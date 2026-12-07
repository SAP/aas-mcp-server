# SPDX-FileCopyrightText: 2026 SAP SE or an SAP affiliate company and aas-mcp-server contributors
# SPDX-License-Identifier: Apache-2.0

import asyncio
import logging
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Awaitable, Callable

from opentelemetry import metrics
from opentelemetry.metrics import Meter

from aas_mcp_server.constants import (
    METRIC_BACKEND_TOKEN_CACHE_LOOKUPS,
    OTEL_INSTRUMENTATION_NAME,
)

logger = logging.getLogger(__name__)

EXPIRY_BUFFER_SECONDS = 30
DEFAULT_TOKEN_LIFETIME_SECONDS = 300
DEFAULT_TOKEN_CACHE_MAX_ENTRIES = 1024

CACHE_ATTR_STRATEGY = "aas_mcp.backend_auth.strategy"
CACHE_ATTR_RESULT = "aas_mcp.cache.result"
CACHE_RESULT_HIT = "hit"
CACHE_RESULT_MISS = "miss"


@dataclass
class _CacheEntry:
    """One cached backend token with its monotonic-clock expiry."""

    token: str
    expires_at: float


class _KeyedTokenCache:
    """In-memory keyed token cache with per-key coalescing and LRU eviction.

    Both TokenExchangeStrategy (keyed per subject) and ClientCredentialsStrategy
    (single fixed key) delegate their caching here so the timing and locking
    behaviour cannot drift between them.

    Behaviour:

    - `get_or_fetch(key, fetch, label=...)` returns the cached token for `key`
      when the monotonic clock has not yet reached
      `expires_at - EXPIRY_BUFFER_SECONDS`. Otherwise it acquires a per-key
      lock (creating one on demand), re-checks under the lock, calls `fetch()`,
      stores the result, and returns the fetched token.
    - `fetch()` must return `(token, expires_in)`. When `expires_in` is not a
      positive integer, `DEFAULT_TOKEN_LIFETIME_SECONDS` is used instead.
    - Concurrent misses under the same key coalesce into one `fetch()` call
      via the per-key lock; concurrent misses under different keys proceed in
      parallel.
    - An exception raised by `fetch()` propagates to the caller that made the
      call and does NOT store an entry — subsequent callers under the same
      key will retry independently.
    - The cache holds at most `max_entries`. Reaching an existing entry
      (whether cache hit or refresh) marks it most-recently-used. Inserting
      a new entry when at capacity evicts the least-recently-used entry.
      Locks for evicted keys are dropped at the same time.
    """

    def __init__(
        self,
        max_entries: int = DEFAULT_TOKEN_CACHE_MAX_ENTRIES,
        *,
        strategy: str = "unknown",
        meter: Meter | None = None,
    ) -> None:
        self._entries: "OrderedDict[str, _CacheEntry]" = OrderedDict()
        self._locks: dict[str, asyncio.Lock] = {}
        self._max_entries = max_entries
        self._lookups = (
            meter or metrics.get_meter(OTEL_INSTRUMENTATION_NAME)
        ).create_counter(
            METRIC_BACKEND_TOKEN_CACHE_LOOKUPS,
            unit="{lookup}",
            description="Backend token cache lookups, by result (hit or miss).",
        )
        self._hit_attributes = {
            CACHE_ATTR_STRATEGY: strategy,
            CACHE_ATTR_RESULT: CACHE_RESULT_HIT,
        }
        self._miss_attributes = {
            CACHE_ATTR_STRATEGY: strategy,
            CACHE_ATTR_RESULT: CACHE_RESULT_MISS,
        }

    def _lock_for(self, key: str) -> asyncio.Lock:
        lock = self._locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[key] = lock
        return lock

    async def get_or_fetch(
        self,
        key: str,
        fetch: Callable[[], Awaitable[tuple[str, int]]],
        *,
        label: str,
    ) -> str:
        entry = self._entries.get(key)
        now = time.monotonic()
        if entry is not None and now < entry.expires_at - EXPIRY_BUFFER_SECONDS:
            self._entries.move_to_end(key)
            self._lookups.add(1, self._hit_attributes)
            logger.debug(
                "%s: reusing cached token (%.0fs until refresh)",
                label,
                entry.expires_at - EXPIRY_BUFFER_SECONDS - now,
            )
            return entry.token

        lock = self._lock_for(key)
        async with lock:
            entry = self._entries.get(key)
            now = time.monotonic()
            if entry is not None and now < entry.expires_at - EXPIRY_BUFFER_SECONDS:
                self._entries.move_to_end(key)
                self._lookups.add(1, self._hit_attributes)
                logger.debug(
                    "%s: reusing cached token (%.0fs until refresh)",
                    label,
                    entry.expires_at - EXPIRY_BUFFER_SECONDS - now,
                )
                return entry.token

            self._lookups.add(1, self._miss_attributes)
            logger.debug("%s: fetching new token", label)
            token, expires_in = await fetch()
            if not isinstance(expires_in, int) or expires_in <= 0:
                expires_in = DEFAULT_TOKEN_LIFETIME_SECONDS

            self._entries[key] = _CacheEntry(
                token=token,
                expires_at=time.monotonic() + expires_in,
            )
            self._entries.move_to_end(key)
            self._evict_if_over_capacity()

            logger.debug(
                "%s: token acquired, length=%d expires_in=%ds",
                label,
                len(token),
                expires_in,
            )
            return token

    def _evict_if_over_capacity(self) -> None:
        """Drop least-recently-used entries (and their locks) until under cap."""
        while len(self._entries) > self._max_entries:
            evicted_key, _ = self._entries.popitem(last=False)
            self._locks.pop(evicted_key, None)
