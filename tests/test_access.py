"""access.py: the notice that an area, or part of the watched list, waits for Open Waters access.

Python with Home Assistant installed; nothing is started. What it pins down:
  * no notice before an hour, one after it, none twice
  * it goes when the waiting ends, and the next wait starts its own hour
  * an area and the watched list have their own text, and every language has both
Run: python test_access.py
"""

import json
import pathlib
import sys
import types

sys.path.insert(
    0, str(pathlib.Path(__file__).resolve().parents[1] / "custom_components")
)

from live_track_ships import access as A  # noqa: E402

passed = failed = 0


def check(label, got, want=True):
    global passed, failed
    ok = got == want
    passed, failed = passed + ok, failed + (not ok)
    print(
        f"  {'ok  ' if ok else 'FAIL'} {label}"
        + ("" if ok else f"   got {got!r} want {want!r}")
    )


log = []
A.ir = types.SimpleNamespace(
    IssueSeverity=A.ir.IssueSeverity,
    async_create_issue=lambda hass, domain, issue_id, **kw: log.append(
        ("create", issue_id, kw["translation_key"], kw["translation_placeholders"])
    ),
    async_delete_issue=lambda hass, domain, issue_id: log.append(("delete", issue_id)),
)
now = [0.0]
entry = types.SimpleNamespace(entry_id="e1", title="Ships near Nuuk")
feed = types.SimpleNamespace(waiting=False, kind="area")
n = A.WaitNotice(None, entry, feed, clock=lambda: now[0])

n.check()
check("not waiting: nothing", log, [])
feed.waiting = True
n.check()
now[0] = A.WAIT_S - 1
n.check()
check("a second short of an hour: nothing", log, [])
now[0] = A.WAIT_S
n.check()
n.check()
check(
    "an hour: one notice",
    log,
    [
        (
            "create",
            "open_waters_waiting_e1",
            "open_waters_waiting_area",
            {"name": "Ships near Nuuk"},
        )
    ],
)
log.clear()
feed.waiting = False
n.check()
n.check()
check("it ends: gone, once", log, [("delete", "open_waters_waiting_e1")])
log.clear()
feed.waiting = True
now[0] += 10
n.check()
now[0] += A.WAIT_S - 1
n.check()
check("the next wait starts its own hour", log, [])
feed.kind = A.KIND_WATCH
now[0] += 1
n.check()
check("the watched list has its own text", log[0][2], "open_waters_waiting_vessels")
log.clear()
n.clear()
check("unloading takes it away", log, [("delete", "open_waters_waiting_e1")])

root = pathlib.Path(A.__file__).parent
files = [root / "strings.json", *sorted((root / "translations").glob("*.json"))]
for path in files:
    issues = json.loads(path.read_text(encoding="utf-8"))["issues"]
    texts = [issues.get(f"open_waters_waiting_{k}", {}) for k in ("area", "vessels")]
    check(
        f"{path.name}: both texts, with the name",
        all("{name}" in t.get("title", "") and t.get("description") for t in texts),
    )

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
