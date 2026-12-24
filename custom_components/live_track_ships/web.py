"""Serves the vessel marker icons: coloured, sized, rotated.

The pattern is Live Track Aircraft's (SSOT item 254): the icons ship INSIDE
the component, so a user installs the integration and gets them, with nothing
to copy into www/; and the picture reaches the map as `entity_picture`, which
the shared map's card draws.
"""

from __future__ import annotations

import logging

from aiohttp import web

from homeassistant.components.http import HomeAssistantView
from homeassistant.core import HomeAssistant

from . import icons

_LOGGER = logging.getLogger(__name__)

URL_BASE = "/api/live_track_ships/icon"

# ! Bumped whenever the ARTWORK or the renderer changes. Responses are cached
# for a day as immutable, so without this a browser keeps yesterday's picture
# and a fix looks like it did nothing (06_MAP_CONTRACT.md D6a-0a, one level down).
ARTWORK_VERSION = "22"


def picture_url(
    key: str,
    degrees: int | None,
    tone: str = "default",
    weight: float | None = None,
    badge: bool = True,
    counter: int | None = None,
    tow=None,
    moving: bool = False,
    lights: str | None = None,
) -> str:
    """The entity_picture for one icon. `tow` = (length, beam), whole metres,
    from icons.tow_for: the tug pushing a barge.

    ! Tone, weight, badge and the symbol's counter-rotation ride as QUERY
    parameters and only when not the default, so the query is part of the
    cache key and a plain vessel's URL stays short."""
    url = "%s/%s/%s.svg" % (URL_BASE, key, "fixed" if degrees is None else degrees)
    extra = ["v=%s" % ARTWORK_VERSION]
    if tone and tone != "default":
        extra.append("t=%s" % tone)
    if weight is not None:
        extra.append("w=%.2f" % weight)
    if not badge:
        extra.append("b=0")
    if counter:
        extra.append("s=%d" % counter)
    if tow:
        extra.append("tl=%d&tb=%d" % tow)
    if moving:
        extra.append("m=1")
    # The list's glow (backlog 315 task 5): only on a listed vessel, so every other URL is unchanged and
    # ARTWORK_VERSION stands (no existing picture changed).
    if lights == icons.LIGHTS_GLOW:
        extra.append("l=g")
    # The sanctions halo (sanctions.py): likewise only on a marked vessel.
    elif lights in _HALO_CODE:
        extra.append("l=" + _HALO_CODE[lights])
    return url + "?" + "&".join(extra)


# The query's code for each halo, and back (an unknown code is no halo).
_HALO_CODE = {icons.LIGHTS_SANCTIONED: "s", icons.LIGHTS_UA: "u"}
_LIGHTS_FROM = {"g": icons.LIGHTS_GLOW, **{v: k for k, v in _HALO_CODE.items()}}


def _render_key(
    key: str,
    degrees: int | None,
    tone: str,
    weight: float,
    badge: bool,
    counter: int | None,
    tow,
    moving: bool,
    lights: str | None,
) -> str | None:
    """In the executor: the icon file's lookup (a stat) and the render, both
    off the event loop. None when the key names no file."""
    path = icons.icon_path(key)
    if path is None:
        return None
    return icons.render(
        path, key, degrees, 64, tone, weight, badge, counter, tow, moving, lights
    )


class ShipIconView(HomeAssistantView):
    """Return one vessel silhouette."""

    url = URL_BASE + "/{key}/{angle}.svg"
    name = "api:live_track_ships:icon"

    # ! An <img> cannot send an Authorization header, so a picture URL must
    # be reachable without one. The response is our own artwork with no user
    # data in it; the URL says only that a vessel of some type exists.
    requires_auth = False

    async def get(self, request: web.Request, key: str, angle: str) -> web.Response:
        # ! No disk on the event loop (hacs/default#14499): valid_key() is a
        # regex and a set; the file lookup runs with the render, in _render_key.
        if not icons.valid_key(key):
            return web.Response(status=404, text="unknown icon")
        if angle == "fixed":
            degrees: int | None = None
        else:
            try:
                degrees = int(angle) % 360
            except ValueError:
                return web.Response(status=400, text="bad angle")

        # ! UNTRUSTED input off a URL: tone falls back through a lookup,
        # weight is clamped in render(), counter is reduced mod 360.
        q = request.query
        tone = q.get("t", "default")
        try:
            weight = float(q.get("w", 0.70))
        except (TypeError, ValueError):
            weight = 0.70
        badge = q.get("b") != "0"
        try:
            counter = int(q.get("s", 0)) % 360 or None
        except (TypeError, ValueError):
            counter = None
        # The barge: both numbers or neither, whole metres, clamped to what
        # icons.tow_for can send; for the tug only. Anything else: a plain tug.
        moving = q.get("m") == "1"
        lights = _LIGHTS_FROM.get(q.get("l"))
        tow = None
        if key == "tug" and "tl" in q and "tb" in q:
            try:
                lo, hi = icons.TOW_LENGTH_LIMITS
                blo, bhi = icons.TOW_BEAM_LIMITS
                tow = (max(lo, min(hi, int(q["tl"]))), max(blo, min(bhi, int(q["tb"]))))
            except (TypeError, ValueError):
                tow = None

        try:
            svg = await request.app["hass"].async_add_executor_job(
                _render_key,
                key,
                degrees,
                tone,
                weight,
                badge,
                counter,
                tow,
                moving,
                lights,
            )
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Could not render %s at %s", key, angle)
            return web.Response(status=500, text="render failed")
        if svg is None:
            # A named icon whose file is missing from the install.
            return web.Response(status=404, text="unknown icon")

        return web.Response(
            body=svg.encode("utf-8"),
            content_type="image/svg+xml",
            headers={"Cache-Control": "public, max-age=86400, immutable"},
        )


def register(hass: HomeAssistant) -> None:
    """Once per Home Assistant run; a second config entry must not register
    the route again."""
    key = f"{URL_BASE}_registered"
    if hass.data.get(key):
        return
    hass.http.register_view(ShipIconView())
    hass.data[key] = True
