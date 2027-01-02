"""Open Waters AIS: the token an entry connects with, and the area it asks for (backlog 371, 2026-12-06).

THE TOKEN, in this order: the entry's own (a user who pasted one, a feeder token say); else the free personal token
made ONCE for this Home Assistant and kept in the entry's data (decided 2026-12-06: each integration mints its own,
automatically); else none, which connects anonymously. Minting is one POST https://ais.openwaters.io/v1/keys with an
Ed25519 public key made here (saw_livetrack.openwaters.mint_token): no account, no email, the token never expires.
The service allows 10 such requests a minute per address and says one is all a client needs, so it is asked once,
under a lock, and the first entry's token is copied to every later one. A failed mint is not retried for
RETRY_AFTER_S; meanwhile the entry connects anonymously, or waits (ConfigEntryNotReady) when its circle is too
large for an anonymous connection.

THE AREA. The service counts the sum of |dLat x dLon| over a connection's boxes against the token's cap (personal
400 square degrees, anonymous 100), and refuses a larger subscription while keeping the old one. Every Ships area on
one token shares ONE connection, so the cap is shared: the setup and options dialogs check the circle against what
the other areas on that token already ask for.

ACCESS RISES AND FALLS (2027-01-02, 10_Reference/DESIGN_contributor_access_20270102.md). A token whose station brings
enough new messages gets contributor access, by itself, and loses it by itself. The credit goes to the token the
receiver is shared with, so async_share_token shares with the one the map uses. What the access of the moment does not
allow waits in the library (saw_livetrack.openwaters, is_waiting); no entry is ever changed or refused for it.
"""

from __future__ import annotations

import asyncio
import logging
import time

from saw_livetrack import openwaters as _lib

from .const_flow import (
    CONF_LATITUDE,
    CONF_LONGITUDE,
    CONF_OW_MINTED,
    CONF_OW_SEED,
    CONF_OW_TOKEN,
    CONF_RADIUS_KM,
    CONF_SOURCE,
    DOMAIN,
    KIND_AREA,
    SOURCE_OPENWATERS,
    kind_of,
)
from .geo import DEFAULT_RADIUS_KM, bounding_boxes, listen_margin_km

_LOGGER = logging.getLogger(__name__)

LOCK_KEY = f"{DOMAIN}_ow_lock"
FAILED_KEY = f"{DOMAIN}_ow_mint_failed"
RETRY_AFTER_S = 600.0
CANNOT_SEND_KEY = f"{DOMAIN}_ow_cannot_send"  # tokens the service refused a send from, until Home Assistant restarts
INSTANCE = "instance"  # the area group of every entry without its own token


def own_token(cfg) -> str:
    return str(cfg.get(CONF_OW_TOKEN) or "").strip()


def group_of(cfg) -> str:
    """Which connection an entry shares: its own token's, or the instance token's."""
    return own_token(cfg) or INSTANCE


def entry_boxes(cfg) -> list:
    """The boxes an area entry asks for: the circle plus the listening ring (geo.listen_margin_km), as built."""
    radius = cfg.get(CONF_RADIUS_KM, DEFAULT_RADIUS_KM)
    return bounding_boxes(
        cfg[CONF_LATITUDE], cfg[CONF_LONGITUDE], radius, listen_margin_km(radius)
    )


def entry_area(cfg) -> float:
    return _lib.area_sq_deg(entry_boxes(cfg))


def area_of_others(hass, cfg, own_entry_id=None) -> float:
    """Square degrees the OTHER enabled Open Waters areas on the same connection ask for."""
    group = group_of(cfg)
    total = 0.0
    for e in hass.config_entries.async_entries(DOMAIN):
        if e.entry_id == own_entry_id or e.disabled_by is not None:
            continue
        other = {**e.data, **e.options}
        if (
            other.get(CONF_SOURCE) == SOURCE_OPENWATERS
            and kind_of(other) == KIND_AREA
            and group_of(other) == group
        ):
            try:
                total += entry_area(other)
            except (KeyError, ValueError):
                continue
    return total


def area_error(hass, cfg, own_entry_id=None):
    """(None, None) when the circle fits; else ("area_too_large", placeholders). Every entry is expected to have a
    personal token (its own, or the one made for this Home Assistant), so the personal cap applies."""
    cap = _lib.PERSONAL["area"]
    try:
        mine = entry_area(cfg)
    except (KeyError, ValueError):
        return None, None  # the radius and centre have their own errors
    used = area_of_others(hass, cfg, own_entry_id)
    if mine + used <= cap:
        return None, None
    return "area_too_large", {
        "area": str(round(mine)),
        "used": str(round(used)),
        "limit": str(int(cap)),
    }


async def async_token(hass, entry, update=True) -> str:
    """The token this entry connects with ("" for anonymous). Mints the instance's token if none exists yet.

    update=False is the forwarder's (forward.py): it asks while the entry runs, and writing to a running entry
    reloads it. The token another entry holds is then used without a copy; one minted here is still kept."""
    cfg = {**entry.data, **entry.options}
    own = own_token(cfg)
    if own:
        return own
    if entry.data.get(CONF_OW_MINTED):
        return entry.data[CONF_OW_MINTED]
    lock = hass.data.setdefault(LOCK_KEY, asyncio.Lock())
    async with lock:
        for e in hass.config_entries.async_entries(DOMAIN):
            token = e.data.get(CONF_OW_MINTED)
            if token:
                if update and e.entry_id != entry.entry_id:
                    hass.config_entries.async_update_entry(
                        entry,
                        data={
                            **entry.data,
                            CONF_OW_MINTED: token,
                            CONF_OW_SEED: e.data.get(CONF_OW_SEED),
                        },
                    )
                return token
        failed = hass.data.get(FAILED_KEY)
        if failed is not None and time.monotonic() - failed < RETRY_AFTER_S:
            return ""
        from homeassistant.helpers.aiohttp_client import async_get_clientsession

        try:
            seed = await hass.async_add_executor_job(_lib.new_key_seed)
            token = await _lib.mint_token(async_get_clientsession(hass), seed)
        except (_lib.MintError, ImportError) as exc:
            hass.data[FAILED_KEY] = time.monotonic()
            _LOGGER.warning(
                "Open Waters: no personal token yet (%s); connecting anonymously until one is made",
                exc,
            )
            return ""
        hass.data.pop(FAILED_KEY, None)
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_OW_MINTED: token, CONF_OW_SEED: seed}
        )
        _LOGGER.info(
            "Open Waters: a free personal token was made for this Home Assistant"
        )
        return token


async def async_share_token(hass, entry) -> str:
    """The token this entry's receiver is shared with: the user's own, when the Open Waters entries hold exactly one,
    so that what the receiver earns reaches the map; else the one made for this Home Assistant. A token that can only
    read (a paid one) is passed over once the service has refused it (cannot_send)."""
    own = {
        own_token({**e.data, **e.options})
        for e in hass.config_entries.async_entries(DOMAIN)
        if e.disabled_by is None
        and {**e.data, **e.options}.get(CONF_SOURCE) == SOURCE_OPENWATERS
    } - {""}
    if len(own) == 1 and not own & hass.data.get(CANNOT_SEND_KEY, set()):
        return own.pop()
    return await async_token(hass, entry, update=False)


def cannot_send(hass, entry, token) -> bool:
    """The service refused a send with this token. True when async_share_token now gives another one."""
    if not token or token == entry.data.get(CONF_OW_MINTED):
        return False
    refused = hass.data.setdefault(CANNOT_SEND_KEY, set())
    if token in refused:
        return False
    refused.add(token)
    return True
