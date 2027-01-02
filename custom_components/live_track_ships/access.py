"""Tell the user when an area, or part of the watched list, has waited an hour for Open Waters access.

An area waits when all the Open Waters areas together ask for more than the token's access allows: after contributor
access lapsed, say. The library leaves it out and takes it up again by itself (saw_livetrack.openwaters). A short wait
is no news, so the notice comes after WAIT_S and goes by itself."""

from __future__ import annotations

import time
from datetime import timedelta

from homeassistant.core import callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_track_time_interval

from .const_flow import DOMAIN, KIND_WATCH, OPENWATERS_CONTRIBUTE_URL

WAIT_S = 3600.0
CHECK_EVERY = timedelta(minutes=5)


class WaitNotice:
    """One entry's notice under Settings > Repairs."""

    def __init__(self, hass, entry, feed, clock=time.monotonic):
        self._hass, self._entry, self._feed, self._clock = hass, entry, feed, clock
        self._since: float | None = None
        self._shown = False
        self.issue_id = f"open_waters_waiting_{entry.entry_id}"

    @callback
    def check(self, _now=None) -> None:
        if not self._feed.waiting:
            self._since = None
            self.clear()
            return
        if self._since is None:
            self._since = self._clock()
        if self._shown or self._clock() - self._since < WAIT_S:
            return
        self._shown = True
        kind = "vessels" if self._feed.kind == KIND_WATCH else "area"
        ir.async_create_issue(
            self._hass,
            DOMAIN,
            self.issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=f"open_waters_waiting_{kind}",
            translation_placeholders={"name": self._entry.title},
            learn_more_url=OPENWATERS_CONTRIBUTE_URL,
        )

    @callback
    def clear(self) -> None:
        if self._shown:
            self._shown = False
            ir.async_delete_issue(self._hass, DOMAIN, self.issue_id)


def attach(hass, entry, feed) -> WaitNotice:
    notice = WaitNotice(hass, entry, feed)
    entry.async_on_unload(feed.add_listener(notice.check))
    entry.async_on_unload(async_track_time_interval(hass, notice.check, CHECK_EVERY))
    entry.async_on_unload(notice.clear)
    return notice
