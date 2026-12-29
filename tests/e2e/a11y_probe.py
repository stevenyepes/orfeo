"""The rig's own reader of the fixture's accessibility tree, run as a program over the
bus `AT_SPI_BUS_ADDRESS` names: libatspi keeps one connection per process, so the
test process, which may face several rigs, never imports it.

`a11y_probe.py PID` prints the app's controls as JSON (name, role, the box in window
coordinates, how many actions); `a11y_probe.py PID --press NAME` runs the named
control's first action. It exits 3 while the app is not on the bus yet."""

import json
import sys

import gi

gi.require_version("Atspi", "2.0")
# The typelibs are generated at run time: only pygobject-stubs describes them.
from gi.repository import Atspi  # noqa: E402  # pyright: ignore[reportMissingModuleSource]

NOT_YET = 3


def controls(node: Atspi.Accessible) -> list[Atspi.Accessible]:
    found: list[Atspi.Accessible] = []
    for index in range(node.get_child_count()):
        child = node.get_child_at_index(index)
        found.append(child)
        found.extend(controls(child))
    return found


def described(node: Atspi.Accessible) -> dict[str, object]:
    box = node.get_extents(Atspi.CoordType.WINDOW)
    action = node.get_action_iface()
    return {
        "name": node.get_name(),
        "role": node.get_role_name(),
        "box": [box.x, box.y, box.width, box.height],
        "actions": action.get_n_actions(),
    }


def main(argv: list[str]) -> int:
    pid = int(argv[0])
    desktop = Atspi.get_desktop(0)
    apps = [desktop.get_child_at_index(i) for i in range(desktop.get_child_count())]
    app = next((a for a in apps if a.get_process_id() == pid), None)
    if app is None:
        return NOT_YET
    nodes = [n for n in controls(app) if n.get_name()]
    if argv[1:2] == ["--press"]:
        target = next(n for n in nodes if n.get_name() == argv[2])
        return 0 if target.get_action_iface().do_action(0) else 1
    print(json.dumps([described(n) for n in nodes], ensure_ascii=False))  # noqa: T201
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
