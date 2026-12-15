# Configuration

## Environment variables

| Variable | Default | Description |
|----------|---------|-------------|
| `MORI_PROVIDER_MODE` | `bifrost` | `direct` or `bifrost`. New users without a custom gateway should set `direct`. |
| `MORI_API_KEY` | — | Provider key (required in `direct` mode) |
| `MORI_BASE_URL` | depends | OpenAI-compatible base URL |
| `MORI_ADVISOR_MODEL` | `moonshotai/kimi-k2.6` | Advisor VK model (bifrost mode) |
| `MORI_DREAM_MODEL` | `moonshotai/kimi-k2.6` | Dream VK model (bifrost mode) |
| `MORI_FAST_MODEL` | `Novita/deepseek/deepseek-v4-flash` | Fast VK model — contradiction scans, cheap tasks (bifrost mode) |
| `MORI_BIFROST_ADVISOR_VK` | `mori-advisor-local` | Bifrost virtual key name for advisor calls |
| `MORI_BIFROST_DREAM_VK` | `mori-dream-local` | Bifrost virtual key name for dream calls |
| `MORI_BIFROST_FAST_VK` | `mori-fast-local` | Bifrost virtual key name for fast calls |
| `MORI_MCP_SERVER_NAME` | `mori` | MCP tool prefix |
| `MORI_ADVISOR_DATA` | `/data/mori-advisor` | Data directory (memories.db, msg.db, etc.) |
| `MORI_INGEST_ROOT` | — (off) | The one folder `mori_ingest` and `mori_ingest_preview` may read server files from. Unset: path ingestion is off (uploads still work). See [Path ingestion](#path-ingestion). |
| `MORI_DATABASE_URL` | — | PostgreSQL connection URL (`postgresql://user:pass@host/db`). If unset, SQLite is used. |
| `MORI_REQUIRE_POSTGRES` | — | If `true`, abort on startup when Postgres is unreachable. Prevents silent SQLite fallback in team/GCP deployments. |
| `APP_PORT` | `8968` | Override the server listen port. Useful for side-by-side UAT instances. |
| `MORI_NATS_URL` | — | NATS JetStream URL for cross-device messaging and `mori-msg` daemon (`nats://user:pass@host:4222`). |
| `MORI_API_KEYS` | — | Named API keys: `name:secret,...`; since v2.3.17 an entry may instead be hashed, `name:sha256:<64 lowercase hex>` (recommended for production deployments). The **first** entry stays plain — see [Authentication](#authentication) |
| `MORI_ADVISOR_API_KEY` | — | Legacy single key (backward compat — prefer `MORI_API_KEYS`; a plain key, warned about in api mode) |
| `MORI_API_KEY_ROLES` | — | Capability roles per key: `name:role,name:role,...` — roles: `read`, `write`, `dreamer`. Names absent from this list default to `read` (fail closed). Only consulted when `MORI_TD_MODE=api`. See [Capability roles](#capability-roles). |
| `MORI_TD_MODE` | `host` | Trusted-dreamer mode switch. `api`: the API key's role is the authority for write/approve operations. `host`: no key-role checks — **one user on one machine** only. Since v2.3.16 a server with API keys configured **refuses to start** unless this is `api`. |
| `MORI_LOCAL_FULL_ACCESS` | `false` | When `true`, a missing actor (e.g. stdio transport without an ASGI request) is treated as having dreamer access. Only set on fully-trusted single-user deployments. |
| `MORI_TRUSTED_DREAMERS` | — | Comma-separated hostnames for write approval bypass (host mode only) |
| `MORI_TIER_ENFORCE` | — | **Retired in v2.3.16** (set, it logs a deprecation and is ignored). The canon lock replaces it — see [The canon lock](#the-canon-lock). |
| `MORI_ANATOMY_ENFORCE` | `audit` | Completeness/anatomy enforcement at `store.write`. `audit` (default): log + count incomplete writes (empty body / missing warrant). `enforce`: route incomplete writes to the pending review queue. Same `audit \| enforce \| enforce:actor` grammar. |
| `MORI_STANDARDS_DIR` | — | Path to team standards .md directory |
| `MORI_SKILLS_DIR` | — | Path to slash command skill files (for /update) |
| `MORI_PROMPTS_DIR` | packaged | Directory of distillation prompt files (`dreamer.txt`, `archivist.txt`). Overrides the packaged defaults — see [Distillation prompts](#distillation-prompts). |
| `MORI_DREAM_INTERVAL` | `60` | Dream pipeline interval in minutes |
| `MORI_BIFROST_TIMEOUT` | `300` | API timeout in seconds |
| `MORI_MSG_HEADLESS_ENABLED` | `false` | Spawn headless `claude` process for incoming `task` messages |
| `MORI_MSG_HEADLESS_TRUSTED` | `""` | Comma-separated hostnames allowed to trigger headless CC |
| `MORI_POST_COMPACT_BRIEF` | `true` | Set to `false` to suppress the PostCompact re-grounding prompt |
| `MORI_POST_COMPACT_WINDOW` | `6h` | Default `since` window for `/brief --post-compact` when the client supplies no marker/session boundary. Accepts `6h`/`30m`/`7d` or ISO-8601. |
| `MORI_CONSULT_CAPTURE` | `true` | Set to `false` to suppress automatic capture of `consult_advisor` responses as working-tier memories |
| `MORI_CAPTURE_THINKING` | `false` | Set to `true` to also capture the assistant's thinking blocks (not just text) when extracting reasoning from the `Stop` hook |
| `MORI_SESSION_IDLE_TTL_S` | `43200` (12 h) | An MCP session unused for this long is refused with 404; the client re-initialises. Positive integer seconds. See [Sessions](#sessions). |
| `MORI_SESSION_MAX_AGE_S` | `604800` (7 d) | Absolute lifetime of an MCP session, however active. |
| `MORI_SESSION_CAP` | `10000` | Live sessions held per process; the least recently used is evicted beyond it. |
| `MORI_ADVISOR_MAX_RETRIES` | `0` | OpenAI-SDK retries for **advisor (consult)** calls only. `0`: a consult call is never re-sent by the SDK (the gateway owns failover). Fast/dream calls keep the SDK default. |
| `MORI_CORS_ORIGINS` | — (none) | Comma-separated origins allowed to read the REST API from a browser on another origin (`GET /api/memories`, `GET /api/memories/{name}`, `GET /api/events`). The bundled pages are same-origin and need nothing. With API keys, `*` is honoured and the routes stay key-gated; in open mode `*` is dropped (v2.3.22). |
| `MORI_HOST` | `0.0.0.0` with keys; `127.0.0.1` in open mode | The address the advisor binds (new in v2.3.22). In open mode only a loopback address is accepted; see [Open mode](#open-mode). |
| `MORI_ALLOWED_HOSTS` | — | Open mode only: extra `Host` names accepted besides `localhost`, `127.0.0.1` and `[::1]`. Entries with `*`, a port or a path are dropped. |
| `MORI_OPEN_MODE_BIND_ANY` | — | Open mode only: `1` lets an explicit non-loopback `MORI_HOST`/`MORI_INTAKE_HOST` start (for a container published only to the host's loopback). It logs a critical line; the Host and Origin checks stay on. |

## Authentication

Mori uses named API keys — one per client. Keys are validated at the transport
layer before any MCP tool or HTTP endpoint is reached.

### Setting keys

```bash
# In your server .env
MORI_API_KEYS=laptop:a1b2...,workstation:c3d4...,ci-runner:sha256:9f86d0...
```

Each entry is `name:secret` or, since v2.3.17, `name:sha256:<hex>`, where:
- `name` is a human-readable label used in logs and audit trail;
- `secret` is a 32-byte hex string (64 chars), or, hashed, the hex is `sha256(secret)` — 64 lowercase hex characters.

The client always sends the plain secret as `X-Api-Key`; for a hashed entry the server hashes what is presented and
compares in constant time. Every entry is compared. Plain entries are accepted (in api mode with a warning naming
them); hashing is recommended for production deployments. An entry that starts with `sha256:` but isn't 64 lowercase
hex is warned about: it would otherwise be a key no client can present.

**The first entry is the deploy contract's identity.** The GCE CD template's deploy check reads the **first**
`MORI_API_KEYS` entry's secret from the env file. So that entry:
- **stays first** — its name owns the contract's working probe rows; renaming it, or putting another key ahead of it,
  makes the contract's working-row write return 202 (another key's row), and the deploy fails;
- **stays plain** — the deploy cuts the secret out of the line; a hashed first entry yields the literal `sha256`;
- **has the `write` role**.

Every later entry may be hashed.

Generate a secret:
```bash
python3 -c "import secrets; print(secrets.token_hex(32))"
```

**Adding a key** — `scripts/mori-key-add.sh`, run by a person in their own terminal (it refuses under Claude Code):
```bash
scripts/mori-key-add.sh --host <user@server> <name> <read|write|dreamer>
```
It generates the secret locally, appends `name:sha256:<hex>` and the role to the server's table (the first entry is
untouched), and shows the secret once. The `key_generate` MCP tool was removed in v2.3.17: it handed a new secret to
whichever agent called it.

**Converting an existing table** in place: `python3 scripts/mori-hash-keys.py <env file>` — idempotent; keeps every
other line; keeps the file's owner and group, mode 600; no backup; refuses if `MORI_ADVISOR_API_KEY` is set or
another line still holds a plain table. It **leaves the first entry plain** and names it; `--include-first` converts
that too, with a warning that a deploy reading the first entry will then fail. v2.3.16 and earlier can't read hashes,
so keep a copy of the plain table until the new release is stable.

**Header only.** The key is accepted only in the `X-Api-Key` header. A request carrying
`?api-key=` or `?api_key=` in its URL is refused with **400** on every path (open ones
included) — URLs end up in access logs. The access log also redacts such values.

### Sessions

An MCP session is bound to the key that opened it (v2.3.12):

- **Every** request on a session must carry that same key in `X-Api-Key` — no key, or a
  different valid key, is refused with 401. Claude Code, Cursor, Antigravity, Cline and
  opencode send the configured header on every request.
- Identity is decided **per request**: the tool sees the actor of the current request, and the
  rate limiter counts session requests like any other.
- Sessions expire after `MORI_SESSION_IDLE_TTL_S` idle or `MORI_SESSION_MAX_AGE_S` in total. An
  expired or unknown session id gets **404** — the MCP signal for "start a new session"; clients
  re-initialise on their own.
- Session ids are logged only as a short hash. `mori_mcp_sessions` and
  `mori_session_rejections_total{reason}` (`no_key`, `wrong_key`, `expired`) are on `/metrics`.

### Deployment assumptions

mori's guarantees hold at the mori boundary. They assume that agents have no operating-system access to the host
running mori, and that review keys are used only from machines where agents don't run.

Each guarantee in this reference is a property of mori under these assumptions — for example, "in api mode, a
canonical row changes only when a dreamer key writes it or approves a proposal". Anything with operating-system access
to the host can edit the key table or the database directly: that is operator tooling, outside mori. The review page
keeps the review key in memory only (asked for on every load, never written to browser storage), so the second
assumption doesn't depend on browser storage behaving itself.

### Web dashboard

Mori serves the web dashboard at its **root URL** (`http://<host>:<port>/`) — open it in
a browser and enter any valid key. It sends the secret as `X-Api-Key` on every `/api/*`
request, exactly like an MCP client. The dashboard is read-only, so any key with read
access works — no special role required. Because it's served same-origin, no base URL or
CORS config is needed. (The page is also available standalone at `dashboard/index.html`
for hosting elsewhere — that cross-origin case needs `MORI_CORS_ORIGINS` to permit the
dashboard's origin; default none.)

### Open mode

If neither `MORI_API_KEYS` nor `MORI_ADVISOR_API_KEY` is set, the server starts in **open mode**: every
request is accepted as "anonymous". Open mode is for **one user on one machine** (v2.3.22):

- **Loopback only.** The advisor and intake bind `127.0.0.1` (or another loopback address in `MORI_HOST` /
  `MORI_INTAKE_HOST`). A non-loopback address refuses to start. To reach mori from another device, Tailscale
  included, **configure API keys**.
- **Host check.** Only `localhost`, `127.0.0.1`, `[::1]` and `MORI_ALLOWED_HOSTS` are accepted (400 otherwise), which
  stops DNS rebinding.
- **Cross-site requests are refused (403)** on every method except `OPTIONS`:
  - a `Sec-Fetch-Site` other than `same-origin` or `none` (so a page on another site, or on another localhost port,
    can't trigger anything);
  - an `Origin` other than this server's own or one in `MORI_CORS_ORIGINS`; and `Origin: null`.
  - A request with neither header (curl, MCP clients, cron) is unaffected.
- **No CORS `*`.** It's dropped from `MORI_CORS_ORIGINS`.
- **Containers:** a server inside a container must bind a non-loopback address for port publishing. Set
  `MORI_HOST=0.0.0.0` **and** `MORI_OPEN_MODE_BIND_ANY=1`, and publish to the host's loopback only
  (`-p 127.0.0.1:8968:8968`). The flag alone doesn't widen the bind. If the host port differs from the container's,
  list the host-side origin (`http://localhost:<host port>`) in `MORI_CORS_ORIGINS`.
- `localhost` may resolve to `::1` first: if a client gets "connection refused", use `127.0.0.1` or set
  `MORI_HOST=::1`.

### Open paths

The following endpoints are always accessible without a key (standard probe convention):

| Path | Purpose |
|------|---------|
| `/health` | Liveness probe |
| `/ready` | Readiness probe |
| `/metrics` | Prometheus scrape |

### Capability roles

Key-based capability scoping requires **both** `MORI_API_KEY_ROLES` and `MORI_TD_MODE=api`.
Setting `MORI_API_KEY_ROLES` alone has no effect — the mode switch must be explicitly opted in.

#### Roles (least to most privileged)

| Role | Allowed operations |
|------|-------------------|
| `read` | All read operations — `memory_read`, `memory_list`, `memory_search`, `memory_export` (returns the content), `brief`, `pensieve`, `GET /api/memories`, `GET /api/events`, etc. |
| `write` | Read + `memory_write`, `memory_delete`, `memory_rollback`, `mori_ingest`, `dream_run`, `consult_advisor`, `nats_pub`, `msg_send`, `POST /api/memories`, `DELETE /api/memories/{name}` (soft; v2.3.17), `POST /api/memories/{name}/restore` (v2.3.17), `POST /api/events`, `POST /api/events/raw`, `POST /api/precompact`, `/api/dream/run`, `POST /api/git/ingest`, `GET /api/pending`. A canonical row is never changed by a write key: its delete is queued (202), its restore refused (409). |
| `dreamer` | Write + `memory_approve`, `memory_reject` (a reason is required), `memory_protect`, `memory_import`, `memory_export_all`, `standards_reload`, `POST /api/memories/{name}/approve`, `POST /api/memories/{name}/reject` (a `note` is required), `POST /api/memories/{name}/protect`, `DELETE /api/memories/{name}?hard=true` |

v2.3.12 put a role on every state-changing surface: the event, precompact, dream and git-ingest
routes and the ingest/dream/consult/bus tools were previously reachable by any valid key.

Hierarchy: `read < write < dreamer`. A dreamer key may call any operation.

#### Example configuration

```bash
# Server .env
MORI_API_KEYS=laptop:a1b2...,ci-runner:c3d4...,gce-dreamer:e5f6...
MORI_API_KEY_ROLES=laptop:write,ci-runner:read,gce-dreamer:dreamer
MORI_TD_MODE=api
```

- `laptop` — can write memories but cannot approve pending writes
- `ci-runner` — read-only (briefing, search, pensieve)
- `gce-dreamer` — full access including approve/reject/protect

#### Fail-closed defaults

- A name present in `MORI_API_KEYS` but **absent** from `MORI_API_KEY_ROLES` defaults to `read`.
  This is intentional — adding a new key without a role assignment does not accidentally grant write access.
- An **unknown role string** (not `read`, `write`, or `dreamer`) is rejected at startup with an error log
  and the key is assigned `read`.
- A **missing actor** (no ASGI request — e.g. stdio transport) is denied for privileged operations
  unless `MORI_LOCAL_FULL_ACCESS=true`.

#### Backward compatibility

In `host` mode (the default), `MORI_API_KEY_ROLES` is loaded but **not consulted** for authorisation —
existing hostname-based trusted-dreamer logic is unchanged. Switching to `api` mode is a per-deployment
opt-in that takes effect immediately on restart.

The write REST API (#14) is implemented and uses the same `require_role` check, so
"write/approve features require `api` mode" is automatic — they fail closed in `host` mode
until the operator opts in.

## Write chokepoint — audit + tier/anatomy enforcement

Every write passes one audited authorization chokepoint (`store.write`). Two enforcement controls
layer on top of the [capability roles](#capability-roles) above — both ship **audit-mode by
default**, so enabling them is a deliberate, measurable opt-in (a zero-behaviour-change default).

### Universal write audit (always on)

Every write — agent, REST, the dreamer, imports — lands a row in the `write_audit` table in the
**same transaction** as the write: who (actor class + the specific key), what (`op`), the memory
name, a content hash, and the source. Nothing reaches memory unaudited. Read it via `GET /api/audit`.

### The canon lock

Since v2.3.16 a change that would create or alter a **canonical** row — a write (including a
`working` write to a canonical name), a rollback, a soft delete — applies only with **canon
authority**: a request whose authenticated key has the `dreamer` role in api mode, or an approval of
a proposal. Anything else is stored as a proposal (`pending_writes`, with its operation and a digest
of the target's state) and the row is unchanged. A hard delete or a restore of a canonical row
without authority is refused.

- **Review:** `/review`, `memory_pending_list` (dreamer role) and `GET /api/pending/json` show each
  proposal's operation and a server-computed diff. Approval applies exactly what was proposed; if the
  memory changed after the proposal was made, approval fails with `stale-proposal` and changes
  nothing.
- **Proposals are immutable.** A second proposal from the same proposer supersedes the open one (the
  old one is kept, linked); a proposal from a different proposer is refused while one is open, and
  the refusal is audited. Caps: 20 open proposals per key, 50 for ingestion, 10 links in a chain.
- **Audit:** every approve, reject, supersession decision, unsupersede and protect records the
  authenticated key name; a `reviewer` argument is kept only as a note.
- **Exceptions:** operator tooling run directly against the database, `MORI_LOCAL_FULL_ACCESS=true`,
  and the standards import (`MORI_STANDARDS_DIR`, idempotent).
- **Retired:** `MORI_TIER_ENFORCE` and `MORI_SUPERSESSION_MODE=write` (the contradiction scan now only
  proposes supersessions; applying one is a dreamer's decision). Set, each logs a deprecation.

### Anatomy/completeness enforcement — `MORI_ANATOMY_ENFORCE`

A deterministic structural check: a memory needs a non-empty body and a real warrant (the
description/reason), and a directive needs an anchor (file path / symbol / URL).

- `audit` (default) — incomplete writes are logged + counted
  (`mori_anatomy_decisions_total{...,mode="audit"}`); the write proceeds.
- `enforce` — incomplete writes are **downgraded to the pending review queue** instead of saved.
  Same `enforce:actor` grammar.

### Recommended rollout

Ship `audit` (the default), watch `mori_tier_decisions_total` / `mori_anatomy_decisions_total` for
≥1 week to learn the real would-block rate per actor, then flip enforcement **per-actor** before
going global. The metrics are the go/no-go — not a guess.

## Write REST API (#14)

Governed write/approve/reject/delete endpoints for non-MCP consumers (dashboard, CI, agents).
All routes require `MORI_TD_MODE=api` and an appropriate role.

### `POST /api/memories` — propose or write (role: write)

Propose-not-overwrite semantics:
- **New name** → insert as working tier immediately → `201 Created`, `{"status":"created"}`
- **Canonical or protected name** → create a pending proposal; canonical row unchanged → `202 Accepted`, `{"status":"pending"}`
- **Working name, same actor** → idempotent update → `200 OK`, `{"status":"updated"}`
- **Working name, different actor** → create a pending proposal → `202 Accepted`, `{"status":"pending"}`

Body (JSON, all fields optional except `name`):

| Field | Type | Description |
|-------|------|-------------|
| `name` | string | Required. Must match `^[a-zA-Z0-9_-]{1,128}$` |
| `title` | string | Human-readable title |
| `description` | string | One-line summary |
| `type` | string | `project`, `profile`, `pattern`, `decision`, `standard`, `requirement` |
| `tier` | string | `working` (default), `canonical`, `ephemeral` |
| `body` | string | Markdown content (max 64 KB) |
| `tags` | list[str] | Tag strings |
| `origin_clients` | list[str] | Contributing client hostnames |

Unexpected fields are rejected with 400. Oversized body → 400. Bad name → 400.

### `GET /api/pending` — list pending proposals (role: write)

Returns pending writes awaiting dreamer approval. Unapproved agent output is not for read-only eyes.

Query params: `status` (default `pending`; also `approved`, `rejected`).

### `POST /api/memories/{name}/approve` — approve pending write (role: dreamer)

Body: `{"write_id": <int>, "note": "...", "reviewer": "..."}`. `write_id` is required — fetch from `GET /api/pending`.

Race-safe: SQLite uses `BEGIN IMMEDIATE`; Postgres uses `SELECT ... FOR UPDATE` inside a transaction. Concurrent approvals cannot duplicate canonical rows.

### `POST /api/memories/{name}/reject` — reject pending write (role: dreamer)

Body: `{"write_id": <int>, "note": "...", "reviewer": "..."}`.

### `DELETE /api/memories/{name}` — hard-delete a memory (role: dreamer)

Permanently removes the memory entry. Soft-delete (`deleted_at`) is deferred to a follow-up (#16).

### Audit log

Every write/approve/reject/delete emits a structured log line at INFO level:

```
AUDIT op=<op> actor=<key_name> name=<name> content_hash=<sha256[:16]>
```

A structured audit table is deferred to a follow-up (#16).

### Deferred (#16)
- Per-key token-bucket rate-limiting + 1 MB body cap in middleware
- `Idempotency-Key` header + TTL replay cache
- Soft-delete (`deleted_at`)
- Structured audit table

### Backward compatibility

If `MORI_ADVISOR_API_KEY` is set and `MORI_API_KEYS` is not, the single key is
loaded as `{"legacy": <key>}` — in host mode only. In api mode (v2.3.17) a plain key refuses
startup; migrate to named, hashed keys.

### Migration from single key

1. Add a named key for each client: `scripts/mori-key-add.sh --host <user@server> myhost write`
2. The server `.env` then holds `MORI_API_KEYS=myhost:sha256:<hex>,...`
3. Update each client's MCP config with its key
4. Restart server
5. Remove `MORI_ADVISOR_API_KEY` from `.env`

---

## PostgreSQL

Set `MORI_DATABASE_URL` to switch from SQLite to PostgreSQL:

```bash
MORI_DATABASE_URL=postgresql://mori:yourpassword@localhost:5432/mori
```

In team and GCP deployments, also set:

```bash
MORI_REQUIRE_POSTGRES=true   # abort instead of silently falling back to SQLite
```

SQLite remains the default — setting `MORI_DATABASE_URL` is the only change needed to activate
the PostgreSQL backend. The store factory (`get_store()`) selects the backend at startup; no
other code changes are required.

See [docs/reference/team-configuration.md](team-configuration.md) for replication, backup, pgBouncer
configuration, and the SQLite → PostgreSQL migration guide.

---

## Dream interval

How often to run the dream phase depends on session density. The `PreCompact`
hook fires on context compression regardless of schedule, so the cron is just
a safety net for sessions that never compact.

Set via `MORI_DREAM_INTERVAL` in your `.env` file (used by the Docker Compose
dream-cron sidecar). For Podman/systemd deployments, set via the dream timer.

| Team size | Suggested interval | Rationale |
|-----------|-------------------|-----------|
| Solo | 240 (4 hours) | Few events per session, low risk of losing context |
| 1–4 people | 60 (1 hour) | More events, catches cold restarts and short sessions |
| 5–10 people | 30 minutes | High event density, any session could be the last before the server goes down |

## Post-compaction re-ground hook

The `mori-post-compact-brief.sh` hook re-grounds the agent after context compression.
It is wired to the **`SessionStart` event with a `compact` matcher**, not `PostCompact` —
Claude Code's `PostCompact` hook is observability-only and cannot inject anything the model
sees, whereas `SessionStart` re-fires after a compaction (`source=compact`) and its
`additionalContext` is honoured. The hook reads the payload on stdin and only nudges when
`source == "compact"`, prompting the agent to run `/brief --post-compact` — a lightweight
delta that re-establishes shared state (new/superseded memories, pending mori-msg items,
NATS traffic) from before the compaction.

Enabled by default. Disable with:

```bash
export MORI_POST_COMPACT_BRIEF=false
```

The hook is deployed alongside other Mori hooks by `scripts/legacy/install-mori-claude.sh` /
`scripts/legacy/install-mori-claude.ps1` (legacy bespoke installers) or via the plugin (`plugins/mori/`).

## Distillation prompts

The prompts that drive memory distillation are **editable text files**, not baked into the
code — tune them without a code change or image rebuild:

| File | Used by | Schema |
|------|---------|--------|
| `dreamer.txt` | Dream pipeline (session events → memory) | `reason / confidence / path / body / evidence` |
| `archivist.txt` | Ingestion pipeline (`/ingest` corpus → memory) | `name / title / description / body / tier / tags / confidence` |

The shipped defaults live in `mori_advisor/prompts/`. To override, point `MORI_PROMPTS_DIR`
at your own directory (a missing or empty file falls back to a compact built-in prompt, logged):

```bash
# Container: bind-mount a host dir and edit prompts on the host, then restart
podman run ... \
  -e MORI_PROMPTS_DIR=/etc/mori/prompts \
  -v /srv/mori/prompts:/etc/mori/prompts:ro \
  ...
# edit /srv/mori/prompts/dreamer.txt → podman restart mori
```

Prompts are resolved **once at startup**, so changes take effect on the next restart. Do not
put the output-format instruction ("raw JSON only…") in the file — the pipeline appends that
contract last, after the dynamic focus/tier/tags lines, so it always sits in the model's
recency-most position.

## Path ingestion

`mori_ingest` and `mori_ingest_preview` read files from the server's own filesystem, so they're confined to one
folder, `MORI_INGEST_ROOT` (v2.3.21). Without it, both tools refuse every path. Upload ingestion
(`POST /api/ingest/upload` on the ingestion server) takes file bytes and doesn't need it.

- **Use a dedicated folder** holding only what you mean to ingest, for example `/srv/mori-ingest`.
- **Refused as the folder**, which leaves path ingestion off with an error in the log: `/`; `/proc`, `/sys`, `/dev`,
  `/etc`, `/run` and anything inside them; the process home directory; the data directory (`MORI_ADVISOR_DATA`), an ancestor of it,
  or anything inside it.
- **Inside the folder:**
  - sources are resolved, so `..` and symlinks are settled, and must stay inside;
  - relative sources are taken from the folder;
  - dot-files, dot-folders, and names on the sensitive-path denylist (`.env*`, key and certificate files, names
    containing `secret` or `credential`, `.git`/`.ssh`/`.gnupg` folders) are refused **whatever `type` is given**.
    Rename a file inside the folder if its name is refused;
  - only regular files are read;
  - a symlink that leaves the folder is refused where it's found.
- **Every refusal reads the same,** `refused or not found: <source>`, so the tools can't be used to probe the server's
  filesystem. The reason is in the server log.
- **`type=git` isn't accepted for local paths.** Git history arrives through the GitHub webhook.
- **Precondition:** the folder must be owned by the service user and not writable by its group, by others, or by
  other containers or processes. Checking a path and then opening it isn't atomic, and hard links aren't symlinks.
  Both need local write access to the folder.

## Ports

| Port | Service |
|------|---------|
| `8968` | MCP server (streamable HTTP) + event capture API |
