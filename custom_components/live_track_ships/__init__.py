"""Live Track Ships — AIS vessel tracking for Home Assistant.

Part of Live Track: ships, aircraft and trains on one map.

⚠ NOT A NAVIGATION PRODUCT. Positions may be animated between two OBSERVED
fixes by a consumer, which costs display lag. That trade is only legitimate
because nobody is navigating by it. See 10_SEED/05_SHARED_LESSONS.md D3c.

⚠ THIS IS NOT A DataUpdateCoordinator. The primary source is a WEBSOCKET PUSH,
and that class is built around "call this function every N seconds". A
long-lived task owns the connection and pushes into the store.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from pathlib import Path

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_FINAL_WRITE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers.aiohttp_client import (
    async_create_clientsession,
    async_get_clientsession,
)
from homeassistant.helpers.event import async_track_time_interval

from .const_flow import (
    CONF_API_KEY,
    CONF_CLIENT_ID,
    CONF_CLIENT_SECRET,
    CONF_INSTANCE_MAX,
    CONF_LATITUDE,
    INSTANCE_MAX_VESSELS,
    MIN_INSTANCE_MAX_VESSELS,
    CONF_LONGITUDE,
    CONF_MAX_VESSELS,
    CONF_RADIUS_KM,
    CONF_SOURCE,
    DEFAULT_MAX_VESSELS,
    DOMAIN,
    NOTIFY_WINDOW_S,
    PLATFORMS,
    SOURCE_BARENTSWATCH,
    SOURCE_DIGITRAFFIC,
    CONF_UDP_PORT,
    CONF_SHARE,
    DEFAULT_UDP_PORT,
    SOURCE_LOCAL,
    SOURCE_AISSTREAM,
    SOURCE_OPENWATERS,
)
from .const_flow import attribution_for
from .geo import DEFAULT_RADIUS_KM, bounding_boxes, listen_margin_km
from . import events as _events
from . import watch as _watch
from .const_flow import CONF_VESSELS, KIND_WATCH, kind_of
from . import held as _held
from . import photos as _photos
from . import sanctions as _sanctions
from . import tracks as _tracks
from .sources import statics as _statics
from saw_livetrack import openwaters as _openwaters
from . import access as _access
from . import ow_token as _ow
from saw_livetrack import enforcement_list as _el
from saw_livetrack import enforcement_vessels as _ev
from .quota import effective_ceiling
from .store import DEFAULT_PRUNE_INTERVAL_S, VesselStore
from .shared_map_card import async_offer_map_card, async_withdraw_map_card

_LOGGER = logging.getLogger(__name__)

HERE = Path(__file__).parent
# The EnforcementVessels list (backlog 315 task 5): asked every hour; the reader holds a good check for 6 h
# and a failed one for 15 min, so several entries and Live Track SALT asking costs one request.
LIST_TICK = timedelta(hours=1)


def _list_session(hass):
    """The lists' own session with the raised header limits (05_SHARED_LESSONS.md B17): GitHub's release
    redirect carries a header over aiohttp's default. Shared with every SAW integration that reads a list."""
    session = hass.data.get(_el.SESSION_KEY)
    if session is None or session.closed:
        session = async_create_clientsession(hass, **_el.SESSION_KWARGS)
        hass.data[_el.SESSION_KEY] = session
    return session


def instance_ceiling(hass) -> int:
    """INSTANCE_MAX_VESSELS as lowered by the users' sliders (item 264): the
    lowest setting on any enabled Ships entry. Cheap enough to read per pass."""
    return effective_ceiling(
        (
            e.options.get(CONF_INSTANCE_MAX)
            for e in hass.config_entries.async_entries(DOMAIN)
            if e.disabled_by is None
        ),
        INSTANCE_MAX_VESSELS,
        MIN_INSTANCE_MAX_VESSELS,
    )


# ⚠ NOT under hass.data[DOMAIN], which maps entry ids to feeds.
STATICS_KEY = f"{DOMAIN}_statics"


class StaticsHolder:
    """The one vessel-statics cache for this Home Assistant (SSOT item 262):
    loaded once, shared by every Open Waters entry and your own receiver, flushed to SQLite by each
    entry's prune pass, at unload, and at shutdown."""

    def __init__(self, hass):
        self.hass = hass
        self.path = hass.config.path(".storage", _statics.FILE_NAME)
        # ⚠ THE SHARED Open Waters CLIENT'S cache (backlog 315, then 371): its
        # connections parse into it, so this is the one that is loaded and saved.
        self.cache = _openwaters.shared(hass.data).statics
        self._loaded: asyncio.Future | None = None
        self._lock = asyncio.Lock()
        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_FINAL_WRITE, self._final_write)

    async def async_load(self):
        if self._loaded is None:
            self._loaded = self.hass.loop.create_future()
            try:
                rows = await self.hass.async_add_executor_job(_statics.load, self.path)
                taken = self.cache.load_rows(rows)
                _LOGGER.debug("Vessel statics: %d read back from disk", taken)
            except Exception as exc:  # noqa: BLE001
                # ⚠ Never block setup on the cache: start empty.
                _LOGGER.warning("Vessel statics not read back: %s", exc)
            finally:
                self._loaded.set_result(True)
        await self._loaded

    async def async_flush(self):
        """Evict, then write what changed. A failed write is logged and its
        rows kept for the next flush - statics never stop positions."""
        async with self._lock:
            deleted = self.cache.evict()
            rows = self.cache.take_dirty()
            if not rows and not deleted:
                return
            try:
                await self.hass.async_add_executor_job(
                    _statics.save, self.path, rows, deleted
                )
            except Exception as exc:  # noqa: BLE001
                self.cache.mark_dirty(r[0] for r in rows)
                _LOGGER.warning("Vessel statics not saved: %s", exc)
                return
            _LOGGER.debug(
                "Vessel statics: %d written, %d dropped, %d held",
                len(rows),
                len(deleted),
                len(self.cache),
            )

    async def _final_write(self, _event):
        await self.async_flush()


# ⚠ NOT under hass.data[DOMAIN], which maps entry ids to feeds.
HELD_KEY = f"{DOMAIN}_held"


class HeldHolder:
    """The saved held angles (SSOT item 270, Lee 2026-09-29): read into
    held.HELD once per Home Assistant, before any entity is made, and written
    as a diff by every entry's prune pass, at unload and at shutdown. Every
    source: a vessel with no heading can come from any of them."""

    def __init__(self, hass):
        self.hass = hass
        self.path = hass.config.path(".storage", _held.FILE_NAME)
        self._loaded: asyncio.Future | None = None
        self._lock = asyncio.Lock()
        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_FINAL_WRITE, self._final_write)

    async def async_load(self):
        if self._loaded is None:
            self._loaded = self.hass.loop.create_future()
            try:
                rows = await self.hass.async_add_executor_job(_held.load, self.path)
                taken = _held.HELD.load_rows(rows)
                _LOGGER.debug("Held angles: %d of %d read back", taken, len(rows))
            except Exception as exc:  # noqa: BLE001
                # ⚠ Never block setup on a convenience: start empty.
                _LOGGER.warning("Held angles not read back: %s", exc)
            finally:
                self._loaded.set_result(True)
        await self._loaded

    async def async_flush(self):
        """Write what changed. A failed write is logged; the next flush
        computes the diff again, so nothing is lost but time."""
        async with self._lock:
            upserts, deletes = _held.HELD.changes()
            if not upserts and not deletes:
                return
            try:
                await self.hass.async_add_executor_job(
                    _held.save, self.path, upserts, deletes
                )
            except Exception as exc:  # noqa: BLE001
                _LOGGER.warning("Held angles not saved: %s", exc)
                return
            _held.HELD.committed(upserts, deletes)
            _LOGGER.debug(
                "Held angles: %d written, %d dropped", len(upserts), len(deletes)
            )

    async def _final_write(self, _event):
        await self.async_flush()


async def _held_holder(hass) -> HeldHolder:
    holder = hass.data.get(HELD_KEY)
    if holder is None:
        holder = hass.data[HELD_KEY] = HeldHolder(hass)
    await holder.async_load()
    return holder


async def _statics_holder(hass) -> StaticsHolder:
    holder = hass.data.get(STATICS_KEY)
    if holder is None:
        holder = hass.data[STATICS_KEY] = StaticsHolder(hass)
    await holder.async_load()
    return holder


class ShipFeed:
    """Owns the source task and the store."""

    def __init__(self, hass, entry):
        self.hass = hass
        self.entry = entry
        cfg = {**entry.data, **entry.options}
        self.kind = kind_of(cfg)
        # Watched vessels (backlog 343): mmsi -> the user's label ("" if none).
        self.labels: dict[str, str] = {}
        if self.kind == KIND_WATCH:
            # ⚠ A WORLD CIRCLE round the home: the store keeps every fix of a
            # listed vessel wherever it is, and a vessel's state (its distance)
            # is measured from the home. Only Open Waters, only the list.
            self.labels = {
                v["mmsi"]: v.get("label", "") for v in cfg.get(CONF_VESSELS) or []
            }
            self.lat = hass.config.latitude
            self.lon = hass.config.longitude
            self.radius = _watch.WORLD_RADIUS_KM
            self.store = VesselStore(
                self.lat, self.lon, self.radius, max(1, len(self.labels))
            )
        else:
            self.lat = cfg[CONF_LATITUDE]
            self.lon = cfg[CONF_LONGITUDE]
            self.radius = cfg.get(CONF_RADIUS_KM, DEFAULT_RADIUS_KM)
            self.store = VesselStore(
                self.lat,
                self.lon,
                self.radius,
                cfg.get(CONF_MAX_VESSELS, DEFAULT_MAX_VESSELS),
            )
        self._cfg = cfg
        # Credit line for everything this entry shows (const_flow.ATTRIBUTION).
        self.attribution = attribution_for(cfg.get(CONF_SOURCE))
        self._task: asyncio.Task | None = None
        self._prune: asyncio.Task | None = None
        self._source = None
        self._statics: StaticsHolder | None = None  # Open Waters and your own receiver
        # The Open Waters token this entry connects with (ow_token.async_token), set before start(); "" is
        # anonymous. Never logged.
        self.token = ""
        # This entry's name on the shared client, and the token its receiver is shared with ("" when it is not).
        self.consumer = f"{DOMAIN}:{entry.entry_id}"
        self.share_token = ""
        self._access_off = None
        self.forwarder = None  # forward.Forwarder, when the user shares their receiver
        self._forward: asyncio.Task | None = None
        self._held: HeldHolder | None = None
        self._listeners: list = []
        self.held_by_instance_cap = 0  # set by geo_location._sync (item 246)
        self.vessel_reader = None  # the EnforcementVessels list (backlog 315 task 5)
        self.sanctions = (
            None  # OpenSanctions' sanctioned and shadow-fleet vessels (sanctions.py)
        )
        self.events = None  # events.AreaEvents (backlog 342)
        self.tracks = None  # tracks.TrackBook, the instance's (backlog 348)
        # ⛔ Item 246: at most one listener pass per window. Instance
        # attribute so a test can shorten it.
        self.notify_window_s = NOTIFY_WINDOW_S
        self._pending: asyncio.TimerHandle | None = None
        self.passes = 0  # listener passes run; for tests

    @property
    def _client(self):
        return _openwaters.shared(self.hass.data)

    @property
    def open_waters_access(self) -> str | None:
        """What the token may do now: "contributor", "personal", "anonymous". None: no Open Waters entry, or not known."""
        if self._cfg.get(CONF_SOURCE) == SOURCE_OPENWATERS:
            return self._client.access(self.token)
        return self._client.access(self.share_token) if self.share_token else None

    @property
    def waiting(self) -> bool:
        """Open Waters is not asked for this area, or for part of this list: the token's access does not allow it now."""
        return self._client.is_waiting(self.consumer)

    @property
    def waiting_mmsis(self) -> frozenset:
        return self._client.waiting_mmsis(self.consumer)

    def add_listener(self, cb):
        self._listeners.append(cb)
        return lambda: self._listeners.remove(cb)

    def _notify(self):
        """⛔ COALESCED (item 246). The first change after a pass schedules one
        pass `notify_window_s` later; later changes fold into it. This used to
        run every listener on every message, and each run wrote state for
        every vessel the entry showed.

        ⚠ EVERY caller goes through here, the prune loop included, so
        departures, expiries, the instance ceiling and ownership handoff all
        still happen - at most one window late."""
        if self._pending is not None:
            return
        self._pending = self.hass.loop.call_later(self.notify_window_s, self._flush)

    def _flush(self):
        self._pending = None
        self.passes += 1
        for cb in list(self._listeners):
            # ⚠ One listener raising must not starve the others. Before the
            # window this propagated into _run and killed the feed.
            try:
                cb()
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Live Track Ships listener failed")

    def _build_source(self):
        session = async_get_clientsession(self.hass)
        if self.kind == KIND_WATCH:
            from .sources.openwaters import OpenWatersSource

            # The shared client's VESSELS connection: the union of every list
            # consumer's MMSIs on this token. In the user's order: when the
            # token's access allows fewer, the first ones are followed.
            return OpenWatersSource(
                session,
                self.token,
                None,
                statics=(self._statics.cache if self._statics else None),
                store=self.hass.data,
                consumer=f"{DOMAIN}:{self.entry.entry_id}",
                create_task=lambda coro, name: self.hass.async_create_background_task(
                    coro, name
                ),
                mmsis=list(self.labels),
                rank=self._rank(),
            )
        # ⚠ The LISTENING RING (geo.listen_margin_km, backlog 342): every
        # source is asked a little wider than the user's circle so a vessel
        # leaving is heard outside; the store keeps only the user's circle.
        margin = listen_margin_km(self.radius)
        listen = self.radius + margin
        if self._cfg[CONF_SOURCE] == SOURCE_LOCAL:
            from .sources.nmea import NmeaUdpSource

            # ⚠ The receiver hears what it hears; no ring is asked of it. The
            # store keeps the circle, and the station sensor counts the rest.
            return NmeaUdpSource(
                self._cfg.get(CONF_UDP_PORT, DEFAULT_UDP_PORT),
                self.lat,
                self.lon,
                self._statics.cache if self._statics else None,
                tap=self.forwarder.offer if self.forwarder else None,
            )
        if self._cfg[CONF_SOURCE] == SOURCE_DIGITRAFFIC:
            from .sources.digitraffic import DigitrafficSource

            return DigitrafficSource(session, self.lat, self.lon, listen)
        if self._cfg[CONF_SOURCE] == SOURCE_BARENTSWATCH:
            from .sources.barentswatch import BarentsWatchSource

            # ⚠ Sends the CIRCLE as a GeoJSON polygon - the only source that
            # can take the shape the user actually asked for, rather than a
            # circumscribing box filtered again locally.
            return BarentsWatchSource(
                session,
                self._cfg[CONF_CLIENT_ID],
                self._cfg[CONF_CLIENT_SECRET],
                self.lat,
                self.lon,
                listen,
            )
        from .sources.openwaters import OpenWatersSource

        # ⚠ The service takes BOXES; the user asked for a CIRCLE. We request
        # the circumscribing box and the store enforces the circle - a corner
        # is 1.41x the radius out.
        # ⚠ The connection is the instance's shared Open Waters client's
        # (backlog 315, 371): entries on one token share ONE connection. The
        # task is Home Assistant's, not this entry's: the connection outlives it.
        return OpenWatersSource(
            session,
            self.token,
            bounding_boxes(self.lat, self.lon, self.radius, margin),
            statics=(self._statics.cache if self._statics else None),
            store=self.hass.data,
            consumer=f"{DOMAIN}:{self.entry.entry_id}",
            create_task=lambda coro, name: self.hass.async_create_background_task(
                coro, name
            ),
            rank=self._rank(),
        )

    def _rank(self) -> float:
        """The oldest entry first, when Open Waters does not allow them all. Never the order of loading: a reload
        would move an area to the back."""
        created = getattr(self.entry, "created_at", None)
        return created.timestamp() if created else 0.0

    async def _async_share_token(self) -> str:
        token = await _ow.async_share_token(self.hass, self.entry)
        if token != self.share_token:
            self.share_token = token
            # What the receiver brings may raise this token's access: its streams ask once an hour.
            self._client.expect_rise(self.consumer, token)
        return token

    async def start(self):
        # ⚠ Only Open Waters and your own receiver (344) learn statics from the
        # air, into the one shared cache. BarentsWatch sends
        # them with every position and Digitraffic's server keeps them, so a
        # restart costs those two nothing (SSOT item 262, read 2026-09-26).
        if self._cfg[CONF_SOURCE] not in (SOURCE_DIGITRAFFIC, SOURCE_BARENTSWATCH):
            self._statics = await _statics_holder(self.hass)
        # Before the platforms make any entity (item 270).
        self._held = await _held_holder(self.hass)
        if self._cfg[CONF_SOURCE] == SOURCE_LOCAL and self._cfg.get(CONF_SHARE):
            await self._start_forwarding()
        if self._cfg[CONF_SOURCE] == SOURCE_OPENWATERS:
            # The sensors say so when the access, or what waits, changes: a waiting area hears nothing that would.
            self._access_off = self._client.add_access_listener(self._notify)
            if _ow.own_token(self._cfg):
                self._client.expect_rise(self.consumer, self.token)
        self._source = self._build_source()
        self._task = self.entry.async_create_background_task(
            self.hass, self._run(), f"{DOMAIN}_feed"
        )
        self._prune = self.entry.async_create_background_task(
            self.hass, self._prune_loop(), f"{DOMAIN}_prune"
        )

    async def _start_forwarding(self):
        """The user shares their receiver with Open Waters (forward.py). A task of its own: a dead internet
        connection must not touch the feed, which works without one."""
        from homeassistant.loader import async_get_integration

        from .forward import Forwarder

        integration = await async_get_integration(self.hass, DOMAIN)
        self.forwarder = Forwarder(
            async_get_clientsession(self.hass),
            self._async_share_token,
            # The contact is an address on purpose: Open Waters writes to it before a change breaks this.
            f"LiveTrackShips/{integration.version} (StrausbergAutomationWorks@recordwise.org)",
            refused=lambda token: _ow.cannot_send(self.hass, self.entry, token),
        )
        self._forward = self.entry.async_create_background_task(
            self.hass, self.forwarder.run(), f"{DOMAIN}_forward"
        )

    async def _run(self):
        try:
            async for obs in self._source.observations():
                if self.store.add(obs):
                    # Backlog 348: a kept fix inside the area joins the vessel's track (thinned there).
                    if self.tracks is not None:
                        self.tracks.add_obs(obs)
                    self._notify()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Live Track Ships feed stopped unexpectedly")

    async def _prune_loop(self):
        """⚠ Eviction is by RETENTION WINDOW, never by total count. The union
        of distinct vessels does NOT converge - 30-37 new per day, still
        climbing at 291 after five days."""
        while True:
            await asyncio.sleep(DEFAULT_PRUNE_INTERVAL_S)
            if self.store.prune():
                self._notify()
            if self._statics is not None:
                await self._statics.async_flush()
            if self._held is not None:
                await self._held.async_flush()

    async def stop(self):
        """⚠ TEAR DOWN CLEANLY. Only THREE connections exist per account and
        per originating IP, applied before authentication. A reload that leaks
        one burns a third of the budget until Home Assistant restarts."""
        for task in (self._task, self._prune, self._forward):
            if task is not None:
                task.cancel()
        if self._access_off is not None:
            self._access_off()
            self._access_off = None
        self._client.expect_rise(self.consumer, None)
        # A pass scheduled after the platforms unloaded has nothing to run.
        if self._pending is not None:
            self._pending.cancel()
            self._pending = None
        if self._source is not None:
            await self._source.close()
        # What this entry learned since the last prune pass (item 262).
        if self._statics is not None:
            await self._statics.async_flush()
        if self._held is not None:
            await self._held.async_flush()


SERVICE_SET_TRACK_HOURS = "set_track_hours"


def _register_track_action(hass: HomeAssistant) -> None:
    """`live_track_ships.set_track_hours` (backlog 348): how many hours of track the instance keeps, 1-168,
    24 by default. For every area at once; shortening drops older fixes at once. Registered once per run."""
    if hass.services.has_service(DOMAIN, SERVICE_SET_TRACK_HOURS):
        return
    import voluptuous as vol
    from homeassistant.exceptions import ServiceValidationError

    async def _set(call) -> None:
        book = await _tracks.shared(hass)
        try:
            hours = book.set_hours(call.data["hours"])
        except ValueError as exc:
            raise ServiceValidationError(str(exc)) from exc
        await hass.async_add_executor_job(book.save)
        _LOGGER.info("Vessel tracks now kept for %s hours", hours)

    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_TRACK_HOURS,
        _set,
        schema=vol.Schema({vol.Required("hours"): vol.Coerce(float)}),
    )


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    # The vessel icons (SSOT item 254). Registered once per HA run.
    from .web import register as register_views

    register_views(hass)
    # LiveTrackMapCard, shipped in frontend/: served once per run, offered, and
    # the one dashboard resource row reconciled (backlog 291). Never raises.
    await async_offer_map_card(hass, DOMAIN, HERE / "frontend")
    feed = ShipFeed(hass, entry)
    if feed._cfg.get(CONF_SOURCE) == SOURCE_OPENWATERS:
        # The entry's own token, else the one made once for this Home
        # Assistant (minted here on first need), else anonymous (backlog 371).
        feed.token = await _ow.async_token(hass, entry)
        # ! WITH A TOKEN an entry always loads, however much it asks for: what the token's access does not allow now
        # waits, and is taken up by itself (feed.waiting). An error here would leave the area off until someone
        # reloads it. WITHOUT one, over the anonymous limits, it waits here instead: setup is what asks for a token.
        if not feed.token:
            cap = _openwaters.limits_for("")
            if feed.kind == KIND_WATCH:
                over = len(feed.labels) > cap["mmsis"]
            else:
                used = feed._client.area_in_use("", except_consumer=feed.consumer)
                over = _ow.entry_area(feed._cfg) + used > cap["area"]
            if over:
                raise ConfigEntryNotReady("waiting for an Open Waters token")
    if feed._cfg.get(CONF_SOURCE) == SOURCE_LOCAL and feed._cfg.get(CONF_SHARE):
        # Get the token NOW, before the update listener below: writing one into a running entry reloads it, and
        # the user's ships would leave the map for a moment. A failure is not one here: forward.py asks again.
        await _ow.async_token(hass, entry)
    # ! THE EnforcementVessels LIST (backlog 315 task 5): a listed vessel is drawn with the list's look
    # (enforcement.py). One reader per instance (saw_livetrack.enforcement_vessels), shared with Live Track SALT.
    first = _ev.STORE_KEY not in hass.data
    feed.vessel_reader = _ev.shared_list(
        hass.data, hass.config.path(".storage", _ev.CACHE_NAME)
    )
    if first:
        await hass.async_add_executor_job(feed.vessel_reader.load_cache)

    async def _check_list(_now=None) -> None:
        await feed.vessel_reader.refresh(
            _list_session(hass), hass.async_add_executor_job
        )

    hass.async_create_background_task(_check_list(), f"{DOMAIN}_vessel_list")
    entry.async_on_unload(async_track_time_interval(hass, _check_list, LIST_TICK))
    # ! SANCTIONED AND SHADOW-FLEET VESSELS (sanctions.py): one reader per instance, cached at
    # .storage/saw_sanctions_vessels.sqlite; asked on the same hourly tick, it downloads at most once a week
    # (a failure waits 6 h). Never blocks setup: until it has a list, no vessel is marked.
    first_sanc = _sanctions.STORE_KEY not in hass.data
    feed.sanctions = _sanctions.shared_list(
        hass.data, hass.config.path(".storage", _sanctions.CACHE_NAME)
    )
    if first_sanc:
        await hass.async_add_executor_job(feed.sanctions.load_cache)

    async def _check_sanctions(_now=None) -> None:
        result = await feed.sanctions.refresh(
            async_get_clientsession(hass), hass.async_add_executor_job
        )
        if result.startswith("failed"):
            _LOGGER.info(
                "OpenSanctions vessel list not refreshed (%s); %s",
                result,
                feed.sanctions.summary,
            )

    hass.async_create_background_task(_check_sanctions(), f"{DOMAIN}_sanctions")
    entry.async_on_unload(async_track_time_interval(hass, _check_sanctions, LIST_TICK))
    # Vessel photos from Wikidata (backlog 346, photos.py): one book per instance, started by the first entry.
    # Never blocks setup: a failure leaves the map without photos.
    try:
        await _photos.shared(hass)
    except Exception:  # noqa: BLE001
        _LOGGER.warning("Vessel photos unavailable this run", exc_info=True)
    # Vessel tracks (backlog 348, tracks.py): one book per instance, its address and the action. Never blocks
    # setup: a failure leaves the map without tracks.
    try:
        feed.tracks = await _tracks.shared(hass)
        _register_track_action(hass)
    except Exception:  # noqa: BLE001
        _LOGGER.warning("Vessel tracks unavailable this run", exc_info=True)
    await feed.start()
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = feed
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    # Entry and exit events (backlog 342), or a watch entry's own (343).
    # AFTER the platforms: see attach().
    if feed.kind == KIND_WATCH:
        feed.events = _watch.attach(hass, entry, feed)
    else:
        feed.events = _events.attach(hass, entry, feed)
    _access.attach(hass, entry, feed)
    entry.async_on_unload(entry.add_update_listener(_reload))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload one area. The map card is NOT withdrawn here: every restart
    and reload unloads, and that is not an uninstall (card SSOT 67.6);
    async_remove_entry does it."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    feed = hass.data[DOMAIN].pop(entry.entry_id, None)
    if feed is not None:
        await feed.stop()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """An area was deleted. The domain's LAST one withdraws the map card."""
    if not [
        e
        for e in hass.config_entries.async_entries(DOMAIN)
        if e.entry_id != entry.entry_id
    ]:
        await async_withdraw_map_card(hass, DOMAIN)


async def _reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """⚠ Options are applied by RELOADING, not by re-subscribing in place.
    The shared client paces replacements to one a second (it was aisstream's
    rule; kept for Open Waters, which documents none)."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Version 1 -> 2 (backlog 371, 2026-12-06): aisstream.io ended, so its entries move to Open Waters AIS.

    Same centre, radius, caps, list and entities (a vessel's entity is keyed by its MMSI, never by the source).
    An entry with no stored source was aisstream (attribution_for read it so). The aisstream key is dropped from
    data AND options, on every entry: the setup form offered the field whatever the source, so a Digitraffic or
    BarentsWatch entry may hold one too. The unique_id moves from `aisstream:<lat>:<lon>` to
    `openwaters:<lat>:<lon>`, unless another entry already holds that id (then it keeps the old one, which still
    blocks a duplicate of itself). No token is made here: the first setup makes it (ow_token.async_token)."""
    if entry.version > 2:
        return False  # a downgrade: refuse rather than guess
    if entry.version == 2:
        return True
    data = dict(entry.data)
    options = dict(entry.options)
    data.pop(CONF_API_KEY, None)
    options.pop(CONF_API_KEY, None)
    unique_id = entry.unique_id
    if data.get(CONF_SOURCE, SOURCE_AISSTREAM) == SOURCE_AISSTREAM:
        data[CONF_SOURCE] = SOURCE_OPENWATERS
        prefix = f"{SOURCE_AISSTREAM}:"
        if unique_id and unique_id.startswith(prefix):
            moved = f"{SOURCE_OPENWATERS}:{unique_id[len(prefix) :]}"
            if not any(
                e.unique_id == moved
                for e in hass.config_entries.async_entries(DOMAIN)
                if e.entry_id != entry.entry_id
            ):
                unique_id = moved
    hass.config_entries.async_update_entry(
        entry, data=data, options=options, unique_id=unique_id, version=2
    )
    _LOGGER.info(
        "Live Track Ships: %s moved to version 2 (source %s)",
        entry.title,
        data.get(CONF_SOURCE),
    )
    return True
