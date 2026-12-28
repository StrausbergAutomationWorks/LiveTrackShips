"""Constants for the config flow and setup wiring."""

DOMAIN = "live_track_ships"
# ⚠ geo_location is the map surface; sensor carries the count the dashboard's
# control card needs. A geo_location integration cannot be counted by a
# template, because its entities are transient and unnamed in advance.
PLATFORMS = ["geo_location", "sensor"]

CONF_SOURCE = "source"
# ! aisstream.io's key (gone with aisstream, backlog 371). Kept as a name only: async_migrate_entry drops it.
CONF_API_KEY = "api_key"
# Open Waters AIS (backlog 371): the user's own token (optional), and the personal token made once for this Home
# Assistant with the key it was made for (ow_token.py). The two made values live in entry.data, never in options.
CONF_OW_TOKEN = "openwaters_token"
CONF_OW_MINTED = "openwaters_minted_token"
CONF_OW_SEED = "openwaters_key_seed"
CONF_LATITUDE = "latitude"
CONF_LONGITUDE = "longitude"
# The setup dialog's map marker (centre.py). Never stored: the entry keeps
# CONF_LATITUDE and CONF_LONGITUDE, as it always has.
CONF_LOCATION = "location"
CONF_RADIUS_KM = "radius_km"
CONF_MAX_VESSELS = "max_vessels"
# ⚠ BarentsWatch is the only source needing TWO credentials - OAuth2
# client_credentials. The client_id has the shape <email>:<clientname>
# and must be stored EXACTLY as issued; URL-encoding happens at request
# time, and pre-encoding it fails with an opaque `invalid_client`.
CONF_CLIENT_ID = "client_id"
CONF_CLIENT_SECRET = "client_secret"

# ⚠ TWO KINDS OF ENTRY (backlog 343, Lee 2026-11-15 22:0x). An AREA (every
# vessel inside a circle; every entry made before 343, which stores no kind)
# and WATCHED VESSELS (a list of MMSIs followed anywhere, on aisstream's
# VESSELS connection; at most one such entry, unique_id "watch").
CONF_KIND = "kind"
KIND_AREA = "area"
KIND_WATCH = "watch"
# The watch entry's list, stored as [{"mmsi": "123456789", "label": "..."}];
# the dialog shows and takes it as text, one vessel per line (watch.py).
CONF_VESSELS = "vessels"
# The setup dialog's known stretch of water (waters.py). Never stored.
CONF_WATER = "water"
WATCH_UNIQUE_ID = "watch"
# How many one entry may follow. aisstream takes at most 200 MMSIs per
# subscription, and the VESSELS connection is shared with Live Track SALT's
# EnforcementVessels list on the same key (saw_livetrack.aisstream MAX_MMSIS).
# ! 50: what Open Waters follows on one personal token (server/tiers.go, 2026-12-06). It was 100 on aisstream.
MAX_WATCHED = 50


def kind_of(cfg) -> str:
    """An entry's kind; one that stores none is an area (every entry before 343)."""
    return cfg.get(CONF_KIND) or KIND_AREA


# ⚠ NO ICON OPTIONS (Lee, 2026-09-25). card_rotation and silhouette_only were
# per-entry options, both default OFF, so an entry created without them drew
# every vessel pre-rotated on a dark disc. Deleted: every entry draws the same
# icon - UNROTATED, no disc, the card turns it by icon_rotation_deg (never both,
# or the rotation doubles: 06_MAP_CONTRACT.md D4). Strangers get LiveTrackMapCard
# too, so there is no "card that cannot rotate" to serve.

# ! aisstream.io ended (backlog 371): it takes no new keys and stops on 31 December 2026. The name stays so an old
# entry can be recognised and moved to Open Waters (__init__.async_migrate_entry); it is no longer offered.
SOURCE_AISSTREAM = "aisstream"
SOURCE_OPENWATERS = "openwaters"
SOURCE_DIGITRAFFIC = "digitraffic"
SOURCE_BARENTSWATCH = "barentswatch"
# ⚠ YOUR OWN RECEIVER (backlog 344, Lee 2026-11-15): NMEA sentences over UDP to
# a port on Home Assistant, decoded by pyais (sources/nmea.py). No account; the
# area's circle still applies, and the entry gets a station sensor.
SOURCE_LOCAL = "local"
CONF_UDP_PORT = "udp_port"
DEFAULT_UDP_PORT = 10110
# Pass what the receiver hears on to Open Waters AIS (forward.py). The setup asks and takes no default:
# what is shared becomes public domain and cannot be taken back.
CONF_SHARE = "share_open_waters"
# The dialog's two answers; the entry stores True or False.
SHARE_YES = "yes"
SHARE_NO = "no"
OPENWATERS_CONTRIBUTE_URL = "https://openwaters.io/ais/contribute/"
OPENWATERS_SIGNALK_URL = "https://openwaters.io/ais/signalk/"
OPENWATERS_AGREEMENT_URL = "https://openwaters.io/ais/contributor-agreement/"
# Unprivileged ports only: below 1024 belongs to the system's own services.
MIN_UDP_PORT = 1024
MAX_UDP_PORT = 65535

# ⚠ aisstream is the ONLY free, live, GLOBAL source that needs no receiver.
# Digitraffic is open and needs no credentials but covers Finnish and Baltic
# waters only. AISHub requires contributing your own receiver feed. Kystverket
# is unreachable without a registration form and was measured DEAD from here -
# all ports timed out. There is NO free live public AIS feed for US waters.
# See Live Track Ships SSOT section 15.
# ⚠ ATTRIBUTION, one line per source (Lee 2026-09-26: "Add attribution to what
# Ships emits"). Set as `attribution` on every vessel entity and on each entry's
# count sensor; Home Assistant shows it in the entity's details. Each line is
# the source's OWN requested credit, not our summary of its terms
# (05_SHARED_LESSONS.md B9 - link, never restate; the README links the terms).
#   Digitraffic: CC BY 4.0. Fintraffic asks for "Source: Fintraffic /
#     digitraffic.fi, license CC 4.0 BY", a link to the licence and to the
#     original, and a notice when the material was changed.
#   BarentsWatch: NLOD unless its API documentation says otherwise; NLOD's
#     default credit names the licensor and asks that changes be indicated.
#   aisstream.io publishes no terms (Ships SSOT item 250); credited anyway.
# We change what we receive (units converted, only vessels inside the circle,
# types labelled), so the two licensed lines say so.
_CHANGED = "Changed by Live Track Ships: units converted, limited to your circle."
ATTRIBUTION = {
    # Each Open Waters record carries its own credit line, which the vessel shows (geo_location.ShipEvent); this
    # is the entry's, for anything without one.
    SOURCE_OPENWATERS: "Open Waters AIS (https://openwaters.io/ais/)",
    SOURCE_AISSTREAM: "Data: aisstream.io (https://aisstream.io)",
    SOURCE_DIGITRAFFIC: (
        "Source: Fintraffic / digitraffic.fi "
        "(https://www.digitraffic.fi/en/marine-traffic/), license CC 4.0 BY "
        "(https://creativecommons.org/licenses/by/4.0/). " + _CHANGED
    ),
    SOURCE_BARENTSWATCH: (
        "Contains data under the Norwegian licence for Open Government data "
        "(NLOD) (https://data.norge.no/nlod/en/2.0) distributed by BarentsWatch "
        "(https://www.barentswatch.no). " + _CHANGED
    ),
    # Nobody else's data: what the user's own receiver heard.
    SOURCE_LOCAL: "Data: your own AIS receiver",
}


def attribution_for(source) -> str | None:
    """The credit line for an entry's source. An entry with no stored source
    was aisstream, and is Open Waters since the migration (backlog 371); an
    unknown source gets none."""
    return ATTRIBUTION.get(source or SOURCE_OPENWATERS)


SOURCES = {
    SOURCE_OPENWATERS: "Open Waters AIS — worldwide, no account",
    SOURCE_DIGITRAFFIC: "Fintraffic Digitraffic — Finnish and Baltic waters, no key",
    SOURCE_BARENTSWATCH: "BarentsWatch AIS Live — Norwegian waters, "
    "free client registration required",
    SOURCE_LOCAL: "Your own AIS receiver — NMEA over UDP, no account",
}

# ⚠⚠ THIS IS A SAFETY CEILING, NOT A DISPLAY LIMIT. Revised 2026-09-08.
#
# It was 50, then 100, both chosen to keep a map readable. That reasoning is
# GONE: ha-map-card renders 154 markers comfortably and `cluster_markers` is a
# RUNTIME TOGGLE the user controls, so nothing about the display needs a cap.
#
# What still needs one is the Home Assistant state machine and the recorder.
# ⚠ MAX_RADIUS_KM is 500, and a 500 km circle at the measured Solent density
# of 43.4 vessels per 1000 km2 holds roughly 34,000 vessels. That is not a map
# problem; it is an instance-destroying problem.
#
# So the default is high enough to be invisible on ordinary water - the peak
# measured over five days on the Chicagoland rectangle was 106 - and the
# ceiling exists only to stop a pathological radius over a busy sea.
#
# ⚠ When it DOES bite, say so. A quietly clipped list looks exactly like
# missing coverage.
DEFAULT_MAX_VESSELS = 1000

# ⛔ THE PER-ENTRY CAP ABOVE DOES NOT BOUND THE INSTANCE (SSOT item 246).
# 2026-09-23: four entries, ~1,830 Ships entities rebuilding at once, two
# watchdog restarts of Home Assistant. This ceiling applies across ALL entries.
# ⚠ HOW IT IS SHARED changed 2026-09-24 (SSOT item 253, Lee): no longer
# first-come. quota.allocate() gives each loaded entry an equal share, passing
# what a quiet entry leaves to the others, and an entry over its share drops its
# FARTHEST vessels. Measured the same day with three entries at the ceiling:
# Digitraffic Finland gave back 857 -> 852 and Chicagoland rose 8 -> 13.
#
# ✅ MEASURED SAFE, KEPT (Lee, 2026-09-23). After the throttle fix below, all
# four entries ran at this ceiling with /api/ at 0.00-0.04 s, including through
# a full restart. That shows 1,500 is safe on the development VM (4 GB). It does
# NOT show that anything higher is, and it is not a limit found by pushing
# until something broke. Raise it only on a new measurement, re-run the same
# way (SSOT item 246).
# ✅ RAISED TO 2,500 ON 2026-09-26 (Lee; SSOT item 264), MEASURED on the
# development VM (3 vCPU, 4 GB): five entries wanted about 2,235 and Denmark
# showed its nearest ~455 of 1,600, its outer ring flickering. At 2,500, steady
# at 2,440 Ships entities: /api/ 0.02 s median, 0.04 s max; HA CPU median 15%
# (10% at 1,500); 1.04 GiB. A full restart spikes /api/ to 7.5 s in its first
# minute, and so does a control restart at ~1,450 (6.5 s): HA's own startup,
# not this ceiling. ⚠ ONE MACHINE. What a Pi or an HA Green tolerates is NOT
# measured, and this constant ships to every user.
INSTANCE_MAX_VESSELS = 2500
# ⚠ THE USER'S SLIDER (Lee, 2026-09-26, item 264): 2,500 ships to everyone, and
# anyone on smaller hardware LOWERS it from any entry's settings. With several
# entries the LOWEST setting on an enabled entry applies: a reduce-only control
# that no other entry can override upward, with nothing copied between entries.
# Read on every pass (__init__.instance_ceiling), never above the constant.
CONF_INSTANCE_MAX = "instance_max_vessels"
MIN_INSTANCE_MAX_VESSELS = 100
INSTANCE_MAX_STEP = 100

# ⛔ ONE PASS PER WINDOW, PER ENTRY (SSOT item 246, Lee 2026-09-23).
# Every message used to rebuild the published set and write state for every
# vessel the entry showed. At 1,500 vessels, with aisstream over Danish water,
# that stalled Home Assistant at a FLAT entity count. Now the first change
# after a pass schedules ONE pass this many seconds later; everything arriving
# in between folds into it. Nothing arrives, nothing runs.
# ⚠ A WINDOW, NOT A CLOCK, and the delay is FIXED from the first arrival - so a
# Digitraffic poll (~1,000 fixes at once) always lands in a single pass.
NOTIFY_WINDOW_S = 5.0
