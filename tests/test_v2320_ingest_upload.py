"""v2.3.20: the ingestion upload API works, and writes where mori reads (board ruling, 13 Dec 2026).

Environment: the ingestion server runs beside mori-advisor on the same data directory; production is Postgres.
Threat model: none — correctness. Before this release:
  1. ``_worker`` ran the async ``ingest_content`` through ``asyncio.to_thread`` and never awaited it, so every upload
     since v2.1.8 failed with "'coroutine' object has no attribute 'get'";
  2. the server's pipeline was wired to the SQLite store whatever the backend, so under Postgres a fixed upload would
     have written to a file nothing reads;
  3. ``/api/ingest/status`` read the SQLite file under any backend;
  4. ``/ready`` (and the start-up check) dropped ``PostgresStore.ping``'s coroutine, so ``/ready`` was always "ok".
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import textwrap
import uuid
from pathlib import Path

import pytest
from starlette.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
PG_URL = os.environ.get("MORI_TEST_DATABASE_URL", "")


# ── 1. the worker awaits the pipeline ──────────────────────────────────────────


class _FakePipeline:
    def __init__(self):
        self.calls = 0

    async def ingest_content(self, **kwargs):
        self.calls += 1
        return {"memories_written": 2, "error_details": []}


def test_the_worker_awaits_ingest_content_and_the_job_completes(monkeypatch):
    import mori_advisor.ingestion_server as ing

    fake = _FakePipeline()
    monkeypatch.setattr(ing, "pipeline", fake)

    async def run():
        q: asyncio.Queue = asyncio.Queue()
        monkeypatch.setattr(ing, "job_queue", q, raising=False)
        job_id = str(uuid.uuid4())
        ing.jobs[job_id] = ing.JobStatus(
            job_id=job_id,
            status="queued",
            files=["a.md"],
            params={
                "focus": "all",
                "tier": "working",
                "tags": "",
                "dry_run": False,
                "force": False,
            },
        )
        worker = asyncio.create_task(ing._worker())
        await q.put(
            (
                job_id,
                [ing._UploadedFile(name="a.md", content_b64="eA==", mime_type="text/markdown")],
            )
        )
        await asyncio.wait_for(q.join(), timeout=5)
        worker.cancel()
        return ing.jobs.pop(job_id)

    job = asyncio.run(run())
    assert job.errors == [], job.errors
    assert (job.status, job.memories_written, fake.calls) == ("complete", 2, 1)


# ── 2. the pipeline writes through the configured backend ───────────────────────────

_WIRING = textwrap.dedent(
    """
    import asyncio, base64, inspect, json, os, sys
    from pathlib import Path
    import mori_advisor.ingestion_server as ing

    async def _a(x):
        return await x if inspect.isawaitable(x) else x

    store, pipe = ing.store, ing.pipeline
    expected_mem = store._mem if hasattr(store, "_mem") else store
    assert pipe._store is store, ("pipeline store is not the server store", type(pipe._store).__name__)
    assert pipe.memory_store is expected_mem, ("memory_store", type(pipe.memory_store).__name__)

    name, marker = sys.argv[1], sys.argv[2]
    mem = {"name": name, "title": "v2.3.20 wiring probe " + marker, "description": "wiring probe",
           "body": "The ingestion server writes through the configured backend. " + marker,
           "type": "pattern", "confidence": 0.95}
    pipe.client.consult = lambda **kw: json.dumps([mem])

    async def run():
        await _a(store.bootstrap())
        res = await pipe.ingest_content(
            files=[{"name": name + ".md", "content_b64": base64.b64encode(("# probe " + marker).encode()).decode(),
                    "mime_type": "text/markdown"}],
            tier="working", tags=["v2320-wiring"], force=True)
        got = await _a(store.read(name))
        status = await _a(store.get_ingestion_status(limit=50))
        if hasattr(store, "aclose"):
            await _a(store.aclose())
        return res, got, status

    res, got, status = asyncio.run(run())
    print("WRITTEN", res.get("memories_written"))
    print("READBACK", marker in str(got))
    print("STATUS", (name + ".md") in str(status))
    print("SQLITE_FILE", (Path(os.environ["MORI_ADVISOR_DATA"]) / "memories.db").exists())
    """
)


@pytest.mark.parametrize("backend", ["sqlite", "postgres"])
def test_the_server_pipeline_writes_through_the_configured_backend(backend, tmp_path):
    """Run in a fresh interpreter: the server builds its store and pipeline at import, from the environment."""
    if backend == "postgres" and not PG_URL:
        pytest.skip("Postgres test database not configured")
    env = {k: v for k, v in os.environ.items() if k != "MORI_DATABASE_URL"}
    env["MORI_ADVISOR_DATA"] = str(tmp_path)
    if backend == "postgres":
        env["MORI_DATABASE_URL"] = PG_URL
    name = f"v2320-wiring-{backend}-{uuid.uuid4().hex[:10]}"
    marker = uuid.uuid4().hex
    r = subprocess.run(
        [sys.executable, "-c", _WIRING, name, marker],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert r.returncode == 0, r.stderr[-3000:]
    out = dict(line.split(" ", 1) for line in r.stdout.splitlines() if " " in line)
    assert out.get("WRITTEN") == "1", r.stdout
    assert out.get("READBACK") == "True", r.stdout  # readable through the store mori reads
    assert out.get("STATUS") == "True", r.stdout  # the status route's source sees the job
    if backend == "postgres":
        assert out.get("SQLITE_FILE") == "False", "a SQLite memories.db was created under Postgres"


# ── 3. the status route reads the backend ───────────────────────────────────────


class _SyncStore:
    def get_ingestion_status(self, limit=20):
        return f"STATUS-FROM-BACKEND limit={limit}"

    def ping(self):
        return None


class _AsyncStore:
    async def get_ingestion_status(self, limit=20):
        return f"STATUS-FROM-BACKEND limit={limit}"

    async def ping(self):
        return None


def _authed_client(monkeypatch):
    import mori_advisor.ingestion_server as ing

    ing.app.dependency_overrides[ing.require_api_key] = lambda: "test"
    return ing, TestClient(ing.app)


@pytest.mark.parametrize("fake", [_SyncStore, _AsyncStore], ids=["sqlite-shape", "postgres-shape"])
def test_the_status_route_reads_the_backend(monkeypatch, fake):
    ing, client = _authed_client(monkeypatch)
    monkeypatch.setattr(ing, "store", fake())
    try:
        r = client.get("/api/ingest/status")
    finally:
        ing.app.dependency_overrides.clear()
    assert r.status_code == 200
    assert r.json() == "STATUS-FROM-BACKEND limit=20"


# ── 4. /ready and start-up await ping() ─────────────────────────────────────────


class _DeadPostgres:
    async def ping(self):
        raise ConnectionError("database is down")


def test_ready_is_503_when_an_async_ping_raises(monkeypatch):
    import mori_advisor.ingestion_server as ing

    monkeypatch.setattr(ing, "store", _DeadPostgres())
    r = TestClient(ing.app).get("/ready")
    assert r.status_code == 503 and "database is down" in r.text


def test_ready_is_ok_when_an_async_ping_succeeds(monkeypatch):
    import mori_advisor.ingestion_server as ing

    monkeypatch.setattr(ing, "store", _AsyncStore())
    assert TestClient(ing.app).get("/ready").status_code == 200


def test_ready_is_503_when_a_later_ping_raises_after_a_good_start(monkeypatch):
    """Start-up succeeds; the database then goes away; /ready must say so."""
    import mori_advisor.ingestion_server as ing

    state = {"up": True}

    class _Flaky:
        async def bootstrap(self):
            return None

        async def ping(self):
            if not state["up"]:
                raise ConnectionError("database went away")

    monkeypatch.setattr(ing, "store", _Flaky())
    with TestClient(ing.app) as client:
        assert client.get("/ready").status_code == 200
        state["up"] = False
        assert client.get("/ready").status_code == 503


def test_startup_refuses_when_the_async_ping_fails(monkeypatch):
    """Fred's ruling (a), 13 Dec: a database that is down at start-up stops the server — as bootstrap already did."""
    import mori_advisor.ingestion_server as ing

    class _BootsThenDies:
        async def bootstrap(self):
            return None

        async def ping(self):
            raise ConnectionError("database is down")

    monkeypatch.setattr(ing, "store", _BootsThenDies())
    with pytest.raises(ConnectionError):
        with TestClient(ing.app):
            pass
