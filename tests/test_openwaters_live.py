"""Backlog 371: the Open Waters source against the LIVE service, anonymously (no token is made or used here).

! The traps this guards against only exist on the wire. Holds ONE anonymous stream (two are allowed per address)
for SECONDS. Run where the network reaches ais.openwaters.io: the box, or the PC.
Run: python test_openwaters_live.py
"""

import asyncio
import importlib
import pathlib
import sys
import types

import aiohttp

from saw_livetrack import openwaters as L

_pkg = types.ModuleType("lts_src")
_pkg.__path__ = [
    str(
        pathlib.Path(__file__).resolve().parents[1]
        / "custom_components"
        / "live_track_ships"
        / "sources"
    )
]
sys.modules["lts_src"] = _pkg
S = importlib.import_module("lts_src.openwaters")
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

passed = failed = 0
SECONDS = 60
# The Chicagoland rectangle every Ships measurement used; 3.3 sq deg, well under the anonymous 100.
BOXES = [[[42.4953, -88.7504], [41.2917, -86.00]]]


def check(label, got, want=True):
    global passed, failed
    ok = got == want
    passed, failed = passed + ok, failed + (not ok)
    print(
        f"  {'ok  ' if ok else 'FAIL'} {label}"
        + ("" if ok else f"   got {got!r} want {want!r}")
    )


async def main():
    store = {}
    obs = []
    async with aiohttp.ClientSession() as session:
        src = S.OpenWatersSource(
            session, "", BOXES, store=store, consumer="live_track_ships:live_test"
        )

        async def drain():
            async for o in src.observations():
                obs.append(o)

        task = asyncio.ensure_future(drain())
        await asyncio.sleep(SECONDS)
        # ! Read the connection WHILE it is open: closing the source removes its consumer and the connection.
        conn = list(L.shared(store)._conns.values())
        status = L.shared(store).status()
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        await src.close()

    print(
        f"\n{len(obs)} observations in {SECONDS} s; statics cached {len(src.statics)}; {status['connections']}\n"
    )
    check("the welcome frame named the tier", conn and conn[0].role, "anonymous")
    check("its area limit read", conn and conn[0].limits.get("area"), 100)
    check("no refusal", conn and conn[0].refusals, 0)
    check("observations arrived (snapshot and live)", len(obs) > 0)
    check(
        "every identity a 9-digit MMSI",
        all(len(o.identity) == 9 and o.identity.isdigit() for o in obs),
    )
    check(
        "every one labelled live_track_ships",
        {o.source for o in obs} <= {"live_track_ships"},
    )
    check(
        "every one carries its record's credit line",
        all(
            (o.extra or {}).get("attribution", "").startswith("Open Waters AIS")
            for o in obs
        ),
    )
    inside = [
        o
        for o in obs
        if 41.2917 <= o.latitude <= 42.4953 and -88.7504 <= o.longitude <= -86.0
    ]
    check("every one inside the box", len(inside), len(obs))
    check(
        "no unavailable heading published as 511",
        any(o.heading_deg == 511 for o in obs),
        False,
    )
    check(
        "no unavailable course published as 360",
        any(o.course_deg == 360.0 for o in obs),
        False,
    )
    feeds = sorted({(o.extra or {}).get("feed") for o in obs})
    print(f"  feeds heard: {feeds}")
    print(f"\n{passed} passed, {failed} failed")
    sys.exit(1 if failed else 0)


asyncio.run(main())
