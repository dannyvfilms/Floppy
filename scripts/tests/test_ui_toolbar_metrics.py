# ruff: noqa: S101
import unittest

from scripts.ui_toolbar_metrics import (
    intersect,
    line_result,
    menu_result,
    movement,
    reachability_result,
)


def rect(x, y, w, h):
    return {"x": x, "y": y, "w": w, "h": h}


class ToolbarMetricsTests(unittest.TestCase):
    def test_line_requires_positive_height(self):
        assert line_result([rect(0, 0, 20, 44), rect(30, 43, 20, 44)])["status"] == "pass"
        assert line_result([rect(0, 0, 20, 44), rect(30, 44, 20, 44)])["status"] == "fail"
        assert line_result([])["status"] == "unmeasured"


    def test_menu_placement_and_unknown_space(self):
        trigger, available = rect(40, 30, 50, 44), rect(0, 0, 390, 800)
        assert menu_result(trigger, rect(45, 74, 100, 200), available, 200)["status"] == "pass"
        assert menu_result(trigger, rect(45, 73, 100, 200), available, 200)["status"] == "fail"
        assert menu_result(trigger, rect(90, 74, 100, 200), available, 200)["status"] == "fail"
        assert menu_result(trigger, rect(45, 74, 100, 200), available, 800)["status"] == "review"
        assert menu_result(trigger, rect(45, 74, 100, 200), available, None)["status"] == "review"
        assert menu_result(trigger, rect(45, 74, 100, 200), available, 200, system_owned=True)["status"] == "review"
        assert intersect(available, rect(20, 30, 100, 200)) == rect(20, 30, 100, 200)
        assert reachability_result(None)["status"] == "unmeasured"
        assert reachability_result(False)["status"] == "fail"


    def test_movement_requires_settled_comparable_frames(self):
        def frames(top, **kwargs):
            return [dict(id="item-1", top=top, ready=True, context="same", **kwargs) for _ in range(3)]

        assert movement(frames(10), frames(10.5), 2)["status"] == "pass"
        assert movement(frames(10), frames(12), 2)["status"] == "warn"
        changed = frames(10)
        changed[1]["id"] = "item-2"
        assert movement(frames(10), changed, 2)["status"] == "inconclusive"
        changed = frames(10)
        changed[1]["ready"] = False
        assert movement(frames(10), changed, 2)["status"] == "inconclusive"
        changed = frames(10)
        changed[1]["top"] = 12
        assert movement(frames(10), changed, 2)["status"] == "inconclusive"

