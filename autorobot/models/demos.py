"""Fixed designs for Scripted replay. No model made them. They show how a run works and test the app.

Every example is a list of turns: (text, [(tool, arguments), ...]). The first versions have mistakes on purpose, so you can see a report and a fix.
"""
from __future__ import annotations

SERVO = "robotis/xc330-m288-t"        # the demos always use this one; the tasks themselves name no servo


def _base(height: str = "axis_h", extra: list | None = None, size=(64, 56, 4)) -> dict:
    """A plate with an upright wall. The back of the servo sits on the wall, its shaft points to +y at exactly `height`."""
    return {
        "title": "Base",
        "features": [
            {"id": "foot", "shape": "plate", "size": list(size), "r": 6, "at": [0, 8, 0]},
            {"id": "wall", "shape": "box", "size": [34, 5, f"{height} + 12"], "at": [0, -2.5, 0]},
            {"id": "rib", "shape": "box", "size": [4, 16, 14], "at": [15, 7.5, 3.5]},
            {"id": "rib2", "shape": "box", "size": [4, 16, 14], "at": [-15, 7.5, 3.5]},
            {"id": "servo_holes", "shape": "mount", "frame": "servo", "for": f"{SERVO}:back", "depth": 5},
            *(extra or []),
        ],
        "interfaces": {
            "ground": {"at": [0, 8, 0], "z": [0, 0, -1]},
            "servo": {"at": [0, 0, f"{height} - 7"], "z": [0, 1, 0], "x": [-1, 0, 0]},
        },
    }


def _swing() -> list:
    link = lambda w: {  # noqa: E731
        "title": "Swing link",
        "features": [
            {"id": "bar", "shape": "bar", "length": "link_len", "width": w, "thickness": "link_t"},
            {"id": "horn_holes", "shape": "mount", "frame": "hub", "for": f"{SERVO}:output", "depth": "link_t"},
        ],
        "interfaces": {"hub": {"at": [0, 0, 0], "z": [0, 0, -1], "x": [1, 0, 0]}, "tip": {"at": ["link_len", 0, "link_t"], "z": [0, 0, 1]}},
    }
    sweep = lambda a: {"duration": 5, "tracks": {"swing": [[0, -a], [2.5, a], [5, -a]]}}  # noqa: E731
    return [
        ("First, look up the servo’s interfaces in the library.", [("library_get", {"id": SERVO})]),
        ("The base is a plate with an upright, and the back of the servo sits against the upright. The swing link mounts straight onto the horn and points up at 0°.", [
            ("set_params", {"params": {"axis_h": 40, "link_len": 120, "link_t": 4}}),
            ("put_part", {"id": "base", "part": _base()}),
            ("put_part", {"id": "link", "part": link(16)}),
            ("put_instance", {"id": "base", "part": "base"}),
            ("put_instance", {"id": "servo", "lib": SERVO}),
            ("put_instance", {"id": "link", "part": "link"}),
            ("put_connection", {"id": "mount", "connection": {"type": "fixed", "a": "base.servo", "b": "servo.back"}}),
            ("put_connection", {"id": "swing", "connection": {"type": "revolute", "a": "servo.output", "b": "link.hub", "angle": 90, "limits": [-90, 90], "actuator": "servo"}}),
            ("set_motion", sweep(50)),
        ]),
        ("", [("submit_design", {"summary": "First version: base plus a 16 mm wide swing link"})]),
        ("The wall outside the horn holes is too thin. Widen the swing link to 20 mm.", [("put_part", {"id": "link", "part": link(20)}), ("submit_design", {"summary": "Swing link widened to 20 mm"})]),
        ("The travel is only 100°. Increase the swing to ±62°.", [("set_motion", sweep(62)), ("submit_design", {"summary": "Swing increased to ±62°"})]),
    ]


def _arm() -> list:
    upper = {
        "title": "Upper arm",
        "features": [
            {"id": "bar", "shape": "bar", "length": "upper_len", "width": 20, "thickness": "arm_t"},
            {"id": "pad", "shape": "plate", "size": [40, 24, "arm_t"], "r": 4, "at": ["upper_len - 7", 0, 0]},
            {"id": "horn_holes", "shape": "mount", "frame": "hub", "for": f"{SERVO}:output", "depth": "arm_t"},
            {"id": "elbow_holes", "shape": "mount", "frame": "elbow", "for": f"{SERVO}:back", "depth": "arm_t"},
        ],
        "interfaces": {"hub": {"at": [0, 0, 0], "z": [0, 0, -1], "x": [1, 0, 0]},
                       "elbow": {"at": ["upper_len - 7", 0, "arm_t"], "z": [0, 0, 1], "x": [0, -1, 0]}},
    }
    fore = {
        "title": "Forearm",
        "features": [
            {"id": "bar", "shape": "bar", "length": "fore_len", "width": 20, "thickness": "arm_t"},
            {"id": "horn_holes", "shape": "mount", "frame": "hub", "for": f"{SERVO}:output", "depth": "arm_t"},
        ],
        "interfaces": {"hub": {"at": [0, 0, 0], "z": [0, 0, -1], "x": [1, 0, 0]}, "tip": {"at": ["fore_len", 0, "arm_t"], "z": [0, 0, 1]}},
    }
    circle = {"frame": "forearm.tip", "plane": "xz", "circle": {"center": [90, 110], "r": 25}, "start": {"shoulder": -70, "elbow": 80}}
    return [
        ("Two servos in series: the first on the base, the second at the end of the upper arm. Check the interfaces first.", [("library_get", {"id": SERVO})]),
        ("", [
            ("set_params", {"params": {"axis_h": 40, "upper_len": 60, "fore_len": 60, "arm_t": 4}}),
            ("put_part", {"id": "base", "part": _base(size=(80, 90, 4))}),
            ("put_part", {"id": "upper", "part": upper}), ("put_part", {"id": "fore", "part": fore}),
            ("put_instance", {"id": "base", "part": "base"}), ("put_instance", {"id": "servo1", "lib": SERVO}),
            ("put_instance", {"id": "upper", "part": "upper"}), ("put_instance", {"id": "servo2", "lib": SERVO}),
            ("put_instance", {"id": "forearm", "part": "fore"}),
            ("put_connection", {"id": "m1", "connection": {"type": "fixed", "a": "base.servo", "b": "servo1.back"}}),
            ("put_connection", {"id": "shoulder", "connection": {"type": "revolute", "a": "servo1.output", "b": "upper.hub", "angle": 180, "limits": [-180, 30], "actuator": "servo1"}}),
            ("put_connection", {"id": "m2", "connection": {"type": "fixed", "a": "upper.elbow", "b": "servo2.back"}}),
            ("put_connection", {"id": "elbow", "connection": {"type": "revolute", "a": "servo2.output", "b": "forearm.hub", "angle": 90, "limits": [-150, 150], "actuator": "servo2"}}),
        ]),
        ("Solve the joint motion for the circle in the task.", [("plan_motion", {**circle, "duration": 7})]),
        ("The workspace is too small to reach the far side of the circle. Lengthen both links to 80 mm and solve again.", [("set_params", {"params": {"upper_len": 80, "fore_len": 80}}), ("plan_motion", {**circle, "duration": 7})]),
        ("", [("submit_design", {"summary": "Planar arm with two 80 mm links"})]),
    ]


def _gripper() -> list:
    base = _base(size=(120, 64, 4), extra=[
        {"id": "post", "shape": "box", "size": [16, 26, "axis_h + 8"], "at": ["ground_len", 13, 0]},
        {"id": "pin4", "shape": "cylinder", "frame": "pivot", "d": "pin_d", "h": 4.6},
        {"id": "jaw_post", "shape": "box", "size": [8, 18, "axis_h + finger_len + 6"], "at": ["jaw_x + 4", 21, 0]},
    ])
    base["features"][0]["at"] = [26, 8, 0]
    base["interfaces"]["ground"]["at"] = [26, 8, 0]
    base["interfaces"]["pivot"] = {"at": ["ground_len", 26, "axis_h"], "z": [0, 1, 0], "x": [1, 0, 0]}
    base["interfaces"]["jaw"] = {"at": ["jaw_x", 28, "axis_h + finger_len"], "z": [-1, 0, 0]}
    crank = {
        "title": "Crank",
        "features": [
            {"id": "hub", "shape": "cylinder", "d": 20, "h": 4},
            {"id": "arm", "shape": "bar", "length": "crank_len", "width": 11, "thickness": 4},
            {"id": "boss", "shape": "cylinder", "d": 9, "h": 2.7, "at": ["crank_len", 0, 3.8]},
            {"id": "pin", "shape": "cylinder", "frame": "pin", "d": "pin_d", "h": 4.6},
            {"id": "horn_holes", "shape": "mount", "frame": "hub", "for": f"{SERVO}:output", "depth": 4},
        ],
        "interfaces": {"hub": {"at": [0, 0, 0], "z": [0, 0, -1], "x": [1, 0, 0]}, "pin": {"at": ["crank_len", 0, 6.5], "z": [0, 0, 1], "x": [1, 0, 0]}},
    }
    coupler = {
        "title": "Link",
        "features": [
            {"id": "bar", "shape": "bar", "length": "coupler_len", "width": 12, "thickness": 4},
            {"id": "bore1", "shape": "hole", "frame": "e1", "d": "pin_d", "depth": 4, "fit": "slide"},
            {"id": "bore2", "shape": "hole", "frame": "e2", "d": "pin_d", "depth": 4, "fit": "slide"},
        ],
        "interfaces": {"e1": {"at": [0, 0, 0], "z": [0, 0, -1], "x": [1, 0, 0]}, "e2": {"at": ["coupler_len", 0, 0], "z": [0, 0, -1], "x": [1, 0, 0]}},
    }
    finger = lambda fit: {  # noqa: E731
        "title": "Moving finger",
        "features": [
            {"id": "bar", "shape": "bar", "length": "finger_len", "width": 12, "thickness": 4},
            {"id": "boss", "shape": "cylinder", "d": 9, "h": 2.7, "at": ["rocker_len", 0, 3.8]},
            {"id": "pin", "shape": "cylinder", "frame": "pin", "d": "pin_d", "h": 4.6},
            {"id": "bore", "shape": "hole", "frame": "pivot", "d": "pin_d", "depth": 4, "fit": fit},
        ],
        "interfaces": {"pivot": {"at": [0, 0, 0], "z": [0, 0, -1], "x": [1, 0, 0]}, "pin": {"at": ["rocker_len", 0, 6.5], "z": [0, 0, 1], "x": [1, 0, 0]},
                       "tip": {"at": ["finger_len", 6, 2], "z": [0, 1, 0], "x": [1, 0, 0]}},
    }
    sweep = {"duration": 4, "tracks": {"drive": [[0, -38], [2, 38], [4, -38]]}}
    conns = [
        ("m1", {"type": "fixed", "a": "base.servo", "b": "servo.back"}),
        ("drive", {"type": "revolute", "a": "servo.output", "b": "crank.hub", "angle": 90, "limits": [-60, 60], "actuator": "servo"}),
        ("j_crank", {"type": "revolute", "a": "crank.pin", "b": "coupler.e1", "guess": 66}),
        ("j_finger", {"type": "revolute", "a": "finger.pin", "b": "coupler.e2", "guess": 66}),
        ("j_ground", {"type": "revolute", "a": "base.pivot", "b": "finger.pivot", "guess": -90}),
    ]
    return [
        ("Single-servo four-bar: crank 14, rocker 28, with the moving finger extending from the rocker. The link length is chosen so the loop closes exactly when the crank and rocker both point up.", [
            ("set_params", {"params": {"axis_h": 40, "crank_len": 14, "rocker_len": 28, "ground_len": 32, "finger_len": 75, "pin_d": 5, "jaw_x": 62,
                                       "coupler_len": "sqrt(ground_len**2 + (rocker_len - crank_len)**2)"}}),
            ("put_part", {"id": "base", "part": base}), ("put_part", {"id": "crank", "part": crank}),
            ("put_part", {"id": "coupler", "part": coupler}), ("put_part", {"id": "finger", "part": finger("exact")}),
            *[("put_instance", {"id": i, "part": i}) for i in ("base", "crank", "coupler", "finger")],
            ("put_instance", {"id": "servo", "lib": SERVO}),
            *[("put_connection", {"id": i, "connection": c}) for i, c in conns],
            ("set_motion", sweep),
        ]),
        ("", [("submit_design", {"summary": "First version of the four-bar gripper"})]),
        ("The moving finger’s hinge hole has no clearance. Switch to a slide fit so the compiler enlarges it for the printer.", [("put_part", {"id": "finger", "part": finger("slide")}), ("submit_design", {"summary": "Moving finger hinge changed to a slide fit"})]),
    ]


LINK_SCRIPT = f'''L, W, T = 120, 20, 4
b = bar(L, W, T)
b = mount(b, "{SERVO}:output", at=(0, 0, 0), z=(0, 0, -1), x=(1, 0, 0), depth=T)
interface("hub", at=(0, 0, 0), z=(0, 0, -1), x=(1, 0, 0))
interface("tip", at=(L, 0, T))
print("link volume", round(volume(b)), "mm3")
done(b)
'''


def _swing_script() -> list:
    """The swing link again, with the link drawn by a script in the design tool instead of features."""
    return [
        ("First, look up the servo’s interfaces in the library.", [("library_get", {"id": SERVO})]),
        ("The base is a plate with an upright. The link is drawn by a script.", [
            ("set_params", {"params": {"axis_h": 40}}),
            ("put_part", {"id": "base", "part": _base()}),
            ("make_part", {"id": "link", "title": "Swing link", "script": LINK_SCRIPT}),
            ("put_instance", {"id": "base", "part": "base"}),
            ("put_instance", {"id": "servo", "lib": SERVO}),
            ("put_instance", {"id": "link", "part": "link"}),
            ("put_connection", {"id": "mount", "connection": {"type": "fixed", "a": "base.servo", "b": "servo.back"}}),
            ("put_connection", {"id": "swing", "connection": {"type": "revolute", "a": "servo.output", "b": "link.hub", "angle": 90, "limits": [-90, 90], "actuator": "servo"}}),
            ("set_motion", {"duration": 5, "tracks": {"swing": [[0, -62], [2.5, 62], [5, -62]]}}),
        ]),
        ("", [("submit_design", {"summary": "Base from features, swing link from a script"})]),
    ]


DEMOS = {"swing-link": _swing, "planar-arm": _arm, "gripper": _gripper, "swing-link-script": _swing_script}


def demo(task_id: str) -> list | None:
    f = DEMOS.get(task_id)
    return f() if f else None
