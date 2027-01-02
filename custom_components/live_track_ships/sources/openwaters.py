"""Open Waters AIS - the worldwide source since 0.1.5 (backlog 371, 2026-12-06).

aisstream.io takes no new keys and stops on 31 December 2026, so its entries move here at the upgrade (__init__.py,
async_migrate_entry). The connection is the instance's SHARED client, saw_livetrack.openwaters: at most two
connections per token - an AREA subscription (the union of every area consumer's boxes; every Ships Open Waters
entry is one) and a VESSELS subscription (MMSI lists; the watch entry, and Live Track SALT on its own token). The
service's rules are in that module's docstring, read from the service's own server source; they bind every
consumer. What stays here is the Source seam: this adapter adds the entry's boxes (or the watch list) as one
consumer and yields what the client delivers.

! THE TOKEN is the entry's own, or the personal token minted once for this Home Assistant (ow_token.py), or none
(anonymous: 100 square degrees, 10 vessels).

! TEAR DOWN CLEANLY. close() removes the consumer; a consumer left behind keeps its connection open and its queue
growing.
"""

from __future__ import annotations

import asyncio

from saw_livetrack import openwaters as _lib

from .statics import StaticCache


class OpenWatersSource:
    """One Ships entry's boxes (or the watch entry's list) on the instance's shared Open Waters client."""

    domain = "live_track_ships"

    def __init__(
        self,
        session,
        token,
        boxes,
        statics=None,
        store=None,
        consumer=None,
        create_task=None,
        mmsis=None,
        rank=0.0,
    ):
        self._session = session
        self._token = token or ""
        self._boxes = boxes
        # Backlog 343: a watch entry's list. With MMSIs this is a VESSELS consumer (worldwide, the list only), else
        # an AREA consumer.
        self._mmsis = list(mmsis) if mmsis else None
        # store is hass.data in production: one client per Home Assistant. A private client when none is given
        # (tests, scripts).
        self._client = _lib.shared(store if store is not None else {})
        self._consumer = consumer or f"{self.domain}:{id(self)}"
        self._create_task = create_task
        # When the token's access does not allow everything, the lowest rank is asked for first.
        self._rank = rank
        # The client's connections parse into client.statics, the instance's one cache (Ships loads and saves it,
        # item 262). This parser serves _to_observation only.
        self._parser = _lib.Parser(
            statics if statics is not None else self._client.statics, self.domain
        )
        self._added = False

    @property
    def statics(self) -> StaticCache:
        return self._client.statics

    def _to_observation(self, event):
        """One Open Waters event -> Observation or None (the shared parser)."""
        return self._parser._to_observation(event)

    async def observations(self):
        """Yield Observations until closed. The client reconnects; nothing here does."""
        queue: asyncio.Queue = asyncio.Queue()
        if self._mmsis:
            self._client.add_vessels(
                self._consumer,
                self._session,
                self._token,
                self._mmsis,
                queue.put_nowait,
                self.domain,
                create_task=self._create_task,
                rank=self._rank,
            )
        else:
            self._client.add_area(
                self._consumer,
                self._session,
                self._token,
                self._boxes,
                queue.put_nowait,
                self.domain,
                create_task=self._create_task,
                rank=self._rank,
            )
        self._added = True
        try:
            while True:
                yield await queue.get()
        finally:
            await self.close()

    async def close(self):
        if self._added:
            self._added = False
            await self._client.remove(self._consumer)
