"""Module K: the one GitHub HTTP client (SPEC-V2 K) and the background repo sync.

Foundation stub. Contract:
- All GitHub calls go through this module (httpx; base URL CAIRN_GITHUB_API_URL; timeouts).
  Tests mock it with httpx.MockTransport; no network in tests.
- scheduler(settings): async context manager run in the app lifespan. It syncs connected repos
  every CAIRN_GITHUB_SYNC_MINUTES when CAIRN_BACKGROUND_JOBS is true (off in tests).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from cairn.config import Settings


@asynccontextmanager
async def scheduler(settings: Settings) -> AsyncIterator[None]:
    """Background GitHub sync. Foundation: nothing runs."""
    yield
