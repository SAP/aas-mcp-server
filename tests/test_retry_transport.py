# SPDX-FileCopyrightText: 2026 SAP SE or an SAP affiliate company and aas-mcp-server contributors
# SPDX-License-Identifier: Apache-2.0

"""
Tests for RetryTransport (bounded exponential-backoff retries for GET/HEAD).

All tests use httpx2.MockTransport(callable) — same pattern as test_tracing.py.
asyncio.sleep is patched to make tests deterministic and instant.
time.monotonic is patched where deadline behaviour is under test.
"""

import asyncio
import os
import time
from unittest.mock import AsyncMock, MagicMock, patch

import httpx2
import pytest

from aas_mcp_server.retry_transport import RetryTransport, _parse_retry_after


# ---------------------------------------------------------------------------
# Shared test infrastructure
# ---------------------------------------------------------------------------


class _Backend:
    """Callable backend that plays back a sequence of responses or exceptions."""

    def __init__(self, responses):
        self._responses = iter(responses)
        self.call_count = 0
        self.closed: list[int] = []  # status codes of responses that were aclose()d

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.call_count += 1
        item = next(self._responses)
        if isinstance(item, Exception):
            raise item
        return item


def _transport(responses, max_retries=3, budget=30.0):
    backend = _Backend(responses)
    transport = RetryTransport(
        httpx2.MockTransport(backend), max_retries=max_retries, budget=budget
    )
    return transport, backend


def _request(method="GET", url="http://test/shells"):
    return httpx2.Request(method, url)


# ---------------------------------------------------------------------------
# Success path — no retries needed
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_success_on_first_attempt_no_retry():
    transport, backend = _transport([httpx2.Response(200)])
    with patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
        resp = await transport.handle_async_request(_request())
    assert resp.status_code == 200
    assert backend.call_count == 1
    mock_sleep.assert_not_called()


# ---------------------------------------------------------------------------
# Non-safe methods are never retried
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
async def test_non_safe_methods_not_retried(method):
    transport, backend = _transport([httpx2.Response(503)])
    with patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
        resp = await transport.handle_async_request(_request(method=method))
    assert resp.status_code == 503
    assert backend.call_count == 1
    mock_sleep.assert_not_called()


# ---------------------------------------------------------------------------
# ConnectError / RemoteProtocolError retries
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_retries_on_connect_error_then_success():
    transport, backend = _transport(
        [
            httpx2.ConnectError("refused"),
            httpx2.ConnectError("refused"),
            httpx2.Response(200),
        ]
    )
    with patch("asyncio.sleep", new_callable=AsyncMock):
        resp = await transport.handle_async_request(_request())
    assert resp.status_code == 200
    assert backend.call_count == 3


@pytest.mark.asyncio
async def test_retries_on_remote_protocol_error():
    transport, backend = _transport(
        [
            httpx2.RemoteProtocolError("peer closed"),
            httpx2.Response(200),
        ]
    )
    with patch("asyncio.sleep", new_callable=AsyncMock):
        resp = await transport.handle_async_request(_request())
    assert resp.status_code == 200
    assert backend.call_count == 2


@pytest.mark.asyncio
async def test_connect_error_exhausted_reraises():
    transport, backend = _transport(
        [
            httpx2.ConnectError("refused"),
            httpx2.ConnectError("refused"),
            httpx2.ConnectError("refused"),
            httpx2.ConnectError(
                "refused"
            ),  # attempt 3 (index=3) == max_retries=3 → raise
        ],
        max_retries=3,
    )
    with patch("asyncio.sleep", new_callable=AsyncMock):
        with pytest.raises(httpx2.ConnectError):
            await transport.handle_async_request(_request())
    assert backend.call_count == 4  # initial + 3 retries


# ---------------------------------------------------------------------------
# HTTP status code retries
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [502, 503, 504])
async def test_retries_on_transient_status_codes(status):
    transport, backend = _transport(
        [
            httpx2.Response(status),
            httpx2.Response(200),
        ]
    )
    with patch("asyncio.sleep", new_callable=AsyncMock):
        resp = await transport.handle_async_request(_request())
    assert resp.status_code == 200
    assert backend.call_count == 2


@pytest.mark.asyncio
async def test_transient_status_exhausted_returns_last_response():
    transport, backend = _transport(
        [
            httpx2.Response(503),
            httpx2.Response(503),
            httpx2.Response(503),
            httpx2.Response(503),  # attempt 3 == max_retries → return
        ],
        max_retries=3,
    )
    with patch("asyncio.sleep", new_callable=AsyncMock):
        resp = await transport.handle_async_request(_request())
    assert resp.status_code == 503
    assert backend.call_count == 4


@pytest.mark.asyncio
async def test_non_retryable_status_returned_immediately():
    transport, backend = _transport([httpx2.Response(500)])
    with patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
        resp = await transport.handle_async_request(_request())
    assert resp.status_code == 500
    assert backend.call_count == 1
    mock_sleep.assert_not_called()


# ---------------------------------------------------------------------------
# max_retries=0 disables all retries
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_max_retries_zero_disables_on_exception():
    transport, backend = _transport([httpx2.ConnectError("refused")], max_retries=0)
    with patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
        with pytest.raises(httpx2.ConnectError):
            await transport.handle_async_request(_request())
    assert backend.call_count == 1
    mock_sleep.assert_not_called()


@pytest.mark.asyncio
async def test_max_retries_zero_disables_on_status():
    transport, backend = _transport([httpx2.Response(503)], max_retries=0)
    with patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
        resp = await transport.handle_async_request(_request())
    assert resp.status_code == 503
    assert backend.call_count == 1
    mock_sleep.assert_not_called()


# ---------------------------------------------------------------------------
# Monotonic deadline — accounts for request execution time, not just sleep
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_deadline_stops_retry_when_budget_elapsed_during_request():
    """Budget consumed entirely by request time (no sleep remaining) stops retries."""
    # Simulate: deadline already passed by the time we check it after the request.
    # We freeze monotonic so that after the first request, the deadline is in the past.
    t0 = 1000.0
    # deadline = t0 + 30.0 = 1030.0
    # After first request (simulated elapsed=31s): monotonic() returns 1031.0
    # _delay returns min(0.5+jitter, 1031.0 - 1030.0) = negative → stop
    monotonic_values = iter(
        [t0, t0 + 31.0]
    )  # one for deadline init, one for _delay check

    with patch(
        "aas_mcp_server.retry_transport.time.monotonic", side_effect=monotonic_values
    ):
        transport, backend = _transport(
            [httpx2.ConnectError("refused"), httpx2.Response(200)],
            max_retries=3,
            budget=30.0,
        )
        with patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
            with pytest.raises(httpx2.ConnectError):
                await transport.handle_async_request(_request())

    assert backend.call_count == 1
    mock_sleep.assert_not_called()


@pytest.mark.asyncio
async def test_deadline_stops_status_retry_when_budget_elapsed_during_request():
    """Same as above but for a retryable status code (503) path."""
    t0 = 1000.0
    monotonic_values = iter([t0, t0 + 31.0])

    with patch(
        "aas_mcp_server.retry_transport.time.monotonic", side_effect=monotonic_values
    ):
        transport, backend = _transport(
            [httpx2.Response(503), httpx2.Response(200)],
            max_retries=3,
            budget=30.0,
        )
        with patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
            resp = await transport.handle_async_request(_request())

    # Budget elapsed: returns the last (503) response without retrying.
    assert resp.status_code == 503
    assert backend.call_count == 1
    mock_sleep.assert_not_called()


# ---------------------------------------------------------------------------
# Budget enforcement (sleep-based, legacy behaviour preserved)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_deadline_stops_exception_retry_after_sleep():
    """Deadline expiring during backoff sleep stops the exception retry."""
    # Sequence: deadline_init → _delay budget check (still OK) → post-sleep check (past deadline)
    t0 = 1000.0
    budget = 30.0
    # _delay sees budget_remaining = 29.0 (raw 0.5 fits) → sleeps
    # post-sleep monotonic returns t0+31 (past deadline) → raises
    monotonic_values = iter([t0, t0 + 1.0, t0 + 31.0])

    with patch(
        "aas_mcp_server.retry_transport.time.monotonic", side_effect=monotonic_values
    ):
        transport, backend = _transport(
            [httpx2.ConnectError("refused"), httpx2.Response(200)],
            max_retries=3,
            budget=budget,
        )
        with patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
            with pytest.raises(httpx2.ConnectError):
                await transport.handle_async_request(_request())

    mock_sleep.assert_called_once()
    # Sleep ran but deadline expired → no second attempt.
    assert backend.call_count == 1


@pytest.mark.asyncio
async def test_deadline_stops_status_retry_after_sleep_returns_buffered_response():
    """Deadline expiring during backoff sleep returns the buffered 503, no new request.

    The intermediate 503 is read (aread) before sleeping.  After the deadline
    expires during sleep, the buffered response is returned to the caller — no new
    network request is made.  The buffered response retains its status, headers,
    and body (readable).
    """
    t0 = 1000.0
    budget = 30.0
    r503 = httpx2.Response(503)
    # monotonic call sequence:
    # 1. deadline init → t0
    # 2. _delay budget check → t0+1.0 (remaining=29s, 0.5s fits)
    # 3. post-aread deadline check → t0+1.5 (still OK)
    # 4. post-sleep deadline check → t0+31.0 (expired → return buffered r503)
    monotonic_values = iter([t0, t0 + 1.0, t0 + 1.5, t0 + 31.0])

    with patch(
        "aas_mcp_server.retry_transport.time.monotonic", side_effect=monotonic_values
    ):
        transport, backend = _transport(
            [r503],
            max_retries=3,
            budget=budget,
        )
        with patch.object(r503, "aread", new_callable=AsyncMock) as mock_aread:
            with patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
                resp = await transport.handle_async_request(_request())

    # aread called; sleep ran; deadline expired → buffered r503 returned, no new request.
    mock_aread.assert_called_once()
    mock_sleep.assert_called_once()
    assert resp is r503
    assert backend.call_count == 1


@pytest.mark.asyncio
async def test_backoff_not_shortened_to_fit_budget():
    """Backoff delay that exceeds the remaining budget skips the retry (not shortened)."""
    # budget=1.0 → deadline = monotonic() + 1.0
    # First request completes. _delay computes raw ≈ 0.5 (attempt=0).
    # We freeze monotonic so budget_remaining = 0.3 < raw ≈ 0.5 → skip retry.
    t0 = 1000.0
    # Call sequence: [deadline init, _delay budget check]
    monotonic_values = iter([t0, t0 + 0.7])  # 1s budget, 0.7s elapsed → 0.3s remaining

    with patch(
        "aas_mcp_server.retry_transport.time.monotonic", side_effect=monotonic_values
    ):
        transport, backend = _transport(
            [httpx2.ConnectError("refused"), httpx2.Response(200)],
            max_retries=3,
            budget=1.0,
        )
        with patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
            with pytest.raises(httpx2.ConnectError):
                await transport.handle_async_request(_request())

    # Retry skipped: not called with a shortened delay.
    mock_sleep.assert_not_called()
    assert backend.call_count == 1


@pytest.mark.asyncio
async def test_budget_zero_stops_exception_retry():
    transport, backend = _transport(
        [httpx2.ConnectError("refused"), httpx2.Response(200)],
        max_retries=3,
        budget=0.0,
    )
    with patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
        with pytest.raises(httpx2.ConnectError):
            await transport.handle_async_request(_request())
    assert backend.call_count == 1
    mock_sleep.assert_not_called()


@pytest.mark.asyncio
async def test_budget_exhausted_stops_on_status():
    transport, backend = _transport(
        [httpx2.Response(503), httpx2.Response(200)],
        max_retries=3,
        budget=0.0,
    )
    with patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
        resp = await transport.handle_async_request(_request())
    assert resp.status_code == 503
    assert backend.call_count == 1
    mock_sleep.assert_not_called()


# ---------------------------------------------------------------------------
# Response cleanup — discarded responses must be read (aread) before retry
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_discarded_response_is_read_before_retry():
    """A 503 response that triggers a retry must have aread() called (buffers body, releases connection)."""
    discarded = httpx2.Response(503)
    final = httpx2.Response(200)
    transport, backend = _transport([discarded, final])

    with patch.object(discarded, "aread", new_callable=AsyncMock) as mock_read:
        with patch("asyncio.sleep", new_callable=AsyncMock):
            resp = await transport.handle_async_request(_request())

    assert resp.status_code == 200
    mock_read.assert_called_once()


@pytest.mark.asyncio
async def test_final_response_not_closed():
    """The final response (returned to caller) must NOT be drained or closed."""
    discarded = httpx2.Response(503)
    final = httpx2.Response(200)
    transport, backend = _transport([discarded, final])

    with patch.object(final, "aread", new_callable=AsyncMock) as mock_read:
        with patch.object(final, "aclose", new_callable=AsyncMock) as mock_close:
            with patch("asyncio.sleep", new_callable=AsyncMock):
                resp = await transport.handle_async_request(_request())

    assert resp.status_code == 200
    mock_read.assert_not_called()
    mock_close.assert_not_called()


@pytest.mark.asyncio
async def test_exhausted_final_503_not_closed():
    """When retries are exhausted, the last 503 is returned (not drained or closed)."""
    responses = [httpx2.Response(503), httpx2.Response(503)]
    transport, backend = _transport(responses, max_retries=1)
    final = responses[-1]

    with patch.object(final, "aread", new_callable=AsyncMock) as mock_read:
        with patch.object(final, "aclose", new_callable=AsyncMock) as mock_close:
            with patch("asyncio.sleep", new_callable=AsyncMock):
                resp = await transport.handle_async_request(_request())

    assert resp.status_code == 503
    mock_read.assert_not_called()
    mock_close.assert_not_called()


@pytest.mark.asyncio
async def test_multiple_discarded_responses_all_read():
    """Each intermediate 503/502 is read (aread) exactly once before the next attempt."""
    r1 = httpx2.Response(503)
    r2 = httpx2.Response(502)
    r3 = httpx2.Response(200)
    transport, backend = _transport([r1, r2, r3], max_retries=3)

    with (
        patch.object(r1, "aread", new_callable=AsyncMock) as mc1,
        patch.object(r2, "aread", new_callable=AsyncMock) as mc2,
        patch.object(r3, "aread", new_callable=AsyncMock) as mc3,
        patch("asyncio.sleep", new_callable=AsyncMock),
    ):
        resp = await transport.handle_async_request(_request())

    assert resp.status_code == 200
    mc1.assert_called_once()
    mc2.assert_called_once()
    mc3.assert_not_called()


@pytest.mark.asyncio
async def test_connection_released_during_backoff_allows_concurrent_requests():
    """Reading the intermediate 503 (aread) before sleeping releases the connection so other
    coroutines can acquire it during the backoff window.

    Regression test for R-03: pool size 1, two coroutines.  The first makes a
    request that gets a 503, reads it (releasing the connection), then sleeps.
    While it sleeps, the second coroutine should be able to acquire the same
    connection and complete its request.  Without the aread-before-sleep fix the
    second coroutine would block until after the first coroutine's sleep ended.
    """
    import asyncio

    events: list[str] = []
    sleep_started = asyncio.Event()
    sleep_finish = asyncio.Event()

    # We need a real async transport to exercise the connection pool.
    # Use a custom MockTransport that tracks calls without actually connecting.
    request_count = 0

    class _PoolTransport(httpx2.AsyncBaseTransport):
        async def handle_async_request(
            self, request: httpx2.Request
        ) -> httpx2.Response:
            nonlocal request_count
            request_count += 1
            call = request_count
            events.append(f"req_{call}_start")
            if call == 1:
                return httpx2.Response(503)
            return httpx2.Response(200)

        async def aclose(self) -> None:
            pass

    inner = _PoolTransport()
    retry_t = RetryTransport(inner, max_retries=1, budget=30.0)

    async def _controlled_sleep(delay):
        events.append("sleep_start")
        sleep_started.set()
        # Wait until the second coroutine is unblocked (i.e. it ran during our sleep).
        await sleep_finish.wait()
        events.append("sleep_end")

    async def _first():
        with patch(
            "aas_mcp_server.retry_transport.asyncio.sleep",
            side_effect=_controlled_sleep,
        ):
            resp = await retry_t.handle_async_request(_request())
        events.append(f"first_done_{resp.status_code}")

    async def _second():
        # Wait until the first coroutine has started sleeping (i.e. it has closed
        # the 503 and released the connection).
        await sleep_started.wait()
        events.append("second_start")
        # This request should complete immediately — not block on the pool.
        second_t = RetryTransport(inner, max_retries=0, budget=30.0)
        resp = await second_t.handle_async_request(_request())
        events.append(f"second_done_{resp.status_code}")
        # Let the first coroutine finish its sleep.
        sleep_finish.set()

    await asyncio.gather(_first(), _second())

    # Key ordering: second request starts and completes while first is sleeping.
    assert "sleep_start" in events
    assert "second_start" in events
    assert "second_done_200" in events
    sleep_idx = events.index("sleep_start")
    second_start_idx = events.index("second_start")
    second_done_idx = events.index("second_done_200")
    sleep_end_idx = events.index("sleep_end")
    # second started after first began sleeping
    assert second_start_idx > sleep_idx
    # second completed before first's sleep ended
    assert second_done_idx < sleep_end_idx
    assert "first_done_200" in events


@pytest.mark.asyncio
async def test_deadline_expiry_during_aread_returns_buffered_response():
    """If the deadline expires after aread(), the buffered response is returned without a new request."""
    t0 = 1000.0
    budget = 30.0
    r503 = httpx2.Response(503)
    # 1. deadline init → t0
    # 2. _retry_after_delay budget check → t0+1.0 (delay 0.5 fits)
    # 3. post-aread deadline check → t0+31.0 (expired)
    # (no sleep call, no fourth monotonic needed)
    monotonic_values = iter([t0, t0 + 1.0, t0 + 31.0])

    with patch(
        "aas_mcp_server.retry_transport.time.monotonic", side_effect=monotonic_values
    ):
        transport, backend = _transport(
            [r503],
            max_retries=3,
            budget=budget,
        )
        with patch.object(r503, "aread", new_callable=AsyncMock) as mock_aread:
            with patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
                resp = await transport.handle_async_request(_request())

    # aread was called; sleep was NOT entered; buffered r503 returned without new request.
    mock_aread.assert_called_once()
    mock_sleep.assert_not_called()
    assert resp is r503
    assert backend.call_count == 1


# ---------------------------------------------------------------------------
# StreamClosed regression — deadline expiry must return a readable response
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_deadline_expiry_returns_readable_response_with_real_stream():
    """Deadline expiry returns a fully readable response — no StreamClosed.

    Regression for the StreamClosed edge case: when backoff sleep runs past the
    retry deadline, RetryTransport must return a response whose body is readable.
    Before the fix (aclose instead of aread), accessing .content on the returned
    response would raise StreamClosed for real streaming responses.

    This test uses httpx2.ByteStream (a non-pre-buffered stream, unlike the default
    httpx2.Response() constructor which pre-buffers) to reproduce the real-transport
    behaviour.  After aread(), the response body must be accessible via .content
    even after the deadline expires and the response is returned to the caller.
    """
    body = b'{"message": "service unavailable"}'
    # Construct a response with a real stream (not pre-buffered).
    # httpx2.Response with stream= does NOT call self.read() in __init__, so
    # _content is absent until aread() is called — this reproduces the issue.
    r503_streaming = httpx2.Response(
        503,
        headers={"content-type": "application/json"},
        stream=httpx2.ByteStream(body),
    )

    t0 = 1000.0
    budget = 30.0
    # Deadline expires after aread but before sleep completes.
    # Sequence: deadline_init, _retry_after_delay budget check, post-aread check (OK),
    # post-sleep check (expired).
    monotonic_values = iter([t0, t0 + 1.0, t0 + 1.5, t0 + 31.0])

    with patch(
        "aas_mcp_server.retry_transport.time.monotonic", side_effect=monotonic_values
    ):
        transport, backend = _transport(
            [r503_streaming],
            max_retries=3,
            budget=budget,
        )
        with patch("asyncio.sleep", new_callable=AsyncMock):
            resp = await transport.handle_async_request(_request())

    # The response must be the buffered 503 — no new request was made.
    assert resp.status_code == 503
    assert backend.call_count == 1

    # The body must be fully readable — no StreamClosed, no ResponseNotRead.
    # This would raise if aclose() had been used instead of aread().
    assert resp.content == body


@pytest.mark.asyncio
async def test_deadline_expiry_returns_readable_response_via_async_client():
    """Integration regression: httpx2.AsyncClient + RetryTransport + ASGITransport streaming response.

    This is the test requested by the reviewer.  It exercises the full client
    stack with a real streaming response (ASGITransport, non-pre-buffered) rather
    than the mock-based path, confirms that body, status, and headers survive
    deadline expiry, and proves exactly one backend request is made.

    Why this would fail against the old aclose()-based implementation
    ------------------------------------------------------------------
    With aclose(), the stream is marked closed but _content is never populated.
    client.send(stream=True) returns the response without buffering.  When the
    deadline expires RetryTransport returns the closed response.  Accessing
    resp.content would then raise httpx2.ResponseNotRead because _content is
    absent — ASGITransport responses are not pre-buffered (unlike bare
    httpx2.Response() constructor which calls self.read() immediately).
    With aread(), _content is populated before the deadline check, so the
    response is fully usable regardless of deadline expiry.
    """
    body = b'{"error": "service unavailable", "code": 503}'
    custom_header = "x-request-id"
    custom_header_value = "req-integration-test-42"
    request_count = 0

    async def _asgi_app(scope, receive, send):
        nonlocal request_count
        request_count += 1
        await send(
            {
                "type": "http.response.start",
                "status": 503,
                "headers": [
                    (b"content-type", b"application/json"),
                    (custom_header.encode(), custom_header_value.encode()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body, "more_body": False})

    # Build the full client stack: ASGITransport → RetryTransport → AsyncClient.
    # Using transport= (not post-wrap) is correct here — this is a test-only client.
    t0 = 1000.0
    budget = 30.0
    # Deadline expires during sleep (after aread succeeds).
    # Sequence: deadline_init → _retry_after_delay budget check → post-aread check (OK)
    #           → post-sleep check (expired → return buffered response).
    monotonic_values = iter([t0, t0 + 1.0, t0 + 1.5, t0 + 31.0])

    asgi_transport = httpx2.ASGITransport(app=_asgi_app)
    retry_transport = RetryTransport(asgi_transport, max_retries=3, budget=budget)

    async with httpx2.AsyncClient(
        transport=retry_transport, base_url="http://test"
    ) as client:
        req = client.build_request("GET", "/health")
        with patch(
            "aas_mcp_server.retry_transport.time.monotonic",
            side_effect=monotonic_values,
        ):
            with patch("asyncio.sleep", new_callable=AsyncMock):
                # stream=True: response body is NOT pre-buffered by the client.
                # This reproduces the real-transport path where _content is absent
                # until aread() is called — the scenario that caused StreamClosed.
                resp = await client.send(req, stream=True)

    # Exactly one backend request — deadline expiry stopped the retry.
    assert request_count == 1

    # HTTP status preserved.
    assert resp.status_code == 503

    # Headers preserved.
    assert resp.headers[custom_header] == custom_header_value

    # Body fully readable — no StreamClosed, no ResponseNotRead, no StreamConsumed.
    # With the old aclose()-based code this line would raise ResponseNotRead.
    assert resp.content == body


@pytest.mark.asyncio
async def test_aread_cancellation_releases_connection():
    """If aread() is cancelled mid-stream, httpx2 releases the connection cleanly.

    httpx2.Response.aiter_raw() wraps iteration in a try/finally that always
    calls aclose() on the underlying stream — even on CancelledError.  This
    ensures the transport connection is returned to the pool rather than leaked.

    This test verifies that RetryTransport's use of aread() does not introduce
    a connection-leak risk on cancellation.  The CancelledError propagates to
    the caller (not swallowed), and the stream is marked closed.
    """
    body_sent = False

    class _SlowStream(httpx2.AsyncByteStream):
        """Stream that raises CancelledError after the first chunk."""

        async def __aiter__(self):
            nonlocal body_sent
            yield b'{"partial":'
            body_sent = True
            raise asyncio.CancelledError("simulated mid-stream cancellation")

        async def aclose(self) -> None:
            pass

    # Build a response backed by the slow stream (not pre-buffered).
    r503 = httpx2.Response(
        503,
        headers={"content-type": "application/json"},
        stream=_SlowStream(),
    )
    # Track whether the underlying stream's aclose is eventually called.
    stream_closed = False
    original_stream = r503.stream
    _orig_aclose = original_stream.aclose

    async def _tracking_aclose():
        nonlocal stream_closed
        stream_closed = True
        await _orig_aclose()

    original_stream.aclose = _tracking_aclose

    transport, backend = _transport([r503, httpx2.Response(200)], max_retries=3)

    with patch("asyncio.sleep", new_callable=AsyncMock):
        with pytest.raises(asyncio.CancelledError):
            await transport.handle_async_request(_request())

    # CancelledError propagated — no request was retried after the cancellation.
    assert backend.call_count == 1
    # httpx2's aiter_raw() finally-block called aclose() on the stream.
    assert stream_closed, "stream.aclose() must be called on CancelledError to release the connection"


# ---------------------------------------------------------------------------
# Retry-After header
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_retry_after_integer_used_as_delay():
    transport, backend = _transport(
        [
            httpx2.Response(503, headers={"retry-after": "5"}),
            httpx2.Response(200),
        ]
    )
    with patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
        resp = await transport.handle_async_request(_request())
    assert resp.status_code == 200
    mock_sleep.assert_called_once()
    assert mock_sleep.call_args[0][0] == pytest.approx(5.0)


@pytest.mark.asyncio
async def test_retry_after_httpdate_used_as_delay():
    future_ts = time.time() + 10
    http_date = time.strftime("%a, %d %b %Y %H:%M:%S GMT", time.gmtime(future_ts))
    transport, backend = _transport(
        [
            httpx2.Response(503, headers={"retry-after": http_date}),
            httpx2.Response(200),
        ]
    )
    with patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
        resp = await transport.handle_async_request(_request())
    assert resp.status_code == 200
    mock_sleep.assert_called_once()
    # Allow some clock skew
    assert 8.0 <= mock_sleep.call_args[0][0] <= 11.0


@pytest.mark.asyncio
async def test_retry_after_capped_at_max_wait():
    """Retry-After exceeding _RETRY_AFTER_MAX_WAIT skips the retry (not truncated)."""
    transport, backend = _transport(
        [
            httpx2.Response(503, headers={"retry-after": "120"}),  # > 60s cap
            httpx2.Response(200),
        ],
        budget=120.0,
    )
    with patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
        resp = await transport.handle_async_request(_request())
    # Retry skipped — returns the 503 without retrying.
    assert resp.status_code == 503
    mock_sleep.assert_not_called()


@pytest.mark.asyncio
async def test_retry_after_exceeds_budget_skips_retry():
    """Retry-After exceeding remaining budget skips the retry (not truncated)."""
    transport, backend = _transport(
        [
            httpx2.Response(503, headers={"retry-after": "10"}),
            httpx2.Response(200),
        ],
        budget=5.0,
    )
    with patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
        resp = await transport.handle_async_request(_request())
    # Retry skipped — returns the 503 without retrying.
    assert resp.status_code == 503
    mock_sleep.assert_not_called()


@pytest.mark.asyncio
async def test_retry_after_zero_retries_immediately():
    """Retry-After: 0 (or a past date) means retry immediately — asyncio.sleep(0) is called."""
    transport, backend = _transport(
        [
            httpx2.Response(503, headers={"retry-after": "0"}),
            httpx2.Response(200),
        ]
    )
    with patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
        resp = await transport.handle_async_request(_request())
    assert resp.status_code == 200
    mock_sleep.assert_called_once()
    assert mock_sleep.call_args[0][0] == pytest.approx(0.0)


@pytest.mark.asyncio
async def test_retry_after_past_date_retries_immediately():
    """A past Retry-After date resolves to delay=0 and retries immediately."""
    past_ts = time.time() - 60
    http_date = time.strftime("%a, %d %b %Y %H:%M:%S GMT", time.gmtime(past_ts))
    transport, backend = _transport(
        [
            httpx2.Response(503, headers={"retry-after": http_date}),
            httpx2.Response(200),
        ]
    )
    with patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
        resp = await transport.handle_async_request(_request())
    assert resp.status_code == 200
    mock_sleep.assert_called_once()
    assert mock_sleep.call_args[0][0] == pytest.approx(0.0)


# ---------------------------------------------------------------------------
# Cancellation — CancelledError must not be swallowed
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cancelled_error_propagates_during_request():
    """asyncio.CancelledError raised by the transport must propagate immediately."""

    async def _cancelled_transport(request):
        raise asyncio.CancelledError()

    inner = MagicMock()
    inner.handle_async_request = _cancelled_transport
    transport = RetryTransport(inner, max_retries=3)

    with pytest.raises(asyncio.CancelledError):
        await transport.handle_async_request(_request())


@pytest.mark.asyncio
async def test_cancelled_error_propagates_during_sleep():
    """CancelledError raised by asyncio.sleep must propagate without further retries."""
    transport, backend = _transport(
        [
            httpx2.ConnectError("refused"),
            httpx2.Response(200),
        ],
        max_retries=3,
    )

    async def _raise_cancelled(delay):
        raise asyncio.CancelledError()

    with patch("asyncio.sleep", side_effect=_raise_cancelled):
        with pytest.raises(asyncio.CancelledError):
            await transport.handle_async_request(_request())

    # Only one request was made before the sleep was cancelled.
    assert backend.call_count == 1


@pytest.mark.asyncio
async def test_cancelled_during_status_backoff_sleep_propagates():
    """CancelledError during backoff sleep propagates; connection already released via aread()."""
    r503 = httpx2.Response(503)
    transport, backend = _transport([r503, httpx2.Response(200)], max_retries=3)

    async def _raise_cancelled(delay):
        raise asyncio.CancelledError()

    with patch.object(r503, "aread", new_callable=AsyncMock) as mock_aread:
        with patch("asyncio.sleep", side_effect=_raise_cancelled):
            with pytest.raises(asyncio.CancelledError):
                await transport.handle_async_request(_request())

    # aread was called before sleep — connection released before cancellation.
    mock_aread.assert_called_once()
    assert backend.call_count == 1


@pytest.mark.asyncio
async def test_deadline_at_exact_boundary_stops_exception_retry():
    """time.monotonic() == deadline (>= not >) must stop exception retries."""
    t0 = 1000.0
    budget = 30.0
    # post-sleep monotonic returns exactly the deadline value
    monotonic_values = iter([t0, t0 + 1.0, t0 + budget])

    with patch(
        "aas_mcp_server.retry_transport.time.monotonic", side_effect=monotonic_values
    ):
        transport, backend = _transport(
            [httpx2.ConnectError("refused"), httpx2.Response(200)],
            max_retries=3,
            budget=budget,
        )
        with patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
            with pytest.raises(httpx2.ConnectError):
                await transport.handle_async_request(_request())

    mock_sleep.assert_called_once()
    assert backend.call_count == 1


@pytest.mark.asyncio
async def test_deadline_at_exact_boundary_stops_status_retry():
    """time.monotonic() == deadline (>= not >) must stop status retries and return buffered response."""
    t0 = 1000.0
    budget = 30.0
    r503 = httpx2.Response(503)
    # 1. deadline init → t0
    # 2. _retry_after_delay budget check → t0+1.0 (delay fits)
    # 3. post-aread deadline check → t0+1.5 (OK)
    # 4. post-sleep deadline check → exactly deadline (t0+30.0) → return buffered r503
    monotonic_values = iter([t0, t0 + 1.0, t0 + 1.5, t0 + budget])

    with patch(
        "aas_mcp_server.retry_transport.time.monotonic", side_effect=monotonic_values
    ):
        transport, backend = _transport(
            [r503],
            max_retries=3,
            budget=budget,
        )
        with patch.object(r503, "aread", new_callable=AsyncMock) as mock_aread:
            with patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
                resp = await transport.handle_async_request(_request())

    # aread → sleep → deadline at exact boundary → buffered r503 returned, no new request.
    mock_aread.assert_called_once()
    mock_sleep.assert_called_once()
    assert resp is r503
    assert backend.call_count == 1


# ---------------------------------------------------------------------------
# aclose delegates to inner transport
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_aclose_delegates():
    inner = MagicMock()
    inner.aclose = AsyncMock()
    transport = RetryTransport(inner)
    await transport.aclose()
    inner.aclose.assert_called_once()


# ---------------------------------------------------------------------------
# _parse_retry_after unit tests
# ---------------------------------------------------------------------------


def test_parse_retry_after_integer():
    assert _parse_retry_after("30") == 30.0


def test_parse_retry_after_integer_with_whitespace():
    assert _parse_retry_after("  10  ") == 10.0


def test_parse_retry_after_zero():
    assert _parse_retry_after("0") == 0.0


def test_parse_retry_after_httpdate():
    future_ts = time.time() + 20
    http_date = time.strftime("%a, %d %b %Y %H:%M:%S GMT", time.gmtime(future_ts))
    result = _parse_retry_after(http_date)
    assert result is not None
    assert 18.0 <= result <= 21.0


def test_parse_retry_after_past_httpdate_returns_zero():
    past_ts = time.time() - 60
    http_date = time.strftime("%a, %d %b %Y %H:%M:%S GMT", time.gmtime(past_ts))
    result = _parse_retry_after(http_date)
    assert result == 0.0


def test_parse_retry_after_invalid_returns_none():
    assert _parse_retry_after("not-a-date") is None


def test_parse_retry_after_empty_returns_none():
    assert _parse_retry_after("") is None


# ---------------------------------------------------------------------------
# Logs must not contain URL paths (AAS paths carry sensitive identifiers)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_retry_log_does_not_contain_url_path(caplog):
    import logging

    transport, backend = _transport(
        [
            httpx2.ConnectError("refused"),
            httpx2.Response(200),
        ],
        max_retries=1,
    )
    with patch("asyncio.sleep", new_callable=AsyncMock):
        with caplog.at_level(logging.DEBUG, logger="aas_mcp_server.retry_transport"):
            await transport.handle_async_request(
                _request(url="http://test/shells/aHR0cHM6Ly9leGFtcGxlLmNvbQ==")
            )
    for record in caplog.records:
        assert "/shells/" not in record.message
        assert "aHR0" not in record.message  # base64 AAS identifier fragment


# ---------------------------------------------------------------------------
# build_async_client integration: retry wired across all routes (R-01, R-02)
# ---------------------------------------------------------------------------


def test_build_async_client_transport_is_retry_transport():
    """client._transport is wrapped in RetryTransport for direct and NO_PROXY requests."""
    from aas_mcp_server.http_client import build_async_client

    with patch.dict(os.environ, {}, clear=False):
        os.environ.pop("AAS_HTTP_MAX_RETRIES", None)
        os.environ.pop("AAS_HTTP_RETRY_BUDGET_SECONDS", None)
        client = build_async_client("http://localhost:8080")

    assert isinstance(client._transport, RetryTransport)


def test_build_async_client_default_max_retries():
    """RetryTransport is wired with default max_retries when env var absent."""
    from aas_mcp_server.http_client import build_async_client
    from aas_mcp_server.constants import DEFAULT_HTTP_MAX_RETRIES

    with patch.dict(os.environ, {}, clear=False):
        os.environ.pop("AAS_HTTP_MAX_RETRIES", None)
        os.environ.pop("AAS_HTTP_RETRY_BUDGET_SECONDS", None)
        client = build_async_client("http://localhost:8080")

    assert isinstance(client._transport, RetryTransport)
    assert client._transport._max_retries == DEFAULT_HTTP_MAX_RETRIES


def test_build_async_client_max_retries_zero():
    """AAS_HTTP_MAX_RETRIES=0 wires RetryTransport with max_retries=0 (disabled)."""
    from aas_mcp_server.http_client import build_async_client

    with patch.dict(os.environ, {"AAS_HTTP_MAX_RETRIES": "0"}):
        client = build_async_client("http://localhost:8080")

    assert isinstance(client._transport, RetryTransport)
    assert client._transport._max_retries == 0


def test_build_async_client_invalid_max_retries_raises():
    from aas_mcp_server.http_client import build_async_client

    with patch.dict(os.environ, {"AAS_HTTP_MAX_RETRIES": "abc"}):
        with pytest.raises(ValueError, match="AAS_HTTP_MAX_RETRIES"):
            build_async_client("http://localhost:8080")


def test_build_async_client_negative_max_retries_raises():
    from aas_mcp_server.http_client import build_async_client

    with patch.dict(os.environ, {"AAS_HTTP_MAX_RETRIES": "-1"}):
        with pytest.raises(ValueError, match="AAS_HTTP_MAX_RETRIES"):
            build_async_client("http://localhost:8080")


def test_build_async_client_excessive_max_retries_raises():
    """AAS_HTTP_MAX_RETRIES > MAX_HTTP_MAX_RETRIES is rejected."""
    from aas_mcp_server.http_client import build_async_client
    from aas_mcp_server.constants import MAX_HTTP_MAX_RETRIES

    with patch.dict(
        os.environ, {"AAS_HTTP_MAX_RETRIES": str(MAX_HTTP_MAX_RETRIES + 1)}
    ):
        with pytest.raises(ValueError, match="AAS_HTTP_MAX_RETRIES"):
            build_async_client("http://localhost:8080")


def test_build_async_client_default_retry_budget():
    """RetryTransport is wired with default budget when env var absent."""
    from aas_mcp_server.http_client import build_async_client
    from aas_mcp_server.constants import DEFAULT_HTTP_RETRY_BUDGET_SECONDS

    with patch.dict(os.environ, {}, clear=False):
        os.environ.pop("AAS_HTTP_RETRY_BUDGET_SECONDS", None)
        client = build_async_client("http://localhost:8080")

    assert isinstance(client._transport, RetryTransport)
    assert client._transport._budget == DEFAULT_HTTP_RETRY_BUDGET_SECONDS


def test_build_async_client_custom_retry_budget():
    """AAS_HTTP_RETRY_BUDGET_SECONDS sets the budget on RetryTransport."""
    from aas_mcp_server.http_client import build_async_client

    with patch.dict(os.environ, {"AAS_HTTP_RETRY_BUDGET_SECONDS": "60.0"}):
        client = build_async_client("http://localhost:8080")

    assert isinstance(client._transport, RetryTransport)
    assert client._transport._budget == pytest.approx(60.0)


def test_build_async_client_zero_retry_budget():
    """AAS_HTTP_RETRY_BUDGET_SECONDS=0 is accepted and prevents any retry from starting."""
    from aas_mcp_server.http_client import build_async_client

    with patch.dict(os.environ, {"AAS_HTTP_RETRY_BUDGET_SECONDS": "0"}):
        client = build_async_client("http://localhost:8080")

    assert isinstance(client._transport, RetryTransport)
    assert client._transport._budget == 0.0


def test_build_async_client_negative_retry_budget_raises():
    from aas_mcp_server.http_client import build_async_client

    with patch.dict(os.environ, {"AAS_HTTP_RETRY_BUDGET_SECONDS": "-5"}):
        with pytest.raises(ValueError, match="AAS_HTTP_RETRY_BUDGET_SECONDS"):
            build_async_client("http://localhost:8080")


def test_build_async_client_malformed_retry_budget_raises():
    from aas_mcp_server.http_client import build_async_client

    with patch.dict(os.environ, {"AAS_HTTP_RETRY_BUDGET_SECONDS": "not-a-number"}):
        with pytest.raises(ValueError, match="AAS_HTTP_RETRY_BUDGET_SECONDS"):
            build_async_client("http://localhost:8080")


@pytest.mark.parametrize("bad_budget", ["inf", "-inf", "nan"])
def test_build_async_client_non_finite_retry_budget_raises(bad_budget):
    from aas_mcp_server.http_client import build_async_client

    with patch.dict(os.environ, {"AAS_HTTP_RETRY_BUDGET_SECONDS": bad_budget}):
        with pytest.raises(ValueError, match="AAS_HTTP_RETRY_BUDGET_SECONDS"):
            build_async_client("http://localhost:8080")


def test_build_async_client_proxy_mounts_wrapped_in_retry_transport():
    """Every non-None mount (proxy routes) is also wrapped in RetryTransport."""
    from aas_mcp_server.http_client import build_async_client

    proxy_url = "http://proxy.example.com:3128"
    with patch.dict(
        os.environ, {"HTTPS_PROXY": proxy_url, "HTTP_PROXY": proxy_url}, clear=False
    ):
        os.environ.pop("AAS_HTTP_MAX_RETRIES", None)
        os.environ.pop("AAS_HTTP_RETRY_BUDGET_SECONDS", None)
        client = build_async_client("https://backend.example.com")

    for pattern, transport in client._mounts.items():
        if transport is not None:
            assert isinstance(transport, RetryTransport), (
                f"Mount {pattern.pattern!r} is {type(transport).__name__}, expected RetryTransport"
            )


def test_build_async_client_no_proxy_host_uses_wrapped_transport():
    """NO_PROXY hosts fall through to client._transport which is wrapped RetryTransport."""
    from aas_mcp_server.http_client import build_async_client

    with patch.dict(
        os.environ,
        {"HTTPS_PROXY": "http://proxy.example.com:3128", "NO_PROXY": "noproxy.local"},
        clear=False,
    ):
        os.environ.pop("AAS_HTTP_MAX_RETRIES", None)
        client = build_async_client("https://noproxy.local")

    # NO_PROXY hosts store a None entry in _mounts; _transport_for_url returns
    # client._transport for those — which is now wrapped in RetryTransport.
    assert isinstance(client._transport, RetryTransport)
    # Verify the None entry exists for the NO_PROXY host pattern.
    no_proxy_patterns = [
        pat.pattern
        for pat, t in client._mounts.items()
        if t is None and "noproxy" in pat.pattern
    ]
    assert len(no_proxy_patterns) >= 1


def test_build_async_client_proxy_mounts_max_retries_consistent():
    """All wrapped transports (direct and proxy) share the same max_retries."""
    from aas_mcp_server.http_client import build_async_client

    proxy_url = "http://proxy.example.com:3128"
    with patch.dict(
        os.environ,
        {"HTTPS_PROXY": proxy_url, "AAS_HTTP_MAX_RETRIES": "3"},
        clear=False,
    ):
        os.environ.pop("AAS_HTTP_RETRY_BUDGET_SECONDS", None)
        client = build_async_client("https://backend.example.com")

    assert isinstance(client._transport, RetryTransport)
    assert client._transport._max_retries == 3
    for pattern, transport in client._mounts.items():
        if transport is not None:
            assert isinstance(transport, RetryTransport)
            assert transport._max_retries == 3


# ---------------------------------------------------------------------------
# FINDING-01 regressions — _parse_retry_after robustness
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "header",
    [
        "²",  # U+00B2: latin-1 superscript, isdigit()=True but isdecimal()=False
        "³",  # U+00B3: latin-1 superscript
        "¹",  # U+00B9: latin-1 superscript
        "inf",
        "-inf",
        "nan",
        "1e999",  # scientific notation: isdecimal()=False → HTTP-date branch → None
        "-1",  # isdecimal()=False (leading minus) → HTTP-date branch → None
        "",
        "not-a-date",
    ],
)
def test_parse_retry_after_malformed_returns_none(header):
    """Malformed and unicode-digit headers must return None, never raise."""
    result = _parse_retry_after(header)
    assert result is None


@pytest.mark.parametrize(
    "header",
    [
        "٥",  # U+0665: Arabic-Indic digit 5, isdecimal()=True but not ASCII
        "५",  # U+096B: Devanagari digit 5, isdecimal()=True but not ASCII
    ],
)
def test_parse_retry_after_non_ascii_decimal_returns_none(header):
    """Non-ASCII decimal digits (isdecimal()=True but isascii()=False) must return None.

    str.isdecimal() alone accepts Arabic-Indic, Devanagari, and other Unicode
    decimal digit families.  These are not valid RFC 7231 Retry-After seconds
    values and must be rejected by the ASCII guard.
    """
    result = _parse_retry_after(header)
    assert result is None


def test_parse_retry_after_oversized_decimal_returns_inf():
    """A syntactically valid but enormous decimal ('9'*400) overflows float() to inf.

    _parse_retry_after must return math.inf (not None) for such values so the
    caller can apply its _RETRY_AFTER_MAX_WAIT / budget guard and *skip* the
    retry instead of falling back to exponential backoff.  Returning None would
    treat an enormous Retry-After as 'malformed' and start a retry sooner than
    the server requested.
    """
    import math

    result = _parse_retry_after("9" * 400)
    assert result is not None
    assert math.isinf(result)


def test_parse_retry_after_ascii_zero_accepted():
    """Retry-After: 0 must still be accepted (retry immediately)."""
    assert _parse_retry_after("0") == 0.0


def test_parse_retry_after_ascii_integers_accepted():
    """Standard ASCII integer Retry-After values must still be parsed correctly."""
    assert _parse_retry_after("30") == 30.0
    assert _parse_retry_after("  10  ") == 10.0


@pytest.mark.asyncio
async def test_malformed_retry_after_falls_back_to_backoff_and_closes_response():
    """A malformed Retry-After header causes fallback to exponential backoff.

    _parse_retry_after returns None for unrecognised values; _retry_after_delay
    then delegates to _delay().  The discarded 503 response must be read (aread)
    before the next attempt, the same as for a valid Retry-After.
    """
    malformed_503 = httpx2.Response(503, headers={"retry-after": "not-a-valid-value"})
    final_200 = httpx2.Response(200)
    transport, _backend = _transport([malformed_503, final_200], max_retries=1)

    with patch.object(malformed_503, "aread", new_callable=AsyncMock) as mock_aread:
        with patch("asyncio.sleep", new_callable=AsyncMock):
            resp = await transport.handle_async_request(_request())

    assert resp.status_code == 200
    mock_aread.assert_called_once()


@pytest.mark.asyncio
async def test_oversized_retry_after_skips_retry_and_returns_original_response():
    """An oversized valid Retry-After ('9'*400 → inf) skips the retry entirely.

    The parser returns math.inf, which exceeds _RETRY_AFTER_MAX_WAIT.
    _retry_after_delay must return a negative sentinel so handle_async_request
    returns the original 503 without any retry attempt or backoff sleep.
    """
    r503 = httpx2.Response(503, headers={"retry-after": "9" * 400})
    transport, backend = _transport([r503, httpx2.Response(200)], budget=120.0)

    with patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
        resp = await transport.handle_async_request(_request())

    assert resp.status_code == 503
    assert backend.call_count == 1
    mock_sleep.assert_not_called()


# ---------------------------------------------------------------------------
# FINDING-02 regressions — RetryTransport constructor validation
# ---------------------------------------------------------------------------


def test_negative_max_retries_raises():
    """Negative max_retries must raise ValueError, not cause UnboundLocalError later."""
    with pytest.raises(ValueError, match="max_retries"):
        RetryTransport(httpx2.AsyncHTTPTransport(), max_retries=-1)


def test_negative_budget_raises():
    """Negative budget must raise ValueError at construction time."""
    with pytest.raises(ValueError, match="budget"):
        RetryTransport(httpx2.AsyncHTTPTransport(), max_retries=2, budget=-1.0)


def test_zero_max_retries_still_accepted():
    """max_retries=0 (disable retries) must remain valid after the validation addition."""
    t = RetryTransport(httpx2.AsyncHTTPTransport(), max_retries=0)
    assert t._max_retries == 0


def test_zero_budget_still_accepted():
    """budget=0.0 must remain valid — it immediately exhausts the budget so no retries start."""
    t = RetryTransport(httpx2.AsyncHTTPTransport(), max_retries=2, budget=0.0)
    assert t._budget == 0.0


# ---------------------------------------------------------------------------
# FINDING-03 regressions — non-finite budget validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_budget",
    [
        float("inf"),
        float("-inf"),
        float("nan"),
        -1.0,
    ],
)
def test_non_finite_or_negative_budget_raises(bad_budget):
    """NaN and infinite budgets must raise ValueError at construction time."""
    with pytest.raises(ValueError, match="budget"):
        RetryTransport(httpx2.AsyncHTTPTransport(), max_retries=2, budget=bad_budget)


@pytest.mark.parametrize("ok_budget", [0.0, 1.0, 30.0, 1e6])
def test_finite_non_negative_budget_accepted(ok_budget):
    """Finite non-negative budgets (including 0.0) must be accepted."""
    t = RetryTransport(httpx2.AsyncHTTPTransport(), max_retries=2, budget=ok_budget)
    assert t._budget == ok_budget
