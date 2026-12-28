"""Config flow.

⚠ Prefer zero setup (00_START_HERE.md). Since backlog 371 (2026-12-06) the
worldwide source, Open Waters AIS, needs no account: a free personal token is
made for this Home Assistant the first time an entry connects (ow_token.py),
and a user may paste their own instead. aisstream.io, which needed a key, ended.

⚠ THE OPTIONS FLOW MUST NOT RE-SUBSCRIBE PER KEYSTROKE. Options are applied
on submit, by reloading the entry; the shared client paces replacements.
"""

from __future__ import annotations

import logging

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import selector

from .centre import from_form, to_form
from .waters import KNOWN_WATERS
from .watch import VesselListError, format_vessels, parse_vessels
from .const_flow import (
    CONF_CLIENT_ID,
    CONF_CLIENT_SECRET,
    CONF_INSTANCE_MAX,
    CONF_OW_TOKEN,
    CONF_LATITUDE,
    CONF_LOCATION,
    CONF_LONGITUDE,
    CONF_MAX_VESSELS,
    CONF_RADIUS_KM,
    INSTANCE_MAX_STEP,
    INSTANCE_MAX_VESSELS,
    MIN_INSTANCE_MAX_VESSELS,
    CONF_SOURCE,
    DEFAULT_MAX_VESSELS,
    DOMAIN,
    SOURCE_OPENWATERS,
    SOURCE_BARENTSWATCH,
    SOURCES,
    CONF_KIND,
    CONF_VESSELS,
    CONF_WATER,
    KIND_WATCH,
    MAX_WATCHED,
    WATCH_UNIQUE_ID,
    kind_of,
    CONF_UDP_PORT,
    DEFAULT_UDP_PORT,
    MAX_UDP_PORT,
    MIN_UDP_PORT,
    CONF_SHARE,
    OPENWATERS_AGREEMENT_URL,
    OPENWATERS_SIGNALK_URL,
    OPENWATERS_CONTRIBUTE_URL,
    SHARE_NO,
    SHARE_YES,
    SOURCE_LOCAL,
)
from . import ow_token as _ow
from .geo import (
    DEFAULT_RADIUS_KM,
    MAX_RADIUS_KM,
    MAX_VESSELS,
    MIN_RADIUS_KM,
    RadiusError,
    validate_centre,
    validate_radius,
)

_LOGGER = logging.getLogger(__name__)

# Where a user can make their own Open Waters token (optional: one is made for
# them); a placeholder in the dialog's texts, since hassfest refuses URLs there.
OPENWATERS_TOKEN_URL = "https://openwaters.io/ais/token/"
ISSUES_URL = "https://github.com/StrausbergAutomationWorks/LiveTrackShips/issues"

# Warn when at least this share of the circle is outside what the source can
# show. Below it the gap is an edge sliver, not a surprise.
COVERAGE_WARN_SHARE = 0.05


async def outside_share_for(hass, cfg) -> float | None:
    """Share of the configured circle outside the source's published area, or
    None when there is nothing to say (item 249).

    ⚠ ONLY BarentsWatch publishes its area, so only it is checked. Any failure
    - bad credentials, no network, a changed response - is None, never a
    warning: an unknown area is not a gap, and the flow must not be blocked by
    a check that is advice. The credentials the user just typed are used
    once, for one token and one request, and are not logged."""
    if cfg.get(CONF_SOURCE) != SOURCE_BARENTSWATCH:
        return None
    try:
        from homeassistant.helpers.aiohttp_client import async_get_clientsession
        from .coverage import outside_share
        from .sources.barentswatch import BarentsWatchSource

        src = BarentsWatchSource(
            async_get_clientsession(hass),
            cfg[CONF_CLIENT_ID],
            cfg[CONF_CLIENT_SECRET],
            cfg[CONF_LATITUDE],
            cfg[CONF_LONGITUDE],
            cfg[CONF_RADIUS_KM],
        )
        area = await src.open_area()
        if not area:
            return None
        return await hass.async_add_executor_job(
            outside_share,
            cfg[CONF_LATITUDE],
            cfg[CONF_LONGITUDE],
            cfg[CONF_RADIUS_KM],
            area,
        )
    except Exception:  # noqa: BLE001
        _LOGGER.debug("coverage check skipped", exc_info=True)
        return None


def _share_selector():
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=[SHARE_YES, SHARE_NO],
            mode=selector.SelectSelectorMode.LIST,
            translation_key="share_open_waters",
        )
    )


def _port_selector():
    """A number box, not vol.Range: the range is checked by udp_port_error, so
    the error the user reads is ours, in their language."""
    return selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=MIN_UDP_PORT,
            max=MAX_UDP_PORT,
            step=1,
            mode=selector.NumberSelectorMode.BOX,
        )
    )


def _port_free(port: int) -> bool:
    """True if nothing on this machine holds the UDP port. Run in the executor."""
    import socket

    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.bind(("0.0.0.0", port))
        return True
    except OSError:
        return False
    finally:
        s.close()


async def udp_port_error(hass, value, own_entry_id=None) -> str | None:
    """The error key for a receiver's UDP port, or None (backlog 344).
    ⚠ Checked in this order: the range, another Ships area listening on it
    (whose own socket would also make the bind fail, but deserves its own
    words), then anything else on the machine holding it. An entry's own
    port is not busy to itself: its socket is open while its settings are."""
    try:
        port = int(value)
    except (TypeError, ValueError):
        return "udp_port_range"
    if not MIN_UDP_PORT <= port <= MAX_UDP_PORT:
        return "udp_port_range"
    for e in hass.config_entries.async_entries(DOMAIN):
        if e.entry_id == own_entry_id:
            continue
        cfg = {**e.data, **e.options}
        if (
            cfg.get(CONF_SOURCE) == SOURCE_LOCAL
            and int(cfg.get(CONF_UDP_PORT, DEFAULT_UDP_PORT)) == port
        ):
            return "udp_port_taken"
    if own_entry_id is not None:
        own = hass.config_entries.async_get_entry(own_entry_id)
        cfg = {**own.data, **own.options} if own else {}
        if int(cfg.get(CONF_UDP_PORT, DEFAULT_UDP_PORT)) == port:
            return None
    if not await hass.async_add_executor_job(_port_free, port):
        return "udp_port_busy"
    return None


class LiveTrackShipsConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """⚠ VERSION IS PERMANENT ONCE SHIPPED. Bumping it requires a migration.
    2 (backlog 371): aisstream entries move to Open Waters,
    __init__.async_migrate_entry."""

    VERSION = 2
    # What the area form opens with: a known stretch of water, else None (home).
    _prior = None

    async def async_step_user(self, user_input=None):
        """⚠ A MENU SINCE BACKLOG 343: an area (every vessel inside a circle,
        the step that was `user` until then) or the watched vessels (a list of
        MMSIs followed anywhere). Entries made before keep working: one with
        no `kind` is an area (const_flow.kind_of). `waters` leads to the area
        form with a known stretch of water filled in."""
        return self.async_show_menu(
            step_id="user", menu_options=["area", "waters", "watch"]
        )

    async def async_step_waters(self, user_input=None):
        """A known stretch of water (waters.py): the area form follows, filled
        in and editable. The choice itself is not stored."""
        if user_input is not None:
            lat, lon, radius = KNOWN_WATERS[user_input[CONF_WATER]]
            self._prior = {
                CONF_SOURCE: SOURCE_OPENWATERS,
                CONF_LATITUDE: lat,
                CONF_LONGITUDE: lon,
                CONF_RADIUS_KM: radius,
            }
            return await self.async_step_area()
        return self.async_show_form(
            step_id="waters",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_WATER): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=list(KNOWN_WATERS),
                            mode=selector.SelectSelectorMode.DROPDOWN,
                            translation_key="known_waters",
                            sort=True,
                        )
                    )
                }
            ),
        )

    async def async_step_watch(self, user_input=None):
        """The watched vessels: Open Waters only (aisstream until backlog
        371), one entry."""
        await self.async_set_unique_id(WATCH_UNIQUE_ID)
        self._abort_if_unique_id_configured(error="watch_exists")
        errors: dict[str, str] = {}
        if user_input is not None:
            token = (user_input.get(CONF_OW_TOKEN) or "").strip()
            try:
                vessels = parse_vessels(user_input.get(CONF_VESSELS))
            except VesselListError as exc:
                errors[CONF_VESSELS] = exc.code
            if not errors:
                return self.async_create_entry(
                    title="Watched vessels",
                    data={
                        CONF_KIND: KIND_WATCH,
                        CONF_SOURCE: SOURCE_OPENWATERS,
                        CONF_OW_TOKEN: token,
                        CONF_VESSELS: vessels,
                    },
                )
        prior = user_input or {}
        return self.async_show_form(
            step_id="watch",
            data_schema=vol.Schema(
                {
                    vol.Optional(
                        CONF_OW_TOKEN,
                        default=prior.get(CONF_OW_TOKEN)
                        or self._existing(CONF_OW_TOKEN),
                    ): cv.string,
                    vol.Required(
                        CONF_VESSELS, default=prior.get(CONF_VESSELS, "")
                    ): selector.TextSelector(
                        selector.TextSelectorConfig(multiline=True)
                    ),
                }
            ),
            errors=errors,
            description_placeholders={
                "token_url": OPENWATERS_TOKEN_URL,
                "max_vessels": str(MAX_WATCHED),
                "issues_url": ISSUES_URL,
            },
        )

    async def async_step_area(self, user_input=None):
        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {"area": "", "used": "", "limit": ""}

        if user_input is not None:
            # The map marker arrives as one CONF_LOCATION; the entry stores
            # CONF_LATITUDE and CONF_LONGITUDE (centre.py). The raw input is
            # kept for a re-render, so the marker stays where it was put.
            shown = user_input
            values, loc_error = from_form(user_input)
            if loc_error:
                errors[CONF_LOCATION] = loc_error
                user_input = {k: v for k, v in user_input.items() if k != CONF_LOCATION}
            else:
                user_input = values
            source = user_input[CONF_SOURCE]
            try:
                if not loc_error:
                    validate_centre(
                        user_input[CONF_LATITUDE], user_input[CONF_LONGITUDE]
                    )
                validate_radius(user_input[CONF_RADIUS_KM])
            except RadiusError:
                errors[CONF_RADIUS_KM] = "radius_out_of_range"
            except ValueError:
                errors[CONF_LOCATION] = "invalid_location"

            # Open Waters (backlog 371): the circle must fit the token's area
            # cap together with the other areas on the same connection.
            if source == SOURCE_OPENWATERS and not errors:
                user_input[CONF_OW_TOKEN] = (
                    user_input.get(CONF_OW_TOKEN) or ""
                ).strip()
                code, ph = _ow.area_error(self.hass, user_input)
                if code:
                    errors[CONF_RADIUS_KM] = code
                    placeholders.update(ph)
            elif source != SOURCE_OPENWATERS:
                user_input.pop(CONF_OW_TOKEN, None)
            # ⚠ BarentsWatch needs BOTH. Half a credential pair fails at the
            # token endpoint with `invalid_client`, which says nothing useful
            # about which half is missing - so check here.
            if source == SOURCE_BARENTSWATCH:
                if not user_input.get(CONF_CLIENT_ID):
                    errors[CONF_CLIENT_ID] = "client_id_required"
                if not user_input.get(CONF_CLIENT_SECRET):
                    errors[CONF_CLIENT_SECRET] = "client_secret_required"
            # Your own receiver (backlog 344): the port must be one this area
            # can open. Only the receiver's entry keeps a port.
            if source == SOURCE_LOCAL:
                port_err = await udp_port_error(
                    self.hass, user_input.get(CONF_UDP_PORT, DEFAULT_UDP_PORT)
                )
                if port_err:
                    errors[CONF_UDP_PORT] = port_err
                else:
                    user_input[CONF_UDP_PORT] = int(
                        user_input.get(CONF_UDP_PORT, DEFAULT_UDP_PORT)
                    )
            else:
                user_input.pop(CONF_UDP_PORT, None)

            if not errors:
                # ⚠ unique_id is the CENTRE and SOURCE, not the title. Two
                # entries on the same water from the same source would double
                # every entity and burn one of only THREE connections per IP.
                uid = (
                    f"{source}:{user_input[CONF_LATITUDE]:.4f}:"
                    f"{user_input[CONF_LONGITUDE]:.4f}"
                )
                await self.async_set_unique_id(uid)
                self._abort_if_unique_id_configured()
                self._pending = user_input
                # ⚠ Item 249: say so BEFORE creating the entry when part of
                # the circle lies outside what the source can ever show.
                share = await outside_share_for(self.hass, user_input)
                if share is not None and share >= COVERAGE_WARN_SHARE:
                    self._share = share
                    return await self.async_step_coverage()
                if source == SOURCE_LOCAL:
                    return await self.async_step_share()
                return self._create()

        return self.async_show_form(
            step_id="area",
            data_schema=self._schema(shown if user_input is not None else self._prior),
            errors=errors,
            description_placeholders={
                "radius_min": str(int(MIN_RADIUS_KM)),
                "radius_max": str(int(MAX_RADIUS_KM)),
                # hassfest refuses a URL inside strings.json; the token page
                # is passed in.
                "token_url": OPENWATERS_TOKEN_URL,
                "contribute_url": OPENWATERS_CONTRIBUTE_URL,
                "agreement_url": OPENWATERS_AGREEMENT_URL,
                "signalk_url": OPENWATERS_SIGNALK_URL,
                **placeholders,
                # Where to ask for a ship's own picture, or report a mistake
                # in a translation (the dialog's description says both).
                "issues_url": ISSUES_URL,
            },
        )

    async def async_step_share(self, user_input=None):
        """Your own receiver: share it with Open Waters, yes or no. It cannot
        be skipped, and what is shared is public for good (forward.py), so the
        answer has to be the user's.

        ⚠ A MENU, not a form: Home Assistant's frontend pre-selects the first
        option of a required list, default or not (seen 2026-12-27)."""
        return self.async_show_menu(
            step_id="share",
            menu_options=["share_yes", "share_no"],
            description_placeholders={
                "contribute_url": OPENWATERS_CONTRIBUTE_URL,
                "agreement_url": OPENWATERS_AGREEMENT_URL,
                "signalk_url": OPENWATERS_SIGNALK_URL,
            },
        )

    async def async_step_share_yes(self, user_input=None):
        self._pending[CONF_SHARE] = True
        return self._create()

    async def async_step_share_no(self, user_input=None):
        self._pending[CONF_SHARE] = False
        return self._create()

    def _create(self):
        data = self._pending
        return self.async_create_entry(
            title=f"Ships near {data[CONF_LATITUDE]:.3f}, {data[CONF_LONGITUDE]:.3f}",
            data=data,
        )

    async def async_step_coverage(self, user_input=None):
        """A warning, not an error: the user may want exactly that circle.
        Submitting creates the entry as entered; closing the dialog creates
        nothing."""
        if user_input is not None:
            return self._create()
        return self.async_show_form(
            step_id="coverage",
            data_schema=vol.Schema({}),
            description_placeholders={"percent": str(round(self._share * 100))},
        )

    def _existing(self, key: str) -> str:
        """The value from an entry the user already configured, if any.

        ⚠ Someone adding a SECOND area should not retype a credential (a
        BarentsWatch client, their own Open Waters token). This is the only
        legitimate way to pre-fill it.

        ⚠ WHAT THIS DELIBERATELY DOES NOT DO: read a key from disk. An
        integration that scavenges the filesystem for credentials is a
        security smell and would be flagged in review - and a path that exists
        on the maintainer's machine is exactly the "works only for me" failure
        `00_START_HERE.md` names. A stranger installing from HACS has no such
        file, and the integration must behave identically for them.
        """
        for entry in self._async_current_entries():
            value = entry.data.get(key)
            if value:
                return value
        return ""

    def _schema(self, prior):
        prior = prior or {}
        return vol.Schema(
            {
                vol.Required(
                    CONF_SOURCE, default=prior.get(CONF_SOURCE, SOURCE_OPENWATERS)
                ): vol.In(SOURCES),
                vol.Optional(
                    CONF_CLIENT_ID,
                    default=prior.get(CONF_CLIENT_ID) or self._existing(CONF_CLIENT_ID),
                ): cv.string,
                vol.Optional(
                    CONF_CLIENT_SECRET,
                    default=prior.get(CONF_CLIENT_SECRET)
                    or self._existing(CONF_CLIENT_SECRET),
                ): cv.string,
                vol.Optional(
                    CONF_OW_TOKEN,
                    # ⚠ OPTIONAL: empty means the token made for this Home
                    # Assistant. Pre-filled from another entry's own token, and
                    # editable: a token of one's own (a feeder's, say) is the
                    # reason to fill it.
                    default=prior.get(CONF_OW_TOKEN) or self._existing(CONF_OW_TOKEN),
                ): cv.string,
                # Your own receiver (backlog 344): the UDP port it sends NMEA to.
                vol.Optional(
                    CONF_UDP_PORT, default=prior.get(CONF_UDP_PORT, DEFAULT_UDP_PORT)
                ): _port_selector(),
                # ONE map marker, not two number fields (backlog 317, item 268).
                # A re-render after an error shows the marker where it was put.
                vol.Required(
                    CONF_LOCATION,
                    default=(
                        prior.get(CONF_LOCATION)
                        if isinstance(prior.get(CONF_LOCATION), dict)
                        else to_form(
                            prior, self.hass.config.latitude, self.hass.config.longitude
                        )
                    ),
                ): selector.LocationSelector(
                    selector.LocationSelectorConfig(radius=False, icon="mdi:ferry")
                ),
                vol.Required(
                    CONF_RADIUS_KM, default=prior.get(CONF_RADIUS_KM, DEFAULT_RADIUS_KM)
                ): vol.All(
                    vol.Coerce(float), vol.Range(min=MIN_RADIUS_KM, max=MAX_RADIUS_KM)
                ),
                vol.Required(
                    CONF_MAX_VESSELS,
                    default=prior.get(CONF_MAX_VESSELS, DEFAULT_MAX_VESSELS),
                ):
                # ⚠ MAX_VESSELS is a VALIDATION CEILING, not a count and not a
                # default. Conflating the two is a recurring error - see
                # 05_SHARED_LESSONS.md A2.
                vol.All(vol.Coerce(int), vol.Range(min=1, max=MAX_VESSELS)),
            }
        )

    @staticmethod
    @callback
    def async_get_options_flow(entry):
        return LiveTrackShipsOptionsFlow()


class LiveTrackShipsOptionsFlow(config_entries.OptionsFlow):
    """⚠ Applied on SUBMIT, never per field: one reload, one replaced
    subscription."""

    async def async_step_init(self, user_input=None):
        current = {**self.config_entry.data, **self.config_entry.options}
        if kind_of(current) == KIND_WATCH:
            return await self.async_step_watch(user_input)
        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {
            "issues_url": ISSUES_URL,
            "area": "",
            "used": "",
            "limit": "",
        }
        if user_input is not None:
            # The centre can move (Lee 2026-11-15). It is stored in options as
            # CONF_LATITUDE and CONF_LONGITUDE, which override data everywhere
            # the entry is read ({**data, **options}).
            values, loc_error = from_form(user_input)
            if loc_error:
                errors[CONF_LOCATION] = loc_error
            else:
                moved = values[CONF_LATITUDE] != current.get(CONF_LATITUDE) or values[
                    CONF_LONGITUDE
                ] != current.get(CONF_LONGITUDE)
                if moved and self._uid_taken(values):
                    # The same source already watches that centre in another
                    # entry: two would double every vessel and spend a connection.
                    errors[CONF_LOCATION] = "already_watched"
            if current.get(CONF_SOURCE) == SOURCE_LOCAL:
                port_err = await udp_port_error(
                    self.hass,
                    user_input.get(CONF_UDP_PORT, DEFAULT_UDP_PORT),
                    self.config_entry.entry_id,
                )
                if port_err:
                    errors[CONF_UDP_PORT] = port_err
                elif not loc_error:
                    values[CONF_UDP_PORT] = int(
                        user_input.get(CONF_UDP_PORT, DEFAULT_UDP_PORT)
                    )
                    values[CONF_SHARE] = user_input[CONF_SHARE] == SHARE_YES
            if current.get(CONF_SOURCE) == SOURCE_OPENWATERS and not errors:
                # Backlog 371: the token may change here, and a larger circle
                # or a move must still fit the token's area cap.
                values[CONF_OW_TOKEN] = (user_input.get(CONF_OW_TOKEN) or "").strip()
                code, ph = _ow.area_error(
                    self.hass, {**current, **values}, self.config_entry.entry_id
                )
                if code:
                    errors[CONF_RADIUS_KM] = code
                    placeholders.update(ph)
            if not errors:
                # ⚠ Item 249: a larger radius or a moved centre can push the
                # circle past what BarentsWatch shows.
                if moved or values.get(CONF_RADIUS_KM) != current.get(CONF_RADIUS_KM):
                    share = await outside_share_for(self.hass, {**current, **values})
                    if share is not None and share >= COVERAGE_WARN_SHARE:
                        self._pending, self._share = values, share
                        return await self.async_step_coverage()
                return self._save(values)

        port_field = {}
        token_field = {}
        if current.get(CONF_SOURCE) == SOURCE_OPENWATERS:
            token_field = {
                vol.Optional(
                    CONF_OW_TOKEN,
                    default=(user_input or {}).get(CONF_OW_TOKEN)
                    if user_input
                    else current.get(CONF_OW_TOKEN, ""),
                ): cv.string
            }
        if current.get(CONF_SOURCE) == SOURCE_LOCAL:
            # Your own receiver (backlog 344): its port can change here.
            port_field = {
                vol.Required(
                    CONF_UDP_PORT,
                    default=(user_input or {}).get(CONF_UDP_PORT)
                    or current.get(CONF_UDP_PORT, DEFAULT_UDP_PORT),
                ): _port_selector(),
                vol.Required(
                    CONF_SHARE,
                    # A receiver from before the question shares nothing: No.
                    default=(user_input or {}).get(CONF_SHARE)
                    or (SHARE_YES if current.get(CONF_SHARE) else SHARE_NO),
                ): _share_selector(),
            }
        return self.async_show_form(
            step_id="init",
            errors=errors,
            description_placeholders={
                **placeholders,
                "token_url": OPENWATERS_TOKEN_URL,
                "contribute_url": OPENWATERS_CONTRIBUTE_URL,
                "agreement_url": OPENWATERS_AGREEMENT_URL,
                "signalk_url": OPENWATERS_SIGNALK_URL,
            },
            data_schema=vol.Schema(
                {
                    # The same map marker as at setup (centre.py); it starts at
                    # the area's centre, or where it was put if a re-render.
                    vol.Required(
                        CONF_LOCATION,
                        default=(
                            user_input.get(CONF_LOCATION)
                            if user_input
                            and isinstance(user_input.get(CONF_LOCATION), dict)
                            else to_form(
                                current,
                                self.hass.config.latitude,
                                self.hass.config.longitude,
                            )
                        ),
                    ): selector.LocationSelector(
                        selector.LocationSelectorConfig(radius=False, icon="mdi:ferry")
                    ),
                    vol.Required(
                        CONF_RADIUS_KM,
                        default=current.get(CONF_RADIUS_KM, DEFAULT_RADIUS_KM),
                    ): vol.All(
                        vol.Coerce(float),
                        vol.Range(min=MIN_RADIUS_KM, max=MAX_RADIUS_KM),
                    ),
                    vol.Required(
                        CONF_MAX_VESSELS,
                        default=current.get(CONF_MAX_VESSELS, DEFAULT_MAX_VESSELS),
                    ): vol.All(vol.Coerce(int), vol.Range(min=1, max=MAX_VESSELS)),
                    # ⚠ Item 264: ALL Ships entries together, and it can only
                    # LOWER INSTANCE_MAX_VESSELS; the lowest enabled setting wins.
                    vol.Required(
                        CONF_INSTANCE_MAX,
                        default=current.get(CONF_INSTANCE_MAX, INSTANCE_MAX_VESSELS),
                    ): selector.NumberSelector(
                        selector.NumberSelectorConfig(
                            min=MIN_INSTANCE_MAX_VESSELS,
                            max=INSTANCE_MAX_VESSELS,
                            step=INSTANCE_MAX_STEP,
                            mode=selector.NumberSelectorMode.SLIDER,
                        )
                    ),
                    **port_field,
                    **token_field,
                    # No icon options: one icon form for every entry (const_flow.py).
                }
            ),
        )

    async def async_step_watch(self, user_input=None):
        """The watch entry's settings: its list (backlog 343). Saving reloads
        the entry, which replaces the VESSELS subscription once."""
        current = {**self.config_entry.data, **self.config_entry.options}
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                vessels = parse_vessels(user_input.get(CONF_VESSELS))
            except VesselListError as exc:
                errors[CONF_VESSELS] = exc.code
            else:
                return self.async_create_entry(data={CONF_VESSELS: vessels})
        return self.async_show_form(
            step_id="watch",
            errors=errors,
            description_placeholders={
                "max_vessels": str(MAX_WATCHED),
                "issues_url": ISSUES_URL,
            },
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_VESSELS,
                        default=(user_input or {}).get(CONF_VESSELS)
                        or format_vessels(current.get(CONF_VESSELS)),
                    ): selector.TextSelector(
                        selector.TextSelectorConfig(multiline=True)
                    ),
                }
            ),
        )

    def _uid_taken(self, values) -> bool:
        """Another entry of this source already has the moved centre's id."""
        uid = self._uid(values)
        return any(
            e.unique_id == uid and e.entry_id != self.config_entry.entry_id
            for e in self.hass.config_entries.async_entries(DOMAIN)
        )

    def _uid(self, values) -> str:
        """The setup flow's unique_id shape: source and centre to 4 places."""
        source = self.config_entry.data.get(CONF_SOURCE, SOURCE_OPENWATERS)
        return f"{source}:{values[CONF_LATITUDE]:.4f}:{values[CONF_LONGITUDE]:.4f}"

    def _save(self, values):
        """Save the options; a moved centre also moves the entry's title and
        unique_id, in the SAME update, so the entry reloads once.

        ⚠ ONE update, not two: async_create_entry then writes the same options
        again, which changes nothing and so does not reload a second time. Two
        reloads within a second would replace the subscription twice. The vessel entities are keyed by MMSI, not by the centre, so
        none is renamed."""
        current = {**self.config_entry.data, **self.config_entry.options}
        if values[CONF_LATITUDE] != current.get(CONF_LATITUDE) or values[
            CONF_LONGITUDE
        ] != current.get(CONF_LONGITUDE):
            self.hass.config_entries.async_update_entry(
                self.config_entry,
                options=values,
                unique_id=self._uid(values),
                title=f"Ships near {values[CONF_LATITUDE]:.3f}, "
                f"{values[CONF_LONGITUDE]:.3f}",
            )
        return self.async_create_entry(data=values)

    async def async_step_coverage(self, user_input=None):
        """The same warning as at setup; submitting saves the options as
        entered."""
        if user_input is not None:
            return self._save(self._pending)
        return self.async_show_form(
            step_id="coverage",
            data_schema=vol.Schema({}),
            description_placeholders={"percent": str(round(self._share * 100))},
        )
