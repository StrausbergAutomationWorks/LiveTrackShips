"""Codes 38 and 39 (reserved in ITU; trawler and patrol vessel in the USCG guide only) say nothing unless a US federal
MMSI sends them (2026-12-27): every civilian vessel seen sending 39 had been drawn as military. The rule itself, then
the marker and the event a user gets. Run: python test_type_meaning.py"""

import datetime as dt
import pathlib
import sys

sys.path.insert(
    0, str(pathlib.Path(__file__).resolve().parents[1] / "custom_components")
)

from live_track_ships.events import vessel_data  # noqa: E402
from live_track_ships.geo_location import ShipEvent  # noqa: E402
from live_track_ships.ship_types import (  # noqa: E402
    is_us_federal,
    label_for,
    meaning,
)
from live_track_ships.sources.base import Observation  # noqa: E402

passed = failed = 0
T0 = dt.datetime(2026, 12, 27, 21, 0, 0, tzinfo=dt.timezone.utc)


def check(label, got, want=True):
    global passed, failed
    ok = got == want
    passed, failed = passed + ok, failed + (not ok)
    print(
        f"  {'ok  ' if ok else 'FAIL'} {label}"
        + ("" if ok else f"   got {got!r} want {want!r}")
    )


print("=== the rule ===")
for mmsi, want in (
    ("366949999", False),
    ("366950000", True),
    ("366999999", True),
    ("367000000", False),
    ("338926458", True),  # a Coast Guard cutter
    ("338227315", False),  # a private US boat
    ("368186340", False),
    ("319145400", False),
    (None, False),
    ("", False),
):
    check(f"federal {mmsi!r}", is_us_federal(mmsi), want)
for code in (38, 39, "39"):
    check(f"{code!r} from a civilian says nothing", meaning(code, "319000001"), None)
    check(f"{code!r} from a federal MMSI stands", meaning(code, "366999708"), int(code))
for code in range(1, 100):
    if code not in (38, 39) and label_for(code) is not None:
        if meaning(code, "319000001", "M/Y SOMETHING") != code:
            check(f"{code} is left alone", False)
check("every other labelled code is left alone, M/Y or not", True)
for code in (0, None, 8, 39, "x"):
    check(f"M/Y with {code!r}", meaning(code, "319000001", " m/y Freedom"), 37)
    check(f"no M/Y with {code!r}", meaning(code, "319000001", "FREEDOM"), None)
check("MY without the slash is not taken", meaning(39, "319000001", "MY GIRL"), None)
check("VIKING", meaning(39, "273350380", "VIKING"), 52)
check("ROCK BOAT V", meaning(39, "368186340", "ROCK BOAT V"), 37)
check("a corrected transmitter wins", meaning(70, "273350380", "VIKING"), 70)


def ship(mmsi, name, code, length=None):
    return Observation(
        identity=mmsi,
        source="live_track_ships",
        observed_at=T0,
        latitude=41.9,
        longitude=-87.6,
        course_deg=90.0,
        heading_deg=91,
        speed_kmh=0.0,
        name=name,
        ship_type=code,
        length_m=length,
        raw_message_type="PositionReport",
    )


print("\n=== the marker and the event ===")
OLIVE = "t=military"
for mmsi, name, code, length, icon, label, group, olive in (
    ("319145400", "M/Y FREEDOM", 39, 42.0, "pleasure", "Pleasure craft", "pleasure", 0),
    ("368186340", "ROCK BOAT V", 39, 12.0, "pleasure", "Pleasure craft", "pleasure", 0),
    ("273350380", "VIKING", 39, 31.0, "tug", "Tug", "service", 0),
    ("319000001", "NOBODY KNOWS", 39, 30.0, "generic", None, "type_unknown", 0),
    ("538071499", "SAINT V", 38, None, "generic", None, "type_unknown", 0),
    ("366999001", "FEDERAL", 39, 30.0, "military", "Patrol vessel", "government", 1),
    (
        "366991413",
        "USNS CODY",
        35,
        103.0,
        "military",
        "Military operations",
        "government",
        1,
    ),
    (
        "366999708",
        "CGC SEA HORSE",
        55,
        26.0,
        "police",
        "Law enforcement",
        "government",
        0,
    ),
    (
        "273350999",
        "A WARSHIP",
        35,
        90.0,
        "military",
        "Military operations",
        "government",
        1,
    ),
):
    o = ship(mmsi, name, code, length)
    e = ShipEvent(o, 1.0, "x")
    a = e.extra_state_attributes
    check(
        f"{name}: icon, label, group, olive",
        (
            a.get("icon_category"),
            a.get("ship_type_label"),
            a.get("marker_group"),
            OLIVE in e.entity_picture,
        ),
        (icon, label, group, bool(olive)),
    )
    check(f"{name}: ship_type stays what was sent", a["ship_type"], code)
    check(
        f"{name}: the event says the same",
        vessel_data(o, None, 41.0, -87.0).get("ship_type_label"),
        label,
    )
check(
    "with no name, the label is not 'Patrol vessel'",
    ShipEvent(ship("319000001", None, 39), 1.0, "x").marker_label,
    "?",
)

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
