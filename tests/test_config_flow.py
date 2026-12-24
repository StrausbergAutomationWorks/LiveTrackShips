"""Test the config flow's credential pre-fill and validation. Runs inside HA.

⚠ Home Assistant's ConfigFlow needs hass and a flow manager to run properly,
so this tests the pieces we own - the schema builder, the pre-fill lookup and
the validation - with the flow's own machinery stubbed at the seam.
"""

import sys
import pathlib
import types

sys.path.insert(
    0, str(pathlib.Path(__file__).resolve().parents[1] / "custom_components")
)

from live_track_ships.config_flow import (  # noqa: E402
    LiveTrackShipsConfigFlow,
)
from live_track_ships.const_flow import (  # noqa: E402
    CONF_OW_TOKEN,
    CONF_CLIENT_ID,
    CONF_CLIENT_SECRET,
    CONF_LATITUDE,
    CONF_LOCATION,
    CONF_LONGITUDE,
    CONF_MAX_VESSELS,
    CONF_RADIUS_KM,
    CONF_SOURCE,
    SOURCE_AISSTREAM,
    SOURCE_BARENTSWATCH,
    SOURCE_DIGITRAFFIC,
    SOURCE_OPENWATERS,
)
from live_track_ships.geo import (  # noqa: E402
    MAX_RADIUS_KM,
    MAX_VESSELS,
    MIN_RADIUS_KM,
    RadiusError,
    validate_centre,
    validate_radius,
)

passed = failed = 0


def check(label, got, want=True):
    global passed, failed
    ok = got == want
    passed, failed = passed + ok, failed + (not ok)
    print(
        f"  {'ok  ' if ok else 'FAIL'} {label}"
        + ("" if ok else f"   got {got!r} want {want!r}")
    )


def make_flow(existing=()):
    """A flow with hass and current-entries stubbed at the seam."""
    flow = LiveTrackShipsConfigFlow()
    flow.hass = types.SimpleNamespace(
        config=types.SimpleNamespace(latitude=41.8995, longitude=-87.9403)
    )
    flow._async_current_entries = lambda include_ignore=None: list(existing)
    return flow


def entry(**data):
    return types.SimpleNamespace(data=data)


print("=== ⚠ a token pre-fills from an EXISTING ENTRY, not from disk ===")
f = make_flow()
check("no entries -> empty", f._existing(CONF_OW_TOKEN), "")

f = make_flow([entry(**{CONF_OW_TOKEN: "abc123"})])
check("one entry -> its key", f._existing(CONF_OW_TOKEN), "abc123")

f = make_flow([entry(**{CONF_OW_TOKEN: ""}), entry(**{CONF_OW_TOKEN: "second"})])
check("skips an entry with no key", f._existing(CONF_OW_TOKEN), "second")

f = make_flow([entry(**{CONF_OW_TOKEN: "first"}), entry(**{CONF_OW_TOKEN: "second"})])
check("takes the first that has one", f._existing(CONF_OW_TOKEN), "first")

print("\n=== the schema pre-fills but stays editable ===")
f = make_flow([entry(**{CONF_OW_TOKEN: "prefilled"})])
schema = f._schema(None)
defaults = {
    str(k): k.default()
    for k in schema.schema
    if hasattr(k, "default") and k.default is not None
}
check(
    "the token default is an existing entry's own token",
    defaults.get(CONF_OW_TOKEN),
    "prefilled",
)
check(
    "⚠ the token is Optional: empty means the one made for this Home Assistant",
    any(
        str(k) == CONF_OW_TOKEN and k.__class__.__name__ == "Optional"
        for k in schema.schema
    ),
)
check(
    "the map marker defaults to the HA location",
    defaults.get(CONF_LOCATION),
    {"latitude": 41.8995, "longitude": -87.9403},
)
check(
    "no latitude or longitude field: one marker instead (item 268)",
    {CONF_LATITUDE, CONF_LONGITUDE} & {str(k) for k in schema.schema},
    set(),
)
check(
    "a re-render keeps the marker where it was put",
    {
        str(k): k.default()
        for k in f._schema(
            {CONF_LOCATION: {"latitude": 33.73, "longitude": -118.27}}
        ).schema
        if hasattr(k, "default") and k.default is not None
    }.get(CONF_LOCATION),
    {"latitude": 33.73, "longitude": -118.27},
)

print("\n=== ⚠ prior input beats the pre-fill ===")
f = make_flow([entry(**{CONF_OW_TOKEN: "prefilled"})])
schema = f._schema({CONF_OW_TOKEN: "typed-by-user"})
defaults = {
    str(k): k.default()
    for k in schema.schema
    if hasattr(k, "default") and k.default is not None
}
check("a typed key survives a re-render", defaults.get(CONF_OW_TOKEN), "typed-by-user")

print("\n=== validation the flow relies on ===")
for bad in (0.0, 0.9, 500.1):
    try:
        validate_radius(bad)
        check(f"radius {bad} rejected", False)
    except RadiusError:
        check(f"radius {bad} rejected", True)
check("radius 50 accepted", validate_radius(50), 50.0)
check("centre accepted", validate_centre(41.9, -87.9), (41.9, -87.9))
for lat, lon in ((91.0, 0.0), (0.0, -181.0)):
    try:
        validate_centre(lat, lon)
        check(f"centre {lat},{lon} rejected", False)
    except ValueError:
        check(f"centre {lat},{lon} rejected", True)

print("\n=== ⚠ the ceiling is not the default ===")
from live_track_ships.const_flow import DEFAULT_MAX_VESSELS  # noqa: E402

check("default is below the ceiling", DEFAULT_MAX_VESSELS < MAX_VESSELS)
check(
    "Open Waters and Digitraffic offered",
    {SOURCE_OPENWATERS, SOURCE_DIGITRAFFIC}
    <= set(
        f._schema(None)
        .schema[[k for k in f._schema(None).schema if str(k) == CONF_SOURCE][0]]
        .container
    ),
)


print("\n=== ⚠ BarentsWatch needs TWO credentials ===")
f = make_flow()
schema = f._schema(None)
keys = {str(k) for k in schema.schema}
check("client_id offered", CONF_CLIENT_ID in keys)
check("client_secret offered", CONF_CLIENT_SECRET in keys)
check("the Open Waters token offered", CONF_OW_TOKEN in keys)
check(
    "BarentsWatch is a source option",
    SOURCE_BARENTSWATCH
    in set(
        f._schema(None)
        .schema[[k for k in f._schema(None).schema if str(k) == CONF_SOURCE][0]]
        .container
    ),
)

print("\n=== the pre-fill generalised to ANY credential ===")
f = make_flow(
    [
        entry(
            **{
                CONF_CLIENT_ID: "you@example.com:live_track_ships",
                CONF_CLIENT_SECRET: "sekret",
            }
        )
    ]
)
check(
    "client_id pre-fills",
    f._existing(CONF_CLIENT_ID),
    "you@example.com:live_track_ships",
)
check("client_secret pre-fills", f._existing(CONF_CLIENT_SECRET), "sekret")
check("⚠ an absent credential returns empty, not None", f._existing(CONF_OW_TOKEN), "")

print("\n=== an area's settings can move its centre (Lee 2026-11-15) ===")
from live_track_ships.config_flow import LiveTrackShipsOptionsFlow  # noqa: E402


class _Opts(LiveTrackShipsOptionsFlow):
    config_entry = None  # HA's property, replaced by a plain attribute here


def make_opts(source, others=()):
    o = _Opts()
    o.config_entry = types.SimpleNamespace(
        entry_id="me",
        unique_id=f"{source}:60.0000:25.0000",
        data={CONF_SOURCE: source, CONF_LATITUDE: 60.0, CONF_LONGITUDE: 25.0},
        options={},
    )
    o.hass = types.SimpleNamespace(
        config_entries=types.SimpleNamespace(
            async_entries=lambda domain: [o.config_entry, *others]
        )
    )
    return o


o = make_opts(SOURCE_DIGITRAFFIC)
check(
    "the moved centre's id has the setup flow's shape",
    o._uid({CONF_LATITUDE: 59.5, CONF_LONGITUDE: 24.75}),
    "digitraffic:59.5000:24.7500",
)
other = types.SimpleNamespace(entry_id="other", unique_id="digitraffic:59.5000:24.7500")
o = make_opts(SOURCE_DIGITRAFFIC, [other])
check(
    "another entry of the same source already there -> taken",
    o._uid_taken({CONF_LATITUDE: 59.5, CONF_LONGITUDE: 24.75}),
    True,
)
o = make_opts(SOURCE_OPENWATERS, [other])
check(
    "the same centre on ANOTHER source is free",
    o._uid_taken({CONF_LATITUDE: 59.5, CONF_LONGITUDE: 24.75}),
    False,
)
me = types.SimpleNamespace(entry_id="me", unique_id="digitraffic:59.5000:24.7500")
o = make_opts(SOURCE_DIGITRAFFIC)
o.hass.config_entries.async_entries = lambda domain: [me]
check(
    "the entry's own id never blocks it",
    o._uid_taken({CONF_LATITUDE: 59.5, CONF_LONGITUDE: 24.75}),
    False,
)

print("\n=== your own receiver's UDP port (backlog 344) ===")
import asyncio  # noqa: E402
import socket  # noqa: E402
from live_track_ships.config_flow import udp_port_error  # noqa: E402
from live_track_ships.const_flow import (  # noqa: E402
    CONF_UDP_PORT,
    DEFAULT_UDP_PORT,
    SOURCE_LOCAL,
)


def port_hass(entries):
    async def run(fn, *a):
        return fn(*a)

    return types.SimpleNamespace(
        async_add_executor_job=run,
        config_entries=types.SimpleNamespace(
            async_entries=lambda domain: entries,
            async_get_entry=lambda eid: next(
                (e for e in entries if e.entry_id == eid), None
            ),
        ),
    )


def local(eid, port=None, source=SOURCE_LOCAL):
    data = {CONF_SOURCE: source}
    if port is not None:
        data[CONF_UDP_PORT] = port
    return types.SimpleNamespace(entry_id=eid, data=data, options={})


def perr(entries, value, own=None):
    return asyncio.run(udp_port_error(port_hass(entries), value, own))


holder = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
holder.bind(("0.0.0.0", 0))
busy = holder.getsockname()[1]
free_s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
free_s.bind(("0.0.0.0", 0))
free = free_s.getsockname()[1]
free_s.close()
check("a free port -> no error", perr([], free), None)
check("a number box sends a float: accepted", perr([], float(free)), None)
check("below 1024 -> range", perr([], 514), "udp_port_range")
check("above 65535 -> range", perr([], 70000), "udp_port_range")
check("not a number -> range", perr([], "abc"), "udp_port_range")
check("another program holds it -> busy", perr([], busy), "udp_port_busy")
check(
    "another Ships area listens on it -> taken",
    perr([local("a", free)], free),
    "udp_port_taken",
)
check(
    "an area with no port stored listens on 10110",
    perr([local("a")], DEFAULT_UDP_PORT),
    "udp_port_taken",
)
check(
    "an Open Waters area does not hold a port",
    perr([local("a", free, SOURCE_OPENWATERS)], free),
    None,
)
check(
    "the entry's own port is not busy to itself (its socket is open)",
    perr([local("me", busy)], busy, own="me"),
    None,
)
check(
    "but a different busy port still is",
    perr([local("me", free)], busy, own="me"),
    "udp_port_busy",
)
holder.close()

print(
    "\n=== backlog 371: aisstream is gone from the dialog, Open Waters is the default ==="
)
f = make_flow()
src = [k for k in f._schema(None).schema if str(k) == CONF_SOURCE][0]
check(
    "aisstream is not offered",
    SOURCE_AISSTREAM in f._schema(None).schema[src].container,
    False,
)
check("Open Waters is the default source", src.default(), SOURCE_OPENWATERS)
from live_track_ships.const_flow import MAX_WATCHED  # noqa: E402

check("at most 50 watched vessels: one personal token's list", MAX_WATCHED, 50)

print("\n=== backlog 371: the area cap, shared by the areas on one connection ===")
from live_track_ships import ow_token as OW  # noqa: E402


def ow_entry(eid, lat, lon, radius, token="", disabled=None, source=SOURCE_OPENWATERS):
    return types.SimpleNamespace(
        entry_id=eid,
        disabled_by=disabled,
        options={},
        data={
            CONF_SOURCE: source,
            CONF_LATITUDE: lat,
            CONF_LONGITUDE: lon,
            CONF_RADIUS_KM: radius,
            CONF_OW_TOKEN: token,
        },
    )


def hass_with(entries):
    return types.SimpleNamespace(
        config_entries=types.SimpleNamespace(async_entries=lambda domain: entries)
    )


lake = {
    CONF_SOURCE: SOURCE_OPENWATERS,
    CONF_LATITUDE: 44.99,
    CONF_LONGITUDE: -87.48,
    CONF_RADIUS_KM: 500,
}
area = OW.entry_area(lake)
check(
    "Lake Michigan at 500 km is over the anonymous 100 sq deg and under the personal 400",
    100 < area < 400,
    True,
)
check("alone it fits", OW.area_error(hass_with([]), lake), (None, None))
three = [ow_entry(f"e{i}", 44.99, -87.48 + i, 500) for i in range(3)]
code, ph = OW.area_error(hass_with(three), lake)
check(
    "with three like it on the same connection: area_too_large", code, "area_too_large"
)
check("the error says the limit", ph and ph["limit"], "400")
check(
    "a disabled entry does not count",
    OW.area_error(
        hass_with([ow_entry("d", 44.99, -87.48, 500, disabled="user")] * 3), lake
    ),
    (None, None),
)
check(
    "an entry with its own token is another connection",
    OW.area_error(
        hass_with(
            [
                ow_entry(f"t{i}", 44.99, -87.48, 500, token="ak1.mine.x")
                for i in range(3)
            ]
        ),
        lake,
    ),
    (None, None),
)
check(
    "a Digitraffic entry does not count",
    OW.area_error(
        hass_with(
            [
                ow_entry(f"g{i}", 60.0, 23.0, 500, source=SOURCE_DIGITRAFFIC)
                for i in range(3)
            ]
        ),
        lake,
    ),
    (None, None),
)
check(
    "the entry's own id is left out (options flow)",
    OW.area_error(hass_with([ow_entry("me", 44.99, -87.48, 500)]), lake, "me"),
    (None, None),
)
check(
    "group: own token, else the instance",
    (OW.group_of({CONF_OW_TOKEN: " ak1.x "}), OW.group_of({})),
    ("ak1.x", OW.INSTANCE),
)

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
