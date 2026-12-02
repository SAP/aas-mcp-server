# SPDX-FileCopyrightText: 2026 SAP SE or an SAP affiliate company and aas-mcp-server contributors
# SPDX-License-Identifier: Apache-2.0

"""
Tests for the health endpoints /health and /ready (issue #150).

Covers the readiness check against a mocked AAS backend, the routes on every
HTTP transport, that they stay outside auth and the MCP middleware, how
build_mcp_server wires them, and the uvicorn access log filter.
"""

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import urlparse

import httpx2
import pytest
import uvicorn
from fastmcp import FastMCP
from fastmcp.server.auth.providers.jwt import StaticTokenVerifier
from fastmcp.server.middleware import Middleware
from fastmcp.utilities.tests import run_server_async

from aas_mcp_server.config import ComponentConfig
from aas_mcp_server.constants import (
    ENV_AAS_HTTP_HEADERS,
    ENV_AAS_READY_CHECK_PATH,
    ENV_AAS_READY_CHECK_TIMEOUT,
    HEALTH_PATH,
    READY_CHECK_CACHE_SECONDS,
    READY_PATH,
)
from aas_mcp_server.health import (
    STATUS_OK,
    STATUS_UNAVAILABLE,
    BackendReadinessCheck,
    register_health_routes,
    validate_ready_check_path,
)
from aas_mcp_server.http_client import build_probe_client
from aas_mcp_server.logging import (
    LOGGER_HTTPX,
    LOGGER_UVICORN_ACCESS,
    ProbeAccessLogFilter,
    ProbeRequestLogFilter,
    readiness_probe_context,
    suppress_probe_logs,
)
from aas_mcp_server.server import (
    HTTP_TRANSPORTS,
    _server_lifespan,
    build_mcp_server,
)

# ---------------------------------------------------------------------------
# Test constants
# ---------------------------------------------------------------------------

BACKEND_URL = "http://aas-backend:8081"
CHECK_PATH = "/description"
HEALTH_LOGGER = "aas_mcp_server.health"

TEST_ISSUER_URL = "https://idp.example.com/realms/test"
TEST_TOKEN = "valid-token"

VALID_SPEC = {
    "openapi": "3.0.0",
    "info": {"title": "Test", "version": "0.0.1"},
    "paths": {},
}

MOCK_OIDC_DISCOVERY = {
    "issuer": TEST_ISSUER_URL,
    "authorization_endpoint": f"{TEST_ISSUER_URL}/authorize",
    "token_endpoint": f"{TEST_ISSUER_URL}/token",
    "jwks_uri": f"{TEST_ISSUER_URL}/.well-known/jwks.json",
    "response_types_supported": ["code"],
    "subject_types_supported": ["public"],
    "id_token_signing_alg_values_supported": ["RS256"],
}

MCP_REQUEST = {
    "jsonrpc": "2.0",
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-03-26",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "1"},
    },
    "id": 1,
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


class FakeClock:
    """A monotonic clock the test moves by hand."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class RecordingBackend:
    """Mock AAS backend: answers with a fixed status or raises, records requests."""

    def __init__(self, status: int = 200, error: type[Exception] | None = None):
        self.status = status
        self.error = error
        self.requests: list[httpx2.Request] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        if self.error is not None:
            raise self.error("backend down", request=request)
        return httpx2.Response(self.status, json={})


class EndlessBodyBackend:
    """Mock AAS backend: answers 200 at once, then streams a body that never ends."""

    def __init__(self) -> None:
        self.requests: list[httpx2.Request] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)

        async def endless() -> AsyncIterator[bytes]:
            while True:
                yield b"x"
                await asyncio.sleep(0.001)

        return httpx2.Response(200, content=endless())


class HangingBackend:
    """Mock AAS backend: accepts the request but never answers."""

    def __init__(self) -> None:
        self.requests: list[httpx2.Request] = []

    async def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        await asyncio.Event().wait()
        raise AssertionError("unreachable")


def make_check(
    backend: Callable[[httpx2.Request], Any],
    base_url: str = BACKEND_URL,
    clock: FakeClock | None = None,
    timeout: float = 1.0,
) -> BackendReadinessCheck:
    client = build_probe_client(
        base_url, timeout=timeout, transport=httpx2.MockTransport(backend)
    )
    return BackendReadinessCheck(
        client, CHECK_PATH, timeout=timeout, clock=clock or FakeClock()
    )


class StubReadiness:
    """Stands in for BackendReadinessCheck in route tests."""

    def __init__(self, ready: bool) -> None:
        self.ready = ready

    async def is_ready(self) -> bool:
        return self.ready


class RecordingMiddleware(Middleware):
    """MCP middleware that records every message it sees."""

    def __init__(self) -> None:
        self.methods: list[str | None] = []

    async def on_message(self, context, call_next):
        self.methods.append(context.method)
        return await call_next(context)


def make_server(ready: bool = True, **kwargs) -> FastMCP:
    mcp = FastMCP("health-test", **kwargs)
    register_health_routes(mcp, StubReadiness(ready))  # type: ignore[arg-type]
    return mcp


def asgi_client(mcp: FastMCP, transport: str = "http") -> httpx2.AsyncClient:
    app = mcp.http_app(transport=transport)  # type: ignore[arg-type]
    return httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://testserver"
    )


# MCP endpoint of each transport in FastMCP's http_app
MCP_ENDPOINTS = {"streamable-http": "/mcp", "sse": "/sse"}


async def unauthenticated_mcp_call(
    client: httpx2.AsyncClient, transport: str, url: str
) -> httpx2.Response:
    """An MCP request without a token: SSE opens its stream with GET,
    streamable-http sends a POST."""
    if transport == "sse":
        return await client.get(url)
    return await client.post(url, json=MCP_REQUEST)


def make_mock_component(name: str = "aas-repo") -> MagicMock:
    m = MagicMock(spec=ComponentConfig)
    m.component_name = name
    m.curation = None
    m.official_spec = Path("/app/specs/official.yaml")
    m.implementation_spec = None
    m.overlay = None
    m.has_both_specs.return_value = False
    return m


def build_server(transport: str, log_level: str = "INFO") -> FastMCP:
    """build_mcp_server with the spec pipeline mocked out."""
    with (
        patch("aas_mcp_server.server.configure_logging"),
        patch("aas_mcp_server.server.process_component_spec", return_value=VALID_SPEC),
        patch("aas_mcp_server.server.flatten_spec_schemas", return_value=VALID_SPEC),
        patch("aas_mcp_server.server.curate_openapi_spec", return_value=VALID_SPEC),
        patch("aas_mcp_server.server.prune_unused_schemas", return_value=VALID_SPEC),
    ):
        return build_mcp_server(
            make_mock_component(),
            BACKEND_URL,
            False,
            log_level=log_level,
            transport=transport,
        )


def route_paths(mcp: FastMCP) -> set[str]:
    return {route.path for route in mcp._get_additional_http_routes()}  # type: ignore[attr-defined]


@pytest.fixture(autouse=True)
def _clean_probe_log_filters():
    """Remove probe filters that a test added to the uvicorn and httpx2 loggers."""
    loggers = [
        logging.getLogger(LOGGER_UVICORN_ACCESS),
        logging.getLogger(LOGGER_HTTPX),
    ]
    before = [list(logger.filters) for logger in loggers]
    yield
    for logger, filters in zip(loggers, before):
        logger.filters = filters


def filter_count(logger_name: str, filter_type: type) -> int:
    return sum(
        isinstance(f, filter_type) for f in logging.getLogger(logger_name).filters
    )


# ---------------------------------------------------------------------------
# Readiness check against the AAS backend
# ---------------------------------------------------------------------------


class TestBackendReadinessCheck:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("status", [200, 401, 403])
    async def test_spec_answer_is_ready(self, status):
        """Every AAS service answers GET /description with 200; the probe
        has no token, so a backend that wants one answers 401 or 403."""
        assert await make_check(RecordingBackend(status)).is_ready() is True

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "status", [204, 301, 302, 400, 404, 405, 429, 500, 502, 503, 504]
    )
    async def test_other_answer_is_not_ready(self, status):
        """A 404 means a wrong AAS_BASE_URL or a backend without the check
        path; redirects, other 4xx and 5xx aren't ready either."""
        assert await make_check(RecordingBackend(status)).is_ready() is False

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "error", [httpx2.ConnectError, httpx2.ReadTimeout, httpx2.RemoteProtocolError]
    )
    async def test_transport_error_is_not_ready(self, error):
        assert await make_check(RecordingBackend(error=error)).is_ready() is False

    @pytest.mark.asyncio
    async def test_requests_path_below_base_url(self):
        """A base URL with a path prefix keeps it; the check path is appended."""
        backend = RecordingBackend()
        await make_check(backend, base_url=f"{BACKEND_URL}/api/v3.0").is_ready()
        assert backend.requests[0].method == "GET"
        assert backend.requests[0].url.path == "/api/v3.0/description"

    @pytest.mark.asyncio
    async def test_check_path_keeps_query_string(self):
        """A backend without /description (SAP BNAC) is checked on e.g.
        /shells?limit=1, as the README suggests."""
        backend = RecordingBackend()
        client = build_probe_client(
            BACKEND_URL, timeout=1.0, transport=httpx2.MockTransport(backend)
        )
        check = BackendReadinessCheck(
            client, validate_ready_check_path("/shells?limit=1"), clock=FakeClock()
        )
        assert await check.is_ready() is True
        assert backend.requests[0].url.path == "/shells"
        assert backend.requests[0].url.params["limit"] == "1"

    @pytest.mark.asyncio
    async def test_sends_no_authorization_but_static_headers(self, monkeypatch):
        monkeypatch.setenv(ENV_AAS_HTTP_HEADERS, json.dumps({"X-Api-Key": "k"}))
        backend = RecordingBackend()
        await make_check(backend).is_ready()
        headers = backend.requests[0].headers
        assert "authorization" not in headers
        assert headers["x-api-key"] == "k"

    @pytest.mark.asyncio
    async def test_result_is_cached(self):
        backend = RecordingBackend()
        clock = FakeClock()
        check = make_check(backend, clock=clock)

        await check.is_ready()
        clock.now += READY_CHECK_CACHE_SECONDS - 0.1
        await check.is_ready()
        assert len(backend.requests) == 1

        clock.now += 0.2
        await check.is_ready()
        assert len(backend.requests) == 2

    @pytest.mark.asyncio
    async def test_failure_is_cached_too(self):
        backend = RecordingBackend(error=httpx2.ConnectError)
        check = make_check(backend)
        assert await check.is_ready() is False
        assert await check.is_ready() is False
        assert len(backend.requests) == 1

    @pytest.mark.asyncio
    async def test_concurrent_probes_share_one_request(self):
        backend = RecordingBackend()
        check = make_check(backend)
        results = await asyncio.gather(*(check.is_ready() for _ in range(5)))
        assert results == [True] * 5
        assert len(backend.requests) == 1

    @pytest.mark.asyncio
    async def test_reads_only_the_status_not_the_body(self):
        """A body that never ends doesn't keep the check running: only the
        status counts, so the body is never read."""
        backend = EndlessBodyBackend()
        async with asyncio.timeout(2):
            assert await make_check(backend, timeout=0.5).is_ready() is True
        assert len(backend.requests) == 1

    @pytest.mark.asyncio
    async def test_hanging_backend_is_not_ready_after_timeout(self, caplog):
        """The timeout bounds the whole request. httpx2's own timeout only
        bounds each network operation, which a trickling backend never hits."""
        backend = HangingBackend()
        with caplog.at_level(logging.INFO, logger=HEALTH_LOGGER):
            async with asyncio.timeout(2):
                assert await make_check(backend, timeout=0.05).is_ready() is False
        records = [r for r in caplog.records if r.name == HEALTH_LOGGER]
        assert [r.levelno for r in records] == [logging.WARNING]
        assert "TimeoutError" in records[0].getMessage()

    @pytest.mark.asyncio
    async def test_probes_waiting_on_a_hanging_backend_get_the_timeout(self):
        """Probes queued behind a hanging request get its result once the
        timeout ends it, and don't start another request."""
        backend = HangingBackend()
        check = make_check(backend, timeout=0.05)
        async with asyncio.timeout(2):
            results = await asyncio.gather(*(check.is_ready() for _ in range(3)))
        assert results == [False] * 3
        assert len(backend.requests) == 1

    @pytest.mark.asyncio
    async def test_logs_only_state_changes(self, caplog):
        """A long outage logs one warning, the recovery one info line."""
        backend = RecordingBackend(error=httpx2.ConnectError)
        clock = FakeClock()
        check = make_check(backend, clock=clock)

        with caplog.at_level(logging.INFO, logger=HEALTH_LOGGER):
            for _ in range(3):
                await check.is_ready()
                clock.now += READY_CHECK_CACHE_SECONDS
            backend.error = None
            await check.is_ready()
            clock.now += READY_CHECK_CACHE_SECONDS
            await check.is_ready()

        records = [r for r in caplog.records if r.name == HEALTH_LOGGER]
        assert [r.levelno for r in records] == [logging.WARNING, logging.INFO]
        assert "ConnectError" in records[0].getMessage()

    @pytest.mark.asyncio
    async def test_first_success_is_not_logged_above_debug(self, caplog):
        with caplog.at_level(logging.INFO, logger=HEALTH_LOGGER):
            await make_check(RecordingBackend()).is_ready()
        assert [r for r in caplog.records if r.name == HEALTH_LOGGER] == []

    @pytest.mark.asyncio
    async def test_aclose_closes_client(self):
        check = make_check(RecordingBackend())
        await check.aclose()
        assert check._client.is_closed


class TestValidateReadyCheckPath:
    @pytest.mark.parametrize(
        ("value", "expected"),
        [("/description", "/description"), (" /health ", "/health"), ("/", "/")],
    )
    def test_valid(self, value, expected):
        assert validate_ready_check_path(value) == expected

    @pytest.mark.parametrize(
        "value", ["description", "", "//evil.example.com/x", "http://evil/x"]
    )
    def test_invalid(self, value):
        with pytest.raises(ValueError, match="AAS_READY_CHECK_PATH"):
            validate_ready_check_path(value)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


class TestHealthRoutes:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("transport", sorted(HTTP_TRANSPORTS))
    async def test_health_ok_on_every_http_transport(self, transport):
        async with asgi_client(make_server(), transport) as client:
            r = await client.get(HEALTH_PATH)
        assert r.status_code == 200
        assert r.json() == {"status": STATUS_OK}
        assert r.headers["cache-control"] == "no-store"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("transport", sorted(HTTP_TRANSPORTS))
    async def test_ready_on_every_http_transport(self, transport):
        async with asgi_client(make_server(ready=True), transport) as client:
            assert (await client.get(READY_PATH)).status_code == 200

    @pytest.mark.asyncio
    async def test_ready_503_with_status_only(self):
        async with asgi_client(make_server(ready=False)) as client:
            r = await client.get(READY_PATH)
        assert r.status_code == 503
        assert r.json() == {"status": STATUS_UNAVAILABLE}
        assert r.headers["cache-control"] == "no-store"

    @pytest.mark.asyncio
    async def test_health_stays_200_when_backend_is_down(self):
        """Liveness must not follow the backend, or an outage restarts the pod."""
        async with asgi_client(make_server(ready=False)) as client:
            assert (await client.get(HEALTH_PATH)).status_code == 200

    @pytest.mark.asyncio
    @pytest.mark.parametrize("path", [HEALTH_PATH, READY_PATH])
    async def test_head_is_answered(self, path):
        async with asgi_client(make_server()) as client:
            assert (await client.head(path)).status_code == 200

    @pytest.mark.asyncio
    async def test_post_not_allowed(self):
        async with asgi_client(make_server()) as client:
            assert (await client.post(HEALTH_PATH)).status_code == 405

    @pytest.mark.asyncio
    async def test_probes_bypass_mcp_middleware(self):
        """No MCP message, so audit, metrics and rate limiting never see a probe."""
        recorder = RecordingMiddleware()
        mcp = make_server(middleware=[recorder])
        async with asgi_client(mcp) as client:
            await client.get(HEALTH_PATH)
            await client.get(READY_PATH)
        assert recorder.methods == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize("transport", sorted(MCP_ENDPOINTS))
    async def test_no_token_needed_when_auth_is_on(self, transport):
        """FastMCP guards only the MCP endpoint; a probe without a token gets
        through while an MCP request without one is still rejected."""
        verifier = StaticTokenVerifier(
            tokens={TEST_TOKEN: {"client_id": "c", "scopes": []}}
        )
        mcp = make_server(auth=verifier)
        async with run_server_async(mcp, transport=transport) as url:
            parsed = urlparse(url)
            base = f"{parsed.scheme}://{parsed.netloc}"
            # The timeout keeps an SSE stream that wrongly opens from hanging the test.
            async with httpx2.AsyncClient(timeout=5) as client:
                health = await client.get(f"{base}{HEALTH_PATH}")
                ready = await client.get(f"{base}{READY_PATH}")
                mcp_call = await unauthenticated_mcp_call(client, transport, url)
        assert health.status_code == 200
        assert ready.status_code == 200
        assert mcp_call.status_code == 401


# ---------------------------------------------------------------------------
# Wiring in build_mcp_server
# ---------------------------------------------------------------------------


class TestBuildMcpServerHealth:
    @pytest.mark.parametrize("transport", sorted(HTTP_TRANSPORTS))
    def test_http_transports_get_health_routes(self, transport):
        assert {HEALTH_PATH, READY_PATH} <= route_paths(build_server(transport))

    def test_stdio_gets_no_health_routes(self):
        assert route_paths(build_server("stdio")) == set()

    def test_http_transport_filters_probe_logs(self):
        build_server("streamable-http")
        assert filter_count(LOGGER_UVICORN_ACCESS, ProbeAccessLogFilter) == 1
        assert filter_count(LOGGER_HTTPX, ProbeRequestLogFilter) == 1

    def test_debug_keeps_probe_access_logs(self):
        build_server("streamable-http", log_level="DEBUG")
        filters = logging.getLogger(LOGGER_UVICORN_ACCESS).filters
        assert not any(isinstance(f, ProbeAccessLogFilter) for f in filters)

    def test_stdio_adds_no_access_log_filter(self):
        build_server("stdio")
        filters = logging.getLogger(LOGGER_UVICORN_ACCESS).filters
        assert not any(isinstance(f, ProbeAccessLogFilter) for f in filters)

    def test_invalid_ready_check_path_fails_at_startup(self, monkeypatch):
        monkeypatch.setenv(ENV_AAS_READY_CHECK_PATH, "http://elsewhere/x")
        with pytest.raises(ValueError, match="AAS_READY_CHECK_PATH"):
            build_server("http")

    @pytest.mark.parametrize("value", ["0", "-1", "abc", "nan"])
    def test_invalid_ready_check_timeout_fails_at_startup(self, monkeypatch, value):
        monkeypatch.setenv(ENV_AAS_READY_CHECK_TIMEOUT, value)
        with pytest.raises(ValueError, match="AAS_READY_CHECK_TIMEOUT"):
            build_server("http")

    def test_stdio_ignores_ready_check_settings(self, monkeypatch):
        """Only HTTP transports have /ready, so stdio does not read its settings."""
        monkeypatch.setenv(ENV_AAS_READY_CHECK_PATH, "invalid")
        build_server("stdio")

    @pytest.mark.asyncio
    @pytest.mark.parametrize("transport", sorted(MCP_ENDPOINTS))
    async def test_health_without_token_when_oauth_is_on(self, monkeypatch, transport):
        """The real server builder with OIDCProxy: /health needs no token."""
        for name, value in {
            "OAUTH_ISSUER_URL": TEST_ISSUER_URL,
            "OAUTH_CLIENT_ID": "client-id",
            "OAUTH_CLIENT_SECRET": "client-secret",
            "OAUTH_AUDIENCE": "aas-mcp-server",
        }.items():
            monkeypatch.setenv(name, value)
        oidc_response = MagicMock(spec=httpx2.Response)
        oidc_response.status_code = 200
        oidc_response.json.return_value = MOCK_OIDC_DISCOVERY
        oidc_response.text = json.dumps(MOCK_OIDC_DISCOVERY)

        with patch(
            "fastmcp.server.auth.oidc_proxy.httpx2.get", return_value=oidc_response
        ):
            mcp = build_server(transport)

        async with asgi_client(mcp, transport) as client:
            health = await client.get(HEALTH_PATH)
            mcp_call = await unauthenticated_mcp_call(
                client, transport, MCP_ENDPOINTS[transport]
            )
        assert health.status_code == 200
        assert health.json() == {"status": STATUS_OK}
        assert mcp_call.status_code == 401


class TestServerLifespan:
    @pytest.mark.asyncio
    async def test_closes_provider_and_readiness(self):
        provider = AsyncMock()
        readiness = AsyncMock()
        async with _server_lifespan(MagicMock(), provider, readiness):
            readiness.aclose.assert_not_awaited()
        provider.aclose.assert_awaited_once_with()
        readiness.aclose.assert_awaited_once_with()

    @pytest.mark.asyncio
    async def test_closes_readiness_when_provider_close_fails(self):
        provider = AsyncMock()
        provider.aclose.side_effect = RuntimeError("boom")
        readiness = AsyncMock()
        with pytest.raises(RuntimeError):
            async with _server_lifespan(MagicMock(), provider, readiness):
                pass
        readiness.aclose.assert_awaited_once_with()

    @pytest.mark.asyncio
    async def test_without_readiness(self):
        provider = AsyncMock()
        async with _server_lifespan(MagicMock(), provider):
            pass
        provider.aclose.assert_awaited_once_with()


# ---------------------------------------------------------------------------
# Access log filter
# ---------------------------------------------------------------------------


def access_record(path: str, status: int = 200) -> logging.LogRecord:
    """A record shaped like uvicorn's access log line."""
    return logging.LogRecord(
        LOGGER_UVICORN_ACCESS,
        logging.INFO,
        __file__,
        0,
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:51234", "GET", path, "1.1", status),
        None,
    )


class TestProbeAccessLogFilter:
    @pytest.mark.parametrize(
        "path", [HEALTH_PATH, READY_PATH, f"{HEALTH_PATH}?verbose=1"]
    )
    def test_drops_probe_lines(self, path):
        assert ProbeAccessLogFilter().filter(access_record(path)) is False

    def test_drops_failed_probe_lines_too(self):
        """A /ready 503 every few seconds is noise; the readiness check logs
        the change of state itself."""
        assert ProbeAccessLogFilter().filter(access_record(READY_PATH, 503)) is False

    @pytest.mark.parametrize("path", ["/mcp", "/", "/healthz", "/health/x", "/sse"])
    def test_keeps_other_lines(self, path):
        assert ProbeAccessLogFilter().filter(access_record(path)) is True

    def test_keeps_records_of_other_shape(self):
        record = logging.LogRecord(
            LOGGER_UVICORN_ACCESS, logging.INFO, __file__, 0, "plain", None, None
        )
        assert ProbeAccessLogFilter().filter(record) is True

    def test_suppress_adds_filters_once(self):
        suppress_probe_logs("INFO")
        suppress_probe_logs("WARNING")
        assert filter_count(LOGGER_UVICORN_ACCESS, ProbeAccessLogFilter) == 1
        assert filter_count(LOGGER_HTTPX, ProbeRequestLogFilter) == 1

    def test_suppress_does_nothing_at_debug(self):
        suppress_probe_logs("DEBUG")
        assert filter_count(LOGGER_UVICORN_ACCESS, ProbeAccessLogFilter) == 0
        assert filter_count(LOGGER_HTTPX, ProbeRequestLogFilter) == 0

    @pytest.mark.parametrize("log_config", ["default", None])
    def test_filter_survives_uvicorn_logging_setup(self, log_config):
        """uvicorn configures its loggers when the server starts, after ours;
        the filter must still be there (text mode: dictConfig; JSON mode:
        log_config=None)."""
        suppress_probe_logs("INFO")
        kwargs = {} if log_config == "default" else {"log_config": None}
        uvicorn.Config(app=MagicMock(), **kwargs)  # type: ignore[arg-type]
        filters = logging.getLogger(LOGGER_UVICORN_ACCESS).filters
        assert sum(isinstance(f, ProbeAccessLogFilter) for f in filters) == 1


class TestProbeRequestLogFilter:
    def _record(self) -> logging.LogRecord:
        return logging.LogRecord(
            LOGGER_HTTPX, logging.INFO, __file__, 0, "HTTP Request", None, None
        )

    def test_drops_records_inside_probe_context(self):
        with readiness_probe_context():
            assert ProbeRequestLogFilter().filter(self._record()) is False

    def test_keeps_records_outside_probe_context(self):
        with readiness_probe_context():
            pass
        assert ProbeRequestLogFilter().filter(self._record()) is True

    @pytest.mark.asyncio
    async def test_readiness_request_is_not_logged_but_tool_requests_are(self, caplog):
        """httpx2 logs every request at INFO; the readiness check's own request
        is dropped, a request to the same path outside the check is kept."""
        suppress_probe_logs("INFO")
        backend = RecordingBackend()
        check = make_check(backend)
        with caplog.at_level(logging.INFO, logger=LOGGER_HTTPX):
            await check.is_ready()
            assert [r for r in caplog.records if r.name == LOGGER_HTTPX] == []
            await check._client.get(CHECK_PATH)  # like a GetSelfDescription call
        assert len([r for r in caplog.records if r.name == LOGGER_HTTPX]) == 1
        assert len(backend.requests) == 2
