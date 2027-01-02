"""Share what your own receiver hears with Open Waters AIS (off unless the user turns it on).

Open Waters lost its largest source on 1 January 2027 and lives on volunteer receivers. An area that listens to
the user's own receiver (sources/nmea.py) can pass the same sentences on, so one receiver feeds both.

HOW: POST https://ais.openwaters.io/v1/receive, plain NMEA lines, gzip, every SEND_EVERY_S, with the token
ow_token.async_share_token picks: the user's own, or the free one made for this Home Assistant. The token names the station (station:<public key>); no name, email or
position is sent. Read from the server's own code (openwatersio/aiscast, server/ingest.go and pipeline.go,
a915c11, 2026-12-26).

WHAT IS SENT: only sentences received over the air, !xxVDM with a good checksum. Never:
  * !xxVDO, the receiver's own vessel: it would publish where the user is, under the vessel's name;
  * anything else on the port (GPS, comments, garbage);
  * a sentence older than MAX_AGE_S. ! The server takes a sentence's own time only within 30 s of its clock and
    otherwise stamps it NOW, so a backlog sent after an outage would put ships where they no longer are. What
    could not be sent in time is dropped and counted, never sent late.

The user must send only what their own antenna hears (the contributor agreement).

! NOT FROM SIGNAL K OR OPENCPN (Open Waters, 2026-12-27). Open Waters' Signal K plugin sends the ships of its
network out again as plain !AIVDM, with nothing to mark them (signalk-plugin/src/downlink.ts strips the TAG block),
so they would come back as if a receiver had heard them. One such sentence cannot be told from a received one: the
dialog says it. What CAN be told is the company it keeps. A receiver program (AIS-catcher, rtl-ais, dAISy) sends
AIS and nothing else; Signal K and chart plotters also send other instruments' sentences ($GPRMC, $IIMWV, $ECRMB).
The first of those stops the sharing until Home Assistant or the area is restarted, and nothing at all is shared in
the first LISTEN_FIRST_S, so that one has the time to show itself.
"""

from __future__ import annotations

import asyncio
import collections
import datetime as _dt
import gzip
import logging
import time

_LOGGER = logging.getLogger(__name__)

RECEIVE_URL = "https://ais.openwaters.io/v1/receive"
SEND_EVERY_S = 5.0
MAX_AGE_S = 15.0  # with TIMEOUT_S this stays inside the server's 30 s (maxSkew)
MAX_HELD = 5000  # sentences; far below the server's 1 MB a request
LISTEN_FIRST_S = 60.0  # instruments repeat within seconds
MAX_LINE = 120  # NMEA 0183 allows 82; some receivers run a little over
TIMEOUT_S = 10.0
BACKOFF_MAX_S = 300.0
REFUSED_WAIT_S = 600.0  # a refused token does not get better by asking often


def checksum(body: str) -> str:
    """The two hex digits after the '*': the XOR of every character between '!' and '*'."""
    x = 0
    for ch in body:
        x ^= ord(ch)
    return f"{x:02X}"


def over_the_air(raw: bytes) -> str | None:
    """The bare sentence if it is one the receiver heard (!xxVDM, checksum good), else None. A TAG block in front
    is dropped: it holds another program's station name and time."""
    try:
        line = raw.decode("ascii").strip()
    except UnicodeDecodeError:
        return None
    if line.startswith("\\"):
        line = line.rpartition("\\")[2]
    if len(line) > MAX_LINE or not line.startswith("!") or line[3:7] != "VDM,":
        return None
    body, star, rest = line[1:].partition("*")
    if not star or rest[:2].upper() != checksum(body):
        return None
    return f"!{body}*{rest[:2].upper()}"


def other_instrument(raw: bytes) -> str | None:
    """The five letters of a sentence no AIS receiver program sends ("GPRMC"), checksum good, else None. $AI... is
    AIS equipment's own (alarms, text) and is not one."""
    try:
        line = raw.decode("ascii").strip()
    except UnicodeDecodeError:
        return None
    if line.startswith("\\"):
        line = line.rpartition("\\")[2]
    body, star, rest = line[1:].partition("*")
    if not line.startswith("$") or not star or rest[:2].upper() != checksum(body):
        return None
    name = body.partition(",")[0]
    return None if name.startswith("AI") or not name.isalnum() else name[:8]


def tagged(line: str, when: float) -> str:
    """The sentence with the second it was received in front (NMEA 4.10 TAG block, c:)."""
    tag = f"c:{int(when)}"
    return f"\\{tag}*{checksum(tag)}\\{line}"


class Forwarder:
    """Holds what the receiver sends for a few seconds and posts it. offer() never blocks and never raises: a dead
    connection to Open Waters must not touch the user's own map."""

    def __init__(
        self,
        session,
        get_token,
        user_agent,
        clock=time.time,
        sleep=asyncio.sleep,
        refused=None,
    ):
        self._session = session
        self._get_token = get_token  # async, returns "" while there is none
        self._user_agent = user_agent
        self._refused = refused  # (token) -> True when another token is there to try
        self._clock = clock
        self._sleep = sleep
        self._held: collections.deque = collections.deque()
        self.sent = 0
        self.dropped = 0
        self.last_sent: _dt.datetime | None = None
        self.error: str | None = None  # why nothing is being sent, for the sensor
        self.stopped = False  # the port is not a receiver's: nothing more is shared
        self._heard_first: float | None = None

    def offer(self, data: bytes) -> None:
        if self.stopped:
            return
        now = self._clock()
        for raw in data.splitlines():
            other = other_instrument(raw)
            if other is not None:
                self._stop(other)
                return
            line = over_the_air(raw)
            if line is None:
                continue
            if self._heard_first is None:
                self._heard_first = now
            if now - self._heard_first < LISTEN_FIRST_S:
                continue
            if len(self._held) >= MAX_HELD:
                self._held.popleft()
                self.dropped += 1
            self._held.append((now, line))

    def _stop(self, sentence: str) -> None:
        self.stopped = True
        self._held.clear()
        self.error = (
            f"stopped: the port also carries other instruments' data ({sentence}), so it is not an AIS receiver's own "
            "output. Signal K and chart plotters can pass on ships from the internet"
        )
        _LOGGER.warning(
            "Sharing with Open Waters has %s. Your own map is not affected", self.error
        )

    def _expire(self) -> None:
        oldest = self._clock() - MAX_AGE_S
        while self._held and self._held[0][0] < oldest:
            self._held.popleft()
            self.dropped += 1

    def _failed(self, why: str) -> None:
        if self.error is None:
            _LOGGER.warning(
                "Sharing with Open Waters is not working: %s. Your own map is not affected",
                why,
            )
        self.error = why

    async def send(self) -> float:
        """One turn. Returns how long to wait before the next: SEND_EVERY_S, or longer after a failure."""
        if self.stopped:
            return BACKOFF_MAX_S
        self._expire()
        if not self._held:
            return SEND_EVERY_S
        token = await self._get_token()
        if not token:
            self._failed("no Open Waters token yet")
            return SEND_EVERY_S
        self._expire()  # the token may have taken a while
        batch = list(self._held)  # empty too when _stop() came meanwhile
        if not batch:
            return SEND_EVERY_S
        body = "\n".join(tagged(line, when) for when, line in batch).encode("ascii")
        try:
            async with asyncio.timeout(TIMEOUT_S):
                async with self._session.post(
                    RECEIVE_URL,
                    data=gzip.compress(body, compresslevel=6),
                    headers={
                        "Authorization": f"Bearer {token}",
                        "Content-Type": "text/plain",
                        "Content-Encoding": "gzip",
                        "User-Agent": self._user_agent,
                    },
                    allow_redirects=False,  # never carry the token to another address
                ) as resp:
                    status = resp.status
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            # ! The type only: an exception's text can hold request details.
            self._failed(f"cannot reach Open Waters ({type(exc).__name__})")
            return self._backoff()
        if status == 200:
            # offer() may have dropped the oldest meanwhile: remove what was sent, not a count.
            done = batch[-1][0]
            gone = {id(item) for item in batch}
            while self._held and self._held[0][0] <= done and id(self._held[0]) in gone:
                self._held.popleft()
            self.sent += len(batch)
            self.last_sent = _dt.datetime.now(_dt.timezone.utc)
            if self.error is not None:
                _LOGGER.info("Sharing with Open Waters is working again")
            self.error = None
            self._wait = SEND_EVERY_S
            return SEND_EVERY_S
        if status in (401, 403):
            if self._refused is not None and self._refused(token):
                _LOGGER.info(
                    "Open Waters takes no data with your own token; sharing with the one made for this Home Assistant"
                )
                return SEND_EVERY_S
            self._failed(f"Open Waters refused the token (HTTP {status})")
            return REFUSED_WAIT_S
        self._failed(f"Open Waters answered HTTP {status}")
        return self._backoff()

    _wait = SEND_EVERY_S

    def _backoff(self) -> float:
        self._wait = min(self._wait * 2, BACKOFF_MAX_S)
        return self._wait

    async def run(self) -> None:
        wait = SEND_EVERY_S
        while True:
            await self._sleep(wait)
            try:
                wait = await self.send()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Sharing with Open Waters failed unexpectedly")
                wait = BACKOFF_MAX_S

    def snapshot(self) -> dict:
        out = {
            "sharing_with_open_waters": True,
            "shared_sentences": self.sent,
            "last_shared": self.last_sent.isoformat() if self.last_sent else None,
        }
        if self.dropped:
            out["not_shared_in_time"] = self.dropped
        if self.error:
            out["sharing_error"] = self.error
        return out
