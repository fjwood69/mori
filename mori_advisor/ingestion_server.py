"""Mori ingestion server — dedicated HTTP upload endpoint for client-side files.

Runs on port 8969 (MORI_INGESTION_PORT). Same image as mori-advisor, different
entrypoint: python -m mori_advisor.ingestion_server

Accepts multipart file uploads, queues them as async jobs, and processes them
through the shared IngestionPipeline, which reads and writes through the configured
store backend (``get_store``: Postgres when MORI_DATABASE_URL is set, else the SQLite
``memories.db``) — the same backend mori-advisor reads. Until v2.3.20 the pipeline here
was wired to SQLite whatever the backend.
"""

from __future__ import annotations

import asyncio
import base64
import inspect
import logging
import os
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import JSONResponse
from starlette.requests import Request

from mori_advisor.bifrost_client import BifrostClient
from mori_advisor.ingestion import IngestionPipeline, requested_tier
from mori_advisor.store import get_store

logger = logging.getLogger(__name__)

# ── Configuration ────────────────────────────────────────────────────────

DATA_DIR = Path(os.environ.get("MORI_ADVISOR_DATA", "/data/mori-advisor"))
INGESTION_PORT = int(os.environ.get("MORI_INGESTION_PORT", "8969"))
BIFROST_BASE_URL = os.environ.get("MORI_BASE_URL", "http://localhost:8787")
BIFROST_TIMEOUT = int(os.environ.get("MORI_BIFROST_TIMEOUT", "900"))
MAX_FILE_MB = int(os.environ.get("MORI_INGESTION_MAX_FILE_MB", "50"))
MAX_TOTAL_MB = MAX_FILE_MB * 4

# ── Models ────────────────────────────────────────────────────────────────


@dataclass
class _UploadedFile:
    name: str
    content_b64: str
    mime_type: str


@dataclass
class JobStatus:
    job_id: str
    status: str  # queued|running|complete|failed
    files: list[str]
    params: dict
    memories_written: int = 0
    errors: list[str] = field(default_factory=list)
    started_at: str | None = None
    completed_at: str | None = None


# ── Global state ──────────────────────────────────────────────────────────

store = get_store(DATA_DIR / "memories.db")
# NOTE: bootstrap() is invoked from the async lifespan below, not at import time —
# the Postgres backend's bootstrap is a coroutine and must run inside a loop.
bifrost = BifrostClient(base_url=BIFROST_BASE_URL, timeout=BIFROST_TIMEOUT)
# v2.3.20: the pipeline writes through THE store the lifespan bootstraps — the configured backend — wired as
# main.py wires its own pipeline. Before, it built a SQLite MemoryStore and (no store=) a SQLiteStore on
# memories.db, so under Postgres every write, dedup check and ingestion-log row went to a file nothing reads.
pipeline = IngestionPipeline(
    db_path=DATA_DIR / "memories.db",
    bifrost_client=bifrost,
    memory_store=store._mem if hasattr(store, "_mem") else store,
    store=store,
)
jobs: dict[str, JobStatus] = {}
job_queue: asyncio.Queue  # initialised in lifespan


# ── Auth ──────────────────────────────────────────────────────────────────


def require_api_key(request: Request) -> str:
    """v2.3.16: the main server's key table (MORI_API_KEYS, constant-time via ``auth.check_key``)
    and the write role or above. Before, only the legacy MORI_ADVISOR_API_KEY was checked, and an
    empty one — production's case — let every request through. The caller's identity is NOT bound
    to the request context: uploads keep ingestion's provenance, so a dreamer key at this door is not
    canon authority (a canonical result is still a proposal)."""
    from mori_advisor.auth import check_key
    from mori_advisor.policy import ROLE_LEVELS, role_for

    provided = request.headers.get("X-Api-Key", "")
    name = check_key(provided) if provided else None
    if name is None or name == "anonymous":  # no key, a wrong key, or auth's open mode
        raise HTTPException(status_code=401, detail="Valid X-Api-Key required")
    if ROLE_LEVELS.get(role_for(name), 0) < ROLE_LEVELS["write"]:
        raise HTTPException(status_code=403, detail="the write role is required")
    return name


def startup_check() -> None:
    """Refuse to start with no API keys configured, or with keys in host mode (the R5 rule) —
    v2.3.16. Loads the key table and roles (``init_auth``), which this process never did before."""
    from mori_advisor import auth
    from mori_advisor.policy import assert_mode_fail_closed

    auth.init_auth()
    if not auth._KEYS:
        logger.critical(
            "Refusing to start: no API keys configured (MORI_API_KEYS) — the ingestion server "
            "accepts uploads only from a key with the write role."
        )
        raise SystemExit("MORI_API_KEYS is not set — the ingestion server needs keys to start.")
    assert_mode_fail_closed(True)


# ── Worker ────────────────────────────────────────────────────────────────


async def _worker() -> None:
    while True:
        job_id, uploaded = await job_queue.get()
        job = jobs[job_id]
        logger.info("ingestion job %s starting: %s", job_id, job.files)
        job.status = "running"
        job.started_at = datetime.now(timezone.utc).isoformat()
        try:
            parsed_tags = [t.strip() for t in job.params["tags"].split(",") if t.strip()]
            # v2.3.20: ingest_content is async (since v2.1.8) — awaited here. It was run through
            # asyncio.to_thread, which returned the un-awaited coroutine, so every upload failed.
            result = await pipeline.ingest_content(
                files=[
                    {"name": u.name, "content_b64": u.content_b64, "mime_type": u.mime_type}
                    for u in uploaded
                ],
                focus=job.params["focus"],
                tier=job.params["tier"],
                tags=parsed_tags,
                dry_run=job.params["dry_run"],
                force=job.params["force"],
            )
            job.status = "complete"
            job.memories_written = result.get("memories_written", 0)
            if result.get("error_details"):
                job.errors = result["error_details"][:10]
        except Exception as e:
            logger.error("Ingestion job %s failed: %s", job_id, e)
            job.status = "failed"
            job.errors = [str(e)]
        finally:
            job.completed_at = datetime.now(timezone.utc).isoformat()
            job_queue.task_done()


# ── App ───────────────────────────────────────────────────────────────────


@asynccontextmanager
async def lifespan(app: FastAPI):
    global job_queue
    # Run schema migrations before serving (async-safe for SQLite + Postgres).
    result = store.bootstrap()
    if inspect.isawaitable(result):
        await result
    # v2.3.20: awaited — PostgresStore.ping is async, and the dropped coroutine never checked anything. A database
    # that is down at start-up stops the server, as bootstrap already did (Fred's ruling, 13 Dec 2026).
    ping = store.ping()
    if inspect.isawaitable(ping):
        await ping
    job_queue = asyncio.Queue()
    asyncio.create_task(_worker())
    yield


app = FastAPI(title="mori-ingestion", lifespan=lifespan, docs_url=None, redoc_url=None)


@app.get("/health")
async def health():
    return {"status": "ok", "service": "mori-ingestion"}


@app.get("/ready")
async def ready():
    try:
        ping = store.ping()
        if inspect.isawaitable(ping):  # v2.3.20: PostgresStore.ping is async; it was never awaited
            await ping
        return {"status": "ok"}
    except Exception as e:
        return JSONResponse(status_code=503, content={"status": "error", "detail": str(e)})


@app.post("/api/ingest/upload", status_code=202, dependencies=[Depends(require_api_key)])
async def upload(
    files: list[UploadFile] = File(...),
    focus: str = Form("all"),
    tier: str | None = Form(None),
    tags: str = Form(""),
    dry_run: bool = Form(False),
    force: bool = Form(False),
):
    # v2.3.20: omitted (no field, or "" — the /ingest skill always sends it) lets the model propose a tier per
    # memory; a given tier is honoured. Before, the field defaulted to "working", so the two were indistinguishable,
    # and "" was refused here with 422.
    tier = requested_tier(tier)
    if tier is not None and tier not in ("working", "canonical", "ephemeral"):
        raise HTTPException(status_code=422, detail=f"Invalid tier '{tier}'")

    max_file_bytes = MAX_FILE_MB * 1024 * 1024
    max_total_bytes = MAX_TOTAL_MB * 1024 * 1024
    uploaded: list[_UploadedFile] = []
    total_bytes = 0

    for f in files:
        data = await f.read()
        if len(data) > max_file_bytes:
            raise HTTPException(
                status_code=413, detail=f"{f.filename}: exceeds {MAX_FILE_MB}MB limit"
            )
        total_bytes += len(data)
        if total_bytes > max_total_bytes:
            raise HTTPException(status_code=413, detail=f"Total upload exceeds {MAX_TOTAL_MB}MB")
        uploaded.append(
            _UploadedFile(
                name=f.filename or "upload",
                content_b64=base64.b64encode(data).decode("ascii"),
                mime_type=f.content_type or "application/octet-stream",
            )
        )

    job_id = str(uuid.uuid4())
    jobs[job_id] = JobStatus(
        job_id=job_id,
        status="queued",
        files=[u.name for u in uploaded],
        params={
            "focus": focus,
            "tier": tier,
            "tags": tags,
            "dry_run": dry_run,
            "force": force,
        },
    )
    logger.info("ingestion job %s queued: %s", job_id, [u.name for u in uploaded])
    await job_queue.put((job_id, uploaded))

    return {"job_id": job_id, "status": "queued", "files": [u.name for u in uploaded]}


@app.get("/api/ingest/job/{job_id}", dependencies=[Depends(require_api_key)])
async def get_job(job_id: str):
    job = jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return {
        "job_id": job.job_id,
        "status": job.status,
        "files": job.files,
        "memories_written": job.memories_written,
        "errors": job.errors,
        "started_at": job.started_at,
        "completed_at": job.completed_at,
    }


@app.get("/api/ingest/status", dependencies=[Depends(require_api_key)])
async def ingest_status():
    # v2.3.20: the configured backend's ingestion log — this read the SQLite file under any backend.
    result = store.get_ingestion_status(limit=20)
    if inspect.isawaitable(result):
        result = await result
    return result


# ── Entry point ───────────────────────────────────────────────────────────

if __name__ == "__main__":
    import uvicorn

    logging.basicConfig(level=logging.INFO)
    startup_check()  # v2.3.16: keys required; host mode with keys refused
    uvicorn.run(app, host="0.0.0.0", port=INGESTION_PORT)
