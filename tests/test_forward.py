"""Sharing your own receiver with Open Waters AIS (forward.py): what is passed on, what never is, what happens when
the service is slow, down or refuses, and that the user's own feed does not depend on it. Nothing leaves the machine:
a small web server on 127.0.0.1 stands in for the service.
Run: python test_forward.py
"""

import asyncio
import gzip
import json
import logging
import pathlib
import socket
import sys
import types

sys.path.insert(
    0, str(pathlib.Path(__file__).resolve().parents[1] / "custom_components")
)

import aiohttp  # noqa: E402
from aiohttp import web  # noqa: E402
from saw_livetrack.ais import StaticCache  # noqa: E402
from live_track_ships import forward as F  # noqa: E402
from live_track_ships import ow_token as OW  # noqa: E402
from live_track_ships.config_flow import (  # noqa: E402
    LiveTrackShipsConfigFlow,
    LiveTrackShipsOptionsFlow,
)
from live_track_ships.const_flow import (  # noqa: E402
    CONF_OW_MINTED,
    CONF_SHARE,
    CONF_SOURCE,
    CONF_UDP_PORT,
    SOURCE_DIGITRAFFIC,
    SOURCE_LOCAL,
)
from live_track_ships.sources.nmea import NmeaUdpSource  # noqa: E402

COMP = (
    pathlib.Path(__file__).resolve().parents[1]
    / "custom_components"
    / "live_track_ships"
)
passed = failed = 0


def check(label, got, want=True):
    global passed, failed
    ok = got == want
    passed, failed = passed + ok, failed + (not ok)
    print(
        f"  {'ok  ' if ok else 'FAIL'} {label}"
        + ("" if ok else f"\n         got {got!r}\n         want {want!r}")
    )


GOOD = b"!AIVDM,1,1,,B,15M67FC000G?ufbE`FepT@3n00Sa,0*5C"


def sealed(body):
    return f"!{body}*{F.checksum(body)}".encode()


class Clock:
    def __init__(self):
        self.t = 1_800_000_000.0

    def __call__(self):
        return self.t


print("=== whose output this is ===")
for text, want in (
    ("GPRMC,1,2", "GPRMC"),
    ("IIMWV,1,2", "IIMWV"),
    ("ECRMB,1,2", "ECRMB"),
    ("AITXT,1,2", None),
    ("AIALR,1,2", None),
):
    check(f"${text[:5]}", F.other_instrument(b"$" + sealed(text)[1:]), want)
check(
    "a TAG block in front",
    F.other_instrument(b"\\s:sk*00\\$" + sealed("GPGGA,1")[1:]),
    "GPGGA",
)
check("a ship is no instrument", F.other_instrument(GOOD), None)
check("a bad checksum proves nothing", F.other_instrument(b"$GPRMC,1,2*00"), None)
check("nor does garbage", F.other_instrument(b"$\xff\xfe"), None)
check("nor an empty line", F.other_instrument(b""), None)

print("=== what is passed on ===")
check("a real sentence", F.over_the_air(GOOD + b"\r"), GOOD.decode())
check("another talker", bool(F.over_the_air(sealed("BSVDM,1,1,,A,13HOI:0P,0"))))
check(
    "a TAG block in front is dropped",
    F.over_the_air(b"\\s:x,c:1*00\\" + GOOD),
    GOOD.decode(),
)
check(
    "the receiver's own vessel never",
    F.over_the_air(sealed("AIVDO,1,1,,A,13HOI:0P,0")),
    None,
)
check("a wrong checksum never", F.over_the_air(GOOD[:-2] + b"00"), None)
check("no checksum never", F.over_the_air(GOOD[:-3]), None)
check(
    "GPS never",
    F.over_the_air(b"$GPRMC,123519,A,4807.038,N,01131.000,E,0,0,230394,,*00"),
    None,
)
check("garbage never", F.over_the_air(b"\xff\xfe!AIVDM"), None)
check("an empty line never", F.over_the_air(b""), None)
check(
    "too long never", F.over_the_air(sealed("AIVDM,1,1,,A," + "1" * 200 + ",0")), None
)
line = F.tagged(GOOD.decode(), 1_800_000_000.9)
tag = line.split("\\")[1]
check(
    "the time it was heard is in front",
    tag,
    f"c:1800000000*{F.checksum('c:1800000000')}",
)
check("and the sentence is unchanged", line.endswith("\\" + GOOD.decode()))
check(
    "late sentences are never within reach of the server's 30 s",
    F.MAX_AGE_S + F.TIMEOUT_S < 30,
)


class Service:
    def __init__(self):
        self.status = 200
        self.posts = []
        self.delay = 0

    async def receive(self, req):
        self.posts.append((dict(req.headers), await req.read()))
        await asyncio.sleep(self.delay)
        if self.status == 302:
            raise web.HTTPFound("/elsewhere")
        return web.Response(status=self.status)


async def service():
    svc = Service()
    app = web.Application()
    app.router.add_post("/v1/receive", svc.receive)
    runner = web.AppRunner(app, auto_decompress=False)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    F.RECEIVE_URL = f"http://127.0.0.1:{port}/v1/receive"
    return svc, runner


class Log(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lines = []

    def emit(self, r):
        self.lines.append((r.levelname, r.getMessage()))


def body_lines(post):
    raw = post[1]
    return (
        (gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw).decode().split("\n")
    )


async def sending():
    print("\n=== sending ===")
    log = Log()
    F._LOGGER.addHandler(log)
    F._LOGGER.setLevel(logging.INFO)
    svc, runner = await service()
    clock = Clock()
    tokens = ["ak1.secret.sig"]

    async def token():
        return tokens[0]

    listen, F.LISTEN_FIRST_S = F.LISTEN_FIRST_S, 0.0
    async with aiohttp.ClientSession() as s:
        f = F.Forwarder(s, token, "LiveTrackShips/9.9 (+https://x.example)", clock)
        check(
            "nothing held: no request",
            (await f.send(), svc.posts),
            (F.SEND_EVERY_S, []),
        )
        f.offer(GOOD + b"\r\n" + sealed("AIVDO,1,1,,A,13HOI:0P,0") + b"\r\n$GP\r\n")
        await f.send()
        head = svc.posts[0][0]
        check("one sentence arrived", len(body_lines(svc.posts[0])), 1)
        check("as heard", body_lines(svc.posts[0])[0].endswith(GOOD.decode()))
        check("with the token", head["Authorization"], "Bearer ak1.secret.sig")
        check(
            "naming us", head["User-Agent"], "LiveTrackShips/9.9 (+https://x.example)"
        )
        check("compressed", head["Content-Encoding"], "gzip")
        await f.send()
        check("never sent twice", len(svc.posts), 1)
        check("counted", (f.sent, f.dropped, f.error), (1, 0, None))

        print("\n=== the service is down ===")
        svc.status = 503
        f.offer(GOOD)
        waits = [await f.send()]
        check("the sentence is kept for the next try", len(f._held), 1)
        waits.append(await f.send())
        check(
            "asked less and less often", waits, [2 * F.SEND_EVERY_S, 4 * F.SEND_EVERY_S]
        )
        for _ in range(10):
            f.offer(GOOD)
            last = await f.send()
        check("up to a limit", last, F.BACKOFF_MAX_S)
        check("the sensor says why", f.error, "Open Waters answered HTTP 503")
        check("logged once", [x[0] for x in log.lines], ["WARNING"])
        clock.t += F.MAX_AGE_S + 1
        n = len(svc.posts)
        await f.send()
        check(
            "what is late is dropped, never sent",
            (len(svc.posts), len(f._held)),
            (n, 0),
        )
        check("and counted", f.snapshot()["not_shared_in_time"], f.dropped)
        svc.status = 200
        f.offer(GOOD)
        check("back to normal", (await f.send(), f.error), (F.SEND_EVERY_S, None))
        check("said once", [x[0] for x in log.lines], ["WARNING", "INFO"])

        print("\n=== refused, redirected, unreachable, slow ===")
        svc.status = 401
        f.offer(GOOD)
        check("a refused token waits ten minutes", await f.send(), F.REFUSED_WAIT_S)
        svc.status = 302
        n = len(svc.posts)
        await f.send()
        check(
            "a redirect is not followed",
            (len(svc.posts), f.error),
            (n + 1, "Open Waters answered HTTP 302"),
        )
        svc.status, svc.delay, keep = 200, 1, F.TIMEOUT_S
        F.TIMEOUT_S = 0.05
        await f.send()
        check(
            "a slow answer is given up",
            f.error,
            "cannot reach Open Waters (TimeoutError)",
        )
        F.TIMEOUT_S, svc.delay = keep, 0
        url, F.RECEIVE_URL = F.RECEIVE_URL, "http://127.0.0.1:9/v1/receive"
        await f.send()
        check(
            "no connection is not fatal",
            f.error.startswith("cannot reach Open Waters ("),
        )
        F.RECEIVE_URL = url
        tokens[0] = ""
        n = len(svc.posts)
        await f.send()
        check(
            "no token: nothing is sent",
            (len(svc.posts), f.error),
            (n, "no Open Waters token yet"),
        )
        check(
            "the token is in no log line",
            any("secret" in x[1] for x in log.lines),
            False,
        )

        print("\n=== a flood, and sentences arriving while one post is under way ===")
        g = F.Forwarder(s, token, "x/1", clock)
        for _ in range(F.MAX_HELD + 7):
            g.offer(GOOD)
        check(
            "the oldest go, the newest stay", (len(g._held), g.dropped), (F.MAX_HELD, 7)
        )
        tokens[0] = "ak1.secret.sig"
        svc.delay = 0.2
        t = asyncio.create_task(g.send())
        await asyncio.sleep(0.1)
        late = sealed("AIVDM,1,1,,A,13HOI:0P,0")
        g.offer(late)
        await t
        check("only what was sent is removed", [x[1] for x in g._held], [late.decode()])
        svc.delay = 0

        print("\n=== a token that can only read ===")
        svc.status, told = 401, []
        r = F.Forwarder(
            s, token, "x/1", clock, refused=lambda t: told.append(t) or len(told) == 1
        )
        r._heard_first = clock() - F.LISTEN_FIRST_S
        r.offer(GOOD)
        check("another one is tried at once", await r.send(), F.SEND_EVERY_S)
        check("no error yet, and nothing lost", (r.error, len(r._held)), (None, 1))
        check("told which", told, ["ak1.secret.sig"])
        check("none left: wait", await r.send(), F.REFUSED_WAIT_S)
        check("and say so", "HTTP 401" in (r.error or ""))
        svc.status = 200

        print("\n=== with the real UDP source ===")
        p = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        p.bind(("127.0.0.1", 0))
        port = p.getsockname()[1]
        p.close()
        h = F.Forwarder(s, token, "x/1")
        src = NmeaUdpSource(
            port, 37.8, -122.4, StaticCache(), host="127.0.0.1", tap=h.offer
        )
        first = asyncio.create_task(src.observations().__anext__())
        await asyncio.sleep(0.2)
        tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        tx.sendto(GOOD + b"\r\n", ("127.0.0.1", port))
        obs = await asyncio.wait_for(first, 5)
        n = len(svc.posts)
        await h.send()
        check(
            "one receiver, both maps",
            (obs.identity, len(svc.posts)),
            ("366053209", n + 1),
        )
        await src.close()
        print("\n=== not from Signal K or a chart plotter ===")
        F.LISTEN_FIRST_S = listen
        svc.status, tokens[0] = 200, "ak1.secret.sig"
        gps = b"$" + sealed("GPRMC,123519,A,4807.038,N,01131.000,E,0,0,230394,,")[1:]
        k = F.Forwarder(s, token, "x/1", clock)
        n = len(svc.posts)
        k.offer(GOOD)
        await k.send()
        clock.t += listen - 1
        k.offer(GOOD)
        await k.send()
        check(
            "nothing is shared in the first minute", (len(svc.posts), k.dropped), (n, 0)
        )
        clock.t += 1
        k.offer(GOOD)
        await k.send()
        check("then it is", len(svc.posts), n + 1)
        k.offer(GOOD)
        k.offer(GOOD + b"\r\n" + gps + b"\r\n" + GOOD)
        check(
            "another instrument stops it, held sentences too",
            (k.stopped, len(k._held)),
            (True, 0),
        )
        clock.t += 9999
        k.offer(GOOD)
        await k.send()
        check("for good", (len(svc.posts), len(k._held)), (n + 1, 0))
        check("the sensor says why", "(GPRMC)" in k.snapshot()["sharing_error"])
        k = F.Forwarder(s, token, "x/1", clock)
        k.offer(GOOD + b"\r\n" + gps)
        clock.t += listen + 1
        k.offer(GOOD)
        await k.send()
        check("seen in the first minute: nothing ever leaves", len(svc.posts), n + 1)
    await runner.cleanup()


async def tokens_and_forms():
    print("\n=== the token, while the area runs ===")

    class E:
        def __init__(self, eid, **data):
            self.entry_id, self.data, self.options = eid, data, {}

    a, b = (
        E("ow", **{CONF_OW_MINTED: "ak1.t.s"}),
        E("rx", **{CONF_SOURCE: SOURCE_LOCAL}),
    )
    wrote = []
    hass = types.SimpleNamespace(
        data={},
        config_entries=types.SimpleNamespace(
            async_entries=lambda d: [a, b],
            async_update_entry=lambda e, **k: wrote.append(e.entry_id),
        ),
    )
    check(
        "another area's token is used",
        await OW.async_token(hass, b, update=False),
        "ak1.t.s",
    )
    check("without writing, which would reload the area", wrote, [])

    print("\n=== the dialogs ===")
    flow = LiveTrackShipsConfigFlow()
    flow.hass = types.SimpleNamespace(
        config=types.SimpleNamespace(latitude=41.8781, longitude=-87.6298)
    )
    flow._async_current_entries = lambda include_ignore=None: []
    check("the area form has no box", CONF_SHARE in flow._schema(None).schema, False)
    menu = await flow.async_step_share()
    check(
        "your own receiver is asked", (menu["type"], menu["step_id"]), ("menu", "share")
    )
    check(
        "with two buttons, so nothing is chosen beforehand",
        menu["menu_options"],
        ["share_yes", "share_no"],
    )
    for step, stored in (("share_yes", True), ("share_no", False)):
        flow._pending = {"latitude": 1.0, "longitude": 2.0, CONF_UDP_PORT: 10110}
        flow.async_create_entry = lambda title, data: data
        made = await getattr(flow, f"async_step_{step}")()
        check(f"{step} is stored as {stored}", made[CONF_SHARE] is stored, True)

    def options(source, **extra):
        class _Opts(LiveTrackShipsOptionsFlow):
            config_entry = None

        o = _Opts()
        o.config_entry = E(
            "rx", **{CONF_SOURCE: source, "latitude": 1.0, "longitude": 2.0, **extra}
        )
        o.hass = flow.hass
        return o

    form = await options(
        SOURCE_LOCAL, **{CONF_SHARE: True, CONF_UDP_PORT: 10110}
    ).async_step_init()
    box = next(k for k in form["data_schema"].schema if k == CONF_SHARE)
    check("settings show what was chosen", box.default(), "yes")
    form = await options(
        SOURCE_LOCAL, **{CONF_SHARE: False, CONF_UDP_PORT: 10110}
    ).async_step_init()
    box = next(k for k in form["data_schema"].schema if k == CONF_SHARE)
    check("a No too", box.default(), "no")
    form = await options(SOURCE_LOCAL, **{CONF_UDP_PORT: 10110}).async_step_init()
    box = next(k for k in form["data_schema"].schema if k == CONF_SHARE)
    check("a receiver from before the question shows No", box.default(), "no")
    form = await options(SOURCE_DIGITRAFFIC).async_step_init()
    check(
        "only a receiver's settings have it",
        CONF_SHARE in form["data_schema"].schema,
        False,
    )

    for p in [COMP / "strings.json", *sorted((COMP / "translations").glob("*.json"))]:
        d = json.loads(p.read_text(encoding="utf-8"))
        texts = [
            d["config"]["step"]["share"]["description"],
            d["options"]["step"]["init"]["data_description"][CONF_SHARE],
        ]
        check(
            f"{p.stem}: yes and no have words",
            all(d["selector"][CONF_SHARE]["options"][k] for k in ("yes", "no"))
            and all(
                d["config"]["step"]["share"]["menu_options"][k]
                for k in ("share_yes", "share_no")
            ),
        )
        check(
            f"{p.stem}: both say not from Signal K or OpenCPN",
            all("{signalk_url}" in t and "OpenCPN" in t for t in texts),
        )
        check(
            f"{p.stem}: both dialogs say it and link the agreement",
            len(texts) == 2
            and all("{agreement_url}" in t and "{contribute_url}" in t for t in texts),
        )


asyncio.run(sending())
asyncio.run(tokens_and_forms())
print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
