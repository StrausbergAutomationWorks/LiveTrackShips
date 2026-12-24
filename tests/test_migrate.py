"""Backlog 371: version 1 -> 2, aisstream entries moved to Open Waters (__init__.async_migrate_entry). Runs INSIDE
Home Assistant (it imports the component); hass and the entries are stood in for at the seam.

What it pins down:
  * an aisstream area becomes an Open Waters area: same centre, radius and caps, the key gone from data AND options
  * an entry with no stored source was aisstream, and moves too
  * the unique_id moves from aisstream:<lat>:<lon> to openwaters:<lat>:<lon>, unless another entry holds it
  * the watch entry moves, keeps its list and its unique_id "watch"
  * a Digitraffic or BarentsWatch entry keeps its source; a stray aisstream key is dropped from it too
  * version 2 is left alone; a version from the future is refused
Run: python test_migrate.py
"""

import asyncio
import pathlib
import sys
import types

sys.path.insert(
    0, str(pathlib.Path(__file__).resolve().parents[1] / "custom_components")
)

import live_track_ships as L  # noqa: E402
from live_track_ships.const_flow import (  # noqa: E402
    CONF_API_KEY,
    CONF_KIND,
    CONF_LATITUDE,
    CONF_LONGITUDE,
    CONF_MAX_VESSELS,
    CONF_RADIUS_KM,
    CONF_SOURCE,
    CONF_VESSELS,
    KIND_WATCH,
    SOURCE_AISSTREAM,
    SOURCE_BARENTSWATCH,
    SOURCE_DIGITRAFFIC,
    SOURCE_OPENWATERS,
)
from live_track_ships.config_flow import LiveTrackShipsConfigFlow  # noqa: E402

passed = failed = 0


def check(label, got, want=True):
    global passed, failed
    ok = got == want
    passed, failed = passed + ok, failed + (not ok)
    print(
        f"  {'ok  ' if ok else 'FAIL'} {label}"
        + ("" if ok else f"   got {got!r} want {want!r}")
    )


class Entry:
    def __init__(self, eid, uid, data, options=None, version=1):
        self.entry_id, self.unique_id, self.data = eid, uid, dict(data)
        self.options, self.version, self.title = dict(options or {}), version, eid


class Hass:
    def __init__(self, entries):
        es = entries

        def update(entry, data=None, options=None, unique_id=None, version=None, **kw):
            if data is not None:
                entry.data = data
            if options is not None:
                entry.options = options
            if unique_id is not None:
                entry.unique_id = unique_id
            if version is not None:
                entry.version = version

        self.config_entries = types.SimpleNamespace(
            async_entries=lambda domain: es, async_update_entry=update
        )


AREA = {
    CONF_SOURCE: SOURCE_AISSTREAM,
    CONF_LATITUDE: 44.99,
    CONF_LONGITUDE: -87.481,
    CONF_RADIUS_KM: 500,
    CONF_MAX_VESSELS: 1000,
    CONF_API_KEY: "k" * 40,
}


async def main():
    check("the flow's version is 2", LiveTrackShipsConfigFlow.VERSION, 2)

    lake = Entry(
        "lake",
        "aisstream:44.9900:-87.4810",
        AREA,
        options={CONF_API_KEY: "k" * 40, CONF_RADIUS_KM: 400},
    )
    nosrc = Entry(
        "old",
        "aisstream:41.8781:-87.6298",
        {k: v for k, v in AREA.items() if k != CONF_SOURCE}
        | {CONF_LATITUDE: 41.8781, CONF_LONGITUDE: -87.6298},
    )
    taken_by = Entry(
        "other",
        "openwaters:40.1270:-3.7730",
        {CONF_SOURCE: SOURCE_OPENWATERS},
        version=2,
    )
    madrid = Entry(
        "madrid",
        "aisstream:40.1270:-3.7730",
        AREA | {CONF_LATITUDE: 40.127, CONF_LONGITUDE: -3.773},
    )
    watch = Entry(
        "watch",
        "watch",
        {
            CONF_KIND: KIND_WATCH,
            CONF_SOURCE: SOURCE_AISSTREAM,
            CONF_API_KEY: "k" * 40,
            CONF_VESSELS: [{"mmsi": "219517000", "label": ""}],
        },
    )
    dt = Entry(
        "fi",
        "digitraffic:60.8600:23.0180",
        {CONF_SOURCE: SOURCE_DIGITRAFFIC, CONF_API_KEY: "stray"},
    )
    bw = Entry(
        "no",
        "barentswatch:56.7330:10.3730",
        {CONF_SOURCE: SOURCE_BARENTSWATCH, "client_id": "x"},
    )
    v2 = Entry(
        "v2", "openwaters:1.0000:2.0000", {CONF_SOURCE: SOURCE_OPENWATERS}, version=2
    )
    future = Entry("v3", "x", {CONF_SOURCE: SOURCE_OPENWATERS}, version=3)
    h = Hass([lake, nosrc, taken_by, madrid, watch, dt, bw, v2, future])

    check("aisstream area: migrated", await L.async_migrate_entry(h, lake), True)
    check("now Open Waters", lake.data[CONF_SOURCE], SOURCE_OPENWATERS)
    check("version 2", lake.version, 2)
    check("the key gone from data", CONF_API_KEY in lake.data, False)
    check("and from options", CONF_API_KEY in lake.options, False)
    check(
        "centre, radius and caps kept",
        (
            lake.data[CONF_LATITUDE],
            lake.data[CONF_RADIUS_KM],
            lake.data[CONF_MAX_VESSELS],
            lake.options[CONF_RADIUS_KM],
        ),
        (44.99, 500, 1000, 400),
    )
    check("unique_id moved", lake.unique_id, "openwaters:44.9900:-87.4810")
    check(
        "no token made here", [k for k in lake.data if k.startswith("openwaters_")], []
    )

    await L.async_migrate_entry(h, nosrc)
    check(
        "no stored source: it was aisstream, now Open Waters",
        nosrc.data[CONF_SOURCE],
        SOURCE_OPENWATERS,
    )
    check("its unique_id moved too", nosrc.unique_id, "openwaters:41.8781:-87.6298")

    await L.async_migrate_entry(h, madrid)
    check(
        "another entry holds the new id: the old one kept",
        madrid.unique_id,
        "aisstream:40.1270:-3.7730",
    )
    check("but the source moved", madrid.data[CONF_SOURCE], SOURCE_OPENWATERS)

    await L.async_migrate_entry(h, watch)
    check("watch: Open Waters", watch.data[CONF_SOURCE], SOURCE_OPENWATERS)
    check(
        "watch: list kept",
        watch.data[CONF_VESSELS],
        [{"mmsi": "219517000", "label": ""}],
    )
    check("watch: unique_id kept", watch.unique_id, "watch")
    check("watch: key gone", CONF_API_KEY in watch.data, False)

    await L.async_migrate_entry(h, dt)
    check("Digitraffic keeps its source", dt.data[CONF_SOURCE], SOURCE_DIGITRAFFIC)
    check("a stray aisstream key dropped", CONF_API_KEY in dt.data, False)
    check("its unique_id unchanged", dt.unique_id, "digitraffic:60.8600:23.0180")
    await L.async_migrate_entry(h, bw)
    check(
        "BarentsWatch keeps its source and client",
        (bw.data[CONF_SOURCE], bw.data["client_id"], bw.version),
        (SOURCE_BARENTSWATCH, "x", 2),
    )

    check(
        "version 2: nothing to do",
        (await L.async_migrate_entry(h, v2), v2.data),
        (True, {CONF_SOURCE: SOURCE_OPENWATERS}),
    )
    check(
        "a version from the future: refused",
        await L.async_migrate_entry(h, future),
        False,
    )

    print(f"\n{passed} passed, {failed} failed")
    sys.exit(1 if failed else 0)


asyncio.run(main())
