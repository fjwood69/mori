"""v2.3.22: safe defaults when mori runs without API keys ("open mode").

Environment: the advisor (``main.build_http_app``, its entry point), intake (``mori_intake.app``, its entry point) and
the ingestion server's CORS. Threat model: with no keys, every request is "anonymous". So a web page the user opens, a
DNS-rebinding page, or another device on the network must not reach the store. Open mode is for one user on one
machine. Keyed deployments must be unchanged, except that CORS is empty by default.

Refusals assert the EFFECT: a cross-site ``GET /api/dream/run`` must not start a dream, and a cross-site
``GET /api/smoke`` must not write an event. The board's request table (14 Dec ruling, Q4) is pinned row by row.
"""

from __future__ import annotations

import asyncio
import logging

import pytest
from starlette.testclient import TestClient

BASE = "http://localhost:8968"


@pytest.fixture
def open_mode(monkeypatch):
    from mori_advisor import auth, policy

    for var in (
        "MORI_API_KEYS",
        "MORI_ADVISOR_API_KEY",
        "MORI_CORS_ORIGINS",
        "MORI_ALLOWED_HOSTS",
        "MORI_HOST",
        "MORI_INTAKE_HOST",
        "MORI_OPEN_MODE_BIND_ANY",
        "PORT",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("APP_PORT", "8968")
    monkeypatch.setenv("MORI_INTAKE_PORT", "8971")
    monkeypatch.setattr(auth, "_KEYS", {})
    monkeypatch.setattr(policy, "_TD_MODE", "host")


@pytest.fixture
def keyed(open_mode, monkeypatch):
    from mori_advisor import auth

    monkeypatch.setattr(auth, "_KEYS", {"k": "a" * 64})


class _Dream:
    def __init__(self):
        self.runs = 0

    async def run(self, dry_run=False):
        self.runs += 1
        return []


@pytest.fixture
def advisor(monkeypatch):
    """The advisor's real middleware stack (build_http_app), with the dream pipeline stubbed to count runs."""
    from mori_advisor import main as m

    dream = _Dream()
    monkeypatch.setattr(m, "dream_pipeline", dream)

    def make():
        return TestClient(m.build_http_app(), base_url=BASE, raise_server_exceptions=False)

    return make, dream


# ── Bind by mode ─────────────────────────────────────────────────────────────


def test_open_mode_binds_loopback_by_default(open_mode):
    from mori_advisor.exposure import bind_host

    assert bind_host("MORI_HOST") == "127.0.0.1"
    assert bind_host("MORI_INTAKE_HOST") == "127.0.0.1"


@pytest.mark.parametrize("host", ["127.0.0.1", "::1", "localhost", "127.0.0.5"])
def test_open_mode_accepts_loopback_binds(open_mode, monkeypatch, host):
    from mori_advisor.exposure import bind_host

    monkeypatch.setenv("MORI_HOST", host)
    assert bind_host("MORI_HOST") == host


@pytest.mark.parametrize("host", ["0.0.0.0", "100.64.0.10", "192.0.2.10", "::", "nuc.example"])
def test_open_mode_refuses_non_loopback_binds(open_mode, monkeypatch, host):
    from mori_advisor.exposure import BindRefused, bind_host

    monkeypatch.setenv("MORI_HOST", host)
    with pytest.raises(BindRefused, match="MORI_API_KEYS"):
        bind_host("MORI_HOST")


def test_the_acknowledgement_allows_an_explicit_bind_and_logs_critical(
    open_mode, monkeypatch, caplog
):
    from mori_advisor.exposure import bind_host

    monkeypatch.setenv("MORI_OPEN_MODE_BIND_ANY", "1")
    monkeypatch.setenv("MORI_HOST", "0.0.0.0")
    with caplog.at_level(logging.CRITICAL):
        assert bind_host("MORI_HOST") == "0.0.0.0"
    assert any(r.levelno == logging.CRITICAL and "OPEN MODE" in r.message for r in caplog.records)


def test_the_acknowledgement_alone_still_binds_loopback(open_mode, monkeypatch):
    from mori_advisor.exposure import bind_host

    monkeypatch.setenv("MORI_OPEN_MODE_BIND_ANY", "1")
    assert bind_host("MORI_HOST") == "127.0.0.1"


def test_keyed_mode_binds_all_interfaces_or_the_override(keyed, monkeypatch):
    from mori_advisor.exposure import bind_host

    assert bind_host("MORI_HOST") == "0.0.0.0"
    monkeypatch.setenv("MORI_HOST", "100.64.0.10")
    assert bind_host("MORI_HOST") == "100.64.0.10"


def test_a_legacy_key_counts_as_keyed(open_mode, monkeypatch):
    from mori_advisor import auth
    from mori_advisor.exposure import bind_host
    from mori_advisor.exposure import open_mode as is_open

    monkeypatch.setenv("MORI_ADVISOR_API_KEY", "b" * 64)
    auth.init_auth()
    try:
        assert not is_open() and bind_host("MORI_HOST") == "0.0.0.0"
    finally:
        monkeypatch.delenv("MORI_ADVISOR_API_KEY")
        auth.init_auth()


def test_advisor_entry_point_exits_on_a_refused_bind(open_mode, monkeypatch, caplog):
    from mori_advisor import main as m

    monkeypatch.setenv("MORI_HOST", "0.0.0.0")
    with caplog.at_level(logging.CRITICAL), pytest.raises(SystemExit) as exc:
        m._bind_or_exit()
    assert exc.value.code == 1
    assert any(
        r.levelno == logging.CRITICAL and "Refusing to start" in r.message for r in caplog.records
    )


def test_intake_entry_point_loads_keys_before_binding(open_mode, monkeypatch):
    """Board build detail: init_auth() before bind_host() and uvicorn.run(), so a legacy key binds as keyed."""
    import uvicorn

    from mori_advisor import auth
    from mori_intake import __main__ as entry

    seen = {}
    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: seen.update(k))
    monkeypatch.setenv("MORI_ADVISOR_API_KEY", "c" * 64)
    try:
        entry.main()
        assert seen["host"] == "0.0.0.0" and seen["port"] == 8971
    finally:
        monkeypatch.delenv("MORI_ADVISOR_API_KEY")
        auth.init_auth()


def test_intake_entry_point_refuses_a_wide_open_bind(open_mode, monkeypatch):
    import uvicorn

    from mori_intake import __main__ as entry

    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: pytest.fail("must not start"))
    monkeypatch.setenv("MORI_INTAKE_HOST", "0.0.0.0")
    with pytest.raises(SystemExit) as exc:
        entry.main()
    assert exc.value.code == 1


# ── CORS ─────────────────────────────────────────────────────────────────────


def test_cors_is_empty_by_default(open_mode):
    from mori_advisor.exposure import cors_origins

    assert cors_origins() == []


def test_a_star_anywhere_is_dropped_in_open_mode(open_mode, monkeypatch, caplog):
    from mori_advisor.exposure import cors_origins

    monkeypatch.setenv("MORI_CORS_ORIGINS", "*, http://a.example")
    with caplog.at_level(logging.WARNING):
        assert cors_origins() == ["http://a.example"]
    assert any("'*'" in r.message for r in caplog.records)


def test_a_star_is_honoured_in_keyed_mode(keyed, monkeypatch, advisor):
    make, _ = advisor
    monkeypatch.setenv("MORI_CORS_ORIGINS", "*")
    r = make().get("/health", headers={"Origin": "https://evil.example"})
    assert r.status_code == 200 and r.headers.get("access-control-allow-origin") == "*"


def test_keyed_mode_sends_no_acao_by_default(keyed, advisor):
    make, _ = advisor
    r = make().get("/health", headers={"Origin": "https://evil.example"})
    assert r.status_code == 200 and "access-control-allow-origin" not in r.headers


def test_open_mode_never_sends_a_star(open_mode, monkeypatch, advisor):
    make, _ = advisor
    monkeypatch.setenv("MORI_CORS_ORIGINS", "*, http://a.example")
    r = make().get("/health", headers={"Origin": "http://a.example"})
    assert (
        r.status_code == 200 and r.headers.get("access-control-allow-origin") == "http://a.example"
    )


def test_intake_and_ingestion_send_no_acao(open_mode):
    from mori_advisor import ingestion_server
    from mori_intake.app import app as intake_app

    for app in (intake_app, ingestion_server.app):
        r = TestClient(app, base_url="http://localhost:8971").get(
            "/health", headers={"Origin": "http://localhost:8971"}
        )
        assert r.status_code == 200 and "access-control-allow-origin" not in r.headers


# ── Host (open mode) ─────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "host",
    ["localhost:8968", "127.0.0.1:8968", "[::1]:8968", "localhost", "LOCALHOST:8968", "LocalHost"],
)
def test_loopback_hosts_pass(open_mode, advisor, host):
    make, _ = advisor
    assert make().get("/health", headers={"Host": host}).status_code == 200


@pytest.mark.parametrize(
    "host",
    [
        "evil.example",
        "rebind.attacker.test:8968",
        "0.0.0.0:8968",
        "localhost.:8968",
        "127.0.0.1.evil.example",
        "192.0.2.10:8968",
    ],
)
def test_other_hosts_get_400(open_mode, advisor, host):
    make, dream = advisor
    c = make()
    assert c.get("/health", headers={"Host": host}).status_code == 400
    assert c.get("/api/dream/run", headers={"Host": host}).status_code == 400
    assert c.post("/mcp", headers={"Host": host}, json={}).status_code == 400
    assert dream.runs == 0


def test_a_missing_host_gets_400(open_mode):
    from mori_advisor.exposure import OpenModeGuard

    reached, sent = [], []

    async def inner(scope, receive, send):
        reached.append(scope)

    async def send(msg):
        sent.append(msg)

    async def receive():
        return {"type": "http.request", "body": b""}

    guard = OpenModeGuard(inner, service="advisor")
    asyncio.run(
        guard({"type": "http", "method": "GET", "path": "/health", "headers": []}, receive, send)
    )
    assert not reached and sent[0]["status"] == 400


def test_allowed_hosts_extend_but_refuse_wildcards_ports_and_paths(open_mode, monkeypatch, advisor):
    from mori_advisor.exposure import allowed_hosts

    monkeypatch.setenv("MORI_ALLOWED_HOSTS", "nuc.local, *.local, *, nuc.lan:8968, a/b, [fd00::1]")
    assert allowed_hosts() == ["localhost", "127.0.0.1", "[::1]", "nuc.local", "[fd00::1]"]
    make, _ = advisor
    assert make().get("/health", headers={"Host": "nuc.local:8968"}).status_code == 200
    assert make().get("/health", headers={"Host": "x.local:8968"}).status_code == 400


def test_keyed_mode_accepts_any_host(keyed, advisor):
    """No regression for Tailscale by IP or MagicDNS."""
    make, _ = advisor
    for host in ("100.64.0.11:8968", "mori-advisor.tail1234.ts.net", "evil.example"):
        assert make().get("/health", headers={"Host": host}).status_code == 200


# ── Origin and Sec-Fetch-Site (open mode): the board's table ─────────────────

CROSS = [
    {"Sec-Fetch-Site": "cross-site"},
    {"Sec-Fetch-Site": "same-site"},  # sibling localhost ports
    {"Origin": "https://evil.example"},
    {"Origin": "http://localhost:9999"},  # same host, other port
    {"Origin": "null"},
    {"Origin": "https://evil.example", "Sec-Fetch-Site": "same-origin"},
]


@pytest.mark.parametrize("headers", CROSS, ids=lambda h: ",".join(f"{k}={v}" for k, v in h.items()))
@pytest.mark.parametrize("method", ["GET", "POST"])
def test_cross_site_requests_cannot_start_a_dream(open_mode, advisor, headers, method):
    make, dream = advisor
    r = make().request(method, "/api/dream/run", headers=headers)
    assert r.status_code == 403 and dream.runs == 0


def test_cross_site_get_cannot_write_a_smoke_event(open_mode, advisor, monkeypatch):
    from mori_advisor import main as m

    appended = []

    class _Log:
        async def append_event(self, **kw):
            appended.append(kw)

        def __getattr__(self, name):
            raise AssertionError(f"smoke reached the store ({name})")

    monkeypatch.setattr(m, "session_log", _Log())
    make, _ = advisor
    r = make().get("/api/smoke", headers={"Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403 and appended == []


ALLOWED = [
    {},  # neither header: curl, MCP clients, cron
    {"Sec-Fetch-Site": "none"},  # a typed URL
    {"Sec-Fetch-Site": "same-origin"},
    {"Origin": "http://localhost:8968", "Sec-Fetch-Site": "same-origin"},
    {"Origin": "HTTP://LOCALHOST:8968"},
    {"Origin": "http://127.0.0.1:8968"},
]


@pytest.mark.parametrize(
    "headers", ALLOWED, ids=lambda h: ",".join(f"{k}={v}" for k, v in h.items()) or "none"
)
def test_same_origin_and_headerless_requests_reach_the_dream(open_mode, advisor, headers):
    make, dream = advisor
    r = make().get("/api/dream/run", headers=headers)
    assert r.status_code == 200 and dream.runs == 1


def test_a_listed_origin_is_allowed_whatever_sec_fetch_site_says(open_mode, monkeypatch, advisor):
    make, dream = advisor
    monkeypatch.setenv("MORI_CORS_ORIGINS", "http://dash.example:3000")
    r = make().post(
        "/api/dream/run",
        headers={"Origin": "http://dash.example:3000", "Sec-Fetch-Site": "cross-site"},
    )
    assert r.status_code == 200 and dream.runs == 1


def test_options_preflight_from_a_listed_origin_works(open_mode, monkeypatch, advisor):
    make, _ = advisor
    monkeypatch.setenv("MORI_CORS_ORIGINS", "http://dash.example:3000")
    r = make().options(
        "/api/memories",
        headers={
            "Origin": "http://dash.example:3000",
            "Access-Control-Request-Method": "GET",
            "Sec-Fetch-Site": "cross-site",
        },
    )
    assert (
        r.status_code == 200
        and r.headers.get("access-control-allow-origin") == "http://dash.example:3000"
    )


def test_conflicting_duplicate_headers_are_refused(open_mode):
    from mori_advisor.exposure import request_allowed

    def scope(*pairs):
        return {"headers": [(k.encode(), v.encode()) for k, v in pairs]}

    assert (
        request_allowed(
            scope(("origin", "http://localhost:8968"), ("origin", "https://evil.example")), 8968
        )[0]
        is False
    )
    assert (
        request_allowed(
            scope(("sec-fetch-site", "same-origin"), ("sec-fetch-site", "cross-site")), 8968
        )[0]
        is False
    )
    assert (
        request_allowed(
            scope(("sec-fetch-site", "same-origin"), ("Sec-Fetch-Site", "SAME-ORIGIN")), 8968
        )[0]
        is True
    )


def test_keyed_mode_skips_the_origin_checks(keyed, advisor):
    make, _ = advisor
    r = make().get(
        "/health", headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"}
    )
    assert r.status_code == 200


def test_lifespan_scopes_pass_straight_through(open_mode):
    from mori_advisor.exposure import OpenModeGuard

    reached = []

    async def inner(scope, receive, send):
        reached.append(scope["type"])

    asyncio.run(OpenModeGuard(inner, service="advisor")({"type": "lifespan"}, None, None))
    assert reached == ["lifespan"]


# ── Intake ───────────────────────────────────────────────────────────────────


def test_intake_refuses_cross_site_and_foreign_host_before_the_route(open_mode, monkeypatch):
    from mori_intake import app as intake

    calls = []
    monkeypatch.setattr(intake, "_require_write", lambda key: calls.append(key) or "anonymous")
    c = TestClient(intake.app, base_url="http://localhost:8971", raise_server_exceptions=False)
    body = {"content": "x", "source": "t"}
    assert (
        c.post(
            "/intake/submissions", json=body, headers={"Origin": "https://evil.example"}
        ).status_code
        == 403
    )
    assert (
        c.post(
            "/intake/submissions", json=body, headers={"Sec-Fetch-Site": "cross-site"}
        ).status_code
        == 403
    )
    assert (
        c.post("/intake/submissions", json=body, headers={"Host": "evil.example"}).status_code
        == 400
    )
    assert calls == []


def test_intake_refuses_anonymous_writes_in_api_mode(open_mode, monkeypatch):
    from fastapi import HTTPException

    from mori_advisor import policy
    from mori_intake import app as intake

    assert intake._require_write(None) == "anonymous"  # open host mode keeps them
    monkeypatch.setattr(policy, "_TD_MODE", "api")
    with pytest.raises(HTTPException) as exc:
        intake._require_write(None)
    assert exc.value.status_code == 403


# ── Added after mutation run 1 ───────────────────────────────────────────────


@pytest.mark.parametrize(
    "env, keys, want",
    [
        ({}, {}, "127.0.0.1"),
        ({}, {"k": "a" * 64}, "0.0.0.0"),
        ({"MORI_HOST": "::1"}, {}, "::1"),
        ({"MORI_HOST": "10.0.0.5"}, {"k": "a" * 64}, "10.0.0.5"),
    ],
)
def test_advisor_serve_binds_by_mode(open_mode, monkeypatch, env, keys, want):
    """The advisor's entry point (main._serve) passes bind_host's choice to uvicorn (mutant B4)."""
    import uvicorn

    from mori_advisor import auth
    from mori_advisor import main as m

    seen = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **k: seen.update(k))
    monkeypatch.setattr(auth, "_KEYS", keys)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    m._serve()
    assert seen["host"] == want and seen["port"] == 8968


def test_advisor_serve_exits_on_a_refused_bind(open_mode, monkeypatch):
    import uvicorn

    from mori_advisor import main as m

    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: pytest.fail("must not start"))
    monkeypatch.setenv("MORI_HOST", "0.0.0.0")
    with pytest.raises(SystemExit):
        m._serve()


def test_a_foreign_preflight_is_left_to_cors(open_mode, advisor):
    """OPTIONS is exempt from the guard (board Q4): a foreign-origin preflight gets CORS's refusal, not the guard's 403."""
    make, _ = advisor
    r = make().options(
        "/api/memories",
        headers={
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "GET",
            "Sec-Fetch-Site": "cross-site",
        },
    )
    assert r.status_code == 400 and "access-control-allow-origin" not in r.headers


def test_origin_null_is_refused_even_when_listed(open_mode, monkeypatch, advisor):
    make, dream = advisor
    monkeypatch.setenv("MORI_CORS_ORIGINS", "null")
    assert make().post("/api/dream/run", headers={"Origin": "null"}).status_code == 403
    assert dream.runs == 0


def test_intake_candidates_follows_the_same_rule(open_mode, monkeypatch):
    """GET /intake/candidates is write-gated by design (operators only), so in api mode with no keys the anonymous
    caller, read-only like the advisor's, is refused there too. Open host mode keeps it (board D-item)."""
    from fastapi import HTTPException

    from mori_advisor import policy
    from mori_intake import app as intake

    monkeypatch.setattr(policy, "_TD_MODE", "api")
    c = TestClient(intake.app, base_url="http://localhost:8971", raise_server_exceptions=False)
    assert c.get("/intake/candidates").status_code == 403
    monkeypatch.setattr(policy, "_TD_MODE", "host")
    with pytest.raises(
        Exception
    ) as exc:  # past auth: the route then needs the DB pool, absent here
        TestClient(intake.app, base_url="http://localhost:8971").get("/intake/candidates")
    assert not isinstance(exc.value, HTTPException)


def test_open_mode_logs_one_accurate_warning(open_mode, monkeypatch, caplog):
    """Board, 15 Dec: the start-up warning names the bind address, the checks and the empty CORS default, and nothing
    says the server is open to the network."""
    from mori_advisor import auth
    from mori_advisor.exposure import bind_host

    with caplog.at_level(logging.INFO):
        auth.init_auth()
        bind_host("MORI_HOST")
    text = " ".join(r.getMessage() for r in caplog.records)
    assert "open to anyone on the network" not in text
    warnings = [
        r.getMessage()
        for r in caplog.records
        if r.levelno == logging.WARNING and "OPEN MODE" in r.getMessage()
    ]
    assert len(warnings) == 1
    assert (
        "127.0.0.1" in warnings[0]
        and "Host and Origin checks" in warnings[0]
        and "MORI_CORS_ORIGINS" in warnings[0]
    )


def test_host_case_is_normalised_by_the_guard(open_mode):
    """Host names are case-insensitive: the guard lower-cases Host itself, so the result doesn't depend on the
    installed Starlette (1.10 lower-cases, 1.7 doesn't). An upper-case FOREIGN host is still refused."""
    from mori_advisor.exposure import OpenModeGuard

    def call(host):
        reached, sent = [], []

        async def inner(scope, receive, send):
            reached.append(dict(scope["headers"]).get(b"host"))

        async def send(msg):
            sent.append(msg)

        scope = {
            "type": "http",
            "method": "GET",
            "path": "/health",
            "headers": [(b"host", host.encode())],
        }
        asyncio.run(OpenModeGuard(inner, service="advisor")(scope, None, send))
        return reached, sent

    reached, _ = call("LOCALHOST:8968")
    assert reached == [b"localhost:8968"]
    reached, sent = call("EVIL.EXAMPLE")
    assert reached == [] and sent[0]["status"] == 400
