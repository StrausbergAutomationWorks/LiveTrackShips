"""A ferry Live Track Transit already draws is left out here, and comes back when it is not (06_MAP_CONTRACT.md D11,
2026-12-28). Runs the platform's own pass, geo_location.async_setup_entry, against REAL Home Assistant classes, with a
stand-in hass and feed. Also: Sydney's ferries are drawn as ferries, exactly as Live Track Transit draws them.

Run: python test_drawn_elsewhere.py
"""

import asyncio
import datetime as dt
import pathlib
import sys
import types

sys.path.insert(
    0, str(pathlib.Path(__file__).resolve().parents[1] / "custom_components")
)

from saw_livetrack import ferry_icon, sydney_ferries, vessel_claims  # noqa: E402
from live_track_ships import geo_location, icons  # noqa: E402
from live_track_ships.const_flow import DOMAIN  # noqa: E402
from live_track_ships.sources.base import Observation  # noqa: E402

passed = failed = 0
T0 = dt.datetime(2026, 12, 29, 2, 0, 0, tzinfo=dt.timezone.utc)
FERRY, TUG = "503345500", "503000001"


def check(label, got, want=True):
    global passed, failed
    ok = got == want
    passed, failed = passed + ok, failed + (not ok)
    print(
        f"  {'ok  ' if ok else 'FAIL'} {label}"
        + ("" if ok else f"   got {got!r} want {want!r}")
    )


def obs(mmsi, name, ship_type=60, length=25.0):
    return Observation(
        identity=mmsi,
        source="live_track_ships",
        observed_at=T0,
        latitude=-33.85,
        longitude=151.21,
        course_deg=90.0,
        speed_kmh=20.0,
        name=name,
        ship_type=ship_type,
        length_m=length,
    )


class Store:
    hold_km = 0.0
    truncated_from = None

    def __init__(self, vessels):
        self.vessels = vessels

    def published(self):
        return list(self.vessels)

    def distance_to(self, o):
        return 1.0


class Feed:
    attribution = "test"
    vessel_reader = None
    sanctions = None

    def __init__(self, vessels):
        self.store = Store(vessels)
        self.listener = None

    def add_listener(self, fn):
        self.listener = fn
        return lambda: None


async def run(ceiling=100):
    """The platform set up on a ferry and a tug; returns what a test needs to drive it."""
    feed = Feed([obs(FERRY, "GOLDEN GROVE"), obs(TUG, "TUG ONE", 52)])
    tasks, unload, added = [], [], []
    hass = types.SimpleNamespace(
        data={DOMAIN: {"e1": feed}},
        async_create_task=lambda coro: tasks.append(asyncio.ensure_future(coro)),
        config_entries=types.SimpleNamespace(async_entries=lambda _d: []),
    )
    entry = types.SimpleNamespace(entry_id="e1", async_on_unload=unload.append)
    geo_location.instance_ceiling = lambda _hass: ceiling
    return hass, entry, feed, tasks, unload, added


def drawn(hass):
    return sorted(hass.data[geo_location.OWNERS_KEY])


async def main():
    print("=== the marker goes while it is claimed, and comes back ===")
    hass, entry, feed, tasks, unload, added = await run()
    await geo_location.async_setup_entry(hass, entry, added.extend)
    check("nobody else draws it: both here", drawn(hass), [TUG, FERRY])
    claims = vessel_claims.shared(hass.data)
    claims.claim("live_track_transit:x", [FERRY])
    feed.listener()
    await asyncio.gather(*tasks)
    check("claimed: only the other vessel", drawn(hass), [TUG])
    check(
        "the vessel is still in the store, for its events",
        len(feed.store.published()),
        2,
    )
    check(
        "it takes no share of the ceiling", hass.data[geo_location.DEMANDS_KEY]["e1"], 1
    )
    check("and is not counted as held back by it", feed.held_by_instance_cap, 0)
    claims.release("live_track_transit:x")
    before = len(added)
    feed.listener()
    check("released: back", drawn(hass), [TUG, FERRY])
    check("as one new entity", [e._obs.identity for e in added[before:]], [FERRY])

    print("\n=== a claim made before Ships starts ===")
    hass, entry, feed, tasks, unload, added = await run()
    vessel_claims.shared(hass.data).claim("live_track_transit:x", [FERRY])
    await geo_location.async_setup_entry(hass, entry, added.extend)
    check("never drawn", [e._obs.identity for e in added], [TUG])

    print(
        "\n=== a hidden ferry leaves its place under the ceiling to another vessel ==="
    )
    hass, entry, feed, tasks, unload, added = await run(ceiling=1)
    vessel_claims.shared(hass.data).claim("live_track_transit:x", [FERRY])
    await geo_location.async_setup_entry(hass, entry, added.extend)
    check("the tug has it", drawn(hass), [TUG])

    print("\n=== Sydney's ferries look like ferries, in both integrations ===")
    for mmsi, (name, _length) in sydney_ferries.FERRIES.items():
        length = sydney_ferries.drawn_length(mmsi)
        for ship_type, sent in ((60, 24), (None, None), (20, 70)):
            got = icons.choose(mmsi, None, ship_type, sent)
            if got != ("ferry", ferry_icon.weight(length)):
                check(f"{name}: type {ship_type}, {sent} m", got)
    check(
        "another boat with a ferry's name is not one",
        icons.choose("503000002", None, 36, 24)[0],
        "sailing",
    )
    for length in sorted(
        {sydney_ferries.drawn_length(m) for m in sydney_ferries.FERRIES}
    ):
        mine = icons.render(
            icons.icon_path("ferry"),
            "ferry",
            None,
            64,
            "default",
            ferry_icon.weight(length),
            False,
        )
        check(
            f"{length} m: the same picture, byte for byte",
            ferry_icon.render(length),
            mine,
        )


asyncio.run(main())
print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
