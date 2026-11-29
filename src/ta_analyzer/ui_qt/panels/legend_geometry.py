# -*- coding: utf-8 -*-
"""Pure-Python geometry helpers for floating legend placement and clamping.

All rectangles are ``(x, y, width, height)`` integer tuples so placement,
reachability, and drag clamping stay unit-testable without Qt DLLs.
"""

FLOATING_MARGIN = 12
HEADER_HEIGHT = 24


def rect_intersection(a, b):
    """Return the intersection ``(x, y, w, h)`` of two rectangles, or zero rect."""
    ax, ay, aw, ah = int(a[0]), int(a[1]), int(a[2]), int(a[3])
    bx, by, bw, bh = int(b[0]), int(b[1]), int(b[2]), int(b[3])
    if aw <= 0 or ah <= 0 or bw <= 0 or bh <= 0:
        return (0, 0, 0, 0)
    x0 = max(ax, bx)
    y0 = max(ay, by)
    x1 = min(ax + aw, bx + bw)
    y1 = min(ay + ah, by + bh)
    iw = max(0, x1 - x0)
    ih = max(0, y1 - y0)
    if iw <= 0 or ih <= 0:
        return (0, 0, 0, 0)
    return (x0, y0, iw, ih)


def rect_contains(outer, inner):
    """Return True when both rects are non-empty and ``inner`` fits inside ``outer``."""
    ox, oy, ow, oh = int(outer[0]), int(outer[1]), int(outer[2]), int(outer[3])
    ix, iy, iw, ih = int(inner[0]), int(inner[1]), int(inner[2]), int(inner[3])
    if ow <= 0 or oh <= 0 or iw <= 0 or ih <= 0:
        return False
    return (ix >= ox and iy >= oy
            and ix + iw <= ox + ow and iy + ih <= oy + oh)


def rect_intersects(a, b):
    """Return True when two rectangles overlap with non-zero area."""
    _, _, iw, ih = rect_intersection(a, b)
    return iw > 0 and ih > 0


def _point_in_rect(point, rect):
    px, py = int(point[0]), int(point[1])
    rx, ry, rw, rh = int(rect[0]), int(rect[1]), int(rect[2]), int(rect[3])
    return rw > 0 and rh > 0 and rx <= px < rx + rw and ry <= py < ry + rh


def is_floating_rect_reachable(win_rect, screen_rects, margin=FLOATING_MARGIN,
                               header_height=HEADER_HEIGHT):
    """Return True if enough of the floating legend card & drag header are on-screen."""
    if not screen_rects:
        return True
    x, y, w, h = int(win_rect[0]), int(win_rect[1]), int(win_rect[2]), int(win_rect[3])
    if w <= 0 or h <= 0:
        return False
    margin = int(margin)
    card_x = x + margin
    card_y = y + margin
    card_w = max(1, w - 2 * margin)
    card_h = max(1, h - 2 * margin)
    card = (card_x, card_y, card_w, card_h)
    hdr_h = min(max(1, int(header_height)), card_h)
    header = (card_x, card_y, card_w, hdr_h)
    min_w = min(48, card_w)
    min_hdr_h = min(16, hdr_h)
    min_card_h = min(36, card_h)
    for sr in screen_rects:
        _, _, hw, hh = rect_intersection(header, sr)
        _, _, cw, ch = rect_intersection(card, sr)
        if hw >= min_w and hh >= min_hdr_h and cw >= min_w and ch >= min_card_h:
            return True
    return False


def nearest_screen_rect(point, screen_rects, fallback=(0, 0, 1920, 1080)):
    """Return the screen rect containing ``point``, or the closest screen rect."""
    if not screen_rects:
        return tuple(int(v) for v in fallback)
    px, py = int(point[0]), int(point[1])
    for sr in screen_rects:
        sx, sy, sw, sh = int(sr[0]), int(sr[1]), int(sr[2]), int(sr[3])
        if _point_in_rect((px, py), (sx, sy, sw, sh)):
            return (sx, sy, sw, sh)
    best_sr = None
    best_dist2 = None
    for sr in screen_rects:
        sx, sy, sw, sh = int(sr[0]), int(sr[1]), int(sr[2]), int(sr[3])
        cx = max(sx, min(px, sx + max(1, sw) - 1))
        cy = max(sy, min(py, sy + max(1, sh) - 1))
        dist2 = (px - cx) ** 2 + (py - cy) ** 2
        if best_dist2 is None or dist2 < best_dist2:
            best_dist2 = dist2
            best_sr = (sx, sy, sw, sh)
    return best_sr if best_sr is not None else tuple(int(v) for v in fallback)


def clamp_floating_pos(pos, size, screen_rect, margin=FLOATING_MARGIN):
    """Clamp a floating legend window so its visible card stays within ``screen_rect``."""
    x, y = int(pos[0]), int(pos[1])
    w, h = max(1, int(size[0])), max(1, int(size[1]))
    sx, sy, sw, sh = (int(screen_rect[0]), int(screen_rect[1]),
                      int(screen_rect[2]), int(screen_rect[3]))
    margin = int(margin)
    min_x = sx - margin
    max_x = sx + sw - w + margin
    cx = min_x if max_x < min_x else max(min_x, min(x, max_x))
    min_y = sy - margin
    max_y = sy + sh - h + margin
    cy = min_y if max_y < min_y else max(min_y, min(y, max_y))
    return (int(cx), int(cy))


def clamp_drag_pos(pos, size, cursor_pos, screen_rects,
                   margin=FLOATING_MARGIN, header_height=HEADER_HEIGHT):
    """Keep dragged floating legends reachable while allowing smooth cross-screen moves."""
    if not screen_rects:
        return (int(pos[0]), int(pos[1]))
    proposed = (int(pos[0]), int(pos[1]),
                max(1, int(size[0])), max(1, int(size[1])))
    if is_floating_rect_reachable(proposed, screen_rects,
                                  margin=margin, header_height=header_height):
        return (proposed[0], proposed[1])
    target_sr = nearest_screen_rect(cursor_pos, screen_rects)
    return clamp_floating_pos(
        (proposed[0], proposed[1]),
        (proposed[2], proposed[3]),
        target_sr,
        margin=margin,
    )


def choose_floating_legend_pos(main_rect, win_size, avail_rect,
                               occupied_rect=None, margin=FLOATING_MARGIN):
    """Choose an initial on-screen position next to ``main_rect`` avoiding ``occupied_rect``."""
    mx, my, mw, _mh = (int(main_rect[0]), int(main_rect[1]),
                       int(main_rect[2]), int(main_rect[3]))
    width, height = max(1, int(win_size[0])), max(1, int(win_size[1]))
    ax, ay, aw, ah = (int(avail_rect[0]), int(avail_rect[1]),
                      int(avail_rect[2]), int(avail_rect[3]))
    margin = int(margin)
    top = my + 40 - margin
    if ah >= height:
        top = max(ay, min(top, ay + ah - height))
    else:
        top = ay - margin
    right_x = mx + mw + 8 - margin
    left_x = mx - width - 8 + margin
    fallback_x = max(ax, ax + aw - width - 8)
    fallback = (fallback_x, top)

    has_occ = (occupied_rect is not None and len(occupied_rect) == 4
               and int(occupied_rect[2]) > 0 and int(occupied_rect[3]) > 0)
    occ = tuple(int(v) for v in occupied_rect) if has_occ else None

    positions = [(right_x, top), (left_x, top)]
    if occ is not None:
        positions.extend([
            (right_x, occ[1] + occ[3] + 8),
            (left_x, occ[1] + occ[3] + 8),
        ])
    positions.append(fallback)
    if occ is not None:
        positions.extend([
            (occ[0] - width - 8, top),
            (occ[0] + occ[2] + 8, top),
            (fallback_x, occ[1] + occ[3] + 8),
        ])

    for px, py in positions:
        cand = (px, py, width, height)
        if rect_contains((ax, ay, aw, ah), cand) and (
                occ is None or not rect_intersects(occ, cand)):
            return (int(px), int(py))
    return clamp_floating_pos(fallback, (width, height), (ax, ay, aw, ah),
                              margin=margin)


def _card_covered_by_screens(card, screen_rects):
    if not screen_rects:
        return True
    if len(screen_rects) == 1:
        return rect_contains(screen_rects[0], card)
    cx0, cy0, cw, ch = card
    cx1 = cx0 + max(1, cw) - 1
    cy1 = cy0 + max(1, ch) - 1
    corners = ((cx0, cy0), (cx1, cy0), (cx0, cy1), (cx1, cy1))
    return all(any(_point_in_rect(pt, sr) for sr in screen_rects)
               for pt in corners)


def resolve_floating_legend_pos(current_rect, win_size, placed, main_rect,
                                avail_rect, screen_rects, occupied_rect=None,
                                margin=FLOATING_MARGIN,
                                header_height=HEADER_HEIGHT):
    """Return ``(new_x, new_y, needs_move, new_placed)`` for a floating legend."""
    if not placed:
        px, py = choose_floating_legend_pos(
            main_rect, win_size, avail_rect,
            occupied_rect=occupied_rect, margin=margin,
        )
        return (int(px), int(py), True, True)

    cand = (int(current_rect[0]), int(current_rect[1]),
            max(1, int(win_size[0])), max(1, int(win_size[1])))
    if screen_rects and not is_floating_rect_reachable(
            cand, screen_rects, margin=margin, header_height=header_height):
        px, py = choose_floating_legend_pos(
            main_rect, win_size, avail_rect,
            occupied_rect=occupied_rect, margin=margin,
        )
        return (int(px), int(py), True, True)

    margin_i = int(margin)
    card = (cand[0] + margin_i, cand[1] + margin_i,
            max(1, cand[2] - 2 * margin_i), max(1, cand[3] - 2 * margin_i))
    if screen_rects and not _card_covered_by_screens(card, screen_rects):
        anchor = (cand[0] + cand[2] // 2,
                  cand[1] + margin_i + int(header_height) // 2)
        target_sr = nearest_screen_rect(anchor, screen_rects, fallback=avail_rect)
        cx, cy = clamp_floating_pos(
            (cand[0], cand[1]), (cand[2], cand[3]), target_sr, margin=margin_i)
        return (int(cx), int(cy), (cx != cand[0] or cy != cand[1]), True)

    return (cand[0], cand[1], False, True)
