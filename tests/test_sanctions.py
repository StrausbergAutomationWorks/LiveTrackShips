"""sanctions.py, the OpenSanctions vessel list, WITHOUT Home Assistant. What it pins down:
  * the two states: a `sanction` topic on any row of a ship -> sanctioned (its sanctions datasets as sources); a
    `mare.shadow` topic on a `ua_war_sanctions` row and no sanction -> listed by Ukraine; `mare.shadow` from any
    other dataset, a detention, a registry warning -> nothing
  * rows grouped by IMO (one ship, several entities); an invalid IMO ignored
  * lookup: by IMO; by MMSI ONLY when the vessel sends no valid IMO; an MMSI given to two ships is dropped, even when
    the second ship is not drawn
  * the cache: written beside and swapped in, read back equal; a wrong schema is no cache
  * refresh: the index's version decides; "unchanged" downloads no CSV; weekly by the cache's own clock; a failure
    keeps the list and waits 6 h; the attributes, link and credit a marked vessel publishes
Run: python test_sanctions.py
"""

import asyncio
import json
import pathlib
import sys
import tempfile

sys.path.insert(
    0,
    str(
        pathlib.Path(__file__).resolve().parents[1]
        / "custom_components"
        / "live_track_ships"
    ),
)
import sanctions as s  # noqa: E402  (no Home Assistant import, so loaded alone)

passed = failed = 0


def check(label, got, want=True):
    global passed, failed
    ok = got == want
    passed, failed = passed + ok, failed + (not ok)
    print(
        f"  {'ok  ' if ok else 'FAIL'} {label}"
        + ("" if ok else f"   got {got!r} want {want!r}")
    )


HEAD = '"type","caption","imo","risk","countries","flag","mmsi","id","url","datasets","aliases"\n'


def row(caption, imo, risk, mmsi, ident, datasets, typ="VESSEL"):
    return (
        f'"{typ}","{caption}","{imo}","{risk}","","","{mmsi}","{ident}",'
        f'"https://www.opensanctions.org/entities/{ident}","{datasets}",""\n'
    )


# Real IMO numbers with valid check digits: 9279719 (SUNRISE, listed by Ukraine on 2026-12-07), 9074729, 9256078,
# 9133848, 9196656.
CSV = HEAD + "".join(
    [
        row(
            "SANCTA",
            "IMO9074729",
            "sanction",
            "273111111",
            "ofac-1",
            "us_ofac_sdn;us_trade_csl",
        ),
        row(
            "SANCTA",
            "IMO9074729",
            "mare.detained;reg.warn",
            "",
            "psc-1",
            "tokyo_mou_detention",
        ),
        row("SANCTA", "IMO9074729", "sanction", "", "uk-1", "gb_fcdo_sanctions"),
        row(
            "SUNRISE",
            "IMO9279719",
            "mare.shadow",
            "304201000",
            "imo-vsl-9279719",
            "ua_war_sanctions",
        ),
        row(
            "SHADOW ELSEWHERE",
            "IMO9256078",
            "mare.shadow",
            "",
            "x-1",
            "some_other_list",
        ),
        row(
            "DETAINED ONLY",
            "IMO9133848",
            "mare.detained",
            "273111111",
            "psc-2",
            "abuja_mou_detention",
        ),
        row(
            "BOTH TAGS",
            "IMO9196656",
            "sanction",
            "636000001",
            "eu-1",
            "eu_journal_sanctions",
        ),
        row("BOTH TAGS", "IMO9196656", "mare.shadow", "", "ua-2", "ua_war_sanctions"),
        row(
            "SANCTA",
            "IMO9074729",
            "mare.detained",
            "511000001",
            "psc-3",
            "tokyo_mou_detention",
        ),
        row(
            "BOTH TAGS",
            "IMO9196656",
            "mare.detained",
            "511000001",
            "psc-4",
            "tokyo_mou_detention",
        ),
        row("BAD IMO", "IMO1234560", "sanction", "999999999", "bad-1", "us_ofac_sdn"),
        row("A PERSON", "", "sanction", "", "p-1", "us_ofac_sdn", typ="PERSON"),
    ]
)

print("=== parse: the two states ===")
v, m = s.parse(CSV)
check("three ships drawn", sorted(v), ["9074729", "9196656", "9279719"])
check(
    "sanctioned, its sanctions datasets as sources",
    (v["9074729"].status, v["9074729"].sources),
    (s.SANCTIONED, ("gb_fcdo_sanctions", "us_ofac_sdn", "us_trade_csl")),
)
check(
    "listed by Ukraine",
    (v["9279719"].status, v["9279719"].sources),
    (s.LISTED_UA, ("ua_war_sanctions",)),
)
check("sanctioned wins over the Ukrainian tag", v["9196656"].status, s.SANCTIONED)
check("a shadow tag from another dataset is not drawn", "9256078" in v, False)
check("a detention alone is not drawn", "9133848" in v, False)
check("a bad check digit is no ship", "1234560" in v, False)
check(
    "name and OpenSanctions page",
    (v["9279719"].name, v["9279719"].url),
    ("SUNRISE", "https://www.opensanctions.org/entities/imo-vsl-9279719"),
)
check(
    "an MMSI given to two ships is dropped, though the second is not drawn",
    "273111111" in m,
    False,
)
check("an MMSI given to two DRAWN ships is dropped", "511000001" in m, False)
check(
    "an unambiguous MMSI maps to its IMO",
    (m.get("304201000"), m.get("636000001")),
    ("9279719", "9196656"),
)
try:
    s.parse("a,b\n1,2\n")
    check("a file of another shape raises", False)
except ValueError:
    check("a file of another shape raises", True)

print("\n=== lookup: IMO first, MMSI only without an IMO ===")
d = pathlib.Path(tempfile.mkdtemp())
lst = s.SanctionsList(str(d / s.CACHE_NAME))
lst.vessels, lst.mmsis = v, m
check("by IMO", lst.lookup("9279719", None).status, s.LISTED_UA)
check("by IMO written IMO9279719", lst.lookup("IMO9279719", None) is not None)
check("by MMSI when there is no IMO", lst.lookup(None, "304201000").imo, "9279719")
check(
    "by MMSI when the IMO is not a valid number",
    lst.lookup("1234567X", "304201000").imo,
    "9279719",
)
check(
    "a valid IMO that is not listed wins over a listed MMSI",
    lst.lookup("9133848", "304201000"),
    None,
)
check("0000000 is no IMO", lst.lookup("0000000", "304201000").imo, "9279719")
check("nothing for an unknown vessel", lst.lookup(None, "211000000"), None)
check("an ambiguous MMSI marks nothing", lst.lookup(None, "273111111"), None)

print("\n=== the cache ===")
p = str(d / "c.sqlite")
s._write_db(
    p, v, m, {"schema": s.SCHEMA, "version": "v1", "checked_at": 1000.0, "source": "x"}
)
back = s.SanctionsList(p)
check("reload installs a copy", back.load_cache())
check(
    "read back equal",
    (back.vessels, back.mmsis, back.version, back.checked_at),
    (v, m, "v1", 1000.0),
)
check("no temporary file left", pathlib.Path(p + ".new").exists(), False)
s._write_db(p, v, m, {"schema": "0", "version": "v1", "checked_at": 1000.0})
check("a cache of another schema is no cache", s.SanctionsList(p).load_cache(), False)
check(
    "no file is no cache", s.SanctionsList(str(d / "none.sqlite")).load_cache(), False
)


print("\n=== refresh: the index decides, weekly, failures keep the list ===")


class Resp:
    def __init__(self, status, body):
        self.status, self._body, self.content_length = status, body, len(body)

    async def read(self):
        return self._body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class Session:
    def __init__(self, routes):
        self.routes, self.asked = routes, []

    def get(self, url):
        self.asked.append(url)
        status, body = self.routes.get(url, (404, b""))
        return Resp(status, body)


CSV_URL = "https://data.opensanctions.org/artifacts/maritime/v2/maritime.csv"


def index(version):
    return json.dumps(
        {"version": version, "resources": [{"name": "maritime.csv", "url": CSV_URL}]}
    ).encode()


async def run_sync(f, *a):
    return f(*a)


now = [1_000_000.0]
cp = str(d / "r.sqlite")
r = s.SanctionsList(cp, clock=lambda: now[0])
check("an empty list is due", r.due())
ses = Session({s.INDEX_URL: (200, index("v1")), CSV_URL: (200, CSV.encode("utf-8"))})
check("first check downloads", asyncio.run(r.refresh(ses, run_sync)), "updated")
check("the index's CSV address is used", ses.asked, [s.INDEX_URL, CSV_URL])
check(
    "installed and cached",
    (len(r.vessels), r.version, pathlib.Path(cp).exists()),
    (3, "v1", True),
)
fresh = s.SanctionsList(cp, clock=lambda: now[0])
fresh.load_cache()
check(
    "a download writes its own time into the cache",
    (fresh.checked_at, fresh.due()),
    (now[0], False),
)
check(
    "not due within the week",
    (r.due(), asyncio.run(r.refresh(ses, run_sync))),
    (False, "fresh"),
)
now[0] += s.REFRESH_S
ses.asked.clear()
check(
    "a week on, the same version: unchanged",
    asyncio.run(r.refresh(ses, run_sync)),
    "unchanged",
)
check("unchanged asks the index only", ses.asked, [s.INDEX_URL])
r2 = s.SanctionsList(cp, clock=lambda: now[0])
r2.load_cache()
check(
    "after a restart the week counts from the cache",
    (r2.checked_at, r2.due()),
    (now[0], False),
)
now[0] += s.REFRESH_S
ses.routes[s.INDEX_URL] = (200, index("v2"))
ses.routes[CSV_URL] = (500, b"")
check("a failed download", asyncio.run(r.refresh(ses, run_sync)), "failed: HTTP 500")
check("keeps the list and its version", (len(r.vessels), r.version), (3, "v1"))
check("and waits 6 h", r.due(), False)
now[0] += s.RETRY_S
ses.routes[CSV_URL] = (200, b"not,a,csv\n")
check(
    "a file of another shape fails",
    asyncio.run(r.refresh(ses, run_sync)).startswith("failed: bad file"),
    True,
)
now[0] += s.RETRY_S
ses.routes[CSV_URL] = (200, HEAD.encode())
check(
    "a file with no drawn ship fails",
    asyncio.run(r.refresh(ses, run_sync)),
    "failed: no sanctioned vessels in the file",
)
now[0] += s.RETRY_S
ses.routes[s.INDEX_URL] = (200, b"{}")
check(
    "an index with no version fails",
    asyncio.run(r.refresh(ses, run_sync)),
    "failed: index names no version",
)
now[0] += s.RETRY_S
ses.routes[s.INDEX_URL] = (200, index("v2"))
ses.routes[CSV_URL] = (200, CSV.encode("utf-8"))
check(
    "then a new version is installed",
    (asyncio.run(r.refresh(ses, run_sync)), r.version),
    ("updated", "v2"),
)
check("summary", r.summary, "2 sanctioned, 1 listed by Ukraine, version v2")
r3 = s.SanctionsList(str(d / "fb.sqlite"), clock=lambda: now[0])
ses3 = Session(
    {
        s.INDEX_URL: (200, json.dumps({"version": "v9"}).encode()),
        s.CSV_FALLBACK: (200, CSV.encode("utf-8")),
    }
)
check(
    "an index naming no CSV: the latest address",
    (asyncio.run(r3.refresh(ses3, run_sync)), ses3.asked[-1]),
    ("updated", s.CSV_FALLBACK),
)

print("\n=== what a marked vessel publishes ===")
a = s.attributes(v["9279719"])
check(
    "state and the hover's second part",
    (a["sanction_status"], a["operator_short"]),
    (s.LISTED_UA, "Listed by Ukraine"),
)
check(
    "sources, page, the list's name",
    (a["sanction_sources"], a["sanction_url"], a["sanction_list_name"]),
    (
        ["ua_war_sanctions"],
        "https://www.opensanctions.org/entities/imo-vsl-9279719",
        "SUNRISE",
    ),
)
check(
    "sanctioned reads Sanctioned",
    s.attributes(v["9074729"])["operator_short"],
    "Sanctioned",
)
check(
    "operator_short within D4b's 22 characters",
    max(len(t) for t in s.HOVER.values()) <= 22,
)
check(
    "the link",
    s.link(v["9279719"]),
    {
        "label": "OpenSanctions",
        "url": "https://www.opensanctions.org/entities/imo-vsl-9279719",
    },
)
base = "Open Waters AIS (https://openwaters.io/ais/). AISHub (https://www.aishub.net)"
check(
    "credit FIRST, then the source's", s.attribution(base), s.ATTRIBUTION + "; " + base
)
check("no source credit: OpenSanctions' alone", s.attribution(None), s.ATTRIBUTION)
cut = s.attribution(base)
stop = next(
    i
    for i, ch in enumerate(cut)
    if ch == "." and (i + 1 == len(cut) or cut[i + 1].isspace())
)
check(
    "the attribution box's cut (D4d) keeps both credits",
    cut[:stop],
    s.ATTRIBUTION + "; Open Waters AIS (https://openwaters.io/ais/)",
)
check(
    "the cache name is SAW-neutral",
    s.CACHE_NAME.startswith("saw_") and "ships" not in s.CACHE_NAME,
)

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
