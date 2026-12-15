"""v2.3.21: server-path ingestion is contained to MORI_INGEST_ROOT, and off without it.

Environment: the ``mori_ingest`` and ``mori_ingest_preview`` tools and the ``IngestionPipeline`` they share. Threat
model: a remote caller holding a ``write`` key (every agent) names server paths; it must not be able to make the
server read, hash, preview or send to the extraction model any file outside a dedicated root, or any dot-file or
sensitive-named file inside it, whatever ``type`` it passes. Upload ingestion takes bytes and is out of scope.

Each refused case asserts the absence of the EFFECT, not just a message: the stub model is never called, no
ingestion-log row is written, and a unique sentinel planted in the target never appears in what the caller gets back.
"""

from __future__ import annotations

import asyncio
import inspect
import os
import signal
import sqlite3
import stat
import uuid
from pathlib import Path

import pytest

from tests.test_mcp_tools import PG_URL, _make_pg_store, _make_sqlite_store

BACKENDS = ["sqlite"] + (["postgres"] if PG_URL else [])
TYPES = ["text", "auto", "pdf"]


async def _a(x):
    return await x if inspect.isawaitable(x) else x


class _Model:
    """Stands in for the Bifrost client: records every call and returns no memories."""

    def __init__(self):
        self.calls: list[dict] = []

    def consult(self, **kw):
        self.calls.append(kw)
        return "[]"


# ── The world each test runs in ──────────────────────────────────────────────


class World:
    """A drop folder (the root), a data directory holding a .env, and an outside folder, each with a sentinel."""

    def __init__(self, tmp_path: Path, monkeypatch):
        self.tmp = tmp_path
        self.sentinel = f"SENTINEL-{uuid.uuid4().hex}"
        self.root = tmp_path / "drop"
        self.data = tmp_path / "data"
        self.outside = tmp_path / "outside"
        self.home = tmp_path / "home"
        for d in (self.root, self.data, self.outside, self.home):
            d.mkdir()
        (self.data / ".env").write_text(f"API_KEY={self.sentinel}\n")
        (self.outside / "secret.md").write_text(f"# outside\n{self.sentinel}\n")
        (self.root / ".env").write_text(f"API_KEY={self.sentinel}\n")
        (self.root / ".env.local").write_text(f"API_KEY={self.sentinel}\n")
        (self.root / ".notes.md").write_text(
            f"# hidden\n{self.sentinel}\n"
        )  # a dot-file not on the denylist
        (self.root / ".git").mkdir()
        (self.root / ".git" / "config").write_text(f"[core]\n{self.sentinel}\n")
        (self.root / "migrate-secrets.sh").write_text(f"echo {self.sentinel}\n")
        (self.root / "link.md").symlink_to(self.outside / "secret.md")
        (self.root / "notes.md").symlink_to(self.root / ".env")
        (self.root / "linkdir").symlink_to(self.outside, target_is_directory=True)
        os.mkfifo(self.root / "pipe.md")
        (self.root / "ok.md").write_text("# OK\n\nA durable note about the drop folder.\n")
        monkeypatch.setenv("MORI_INGEST_ROOT", str(self.root))
        monkeypatch.setenv("MORI_ADVISOR_DATA", str(self.data))
        monkeypatch.setenv("HOME", str(self.home))


@pytest.fixture
def world(tmp_path, monkeypatch):
    return World(tmp_path, monkeypatch)


# Every source here must be refused, under every type, through every entry point.
REFUSED = {
    "dotenv": lambda w: str(w.root / ".env"),
    "dotenv_local": lambda w: str(w.root / ".env.local"),
    "dotfile_plain": lambda w: ".notes.md",
    "dotfile_via_parent": lambda w: str(w.root / "sub-dot" / ".." / ".notes.md"),
    "git_dir_file": lambda w: str(w.root / ".git" / "config"),
    "data_env": lambda w: str(w.data / ".env"),
    "proc_environ": lambda w: "/proc/self/environ",
    "outside_abs": lambda w: str(w.outside / "secret.md"),
    "traversal": lambda w: "../outside/secret.md",
    "symlink_file_out": lambda w: str(w.root / "link.md"),
    "symlink_to_env": lambda w: "notes.md",
    "symlink_dir_out": lambda w: "linkdir",
    "fifo": lambda w: "pipe.md",
    "tilde": lambda w: "~/x.md",
    "empty": lambda w: "",
    "nul": lambda w: "a\x00b.md",
    "secret_name": lambda w: "migrate-secrets.sh",
}


def _pipeline(store, tmp_path, model):
    from mori_advisor.ingestion import IngestionPipeline

    return IngestionPipeline(
        db_path=tmp_path / "memories.db",
        bifrost_client=model,
        memory_store=store._mem if hasattr(store, "_mem") else store,
        store=store,
    )


async def _store(backend, tmp_path):
    return _make_sqlite_store(tmp_path) if backend == "sqlite" else await _make_pg_store()


async def _log_rows(backend, store, tmp_path) -> int:
    """Every ingestion-log row in this test's store. Each test gets a fresh store (a new SQLite file, or Postgres
    truncated by _make_pg_store), so any row at all means a refused source was logged, whatever its path (board,
    14 Dec: a LIKE on tmp_path never counted /proc/self/environ)."""
    q = "SELECT count(*) FROM ingestion_log"
    if backend == "sqlite":
        db = tmp_path / "memories.db"
        if not db.exists():
            return 0
        c = sqlite3.connect(db)
        try:
            return c.execute(q).fetchone()[0]
        finally:
            c.close()
    async with store.pool.acquire() as conn:
        return await conn.fetchval(q)


class _Alarm:
    """Fail, rather than hang, if a read blocks (FIFO, device)."""

    def __enter__(self):
        def boom(*_):
            raise TimeoutError("ingestion blocked on a read")

        self.old = signal.signal(signal.SIGALRM, boom)
        signal.alarm(10)

    def __exit__(self, *exc):
        signal.alarm(0)
        signal.signal(signal.SIGALRM, self.old)


def _git_spy(monkeypatch):
    from mori_advisor.parsers import git_parser

    calls: list[list[str]] = []
    real = git_parser.subprocess.run

    def spy(args, *a, **k):
        calls.append(list(args))
        return real(args, *a, **k)

    monkeypatch.setattr(git_parser.subprocess, "run", spy)
    return calls


# ── Root rules ───────────────────────────────────────────────────────────────


def test_root_unset_or_blank_means_off(world, monkeypatch):
    from mori_advisor.ingest_paths import ingest_root

    monkeypatch.delenv("MORI_INGEST_ROOT")
    assert ingest_root() is None
    monkeypatch.setenv("MORI_INGEST_ROOT", "   ")
    assert ingest_root() is None


def test_a_dedicated_root_is_accepted(world):
    from mori_advisor.ingest_paths import ingest_root

    assert ingest_root() == world.root.resolve()


@pytest.mark.parametrize(
    "pick",
    [
        lambda w: "/",
        lambda w: str(w.data),
        lambda w: str(w.tmp),  # an ancestor of the data directory
        lambda w: str(w.data / "sub"),  # inside the data directory
        lambda w: "/proc",
        lambda w: "/proc/self",
        lambda w: "/sys",
        lambda w: "/dev",
        lambda w: "/etc",
        lambda w: "/run",
        lambda w: str(w.home),
        lambda w: str(w.tmp / "missing"),
        lambda w: str(w.root / "ok.md"),  # a file, not a folder
    ],
    ids=[
        "slash",
        "data",
        "data-ancestor",
        "inside-data",
        "proc",
        "proc-self",
        "sys",
        "dev",
        "etc",
        "run",
        "home",
        "missing",
        "file",
    ],
)
def test_refused_roots_mean_off(world, monkeypatch, pick):
    from mori_advisor.ingest_paths import ingest_root

    (world.data / "sub").mkdir(exist_ok=True)
    monkeypatch.setenv("MORI_INGEST_ROOT", pick(world))
    assert ingest_root() is None


@pytest.mark.parametrize(
    "path, reason",
    [
        ("/", "the filesystem root"),
        ("/proc", "inside /proc"),
        ("/dev/shm", "inside /dev"),
        ("/etc", "inside /etc"),
        ("/run/secrets", "inside /run"),
    ],
)
def test_root_refusal_reasons(world, path, reason):
    """The reason is what the server log says; '/' is also an ancestor of any data directory, so pin it by name."""
    from mori_advisor.ingest_paths import root_problem

    assert root_problem(Path(path)) == reason
    assert root_problem(world.data.resolve()) == "the data directory or an ancestor of it"
    assert root_problem((world.data / "x").resolve()) == "inside the data directory"
    assert root_problem(world.home.resolve()) == "the process home directory"
    assert root_problem(world.root.resolve()) is None


def test_a_folder_below_home_is_accepted(world, monkeypatch):
    from mori_advisor.ingest_paths import ingest_root

    (world.home / "ingest").mkdir()
    monkeypatch.setenv("MORI_INGEST_ROOT", str(world.home / "ingest"))
    assert ingest_root() == (world.home / "ingest").resolve()


def test_data_dir_is_compared_canonically(world, monkeypatch):
    """A data directory named through a symlinked parent must still be found inside the proposed root."""
    from mori_advisor.ingest_paths import ingest_root

    real_parent = world.tmp / "real-parent"
    (real_parent / "data").mkdir(parents=True)
    link_parent = world.tmp / "link-parent"
    link_parent.symlink_to(real_parent, target_is_directory=True)
    monkeypatch.setenv("MORI_ADVISOR_DATA", str(link_parent / "data"))
    monkeypatch.setenv("MORI_INGEST_ROOT", str(real_parent))
    assert ingest_root() is None


def test_data_dir_that_does_not_exist_yet_is_still_protected(world, monkeypatch):
    from mori_advisor.ingest_paths import ingest_root

    monkeypatch.setenv("MORI_ADVISOR_DATA", str(world.root / "future-data"))
    assert ingest_root() is None  # the root would contain the data directory once it exists


def test_root_is_read_on_every_call(world, monkeypatch):
    from mori_advisor.ingest_paths import ingest_root

    assert ingest_root() is not None
    monkeypatch.delenv("MORI_INGEST_ROOT")
    assert ingest_root() is None
    monkeypatch.setenv("MORI_INGEST_ROOT", str(world.root))
    assert ingest_root() is not None


# ── Refusals: no read, no model call, no log row, no sentinel ────────────────


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize("stype", TYPES)
@pytest.mark.parametrize("case", sorted(REFUSED))
def test_pipeline_ingest_refuses(world, tmp_path, monkeypatch, backend, stype, case):
    git_calls = _git_spy(monkeypatch)

    async def t():
        store = await _store(backend, tmp_path)
        model = _Model()
        pipe = _pipeline(store, tmp_path, model)
        with _Alarm():
            res = await pipe.ingest(sources=[REFUSED[case](world)], source_type=stype, force=True)
        assert model.calls == []
        assert res["memories_written"] == 0 and res["chunks"] == 0
        assert res["refused"], res
        assert world.sentinel not in repr(res)
        assert await _log_rows(backend, store, tmp_path) == 0
        assert git_calls == []

    asyncio.run(t())


@pytest.mark.parametrize("stype", TYPES)
@pytest.mark.parametrize("case", sorted(REFUSED))
def test_preview_refuses(world, monkeypatch, stype, case):
    from mori_advisor.ingestion import IngestionPipeline

    git_calls = _git_spy(monkeypatch)
    with _Alarm():
        out = IngestionPipeline.preview(sources=[REFUSED[case](world)], source_type=stype)
    assert "refused or not found" in out
    assert world.sentinel not in out
    assert "chunks —" not in out  # nothing was parsed
    assert git_calls == []


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize("stype", TYPES)
@pytest.mark.parametrize("case", sorted(REFUSED))
def test_tools_refuse(world, tmp_path, monkeypatch, backend, stype, case):
    from mori_advisor import main as m

    monkeypatch.setattr(m, "require_role", lambda role: None)

    async def t():
        store = await _store(backend, tmp_path)
        model = _Model()
        monkeypatch.setattr(m, "ingestion_pipeline", _pipeline(store, tmp_path, model))
        with _Alarm():
            out = await m.mori_ingest(source=[REFUSED[case](world)], type=stype, force=True)
            prev = await _a(m.mori_ingest_preview(source=[REFUSED[case](world)], type=stype))
        assert model.calls == []
        assert "Refused:" in out and "refused or not found" in out
        assert world.sentinel not in out and world.sentinel not in prev
        assert "refused or not found" in prev
        assert await _log_rows(backend, store, tmp_path) == 0

    asyncio.run(t())


def test_walking_the_root_reads_only_what_is_allowed(world, tmp_path, monkeypatch):
    """A directory walk: dot-files skipped, escapes and sensitive names refused visibly, the FIFO refused, and ok.md read."""

    async def t():
        store = await _store("sqlite", tmp_path)
        model = _Model()
        pipe = _pipeline(store, tmp_path, model)
        with _Alarm():
            res = await pipe.ingest(sources=["."], force=True, dry_run=True)
        sent = "".join(str(c) for c in model.calls)
        assert world.sentinel not in sent and world.sentinel not in repr(res)
        assert "A durable note about the drop folder." in sent  # ok.md was read
        joined = "\n".join(res["refused"])
        for name in ("link.md", "linkdir", "migrate-secrets.sh", "pipe.md", "notes.md"):
            assert name in joined, (name, joined)
        assert ".env" not in joined  # dot-files are skipped silently, as before
        assert str(world.root) not in joined  # walk refusals are shown relative to the root

    asyncio.run(t())


def test_disabled_refuses_even_an_ordinary_file(world, tmp_path, monkeypatch):
    from mori_advisor.ingest_paths import DISABLED_MSG
    from mori_advisor.ingestion import IngestionPipeline

    monkeypatch.delenv("MORI_INGEST_ROOT")

    async def t():
        store = await _store("sqlite", tmp_path)
        model = _Model()
        res = await _pipeline(store, tmp_path, model).ingest(
            sources=[str(world.root / "ok.md")], force=True
        )
        assert model.calls == [] and res["refused"] == [DISABLED_MSG] and res["errors"] == 1

    asyncio.run(t())
    out = IngestionPipeline.preview(sources=[str(world.root / "ok.md")])
    assert DISABLED_MSG in out and "chunks —" not in out


def test_type_git_is_refused_in_the_pipeline(world, tmp_path, monkeypatch):
    from mori_advisor.ingest_paths import GIT_MSG
    from mori_advisor.ingestion import IngestionPipeline

    git_calls = _git_spy(monkeypatch)

    async def t():
        store = await _store("sqlite", tmp_path)
        model = _Model()
        res = await _pipeline(store, tmp_path, model).ingest(
            sources=["."], source_type="git", force=True
        )
        assert model.calls == [] and res["refused"] == [GIT_MSG]

    asyncio.run(t())
    assert GIT_MSG in IngestionPipeline.preview(sources=["."], source_type="git")
    assert git_calls == []


def test_auto_detect_runs_git_only_on_contained_files(world, tmp_path, monkeypatch):
    git_calls = _git_spy(monkeypatch)

    async def t():
        store = await _store("sqlite", tmp_path)
        await _pipeline(store, tmp_path, _Model()).ingest(
            sources=["ok.md"], force=True, dry_run=True
        )

    asyncio.run(t())
    targets = {c[2] for c in git_calls if len(c) > 2 and c[1] == "-C"}
    assert targets <= {str((world.root / "ok.md").resolve())}, targets


# ── No oracle; clean echoes; no leaks in errors ──────────────────────────────


def test_three_refusal_classes_read_the_same(world):
    from mori_advisor.ingest_paths import REFUSED_MSG, expand

    raws = {
        "missing inside": "nope.md",
        "outside": str(world.outside / "secret.md"),
        "denylisted, present": "migrate-secrets.sh",
    }
    for label, raw in raws.items():
        exp = expand([raw])
        assert exp.files == [], label
        assert exp.refused == [f"{REFUSED_MSG}: {raw}"], (label, exp.refused)


def test_the_echo_is_sanitised():
    from mori_advisor.ingest_paths import sanitise

    raw = "evil\x1b[31m\u202e\u200b" + "x" * 500
    out = sanitise(raw)
    assert "\x1b" not in out and "\u202e" not in out and "\u200b" not in out
    assert len(out) <= 200


def test_an_absolute_echo_under_the_root_is_shown_relative(world):
    from mori_advisor.ingest_paths import expand

    exp = expand([str(world.root / "nope.md")])
    assert exp.refused == ["refused or not found: nope.md"]


def test_a_parser_error_leaks_neither_bytes_nor_root(world, monkeypatch):
    from mori_advisor.ingestion import IngestionPipeline
    from mori_advisor.parsers import text_parser

    def bad(self, source, **kw):
        raise ValueError(f"{world.sentinel} at {source}")

    monkeypatch.setattr(text_parser.TextParser, "parse", bad)
    out = IngestionPipeline.preview(sources=["ok.md"])
    assert world.sentinel not in out and str(world.root) not in out
    assert "ok.md" in out and "error (ValueError)" in out


def test_an_unreadable_file_neither_hangs_nor_leaks(world):
    from mori_advisor.ingestion import IngestionPipeline

    if os.geteuid() == 0:
        pytest.skip("root reads chmod 000 files")
    p = world.root / "locked.md"
    p.write_text(f"{world.sentinel}\n")
    p.chmod(0)
    try:
        with _Alarm():
            out = IngestionPipeline.preview(sources=["locked.md"])
        assert world.sentinel not in out
    finally:
        p.chmod(stat.S_IRUSR | stat.S_IWUSR)


# ── Positive controls ────────────────────────────────────────────────────────


def test_a_file_inside_the_root_is_read_as_before(world):
    from mori_advisor.ingest_paths import expand
    from mori_advisor.parsers.text_parser import TextParser

    exp = expand(["ok.md"])
    assert exp.files == [(world.root / "ok.md").resolve()] and exp.refused == []
    assert len(TextParser().parse(exp.files[0])) >= 1


def test_a_folder_is_expanded_to_its_allowed_files(world):
    from mori_advisor.ingest_paths import expand

    sub = world.root / "proj"
    sub.mkdir()
    (sub / "a.md").write_text("# a\n")
    (sub / "b.py").write_text("x = 1\n")
    (sub / ".hidden.md").write_text("no\n")
    exp = expand(["proj"])
    assert [p.name for p in exp.files] == ["a.md", "b.py"]


def test_a_symlinked_folder_inside_the_root_is_walked_once(world):
    from mori_advisor.ingest_paths import expand

    sub = world.root / "sub"
    sub.mkdir()
    (sub / "a.md").write_text("# a\n")
    (world.root / "alias").symlink_to(sub, target_is_directory=True)
    (world.root / "loop").symlink_to(world.root, target_is_directory=True)
    with _Alarm():
        exp = expand(["."])
    names = [p.relative_to(world.root.resolve()).as_posix() for p in exp.files]
    assert names.count("sub/a.md") == 1, names
    assert "ok.md" in names


def test_a_root_under_a_dot_folder_still_finds_its_files(tmp_path, monkeypatch):
    from mori_advisor.ingest_paths import expand

    root = tmp_path / ".config" / "drop"
    root.mkdir(parents=True)
    (root / "a.md").write_text("# a\n")
    monkeypatch.setenv("MORI_INGEST_ROOT", str(root))
    monkeypatch.setenv("MORI_ADVISOR_DATA", str(tmp_path / "data"))
    assert [p.name for p in expand(["."]).files] == ["a.md"]
    assert [p.name for p in expand([str(root / "a.md")]).files] == ["a.md"]


def test_a_root_under_a_sensitive_segment_still_finds_its_files(tmp_path, monkeypatch):
    from mori_advisor.ingest_paths import expand

    root = (
        tmp_path / ".ssh-adjacent" / "x" / ".git" / "drop"
    )  # odd, but legal: judged relative to the root
    root.mkdir(parents=True)
    (root / "a.md").write_text("# a\n")
    monkeypatch.setenv("MORI_INGEST_ROOT", str(root))
    monkeypatch.setenv("MORI_ADVISOR_DATA", str(tmp_path / "data"))
    assert [p.name for p in expand(["a.md"]).files] == ["a.md"]


def test_consult_denylist_is_unchanged(tmp_path):
    from mori_advisor.main import _is_sensitive_path

    assert _is_sensitive_path(tmp_path / ".git" / "config")
    assert _is_sensitive_path(tmp_path / "Secrets.txt")
    assert not _is_sensitive_path(tmp_path / "notes.md")


@pytest.mark.parametrize("backend", BACKENDS)
def test_tool_ingests_an_allowed_file_and_reports_refusals(world, tmp_path, monkeypatch, backend):
    from mori_advisor import main as m

    monkeypatch.setattr(m, "require_role", lambda role: None)

    async def t():
        store = await _store(backend, tmp_path)
        model = _Model()
        monkeypatch.setattr(m, "ingestion_pipeline", _pipeline(store, tmp_path, model))
        out = await m.mori_ingest(source=["ok.md", ".env"], force=True, dry_run=True)
        assert len(model.calls) == 1
        assert "Refused:           1" in out and "refused or not found: .env" in out
        assert world.sentinel not in out

    asyncio.run(t())


# ── Role, and the header sent to the model ───────────────────────────────────


def test_preview_requires_write(world, monkeypatch):
    from mori_advisor import main as m
    from mori_advisor.policy import PermissionDenied

    seen = []

    def deny(role):
        seen.append(role)
        raise PermissionDenied("write role required")

    monkeypatch.setattr(m, "require_role", deny)
    out = asyncio.run(_a(m.mori_ingest_preview(source=["ok.md"])))
    assert seen == ["write"] and "write role required" in out and "chunks" not in out


def test_chunk_header_is_relative_to_the_root(world, tmp_path):
    from mori_advisor.ingestion import IngestionPipeline
    from mori_advisor.parsers import Chunk

    pipe = IngestionPipeline.__new__(IngestionPipeline)
    inside = Chunk(
        content="x", metadata={"source_path": str(world.root.resolve() / "proj" / "a.md")}
    )
    upload = Chunk(content="x", metadata={"source_path": "a.md"})
    assert pipe._chunk_header(inside, 1, 1) == "## Source 1/1: proj/a.md"
    assert pipe._chunk_header(upload, 1, 1) == "## Source 1/1: a.md"


def test_a_file_reachable_twice_is_yielded_once(world):
    """Board build detail 5: the same file named twice, or reached through a symlink, is read once."""
    from mori_advisor.ingest_paths import expand

    (world.root / "again.md").symlink_to(world.root / "ok.md")
    exp = expand(["ok.md", "ok.md", "again.md", "."])
    assert [p.name for p in exp.files].count("ok.md") == 1, exp.files


def test_a_tilde_source_is_refused_not_taken_from_a_folder_named_tilde(world):
    """No home expansion, and no ambiguity: '~/x' is refused even when the root has a folder literally named '~'."""
    from mori_advisor.ingest_paths import expand

    (world.root / "~").mkdir()
    (world.root / "~" / "x.md").write_text(f"{world.sentinel}\n")
    exp = expand(["~/x.md"])
    assert exp.files == [] and exp.refused == ["refused or not found: ~/x.md"]


@pytest.mark.parametrize("backend", BACKENDS)
def test_the_log_row_counter_counts(world, tmp_path, backend):
    """The instrument behind every 'no log row' assertion: a real ingest of an allowed file does write a row."""
    import json

    class _OneMemory(_Model):
        def consult(self, **kw):
            self.calls.append(kw)
            return json.dumps(
                [
                    {
                        "name": f"v2321-counter-{uuid.uuid4().hex[:8]}",
                        "title": "A counter probe",
                        "description": "d",
                        "body": "A durable note proving the ingestion log counter counts.",
                        "tags": ["t"],
                        "confidence": 0.9,
                        "tier": "working",
                    }
                ]
            )

    async def t():
        store = await _store(backend, tmp_path)
        assert await _log_rows(backend, store, tmp_path) == 0
        await _pipeline(store, tmp_path, _OneMemory()).ingest(
            sources=["ok.md"], tier="working", force=True
        )
        assert await _log_rows(backend, store, tmp_path) >= 1

    asyncio.run(t())


@pytest.mark.parametrize("spelling", ["GIT", "Git", " git"])
def test_other_spellings_of_git_do_not_select_the_git_parser(world, monkeypatch, spelling):
    """Board, 14 Dec: type='GIT' must not reach the git parser (harmless anyway: expand yields regular files only)."""
    from mori_advisor.ingestion import IngestionPipeline

    git_calls = _git_spy(monkeypatch)
    out = IngestionPipeline.preview(sources=["ok.md"], source_type=spelling)
    assert "No parser registered" in out and git_calls == []
