"""Sanctioned and shadow-fleet vessels as ENTITIES, against REAL Home Assistant (runs in the HA container, as
test_listed_geo.py does). What it pins down:
  * a sanctioned vessel: its own silhouette in its own type's tone with the RED halo (l=s), its own name and label,
    `operator_short` "Sanctioned" for the hover, the state, sources and page, OpenSanctions in the links beside
    VesselFinder, OpenSanctions' credit first
  * a vessel listed by Ukraine: the YELLOW halo (l=u) and "Listed by Ukraine"
  * matched by MMSI when the vessel sends no IMO; a valid unlisted IMO is not matched by its MMSI
  * an unmarked vessel, a non-vessel and an entity with no list are drawn exactly as before
  * the EnforcementVessels list wins: its look, no halo, no sanctions fields
  * web.py: l=s / l=u only on a marked picture, read back by the view's table; the renderer draws each halo's
    colour, steady (no animation), and nothing for an unknown value
  * the wiring: each entity is given the instance's list; one reader per instance
Run: python test_sanctions_geo.py   (in the container)
"""

import ast
import datetime as dt
import json
import pathlib
import sys
import tempfile

sys.path.insert(
    0, str(pathlib.Path(__file__).resolve().parents[1] / "custom_components")
)

from saw_livetrack import enforcement_vessels as ev  # noqa: E402
from live_track_ships import icons  # noqa: E402
from live_track_ships import sanctions as sanc  # noqa: E402
from live_track_ships import web  # noqa: E402
from live_track_ships.geo_location import ShipEvent  # noqa: E402
from live_track_ships.sources.base import Observation  # noqa: E402

passed = failed = 0
T0 = dt.datetime(2026, 12, 7, 6, 0, 0, tzinfo=dt.timezone.utc)
CREDIT = "Open Waters AIS (https://openwaters.io/ais/)"


def check(label, got, want=True):
    global passed, failed
    ok = got == want
    passed, failed = passed + ok, failed + (not ok)
    print(
        f"  {'ok  ' if ok else 'FAIL'} {label}"
        + ("" if ok else f"   got {got!r} want {want!r}")
    )


lst = sanc.SanctionsList(str(pathlib.Path(tempfile.mkdtemp()) / sanc.CACHE_NAME))
lst.vessels = {
    "9074729": sanc.Vessel(
        "9074729",
        sanc.SANCTIONED,
        "SANCTA",
        "https://www.opensanctions.org/entities/ofac-1",
        ("gb_fcdo_sanctions", "us_ofac_sdn"),
    ),
    "9279719": sanc.Vessel(
        "9279719",
        sanc.LISTED_UA,
        "SUNRISE",
        "https://www.opensanctions.org/entities/imo-vsl-9279719",
        ("ua_war_sanctions",),
    ),
}
lst.mmsis = {"273111111": "9074729"}


def obs(mmsi, imo=None, name="SANCTA", ship_type=80, raw="PositionReport"):
    return Observation(
        identity=mmsi,
        source="live_track_ships",
        observed_at=T0,
        latitude=44.6,
        longitude=34.7,
        course_deg=90.0,
        heading_deg=91,
        speed_kmh=20.0,
        name=name,
        ship_type=ship_type,
        imo=imo,
        length_m=240.0,
        raw_message_type=raw,
    )


print("=== a sanctioned vessel ===")
plain = ShipEvent(obs("273000001", "9074729"), 3.2, CREDIT)
e = ShipEvent(obs("273000001", "9074729"), 3.2, CREDIT, None, lst)
a = e.extra_state_attributes
check(
    "label and friendly name stay the ship's own",
    (a["marker_label"], e.name),
    ("SANCTA", "SANCTA"),
)
check("`name` the ship's name (D4b rule 14)", a["name"], "SANCTA")
check("hover's second part", a["operator_short"], "Sanctioned")
check(
    "state, sources, page",
    (a["sanction_status"], a["sanction_sources"], a["sanction_url"]),
    (
        "sanctioned",
        ["gb_fcdo_sanctions", "us_ofac_sdn"],
        "https://www.opensanctions.org/entities/ofac-1",
    ),
)
check("the red halo on the picture", "l=s" in e.entity_picture)
check(
    "same picture as unmarked but for the halo",
    e.entity_picture.replace("&l=s", ""),
    plain.entity_picture,
)
check("its own type's tone kept (no list tone)", "t=mil" in e.entity_picture, False)
check(
    "OpenSanctions beside VesselFinder",
    [x["label"] for x in a["marker_links"]],
    ["VesselFinder", "OpenSanctions"],
)
check("OpenSanctions' credit first", e.attribution, sanc.ATTRIBUTION + "; " + CREDIT)
check(
    "identity and id unchanged",
    (a["identity"], e.suggested_object_id),
    ("273000001", "vessel_273000001"),
)

print("\n=== listed by Ukraine ===")
u = ShipEvent(obs("304201000", "9279719", "SUNRISE"), 1.0, CREDIT, None, lst)
ua = u.extra_state_attributes
check(
    "the yellow halo",
    ("l=u" in u.entity_picture, "l=s" in u.entity_picture),
    (True, False),
)
check("hover reads Listed by Ukraine", ua["operator_short"], "Listed by Ukraine")
check("state", ua["sanction_status"], "listed_by_ukraine")

print("\n=== the keys ===")
check(
    "by MMSI when the vessel sends no IMO",
    ShipEvent(obs("273111111"), 1.0, CREDIT, None, lst).extra_state_attributes.get(
        "sanction_status"
    ),
    "sanctioned",
)
check(
    "a valid IMO not listed: its MMSI is not used",
    "sanction_status"
    in ShipEvent(
        obs("273111111", "9133848"), 1.0, CREDIT, None, lst
    ).extra_state_attributes,
    False,
)
moved = ShipEvent(obs("273111111"), 1.0, CREDIT, None, lst)
moved.update_from(obs("273111111", "9133848"), 1.0)
check(
    "static data arriving later re-judges the vessel",
    ("l=s" in moved.entity_picture, "sanction_status" in moved.extra_state_attributes),
    (False, False),
)

print("\n=== everything else is drawn as before ===")
aton = obs("993661234", "9074729", "LIGHT 1", None)
check(
    "the non-vessel case is one (an aid to navigation by its 99 MMSI)",
    aton.kind != "vessel",
)
for label, o in (
    ("an unmarked vessel", obs("211000000", "9133848", "PLAIN", 70)),
    ("a marked IMO on a non-vessel", aton),
):
    p0, p1 = ShipEvent(o, 1.0, CREDIT), ShipEvent(o, 1.0, CREDIT, None, lst)
    check(
        f"{label}: same attributes",
        p1.extra_state_attributes,
        p0.extra_state_attributes,
    )
    check(
        f"{label}: same picture and credit",
        (p1.entity_picture, p1.attribution),
        (p0.entity_picture, CREDIT),
    )
check(
    "no list, nothing marked",
    ShipEvent(obs("273000001", "9074729"), 1.0, CREDIT)._sanctioned,
    None,
)

print("\n=== the EnforcementVessels list wins ===")
DOC = {
    "name": "EnforcementVessels",
    "schema": 1,
    "built": "b",
    "license": "ODbL-1.0",
    "theatres": [],
    "entries": [{"id": "uscg-wpc", "short": "USCG"}],
    "vessels": [
        {
            "mmsi": "338926432",
            "name": "USCGC Benjamin Bottoms (WPC 1132)",
            "agency": "US Coast Guard",
            "entry": "uscg-wpc",
            "status": "sourced",
        }
    ],
}
reader = ev.VesselList(str(pathlib.Path(tempfile.mkdtemp()) / ev.CACHE_NAME))
reader._install(json.dumps(DOC).encode())
both = ShipEvent(obs("338926432", "9074729", "CG", 35), 1.0, CREDIT, reader, lst)
ba = both.extra_state_attributes
check(
    "the list's look and label",
    ("l=g" in both.entity_picture, ba["marker_label"]),
    (True, "USCG"),
)
check(
    "no halo, no sanctions fields",
    ("l=s" in both.entity_picture, "sanction_status" in ba),
    (False, False),
)
check("the list's agency on the hover", ba["operator_short"], "USCG")

print("\n=== web.py and the renderer ===")
check(
    "l=s, l=u, l=g, nothing",
    [
        web.picture_url("tanker", 90, lights=x).split("?")[1].split("&")[-1]
        for x in (icons.LIGHTS_SANCTIONED, icons.LIGHTS_UA, icons.LIGHTS_GLOW, None)
    ],
    ["l=s", "l=u", "l=g", "v=" + web.ARTWORK_VERSION],
)
check(
    "the view's table reads them back",
    [web._LIGHTS_FROM.get(c) for c in ("s", "u", "g", "x", None)],
    [icons.LIGHTS_SANCTIONED, icons.LIGHTS_UA, icons.LIGHTS_GLOW, None, None],
)
p = icons.icon_path("tanker")
red = icons.render(
    p, "tanker", 90, 64, "default", 0.9, badge=False, lights=icons.LIGHTS_SANCTIONED
)
yel = icons.render(
    p, "tanker", 90, 64, "default", 0.9, badge=False, lights=icons.LIGHTS_UA
)
none = icons.render(p, "tanker", 90, 64, "default", 0.9, badge=False)
odd = icons.render(p, "tanker", 90, 64, "default", 0.9, badge=False, lights="nonsense")
check(
    "red halo drawn in its colour",
    icons.HALOS[icons.LIGHTS_SANCTIONED] in red and 'id="hs"' in red,
)
check(
    "yellow halo drawn in its colour",
    icons.HALOS[icons.LIGHTS_UA] in yel and 'id="hs"' in yel,
)
check("steady: no animation", ("<animate" in red, "<animate" in yel), (False, False))
check(
    "no halo unasked, or for an unknown value", ('id="hs"' in none, odd), (False, none)
)
check(
    "a badge form ignores the halo",
    'id="hs"'
    in icons.render(p, "tanker", 90, 64, badge=True, lights=icons.LIGHTS_SANCTIONED),
    False,
)

print("\n=== the wiring ===")
root = (
    pathlib.Path(__file__).resolve().parents[1] / "custom_components/live_track_ships"
)
init = ast.unparse(ast.parse((root / "__init__.py").read_text(encoding="utf-8")))
check(
    "one reader per instance, cached SAW-neutral",
    "_sanctions.shared_list(hass.data, hass.config.path('.storage', _sanctions.CACHE_NAME))"
    in init,
)
check("the cache is read once, by the first entry", "if first_sanc:" in init)
check(
    "asked on the hourly tick",
    "async_track_time_interval(hass, _check_sanctions, LIST_TICK)" in init,
)

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
