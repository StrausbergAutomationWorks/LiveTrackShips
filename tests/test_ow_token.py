"""Backlog 371: the Open Waters token an entry connects with (ow_token.py). Runs anywhere with saw-livetrack 0.2.46:
Home Assistant's session helper and the mint itself are stood in for, so nothing reaches the network.

What it pins down:
  * an entry's own token wins, and nothing is minted for it
  * the first entry mints ONCE and keeps the token and its key's seed in entry.data
  * a later entry copies that token; it never mints a second one
  * several entries setting up at once still mint once (the lock)
  * a failed mint connects anonymously, is not retried for RETRY_AFTER_S, then is
Run: python test_ow_token.py
"""

import asyncio
import pathlib
import sys
import types

# ! The component BY PATH, its __init__.py never run (it needs all of Home Assistant): a bare package object.
COMP = (
    pathlib.Path(__file__).resolve().parents[1]
    / "custom_components"
    / "live_track_ships"
)
_pkg = types.ModuleType("lts_pkg")
_pkg.__path__ = [str(COMP)]
sys.modules["lts_pkg"] = _pkg

try:  # the real helper inside Home Assistant, a stand-in elsewhere
    from homeassistant.helpers import aiohttp_client as _hac
except ImportError:
    ha = types.ModuleType("homeassistant")
    helpers = types.ModuleType("homeassistant.helpers")
    _hac = types.ModuleType("homeassistant.helpers.aiohttp_client")
    ha.helpers, helpers.aiohttp_client = helpers, _hac
    sys.modules.update(
        {
            "homeassistant": ha,
            "homeassistant.helpers": helpers,
            "homeassistant.helpers.aiohttp_client": _hac,
        }
    )
_hac.async_get_clientsession = lambda hass: "SESSION"

import importlib  # noqa: E402

OW = importlib.import_module("lts_pkg.ow_token")
from lts_pkg.const_flow import (  # noqa: E402
    CONF_OW_MINTED,
    CONF_OW_SEED,
    CONF_OW_TOKEN,
    CONF_SOURCE,
    SOURCE_OPENWATERS,
)

passed = failed = 0


def check(label, got, want=True):
    global passed, failed
    ok = got == want
    passed, failed = passed + ok, failed + (not ok)
    print(
        f"  {'ok  ' if ok else 'FAIL'} {label}"
        + ("" if ok else f"   got {got!r} want {want!r}")
    )


class Entry:
    def __init__(self, eid, **data):
        self.disabled_by = None
        self.entry_id, self.data, self.options = (
            eid,
            {CONF_SOURCE: SOURCE_OPENWATERS, **data},
            {},
        )


class Hass:
    def __init__(self, entries):
        self.data = {}
        self.updates = []
        es = entries

        def update(entry, data=None, **kw):
            self.updates.append(entry.entry_id)
            if data is not None:
                entry.data = data

        self.config_entries = types.SimpleNamespace(
            async_entries=lambda domain: es, async_update_entry=update
        )

    async def async_add_executor_job(self, fn, *a):
        return fn(*a)


mints = []


async def fake_mint(session, seed, timeout_s=20.0):
    mints.append((session, seed))
    await asyncio.sleep(0)  # a real await: others may run meanwhile
    return f"ak1.minted{len(mints)}.sig"


async def failing_mint(session, seed, timeout_s=20.0):
    mints.append((session, seed))
    raise OW._lib.MintError("HTTP 503: down")


OW._lib.new_key_seed = lambda: "SEED"


async def main():
    global mints
    OW._lib.mint_token = fake_mint

    own = Entry("own", **{CONF_OW_TOKEN: " ak1.mine.sig "})
    h = Hass([own])
    check("an entry's own token wins", await OW.async_token(h, own), "ak1.mine.sig")
    check("and nothing is minted for it", mints, [])

    a, b = Entry("a"), Entry("b")
    h = Hass([a, b])
    tok = await OW.async_token(h, a)
    check("the first entry mints", tok, "ak1.minted1.sig")
    check(
        "once, with Home Assistant's session and the new key",
        mints,
        [("SESSION", "SEED")],
    )
    check(
        "token and seed kept in entry.data",
        (a.data.get(CONF_OW_MINTED), a.data.get(CONF_OW_SEED)),
        ("ak1.minted1.sig", "SEED"),
    )
    check("the second entry copies it", await OW.async_token(h, b), "ak1.minted1.sig")
    check("no second mint", len(mints), 1)
    check("copied with its seed", b.data.get(CONF_OW_SEED), "SEED")
    check(
        "an entry that has one is not updated again",
        (await OW.async_token(h, a), h.updates.count("a")),
        ("ak1.minted1.sig", 1),
    )

    mints = []
    es = [Entry(f"c{i}") for i in range(4)]
    h = Hass(es)
    toks = await asyncio.gather(*(OW.async_token(h, e) for e in es))
    check("four entries at once: one mint", len(mints), 1)
    check("and all four the same token", set(toks), {"ak1.minted1.sig"})

    mints = []
    OW._lib.mint_token = failing_mint
    d = Entry("d")
    h = Hass([d])
    check("a failed mint connects anonymously", await OW.async_token(h, d), "")
    check("nothing kept", CONF_OW_MINTED in d.data, False)
    check(
        "not retried within the window",
        (await OW.async_token(h, d), len(mints)),
        ("", 1),
    )
    h.data[OW.FAILED_KEY] -= OW.RETRY_AFTER_S + 1
    OW._lib.mint_token = fake_mint
    check("retried after it", await OW.async_token(h, d), "ak1.minted2.sig")
    check("the failure forgotten", OW.FAILED_KEY in h.data, False)

    print("\n=== the token a receiver is shared with ===")
    mints = []
    rx = Entry("rx", **{CONF_SOURCE: "local", CONF_OW_MINTED: "ak1.made.sig"})
    area, other = Entry("area"), Entry("other")
    h = Hass([rx, area, other])
    check(
        "no token of the user's own: the one made here",
        await OW.async_share_token(h, rx),
        "ak1.made.sig",
    )
    area.data[CONF_OW_TOKEN] = " ak1.mine.sig "
    check(
        "the user's own, so the map gets the credit",
        await OW.async_share_token(h, rx),
        "ak1.mine.sig",
    )
    other.data[CONF_OW_TOKEN] = "ak1.mine.sig"
    check(
        "the same one in two areas is still one",
        await OW.async_share_token(h, rx),
        "ak1.mine.sig",
    )
    other.data[CONF_OW_TOKEN] = "ak1.second.sig"
    check(
        "two different ones: the one made here",
        await OW.async_share_token(h, rx),
        "ak1.made.sig",
    )
    other.disabled_by = "user"
    check(
        "a switched-off area does not count",
        await OW.async_share_token(h, rx),
        "ak1.mine.sig",
    )
    check(
        "refused: there is another to try", OW.cannot_send(h, rx, "ak1.mine.sig"), True
    )
    check("and it is used", await OW.async_share_token(h, rx), "ak1.made.sig")
    check(
        "refused again: nothing more to try",
        OW.cannot_send(h, rx, "ak1.mine.sig"),
        False,
    )
    check(
        "the one made here has no other", OW.cannot_send(h, rx, "ak1.made.sig"), False
    )
    check("nothing was minted for any of it", mints, [])

    print(f"\n{passed} passed, {failed} failed")
    sys.exit(1 if failed else 0)


asyncio.run(main())
