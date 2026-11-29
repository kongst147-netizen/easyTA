"""Tour steps, sample lookup, and placement in window-local integer rectangles."""
import sys
from pathlib import Path
from typing import NamedTuple

from ..panels.legend_geometry import rect_intersection


class TourStep(NamedTuple):
    id: str
    anchor: str
    preferred_side: str

    def text_key(self, field):
        return f"onboarding_{self.id}_{field}"


TOUR_STEPS = (
    TourStep("controls", "controls_panel", "left"),
    TourStep("heat", "heat_panel", "right"),
    TourStep("tr", "tr_panel", "left"),
    TourStep("bl", "bl_panel", "right"),
    TourStep("menubar", "menuBar", "bottom"),
    TourStep("statusbar", "statusBar", "top"),
)


def find_sample_csv_path():
    """Return the first bundled or repository sample CSV, if available."""
    roots = [Path(__file__).resolve().parents[4], Path(sys.executable).resolve().parent]
    if getattr(sys, "_MEIPASS", None):
        roots.append(Path(sys._MEIPASS))
    roots.append(Path.cwd())
    for root in roots:
        path = root / "examples" / "synthetic-ta.csv"
        if path.is_file():
            return path
    return None


class StepLayout(NamedTuple):
    card_rect: tuple
    leader_points: tuple


def _clamp(value, lower, upper):
    return max(lower, min(value, upper))


def _leader_points(anchor, card, side):
    ax, ay, aw, ah = anchor
    cx, cy, cw, ch = card
    if side in ("left", "right"):
        start_x, end_x = (ax, cx + cw) if side == "left" else (ax + aw, cx)
        start_y = _clamp(cy + ch // 2, ay, ay + ah)
        end_y = _clamp(start_y, cy, cy + ch)
    else:
        start_y, end_y = (ay, cy + ch) if side == "top" else (ay + ah, cy)
        start_x = _clamp(cx + cw // 2, ax, ax + aw)
        end_x = _clamp(start_x, cx, cx + cw)
    return ((start_x, start_y), (end_x, end_y))


def compute_step_layout(window_rect, anchor_rect, card_size, preferred_side, margin=12, gap=14):
    """Place the card clear of the anchor, with least overlap if space is constrained."""
    wx, wy, ww, wh = window_rect
    ax, ay, aw, ah = anchor_rect
    margin_x = min(margin, max(0, (ww - 1) // 2))
    margin_y = min(margin, max(0, (wh - 1) // 2))
    left, top = wx + margin_x, wy + margin_y
    right, bottom = wx + ww - margin_x, wy + wh - margin_y
    width = min(card_size[0], max(0, right - left))
    height = min(card_size[1], max(0, bottom - top))

    x = _clamp(ax + (aw - width) // 2, left, right - width)
    y = _clamp(ay + (ah - height) // 2, top, bottom - height)
    positions = {
        "left": (ax - gap - width, y),
        "right": (ax + aw + gap, y),
        "top": (x, ay - gap - height),
        "bottom": (x, ay + ah + gap),
    }
    sides = (preferred_side, *(side for side in positions if side != preferred_side))
    fallback = []
    for side in sides:
        x, y = positions[side]
        cx = _clamp(x, left, right - width)
        cy = _clamp(y, top, bottom - height)
        card = (cx, cy, width, height)
        if (cx, cy) == (x, y):
            return StepLayout(card, _leader_points(anchor_rect, card, side))
        _, _, overlap_w, overlap_h = rect_intersection(card, anchor_rect)
        fallback.append((overlap_w * overlap_h, abs(x - cx) + abs(y - cy), card, side))
    overlap, _, card, side = min(fallback, key=lambda item: item[:2])
    return StepLayout(card, _leader_points(anchor_rect, card, side) if not overlap else ())
