"""v2.3.20: an explicit ingestion tier is honoured; an omitted one lets the model propose (Fred's rule, board 13 Dec 2026).

Environment: the ingestion pipeline, shared by the upload route and the ``mori_ingest`` tool. Threat model: governance —
nothing reaches canon without review (the canon lock); otherwise correctness. Before this release the model's own
``tier`` label always won (``effective_tier = mem.get("tier", tier)``) and the prompt named the requested tier only
when it was not ``working``, so ``tier=working`` could still send a memory to the review queue.

  Upload           Model says    Result
  tier=working     canonical     written as working, not queued
  tier=working     working       written as working
  (omitted)        canonical     queued for review, as before
  (omitted)        working       written as working, as before
  tier=canonical   working       queued for review as canonical

An omitted tier is logged as ``auto`` (a log value, not a memory tier): ``ingestion_log.tier`` is NOT NULL.
"""

from __future__ import annotations

import asyncio
import base64
import inspect
import json
import sqlite3
import uuid

import pytest

from tests.test_mcp_tools import PG_URL, _make_pg_store, _make_sqlite_store

BACKENDS = ["sqlite"] + (["postgres"] if PG_URL else [])


async def _a(x):
    return await x if inspect.isawaitable(x) else x


class _Model:
    """Stands in for the Bifrost client: replies with one memory labelled ``label`` and records the prompt."""

    def __init__(self, name, label):
        self.name, self.label, self.systems = name, label, []

    def consult(self, **kw):
        self.systems.append(kw.get("system", ""))
        mem = {
            "name": self.name,
            "title": f"title of {self.name}",
            "description": "d",
            "body": "A durable convention for the tier tests.",
            "tags": ["t"],
            "confidence": 0.9,
        }
        if self.label is not _OMIT:
            mem["tier"] = self.label
        return json.dumps([mem])


_OMIT = object()


async def _store(backend, tmp_path):
    return _make_sqlite_store(tmp_path) if backend == "sqlite" else await _make_pg_store()


def _pipeline(store, tmp_path, model):
    from mori_advisor.ingestion import IngestionPipeline

    return IngestionPipeline(
        db_path=tmp_path / "memories.db",
        bifrost_client=model,
        memory_store=store._mem if hasattr(store, "_mem") else store,
        store=store,
    )


async def _facts(backend, store, tmp_path, name, source):
    """(memory tier or None, pending tier or None, ingestion_log tier or None) straight from the database."""
    q_mem = "SELECT tier FROM memories WHERE name = {p} AND deleted_at IS NULL"
    q_pend = "SELECT tier FROM pending_writes WHERE memory_name = {p} AND status = 'pending'"
    q_log = "SELECT tier FROM ingestion_log WHERE source_path = {p}"
    if backend == "sqlite":
        c = sqlite3.connect(tmp_path / "memories.db")
        try:
            one = lambda q, v: (c.execute(q.format(p="?"), (v,)).fetchone() or [None])[0]  # noqa: E731
            return one(q_mem, name), one(q_pend, name), one(q_log, source)
        finally:
            c.close()
    async with store.pool.acquire() as conn:
        return (
            await conn.fetchval(q_mem.format(p="$1"), name),
            await conn.fetchval(q_pend.format(p="$1"), name),
            await conn.fetchval(q_log.format(p="$1"), source),
        )


async def _ingest(backend, tmp_path, label, tier):
    store = await _store(backend, tmp_path)
    name = f"tier-{uuid.uuid4().hex[:10]}"
    model = _Model(name, label)
    pipe = _pipeline(store, tmp_path, model)
    fname = f"{name}.md"
    kwargs = {} if tier is _OMIT else {"tier": tier}
    await pipe.ingest_content(
        files=[
            {
                "name": fname,
                "content_b64": base64.b64encode(b"# convention\nbody").decode(),
                "mime_type": "text/markdown",
            }
        ],
        force=True,
        **kwargs,
    )
    facts = await _facts(backend, store, tmp_path, name, f"content:{fname}")
    if hasattr(store, "aclose"):
        await _a(store.aclose())
    return facts, model


ROWS = [  # (requested tier, model label, expected memories.tier, expected pending tier)
    (
        "working",
        "canonical",
        "working",
        None,
    ),  # row 1: explicit working wins over the model's canonical
    ("working", "working", "working", None),  # row 2
    (
        _OMIT,
        "canonical",
        None,
        "canonical",
    ),  # row 3: omitted → the model proposes → queued, as before
    (_OMIT, "working", "working", None),  # row 4
    (
        "canonical",
        "working",
        None,
        "canonical",
    ),  # row 5: explicit canonical → queued, never written
    ("ephemeral", "canonical", "ephemeral", None),  # explicit ephemeral, hostile label
    (_OMIT, "standard", None, "canonical"),  # standard is not a stored tier: queued as canonical
    (_OMIT, None, "working", None),  # a null label → working
    (_OMIT, "", "working", None),  # a blank label → working, never a blank tier to the store
    (_OMIT, "bogus", "working", None),  # an invalid label → working
    (_OMIT, _OMIT, "working", None),  # no label at all → working
    ("", "canonical", None, "canonical"),  # "" at the pipeline boundary means omitted
]


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize("tier, label, want_mem, want_pending", ROWS)
def test_the_tier_rule(backend, tmp_path, tier, label, want_mem, want_pending):
    (mem_tier, pend_tier, log_tier), _ = asyncio.run(_ingest(backend, tmp_path, label, tier))
    assert (mem_tier, pend_tier) == (want_mem, want_pending)
    explicit = tier is not _OMIT and tier != ""
    assert log_tier == (
        tier if explicit else "auto"
    )  # 'auto' is a LOG value: the run is still recorded


@pytest.mark.parametrize(
    "tier, says", [("working", True), ("ephemeral", True), (_OMIT, False), ("", False)]
)
def test_an_explicit_tier_is_named_in_the_prompt(tmp_path, tier, says):
    _, model = asyncio.run(_ingest("sqlite", tmp_path, "canonical", tier))
    want = f'Set tier to "{tier}"' if says else "Set tier to"
    assert (want in model.systems[0]) is says


@pytest.mark.parametrize("backend", BACKENDS)
def test_an_omitted_tier_is_logged_auto_and_dedup_still_works(backend, tmp_path):
    """The dedup lookup reads ingestion_log: a run that failed to log (None into NOT NULL) would be distilled again."""

    async def run():
        store = await _store(backend, tmp_path)
        name = f"dedup-{uuid.uuid4().hex[:10]}"
        model = _Model(name, "working")
        pipe = _pipeline(store, tmp_path, model)
        f = [
            {
                "name": f"{name}.md",
                "content_b64": base64.b64encode(name.encode()).decode(),
                "mime_type": "text/markdown",
            }
        ]
        await pipe.ingest_content(files=f)
        await pipe.ingest_content(files=f)  # same bytes, no force → skipped by dedup
        status = await _a(store.get_ingestion_status(limit=50))
        if hasattr(store, "aclose"):
            await _a(store.aclose())
        return len(model.systems), status

    calls, status = asyncio.run(run())
    assert calls == 1, (
        "the second upload of identical bytes was distilled again — the first run was not logged"
    )
    assert "auto" in status


# ── the two callers ───────────────────────────────────────────────────────────


@pytest.fixture
def upload_client(monkeypatch):
    from starlette.testclient import TestClient

    import mori_advisor.ingestion_server as ing

    puts: list = []

    class _Q:
        async def put(self, item):
            puts.append(item)

    monkeypatch.setattr(ing, "job_queue", _Q(), raising=False)
    ing.app.dependency_overrides[ing.require_api_key] = lambda: "test"
    try:
        yield ing, TestClient(ing.app)
    finally:
        ing.app.dependency_overrides.clear()


@pytest.mark.parametrize(
    "form, want_status, want_tier",
    [
        ({}, 202, None),
        ({"tier": ""}, 202, None),
        ({"tier": "working"}, 202, "working"),
        ({"tier": "canonical"}, 202, "canonical"),
        ({"tier": "standard"}, 422, None),
        ({"tier": "bogus"}, 422, None),
    ],
    ids=["no-field", "empty", "working", "canonical", "standard-refused", "bogus-refused"],
)
def test_the_upload_route_keeps_omitted_and_explicit_apart(
    upload_client, form, want_status, want_tier
):
    ing, client = upload_client
    r = client.post("/api/ingest/upload", data=form, files={"files": ("a.md", b"# x")})
    assert r.status_code == want_status, r.text
    if want_status == 202:
        assert ing.jobs[r.json()["job_id"]].params["tier"] == want_tier


@pytest.mark.parametrize(
    "arg, want", [(_OMIT, None), ("", None), ("working", "working"), ("canonical", "canonical")]
)
def test_mori_ingest_passes_omitted_as_none(monkeypatch, arg, want):
    from mori_advisor import main as m

    seen: dict = {}

    async def fake_ingest(**kw):
        seen.update(kw)
        return {"files_processed": 0, "memories_written": 0, "chunks_sent": 0, "errors": 0}

    monkeypatch.setattr(m.ingestion_pipeline, "ingest", fake_ingest)
    monkeypatch.setattr(m, "require_role", lambda role: None)
    kwargs = {} if arg is _OMIT else {"tier": arg}
    asyncio.run(m.mori_ingest(source=["/nonexistent"], **kwargs))
    assert seen["tier"] == want


def test_mori_ingest_still_refuses_an_invalid_tier(monkeypatch):
    from mori_advisor import main as m

    monkeypatch.setattr(m, "require_role", lambda role: None)
    out = asyncio.run(m.mori_ingest(source=["/x"], tier="bogus"))
    assert "Invalid tier" in out


@pytest.mark.parametrize("backend", BACKENDS)
def test_the_written_dicts_carry_the_tier_actually_written(backend, tmp_path):
    """What _write_memories returns (the contradiction scan's input) says the written tier, not the model's label."""

    async def run():
        store = await _store(backend, tmp_path)
        name = f"stamp-{uuid.uuid4().hex[:10]}"
        pipe = _pipeline(store, tmp_path, _Model(name, "canonical"))
        mem = {
            "name": name,
            "title": "t",
            "description": "d",
            "body": "b",
            "tier": "canonical",
            "confidence": 0.9,
        }
        written = await pipe._write_memories([mem], "working", ["t"])
        if hasattr(store, "aclose"):
            await _a(store.aclose())
        return written

    written = asyncio.run(run())
    assert [w["tier"] for w in written] == ["working"]


@pytest.mark.parametrize(
    "requested, label, want",
    [
        ("working", "canonical", "working"),
        ("canonical", "working", "canonical"),
        (None, "canonical", "canonical"),
        (None, "standard", "standard"),
        (None, "Working ", "working"),
        (None, None, "working"),
        (None, "", "working"),
        (None, "  ", "working"),
        (None, "bogus", "working"),
        (None, 3, "working"),
    ],
)
def test_the_effective_tier_never_hands_the_store_a_blank_or_invalid_tier(requested, label, want):
    """The rule itself, before any store normaliser can hide a mistake (board: never pass a blank tier to the store)."""
    from mori_advisor.ingestion import _effective_tier

    assert _effective_tier(requested, label) == want
