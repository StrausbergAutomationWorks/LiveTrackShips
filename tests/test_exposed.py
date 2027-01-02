"""A vessel that goes leaves no record in Home Assistant's list of exposed entities (saw_livetrack.exposed)."""

import asyncio
import pathlib
import sys
import types

sys.path.insert(
    0, str(pathlib.Path(__file__).resolve().parents[1] / "custom_components")
)

from saw_livetrack import exposed  # noqa: E402

from live_track_ships import geo_location as geo  # noqa: E402

passed = failed = 0
NO = {"should_expose": False}
ID, OTHER = "geo_location.vessel_367148850", "geo_location.vessel_367148851"


def check(label, got, want=True):
    global passed, failed
    ok = got == want
    passed, failed = passed + ok, failed + (not ok)
    print(
        f"  {'ok  ' if ok else 'FAIL'} {label}"
        + ("" if ok else f"   got {got!r} want {want!r}")
    )


def record(**assistants):
    return types.SimpleNamespace(assistants=assistants or {"conversation": dict(NO)})


class Vessel:
    """The part of ShipEvent that its removal uses."""

    retired = False

    def __init__(self, hass):
        self.hass, self.entity_id = hass, ID

    async def async_remove(self, force_remove=False):
        del self.hass.states[self.entity_id]
        self.hass = None  # whoever needs it must have it already


def home(records):
    store = types.SimpleNamespace(entities=records)
    return types.SimpleNamespace(data={exposed.KEY: store}, states={ID: "1"})


released = []
records = {ID: record(), OTHER: record()}
h = home(records)
asyncio.run(geo._remove_vessel(Vessel(h), lambda: released.append(1)))
check("the marker is gone", h.states, {})
check("its record is gone, no other", list(records), [OTHER])
check("its MMSI is released", released, [1])

records = {ID: record(conversation={"should_expose": True})}
asyncio.run(geo._remove_vessel(Vessel(home(records)), lambda: None))
check("what the user exposed stays", list(records), [ID])

h = home({})
h.data.clear()
asyncio.run(geo._remove_vessel(Vessel(h), lambda: None))
check("without the list the marker still goes", h.states, {})

tasks = []
records = {ID: record()}
h = home(records)
h.async_create_task = lambda task, eager_start=True: tasks.append((task, eager_start))
late = Vessel(h)
late.retired = True
asyncio.run(geo.ShipEvent.async_added_to_hass(late))
check("added after it left: removed, once it has been added", tasks[0][1], False)
asyncio.run(tasks[0][0])
check("... and its record with it", (h.states, records), ({}, {}))


class Stop(Exception):
    pass


def stops(*_):
    raise Stop


records = {ID: record(), OTHER: record(), "geo_location.lightning_strike_1": record()}
h = home(records)
h.data[geo.DOMAIN] = {"e": None}
real, geo._openwaters.shared = geo._openwaters.shared, stops
try:
    asyncio.run(geo.async_setup_entry(h, types.SimpleNamespace(entry_id="e"), None))
except Stop:
    pass
finally:
    geo._openwaters.shared = real
check(
    "setup clears what the last run left, and nothing else",
    list(records),
    [ID, "geo_location.lightning_strike_1"],
)

print(f"\nchecks: {passed + failed}   passed: {passed}   failed: {failed}")
sys.exit(1 if failed else 0)
