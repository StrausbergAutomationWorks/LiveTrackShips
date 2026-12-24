"""Sanctioned and shadow-fleet vessels from OpenSanctions (decided 2026-12-07).

THE DECISION: OpenSanctions' maritime dataset is the ONLY source. Each install downloads it for its own user, at most
once a week, and keeps what it needs in `.storage/saw_sanctions_vessels.sqlite` (a SAW-neutral name: any SAW
integration that draws vessels finds it). A vessel is matched on its IMO number first and its MMSI second, and is
drawn in one of two states:
  * SANCTIONED - a government has sanctioned it: an OpenSanctions row for the ship carries the topic `sanction`
    (OFAC, the UK, the EU, Canada, Switzerland, the UN and others; measured 2026-12-07: 2,019 ships).
  * LISTED BY UKRAINE - no government has sanctioned it, but Ukraine's War & Sanctions list names it as part of the
    shadow fleet: the topic `mare.shadow` on a row from the dataset `ua_war_sanctions` (120 ships on 2026-12-07).
    OpenSanctions takes that tag from Ukraine's list alone (all 896 tagged ships carry `ua_war_sanctions`), so the
    state names Ukraine, never "sanctioned". A `mare.shadow` tag from any other dataset is NOT drawn.
Anything else in the dataset (port-state detentions, registry warnings, persons of interest) is ignored.

! WHY THE MMSI IS ONLY THE SECOND KEY, AND ONLY WHEN THERE IS NO IMO: a shadow-fleet ship takes a new MMSI each time
it changes flag, and the old MMSI can be issued to another ship; the IMO number stays with the hull. So a vessel
that broadcasts a valid IMO is judged by that IMO alone, and an MMSI in the dataset is used only for a vessel that
sends no valid IMO (AIS sends the IMO in static data, about every six minutes, so a vessel heard for the first time
often has none yet). An MMSI that the dataset gives to two different IMOs is dropped as ambiguous.

! LICENCE: CC BY-NC 4.0 (https://www.opensanctions.org/licensing/). Non-commercial use needs no permission; every
vessel this module marks carries the credit line below in its attribution, first (see ATTRIBUTION). SAW ships only code; the data goes from
OpenSanctions to the user's own Home Assistant and nowhere else.

! The file is read through its index (`index.json`): the dataset's `version` is compared with the cached one and the
CSV (about 5 MB) is downloaded only when it changed. A failure keeps the cached copy, which never expires.
! No Home Assistant import: the session and the executor come from the caller.
"""

from __future__ import annotations

import asyncio
import csv
import io
import os
import re
import sqlite3
import time
from dataclasses import dataclass

INDEX_URL = "https://data.opensanctions.org/datasets/latest/maritime/index.json"
CSV_FALLBACK = "https://data.opensanctions.org/datasets/latest/maritime/maritime.csv"
CSV_NAME = "maritime.csv"
CACHE_NAME = "saw_sanctions_vessels.sqlite"
STORE_KEY = "saw_sanctions_vessels"
SCHEMA = "1"

SANCTIONED = "sanctioned"
LISTED_UA = "listed_by_ukraine"
UA_DATASET = "ua_war_sanctions"

REFRESH_S = 7 * 24 * 3600  # weekly (decided 2026-12-07)
RETRY_S = 6 * 3600
TIMEOUT_S = 120
MAX_BYTES = 64 * 1024 * 1024

# ! NO FULL STOP in this line, and it goes FIRST: the map's attribution box shows a string only up to its first full
# stop (06_MAP_CONTRACT.md D4d), and the Open Waters credit has one after its first source. First and unstopped, the
# box shows "Sanctions: OpenSanctions (...), CC BY-NC 4.0; Open Waters AIS (...)", both credits.
ATTRIBUTION = "Sanctions: OpenSanctions (https://www.opensanctions.org), CC BY-NC 4.0"
# The hover's second part after the vessel's name (06_MAP_CONTRACT.md D4b rules 12 and 14).
HOVER = {SANCTIONED: "Sanctioned", LISTED_UA: "Listed by Ukraine"}
LINK_LABEL = "OpenSanctions"

_IMO7 = re.compile(r"\d{7}")
_MMSI = re.compile(r"^[0-9]{9}$")


def valid_imo(value) -> str | None:
    """A 7-digit IMO number whose check digit holds, else None; 0000000 is no number."""
    if value is None or isinstance(value, bool):
        return None
    s = str(value).strip().upper()
    if s.startswith("IMO"):
        s = s[3:].strip()
    if not re.fullmatch(r"\d{7}", s) or s == "0000000":
        return None
    return (
        s
        if sum(int(d) * w for d, w in zip(s[:6], (7, 6, 5, 4, 3, 2), strict=False)) % 10
        == int(s[6])
        else None
    )


def norm_mmsi(value) -> str | None:
    s = str(value).strip() if value is not None and not isinstance(value, bool) else ""
    return s if _MMSI.match(s) else None


@dataclass(frozen=True)
class Vessel:
    imo: str
    status: str
    name: str | None = None
    url: str | None = None
    sources: tuple[str, ...] = ()


def _split(value) -> list[str]:
    return [p for p in (value or "").split(";") if p]


def parse(text: str) -> tuple[dict[str, Vessel], dict[str, str]]:
    """maritime.csv -> ({imo: Vessel}, {mmsi: imo}), only the two drawn states. Raises ValueError on a file not of
    this shape. Rows are ENTITIES, and one ship is often several rows (a sanctions entity, a shadow-fleet entity, a
    detention), so they are grouped by IMO first."""
    reader = csv.DictReader(io.StringIO(text))
    need = {"type", "caption", "imo", "risk", "mmsi", "url", "datasets"}
    if not reader.fieldnames or not need <= set(reader.fieldnames):
        raise ValueError(
            "not OpenSanctions' maritime.csv (columns %r)" % (reader.fieldnames,)
        )
    groups: dict[str, dict] = {}
    for row in reader:
        if (row.get("type") or "").upper() != "VESSEL":
            continue
        imos = [
            m for m in (valid_imo(x) for x in _IMO7.findall(row.get("imo") or "")) if m
        ]
        if not imos:
            continue
        g = groups.setdefault(imos[0], {"san": [], "ua": [], "mmsi": set()})
        g["mmsi"].update(m for m in re.findall(r"\d{9}", row.get("mmsi") or ""))
        topics, datasets = set(_split(row.get("risk"))), _split(row.get("datasets"))
        if "sanction" in topics:
            g["san"].append((row, datasets))
        elif "mare.shadow" in topics and UA_DATASET in datasets:
            g["ua"].append((row, datasets))
    # Which IMOs each MMSI is given to, across EVERY ship in the file, drawn or not: an MMSI that a sanctioned ship
    # once used and that a detained-only ship now carries is ambiguous, and must not mark a ship that sends no IMO.
    holders: dict[str, set[str]] = {}
    for imo, g in groups.items():
        for m in g["mmsi"]:
            holders.setdefault(m, set()).add(imo)
    vessels: dict[str, Vessel] = {}
    for imo, g in groups.items():
        rows, status = (
            (g["san"], SANCTIONED)
            if g["san"]
            else (g["ua"], LISTED_UA)
            if g["ua"]
            else ((), None)
        )
        if status is None:
            continue
        first = rows[0][0]
        sources = (
            sorted({d for _, ds in rows for d in ds})
            if status == SANCTIONED
            else [UA_DATASET]
        )
        url = first.get("url") or ""
        vessels[imo] = Vessel(
            imo,
            status,
            (first.get("caption") or "").strip() or None,
            url if url.startswith("https://www.opensanctions.org/") else None,
            tuple(sources),
        )
    mmsis = {
        m: next(iter(i))
        for m, i in holders.items()
        if len(i) == 1 and next(iter(i)) in vessels
    }
    return vessels, mmsis


def parse_bytes(raw: bytes) -> tuple[dict[str, Vessel], dict[str, str]]:
    """SYNC: decode and parse, both off the event loop (the file is about 5 MB)."""
    return parse(raw.decode("utf-8-sig"))


def _write_db(
    path: str, vessels: dict[str, Vessel], mmsis: dict[str, str], meta: dict
) -> None:
    """SYNC. Built beside the cache and swapped in, so a reader never sees half a file."""
    tmp = path + ".new"
    if os.path.exists(tmp):
        os.remove(tmp)
    con = sqlite3.connect(tmp)
    try:
        con.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
        con.execute(
            "CREATE TABLE vessel (imo TEXT PRIMARY KEY, status TEXT NOT NULL, name TEXT, url TEXT, "
            "sources TEXT)"
        )
        con.execute("CREATE TABLE mmsi (mmsi TEXT PRIMARY KEY, imo TEXT NOT NULL)")
        con.executemany(
            "INSERT INTO meta VALUES (?, ?)", [(k, str(v)) for k, v in meta.items()]
        )
        con.executemany(
            "INSERT INTO vessel VALUES (?, ?, ?, ?, ?)",
            [
                (v.imo, v.status, v.name, v.url, ";".join(v.sources))
                for v in vessels.values()
            ],
        )
        con.executemany("INSERT INTO mmsi VALUES (?, ?)", list(mmsis.items()))
        con.commit()
    finally:
        con.close()
    os.replace(tmp, path)


def _set_meta(path: str, items: dict) -> None:
    """SYNC: a cached file's meta only (a check that found the same version)."""
    con = sqlite3.connect(path)
    try:
        con.executemany(
            "INSERT OR REPLACE INTO meta VALUES (?, ?)",
            [(k, str(v)) for k, v in items.items()],
        )
        con.commit()
    finally:
        con.close()


def _read_db(path: str) -> tuple[dict[str, Vessel], dict[str, str], dict] | None:
    """SYNC. None when there is no usable cache."""
    if not os.path.exists(path):
        return None
    try:
        con = sqlite3.connect("file:%s?mode=ro" % path, uri=True)
        try:
            meta = dict(con.execute("SELECT key, value FROM meta"))
            if meta.get("schema") != SCHEMA:
                return None
            vessels = {
                r[0]: Vessel(r[0], r[1], r[2], r[3], tuple(_split(r[4])))
                for r in con.execute(
                    "SELECT imo, status, name, url, sources FROM vessel"
                )
            }
            mmsis = dict(con.execute("SELECT mmsi, imo FROM mmsi"))
        finally:
            con.close()
    except sqlite3.Error:
        return None
    return vessels, mmsis, meta


async def _default_run_sync(func, *args):
    return await asyncio.get_running_loop().run_in_executor(None, func, *args)


class _Fault(Exception):
    pass


async def _get(session, url: str) -> bytes:
    async with asyncio.timeout(TIMEOUT_S):
        async with session.get(url) as resp:
            if resp.status != 200:
                raise _Fault("HTTP %d" % resp.status)
            if (resp.content_length or 0) > MAX_BYTES:
                raise _Fault("over %d bytes" % MAX_BYTES)
            raw = await resp.read()
    if len(raw) > MAX_BYTES:
        raise _Fault("over %d bytes" % MAX_BYTES)
    return raw


class SanctionsList:
    """The list in memory, its cache on disk, and its weekly refresh. `clock` is wall time: the week is counted
    from the last good check written in the cache, so a restart does not download again."""

    def __init__(self, cache_path: str, clock=time.time) -> None:
        self.cache_path = cache_path
        self._clock = clock
        self._lock = asyncio.Lock()
        self.vessels: dict[str, Vessel] = {}
        self.mmsis: dict[str, str] = {}
        self.version: str | None = None
        self.checked_at: float | None = None  # last good check (persisted)
        self.failed_at: float | None = None  # last failure (this run only)
        self.last_result = "not checked"

    def lookup(self, imo, mmsi) -> Vessel | None:
        """The vessel's state by IMO; by MMSI only when it sends no valid IMO (module docstring)."""
        i = valid_imo(imo)
        if i is None:
            m = norm_mmsi(mmsi)
            i = self.mmsis.get(m) if m else None
        return self.vessels.get(i) if i else None

    @property
    def summary(self) -> str:
        n = sum(1 for v in self.vessels.values() if v.status == SANCTIONED)
        line = (
            "%d sanctioned, %d listed by Ukraine, version %s"
            % (n, len(self.vessels) - n, self.version)
            if self.vessels
            else "no list"
        )
        return line if self.failed_at is None else line + " (%s)" % self.last_result

    def load_cache(self) -> bool:
        """SYNC (run it in an executor). True when a usable cached copy was installed."""
        got = _read_db(self.cache_path)
        if got is None:
            return False
        self.vessels, self.mmsis, meta = got
        self.version = meta.get("version")
        try:
            self.checked_at = float(meta.get("checked_at", ""))
        except ValueError:
            self.checked_at = None
        return True

    def due(self) -> bool:
        now = self._clock()
        if self.failed_at is not None and now - self.failed_at < RETRY_S:
            return False
        return self.checked_at is None or now - self.checked_at >= REFRESH_S

    async def refresh(self, session, run_sync=None, force: bool = False) -> str:
        """ "fresh", "unchanged", "updated" or "failed: <why>". Never raises for a network or file fault."""
        run_sync = run_sync or _default_run_sync
        async with self._lock:
            if not force and not self.due():
                return "fresh"
            try:
                result = await self._check(session, run_sync)
                self.failed_at = None
            except asyncio.CancelledError:
                raise
            except Exception as err:  # noqa: BLE001 - every fault keeps the cached list
                if isinstance(err, _Fault):
                    why = str(err)
                elif isinstance(err, (asyncio.TimeoutError, TimeoutError)):
                    why = "timeout"
                else:
                    why = type(err).__name__
                result = "failed: %s" % why
                self.failed_at = self._clock()
            self.last_result = result
            return result

    async def _check(self, session, run_sync) -> str:
        import json  # noqa: PLC0415

        try:
            index = json.loads(await _get(session, INDEX_URL))
        except ValueError as err:
            raise _Fault("index is not JSON") from err
        version = str(index.get("version") or "")
        if not version:
            raise _Fault("index names no version")
        now = self._clock()
        if version == self.version and self.vessels:
            await run_sync(_set_meta, self.cache_path, {"checked_at": now})
            self.checked_at = now
            return "unchanged"
        url = next(
            (
                r.get("url")
                for r in index.get("resources") or []
                if isinstance(r, dict) and r.get("name") == CSV_NAME and r.get("url")
            ),
            CSV_FALLBACK,
        )
        raw = await _get(session, url)
        try:
            vessels, mmsis = await run_sync(parse_bytes, raw)
        except (UnicodeDecodeError, ValueError) as err:
            raise _Fault("bad file: %s" % err) from err
        if not vessels:
            raise _Fault("no sanctioned vessels in the file")
        await run_sync(
            _write_db,
            self.cache_path,
            vessels,
            mmsis,
            {"schema": SCHEMA, "version": version, "checked_at": now, "source": url},
        )
        self.vessels, self.mmsis, self.version, self.checked_at = (
            vessels,
            mmsis,
            version,
            now,
        )
        return "updated"


def shared_list(store: dict, cache_path: str) -> SanctionsList:
    """The instance's one reader, made on first use. store is hass.data."""
    reader = store.get(STORE_KEY)
    if reader is None:
        reader = store[STORE_KEY] = SanctionsList(cache_path)
    return reader


# --- what a marked vessel publishes -------------------------------------------------------------------------------


def attributes(v: Vessel) -> dict:
    """The entity's sanctions fields; the hover's `operator_short` (D4b rules 12 and 14). Unknown values omitted."""
    out = {"sanction_status": v.status, "operator_short": HOVER[v.status]}
    if v.sources:
        out["sanction_sources"] = list(v.sources)
    if v.url:
        out["sanction_url"] = v.url
    if v.name:
        out["sanction_list_name"] = v.name
    return out


def link(v: Vessel) -> dict | None:
    """The OpenSanctions page as a D4g `marker_links` row."""
    return {"label": LINK_LABEL, "url": v.url} if v.url else None


def attribution(base: str | None) -> str:
    """OpenSanctions' credit, then the source's (see ATTRIBUTION for the order)."""
    return (ATTRIBUTION + "; " + base) if base else ATTRIBUTION
