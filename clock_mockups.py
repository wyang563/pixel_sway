"""Interactive 4-board HUB75 emulator comparing 4 'Build-Up' Tidbyt Clock designs on 64x96.

Every design centers on the iconic Tidbyt mechanic where numbers slowly build up
piece-by-piece, pixel-by-pixel, or grain-by-grain into the final time.
"""

from __future__ import annotations

import argparse
import base64
import http.server
import json
import math
import socketserver
import webbrowser
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from frames import apply_pixel_mask, darkest_palette_index, encode_frame, load_disabled_pixels, write_png
from weather_mockups import (
    FONT_3X5,
    HEIGHT,
    WIDTH,
    draw_hline,
    fill_rect,
    set_px,
)

DISABLED_PIXELS = load_disabled_pixels()

# ---------------------------------------------------------------------------
# Time-of-day scenarios
# ---------------------------------------------------------------------------

SCENARIOS = {
    "morning": {
        "name": "Morning (8:24 AM)",
        "hour24": 8,
        "minute": 24,
        "dow_str": "WED",
        "month_str": "DEC",
        "day": 9,
        "phase": "morning",
    },
    "afternoon": {
        "name": "Afternoon (2:45 PM)",
        "hour24": 14,
        "minute": 45,
        "dow_str": "WED",
        "month_str": "DEC",
        "day": 9,
        "phase": "afternoon",
    },
    "sunset": {
        "name": "Golden Hour (5:38 PM)",
        "hour24": 17,
        "minute": 38,
        "dow_str": "WED",
        "month_str": "DEC",
        "day": 9,
        "phase": "sunset",
    },
    "night": {
        "name": "Late Night (10:14 PM)",
        "hour24": 22,
        "minute": 14,
        "dow_str": "WED",
        "month_str": "DEC",
        "day": 9,
        "phase": "night",
    },
}


# ---------------------------------------------------------------------------
# Helpers & Crisp Bitmap / Geometric Digit Masks
# ---------------------------------------------------------------------------


def draw_text(
    buf: list[int],
    x: int,
    y: int,
    text: str,
    color: int,
    font: dict[str, tuple[str, ...]] = FONT_3X5,
    spacing: int = 1,
) -> int:
    cx = x
    for ch in text.upper():
        glyph = font.get(ch, font[" "])
        for gy, row in enumerate(glyph):
            for gx, bit in enumerate(row):
                if bit == "1":
                    set_px(buf, cx + gx, y + gy, color)
        cx += len(glyph[0]) + spacing
    return cx - spacing


def fill_rounded_rect(buf: list[int], x: int, y: int, w: int, h: int, r: int, color: int) -> None:
    for py in range(y, y + h):
        for px in range(x, x + w):
            dx = (x + r) - px if px < x + r else (px - (x + w - r - 1) if px >= x + w - r else 0)
            dy = (y + r) - py if py < y + r else (py - (y + h - r - 1) if py >= y + h - r else 0)
            if dx == 0 or dy == 0 or (dx * dx + dy * dy) <= r * r:
                set_px(buf, px, py, color)


_SEG_DIGITS: dict[str, set[str]] = {
    "0": {"T", "B", "TL", "TR", "BL", "BR"},
    "1": {"ONE"},
    "2": {"T", "M", "B", "TR", "BL"},
    "3": {"T", "M", "B", "TR", "BR"},
    "4": {"M", "TL", "TR", "BR"},
    "5": {"T", "M", "B", "TL", "BR"},
    "6": {"T", "M", "B", "TL", "BL", "BR"},
    "7": {"T", "TR", "BR"},
    "8": {"T", "M", "B", "TL", "TR", "BL", "BR"},
    "9": {"T", "M", "B", "TL", "TR", "BR"},
}


def build_geo_mask(ch: str, w: int, h: int, t: int, bevel: int = 2) -> list[list[bool]]:
    """Return boolean (h x w) pixel mask for a crisp rounded geometric digit."""
    mask = [[False] * w for _ in range(h)]
    segs = _SEG_DIGITS.get(ch)
    if not segs:
        return mask

    def fill_box(x0: int, y0: int, bw: int, bh: int) -> None:
        for py in range(max(0, y0), min(h, y0 + bh)):
            for px in range(max(0, x0), min(w, x0 + bw)):
                mask[py][px] = True

    mid_y = (h - t) // 2
    if "ONE" in segs:
        stem_x = (w - t) // 2 + 1
        fill_box(stem_x, 0, t, h)
        flag_w = max(2, t)
        fill_box(max(0, stem_x - flag_w), 1, flag_w, t - 1 if t >= 3 else t)
        fill_box(max(0, stem_x - max(2, t - 1)), h - t, t + max(2, t - 1) * 2 - 1, t)
    else:
        if "T" in segs:
            fill_box(0, 0, w, t)
        if "M" in segs:
            fill_box(0, mid_y, w, t)
        if "B" in segs:
            fill_box(0, h - t, w, t)
        if "TL" in segs:
            fill_box(0, 0, t, mid_y + t)
        if "TR" in segs:
            fill_box(w - t, 0, t, mid_y + t)
        if "BL" in segs:
            fill_box(0, mid_y, t, h - mid_y)
        if "BR" in segs:
            fill_box(w - t, mid_y, t, h - mid_y)

        def shave(cx: int, cy: int, dx: int, dy: int, rad: int) -> None:
            for j in range(rad):
                for i in range(rad - j):
                    px, py = cx + dx * i, cy + dy * j
                    if 0 <= px < w and 0 <= py < h:
                        mask[py][px] = False

        if bevel >= 1:
            if "T" in segs and ch not in ("5", "7"):
                shave(0, 0, 1, 1, bevel)
            if "T" in segs and ch != "7":
                shave(w - 1, 0, -1, 1, bevel)
            if "B" in segs and ch != "2":
                shave(0, h - 1, 1, -1, bevel)
                shave(w - 1, h - 1, -1, -1, bevel)
            if ch in ("3", "8", "9"):
                mask[mid_y][w - 1] = False
                mask[mid_y + t - 1][w - 1] = False
            if ch in ("6", "8"):
                mask[mid_y][0] = False
            if ch == "2":
                mask[mid_y][0] = False
                mask[mid_y + t - 1][w - 1] = False
            elif ch == "5":
                mask[mid_y + t - 1][0] = False
                mask[mid_y][w - 1] = False

    return mask


def mask_outline(mask: list[list[bool]]) -> list[tuple[int, int]]:
    """Return border pixels inside the digit mask for crisp blueprint / glass shell outlines."""
    h, w = len(mask), len(mask[0])
    pts: list[tuple[int, int]] = []
    for y in range(h):
        for x in range(w):
            if not mask[y][x]:
                continue
            if (
                x == 0
                or y == 0
                or x == w - 1
                or y == h - 1
                or not mask[y - 1][x]
                or not mask[y + 1][x]
                or not mask[y][x - 1]
                or not mask[y][x + 1]
            ):
                pts.append((x, y))
    return pts


# ---------------------------------------------------------------------------
# Exact 6x8 Acyclic Gravity-Drop Tetromino Tilings for Digits 0-9 (Option A)
# ---------------------------------------------------------------------------

DIGITS_6X8: dict[str, tuple[str, ...]] = {
    "0": ("######", "######", "##..##", "##..##", "##..##", "##..##", "######", "######"),
    "1": ("..##..", "####..", "..##..", "..##..", "..##..", "..##..", "######", ".####."),
    "2": ("######", "######", "....##", "######", "######", "##....", "######", "######"),
    "3": ("######", "######", "....##", "..####", "..####", "....##", "######", "######"),
    "4": ("##..##", "##..##", "##..##", "##..##", "######", "######", "....##", "....##"),
    "5": ("######", "######", "##....", "######", "######", "....##", "######", "######"),
    "6": ("####..", "######", "##....", "######", "######", "##..##", "######", "######"),
    "7": ("######", "######", "....##", "....##", "....##", "....##", "....##", "....##"),
    "8": ("######", "######", "##..##", "######", "######", "##..##", "######", "######"),
    "9": ("######", "######", "##..##", "######", "######", "....##", "######", "..####"),
}

_TETROMINO_BASE: dict[str, list[tuple[int, int]]] = {
    "I": [(0, 0), (1, 0), (2, 0), (3, 0)],
    "O": [(0, 0), (1, 0), (0, 1), (1, 1)],
    "T": [(0, 0), (1, 0), (2, 0), (1, 1)],
    "S": [(1, 0), (2, 0), (0, 1), (1, 1)],
    "Z": [(0, 0), (1, 0), (1, 1), (2, 1)],
    "J": [(0, 0), (0, 1), (1, 1), (2, 1)],
    "L": [(2, 0), (0, 1), (1, 1), (2, 1)],
}


def _rotations(cells: list[tuple[int, int]]) -> list[tuple[tuple[int, int], ...]]:
    out: set[tuple[tuple[int, int], ...]] = set()
    cur = cells
    for _ in range(4):
        mx = min(x for x, _ in cur)
        my = min(y for _, y in cur)
        out.add(tuple(sorted((x - mx, y - my) for x, y in cur)))
        cur = [(-y, x) for x, y in cur]
    return sorted(out)


_TETROMINO_SHAPES = [(name, rot) for name in ("T", "L", "J", "S", "Z", "I", "O") for rot in _rotations(_TETROMINO_BASE[name])]


def _drop_order_valid(sol: list[tuple[str, tuple[tuple[int, int], ...]]]):
    n = len(sol)
    after = [set() for _ in range(n)]
    indeg = [0] * n
    for i in range(n):
        for j in range(n):
            if i != j and any(xi == xj and yj < yi for (xi, yi) in sol[i][1] for (xj, yj) in sol[j][1]):
                if j not in after[i]:
                    after[i].add(j)
                    indeg[j] += 1
    order = []
    avail = [i for i in range(n) if indeg[i] == 0]
    while avail:
        avail.sort(key=lambda idx: (-max(y for _, y in sol[idx][1]), min(x for x, _ in sol[idx][1])))
        cur = avail.pop(0)
        order.append(sol[cur])
        for nxt in after[cur]:
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                avail.append(nxt)
    return order if len(order) == n else None


def _compute_tetromino_tiling(grid: tuple[str, ...]) -> list[tuple[str, tuple[tuple[int, int], ...]]]:
    cells = {(x, y) for y, row in enumerate(grid) for x, ch in enumerate(row) if ch == "#"}
    sol: list[tuple[str, tuple[tuple[int, int], ...]]] = []
    used = {k: 0 for k in _TETROMINO_BASE}

    def solve(rem: set[tuple[int, int]]) -> bool:
        if not rem:
            return _drop_order_valid(sol) is not None
        anchor = max(rem, key=lambda c: (c[1], -c[0]))
        cands = []
        for name, shape in _TETROMINO_SHAPES:
            for ox, oy in shape:
                dx, dy = anchor[0] - ox, anchor[1] - oy
                placed = tuple((x + dx, y + dy) for x, y in shape)
                if all(p in rem for p in placed):
                    cands.append((used[name] + (2 if name == "O" else 0), name, placed))
        cands.sort(key=lambda t: t[0])
        for _, name, placed in cands:
            used[name] += 1
            sol.append((name, placed))
            if solve(rem - set(placed)):
                return True
            sol.pop()
            used[name] -= 1
        return False

    assert solve(cells)
    ordered = _drop_order_valid(sol)
    assert ordered is not None
    return ordered


TETROMINO_TILINGS: dict[str, list[tuple[str, tuple[tuple[int, int], ...]]]] = {
    d: _compute_tetromino_tiling(g) for d, g in DIGITS_6X8.items()
}


# ---------------------------------------------------------------------------
# Timing model: Demo Loop (14s cycle: 10s build + 4s hold, ticks minute!)
#               vs Real 60s Pace (slow build across :00..:59)
# ---------------------------------------------------------------------------


def clock_state(sc: dict, tick: int, mode: str) -> tuple[int, int, int, str, float, int]:
    """Return (hour12, minute, display_sec, ampm, progress_0_to_1, phase_tick).

    tick advances at 10 Hz (100ms per tick).
    """
    if mode == "realtime":
        # 600 ticks = 60 seconds
        cycle = 600
        min_offset = tick // cycle
        sub = tick % cycle
        sec = sub // 10
        # Build steadily from 0s to 55s, hold solid for final 5s
        progress = min(1.0, sub / 550.0)
    else:
        # Demo loop: 140 ticks = 14 seconds (9.5s lively build + 4.5s admire finished time)
        cycle = 140
        min_offset = tick // cycle
        sub = tick % cycle
        sec = int((sub / cycle) * 60) % 60
        progress = min(1.0, sub / 95.0)

    total_min = (sc["hour24"] * 60 + sc["minute"] + min_offset) % (24 * 60)
    h24 = total_min // 60
    m = total_min % 60
    ampm = "AM" if h24 < 12 else "PM"
    h12 = h24 % 12 or 12
    return h12, m, sec, ampm, progress, sub


# ---------------------------------------------------------------------------
# OPTION A — Tetris Time (Classic Tidbyt Tetromino Drop Build)
# ---------------------------------------------------------------------------


def render_option_a(sc: dict, tick: int, mode: str):
    h12, m, sec, ampm, progress, sub = clock_state(sc, tick, mode)

    # Authentic Tetris 7-piece palette + crisp dark background & lock flash
    pal = (
        (0x00, 0x00, 0x00),  # 0: True black grout
        (0x09, 0x0C, 0x14),  # 1: Deep arcade bg
        (0x13, 0x19, 0x26),  # 2: Subtle digit bay grid
        (0x1E, 0x29, 0x3E),  # 3: Subtle hairline / rail track
        (0x00, 0xE5, 0xFF),  # 4: I - Cyan
        (0xFF, 0xD4, 0x26),  # 5: O - Yellow
        (0xB9, 0x5C, 0xFF),  # 6: T - Purple
        (0x2E, 0xE6, 0x6B),  # 7: S - Green
        (0xFF, 0x45, 0x57),  # 8: Z - Red
        (0x3B, 0x82, 0xF6),  # 9: J - Blue
        (0xFF, 0x8C, 0x24),  # 10: L - Orange
        (0xFF, 0xFF, 0xFF),  # 11: Lock flash / bright highlight
        (0x94, 0xA3, 0xB8),  # 12: Header date silver
        (0x52, 0x63, 0x7A),  # 13: Dim label
        (0xE2, 0xE8, 0xF0),  # 14: Bright seconds
        (0x1B, 0x24, 0x36),  # 15: Pill bg
    )

    piece_color = {"I": 4, "O": 5, "T": 6, "S": 7, "Z": 8, "J": 9, "L": 10}
    buf = [1] * (WIDTH * HEIGHT)

    # Top header: WED DEC 9    [PM]
    draw_text(buf, 5, 4, f"{sc['dow_str']} {sc['month_str']} {sc['day']}", 12)
    fill_rounded_rect(buf, 47, 3, 12, 7, 1, 15)
    draw_text(buf, 49, 4, ampm, 4)

    # 4 digit bays: HH on top (y=14..45), MM on bottom (y=50..81)
    # Each cell is 4x4 pixels (3x3 brick + 1px dark grout), 6x8 cells = 24x32px per digit!
    hh = f"{h12:02d}"
    mm = f"{m:02d}"
    bays = [
        (hh[0], 6, 14, 0.00),
        (hh[1], 34, 14, 0.08),
        (mm[0], 6, 50, 0.16),
        (mm[1], 34, 50, 0.24),
    ]

    def draw_brick(px: int, py: int, col: int, flash: bool = False) -> None:
        c = 11 if flash else col
        fill_rect(buf, px, py, 3, 3, c)
        # Tiny top-left specular pip for classic Tetris brick polish
        if not flash:
            set_px(buf, px, py, 11 if col in (4, 5, 7) else col)
            # Keep specular subtle so 4x4 bricks stay saturated and readable
            set_px(buf, px, py, c)
            # Crisp dark bottom/right grout already comes from 3x3 inside 4x4 cell

    # Subtle stage dividers
    draw_hline(buf, 5, 58, 47, 3)

    for ch, bx, by, delay in bays:
        # Very faint empty Tetris well grid dots inside each 6x8 bay
        for gy in range(8):
            for gx in range(6):
                set_px(buf, bx + gx * 4 + 1, by + gy * 4 + 1, 2)

        pieces = TETROMINO_TILINGS[ch]
        n = len(pieces)
        # Local progress for this digit bay (staggered slightly so all 4 build together organically!)
        local_p = max(0.0, min(1.0, (progress - delay) / max(0.01, 1.0 - 0.24)))
        stage = local_p * n

        for idx, (kind, cells) in enumerate(pieces):
            col = piece_color[kind]
            if idx + 1 <= stage:
                # Piece already landed! Brief 1-step white flash right on landing
                just_landed = (stage - (idx + 1)) < 0.18 and progress < 1.0
                for cx, cy in cells:
                    draw_brick(bx + cx * 4, by + cy * 4, col, flash=just_landed)
            elif idx <= stage < idx + 1:
                # Active falling tetromino! Drops smoothly from top of bay into its exact target cells
                frac = stage - idx
                # Ease slightly into snap
                drop_ease = min(1.0, frac / 0.85)
                min_cy = min(cy for _, cy in cells)
                # Start just above the top of this digit bay
                start_offset_px = -(min_cy * 4 + 4)
                cur_offset_px = int(round(start_offset_px * (1.0 - drop_ease)))
                for cx, cy in cells:
                    py = by + cy * 4 + cur_offset_px
                    # Clip cleanly inside this digit bay (so MM falling pieces don't overlap HH!)
                    if py >= by - 2:
                        for dy in range(3):
                            for dx in range(3):
                                if by <= py + dy < by + 32:
                                    set_px(buf, bx + cx * 4 + dx, py + dy, col)
                break  # Only one piece drops per digit bay at a time (true Tetris!)

    # Bottom progress rail + live seconds readout
    ry = 86
    draw_hline(buf, 4, 59, ry, 3)
    lit_w = int(round(progress * 55))
    for i in range(lit_w + 1):
        set_px(buf, 4 + i, ry, 4 if i >= lit_w - 4 else 9)
    set_px(buf, 4 + lit_w, ry, 11)

    draw_text(buf, 5, 89, "TETRIS", 13)
    draw_text(buf, 47, 89, f":{sec:02d}", 14)

    return pal, buf


# ---------------------------------------------------------------------------
# OPTION B — Pixel Drop (Minimalist Two-Tone Comet Rain Build)
# ---------------------------------------------------------------------------


def render_option_b(sc: dict, tick: int, mode: str):
    h12, m, sec, ampm, progress, _ = clock_state(sc, tick, mode)
    phase = sc["phase"]

    if phase == "morning":
        hh_col, mm_col = (0xFF, 0xFA, 0xF0), (0xFF, 0xA6, 0x2B)
        trail_h, trail_m = (0x6B, 0x62, 0x52), (0x6E, 0x42, 0x10)
    elif phase == "sunset":
        hh_col, mm_col = (0xFF, 0xEB, 0xDC), (0xFF, 0x5C, 0x72)
        trail_h, trail_m = (0x66, 0x4B, 0x45), (0x69, 0x1D, 0x2E)
    elif phase == "night":
        hh_col, mm_col = (0xE6, 0xEE, 0xF8), (0x81, 0x8C, 0xF8)
        trail_h, trail_m = (0x44, 0x52, 0x6E), (0x2A, 0x2F, 0x6B)
    else:
        hh_col, mm_col = (0xF8, 0xFA, 0xFC), (0x22, 0xD3, 0xEE)
        trail_h, trail_m = (0x4D, 0x5C, 0x70), (0x0E, 0x52, 0x66)

    pal = (
        (0x00, 0x00, 0x00),  # 0: Black
        (0x07, 0x0A, 0x11),  # 1: Clean dark slate bg
        (0x13, 0x19, 0x26),  # 2: Subtle ghost digit blueprint
        hh_col,              # 3: Hours bright
        mm_col,              # 4: Minutes accent
        trail_h,             # 5: Hours comet tail
        trail_m,             # 6: Minutes comet tail
        (0xFF, 0xFF, 0xFF),  # 7: Impact flash spark
        (0x94, 0xA3, 0xB8),  # 8: Date text
        (0x33, 0x41, 0x55),  # 9: Quiet hairline / track
        (0x52, 0x63, 0x7A),  # 10: Dim footer
        (0x1B, 0x24, 0x36),  # 11: Ghost dot
        (0xFF, 0xFF, 0xFF),  # 12
        (0xFF, 0xFF, 0xFF),  # 13
        (0xFF, 0xFF, 0xFF),  # 14
        (0xFF, 0xFF, 0xFF),  # 15
    )

    buf = [1] * (WIDTH * HEIGHT)

    # Minimal top strip
    draw_text(buf, 5, 4, f"{sc['dow_str']} {sc['month_str']} {sc['day']}", 8)
    draw_text(buf, 52, 4, ampm, 4)

    # Giant rounded 22x32 numerals quantized into crisp 2x2 falling pixel blocks!
    dw, dh, dt = 22, 32, 6
    hh = f"{h12:02d}"
    mm = f"{m:02d}"
    slots = [
        (hh[0], 6, 14, 3, 5, 11),
        (hh[1], 36, 14, 3, 5, 29),
        (mm[0], 6, 50, 4, 6, 47),
        (mm[1], 36, 50, 4, 6, 71),
    ]

    for ch, sx, sy, col, trail_col, seed in slots:
        mask = build_geo_mask(ch, dw, dh, dt, bevel=2)
        # Collect 2x2 macro-blocks belonging to this digit, ordered bottom-row-up with gentle pseudo-random x jitter
        blocks: list[tuple[int, int, float]] = []
        for by in range(dh - 2, -1, -2):
            row_idx = (dh - 2 - by) // 2  # 0 at bottom .. 15 at top
            for bx in range(0, dw, 2):
                if mask[by][bx] or mask[by + 1][bx] or mask[by][bx + 1] or mask[by + 1][bx + 1]:
                    # Subtle faint blueprint ghost
                    fill_rect(buf, sx + bx, sy + by, 2, 2, 2)
                    # Deterministic arrival time strictly increasing from bottom row to top row
                    jitter = ((bx * 37 + by * 17 + seed * 13) % 100) / 100.0
                    # Spread arrivals cleanly over [0.0 .. 0.88] so every drop finishes before 1.0
                    t_land = (row_idx / 16.0) * 0.78 + jitter * 0.14
                    blocks.append((bx, by, t_land))

        drop_dur = 0.10
        for bx, by, t_land in blocks:
            t_start = max(0.0, t_land - drop_dur)
            if progress >= t_land:
                # Landed! Brief crisp white spark right upon impact
                just_hit = (progress - t_land) < 0.025 and progress < 1.0
                fill_rect(buf, sx + bx, sy + by, 2, 2, 7 if just_hit else col)
            elif progress >= t_start:
                # Falling comet block!
                frac = (progress - t_start) / max(0.001, t_land - t_start)
                # Quadratic gravity acceleration
                fall_eased = frac * frac
                start_y = sy - 10
                cur_y = int(round(start_y + (sy + by - start_y) * fall_eased))
                # Comet tail behind falling 2x2 block (clipped cleanly below header & above lower stage)
                clip_top = max(11, sy - 4)
                for tail_i in range(1, 5):
                    ty = cur_y - tail_i * 2
                    if clip_top <= ty < sy + dh:
                        fill_rect(buf, sx + bx, ty, 2, 2, trail_col)
                if clip_top <= cur_y < sy + dh:
                    fill_rect(buf, sx + bx, cur_y, 2, 2, 7 if frac > 0.85 else col)

    # Bottom clean seconds ticker rail
    ry = 87
    draw_hline(buf, 5, 58, ry, 9)
    lit = int(round(progress * 53))
    for i in range(lit + 1):
        set_px(buf, 5 + i, ry, 4 if i >= lit - 3 else 6)
    set_px(buf, 5 + lit, ry, 7)
    draw_text(buf, 5, 90, "DROP", 10)
    draw_text(buf, 47, 90, f":{sec:02d}", 8)

    return pal, buf


# ---------------------------------------------------------------------------
# OPTION C — Sand Hourglass Build (Grain-by-Grain Fill into Glowing Digits)
# ---------------------------------------------------------------------------


def render_option_c(sc: dict, tick: int, mode: str):
    h12, m, sec, ampm, progress, _ = clock_state(sc, tick, mode)
    phase = sc["phase"]

    if phase == "night":
        sand_bright = (0x7D, 0xD3, 0xFC)   # Moonlit starlight sand
        sand_mid = (0x38, 0xBD, 0xF8)
        sand_deep = (0x1D, 0x6F, 0xA8)
        glass_rim = (0x2D, 0x42, 0x63)
    elif phase == "sunset":
        sand_bright = (0xFF, 0xDF, 0x80)   # Warm sunset rose-gold sand
        sand_mid = (0xFF, 0x8E, 0x53)
        sand_deep = (0xC9, 0x4B, 0x3C)
        glass_rim = (0x4A, 0x32, 0x45)
    else:
        sand_bright = (0xFF, 0xF1, 0x99)   # Iconic golden hourglass sand
        sand_mid = (0xFF, 0xB8, 0x33)
        sand_deep = (0xC4, 0x74, 0x16)
        glass_rim = (0x3A, 0x42, 0x52)

    pal = (
        (0x00, 0x00, 0x00),  # 0: Black
        (0x09, 0x0A, 0x10),  # 1: Deep obsidian bg
        (0x14, 0x18, 0x22),  # 2: Hollow glass interior
        glass_rim,           # 3: Recessed glass shell outline
        sand_deep,           # 4: Packed lower sand
        sand_mid,            # 5: Warm glowing sand body
        sand_bright,         # 6: Shimmering top sand / active grains
        (0xFF, 0xFF, 0xFF),  # 7: Bright sparkle
        (0x94, 0xA3, 0xB8),  # 8: Date / labels
        (0x52, 0x63, 0x7A),  # 9: Dim text
        (0x22, 0x2B, 0x3B),  # 10: Hairline
        (0xFF, 0xFF, 0xFF),  # 11
        (0xFF, 0xFF, 0xFF),  # 12
        (0xFF, 0xFF, 0xFF),  # 13
        (0xFF, 0xFF, 0xFF),  # 14
        (0xFF, 0xFF, 0xFF),  # 15
    )

    buf = [1] * (WIDTH * HEIGHT)

    # Top header with tiny live pixel hourglass right in the center!
    draw_text(buf, 4, 4, f"{sc['dow_str']} {sc['day']}", 8)
    draw_text(buf, 52, 4, ampm, 5)

    # Mini animated hourglass icon (x=28..35, y=2..11)
    hx = 28
    draw_hline(buf, hx, hx + 7, 2, 3)
    draw_hline(buf, hx, hx + 7, 11, 3)
    # Upper bulb & lower bulb frame
    for i in range(4):
        set_px(buf, hx + i, 3 + i, 3)
        set_px(buf, hx + 7 - i, 3 + i, 3)
        set_px(buf, hx + 3 - i, 7 + i, 3)
        set_px(buf, hx + 4 + i, 7 + i, 3)
    # Sand remaining in top bulb shrinks as progress grows!
    top_sand_rows = int(round((1.0 - progress) * 3))
    for r in range(top_sand_rows):
        ry = 6 - r
        span = r + 1
        draw_hline(buf, hx + 4 - span, hx + 3 + span, ry, 6 if r == top_sand_rows - 1 else 5)
    # Sand accumulated in bottom bulb grows!
    bot_sand_rows = int(round(progress * 3))
    for r in range(bot_sand_rows):
        ry = 10 - r
        span = 3 - r
        draw_hline(buf, hx + 4 - span, hx + 3 + span, ry, 5 if r < bot_sand_rows - 1 else 6)

    # Trickling sand stream falling from center hourglass nozzle when still building
    if progress < 0.995:
        for sy in range(12, 84):
            if (sy - tick) % 3 == 0:
                set_px(buf, 31 + ((sy // 6) % 2), sy, 6 if (sy + tick) % 5 == 0 else 4)

    # Stacked giant digits (22x32) that fill with granular sand from bottom to top!
    # Lower MM fills first? Or BOTH fill steadily in parallel with curved sand-dune crests!
    # Parallel fill with a slight lead on HH makes both hours & minutes continuously alive!
    dw, dh, dt = 22, 32, 6
    hh = f"{h12:02d}"
    mm = f"{m:02d}"
    slots = [
        (hh[0], 6, 15, 0),
        (hh[1], 36, 15, 1),
        (mm[0], 6, 51, 2),
        (mm[1], 36, 51, 3),
    ]

    for ch, sx, sy, sidx in slots:
        mask = build_geo_mask(ch, dw, dh, dt, bevel=2)
        outline = set(mask_outline(mask))
        # Compute fill line inside this digit (0 = empty at bottom, dh = full at top)
        fill_height = progress * (dh + 1)

        # Falling live grains inside each digit's columns above the sand surface!
        stream_x1 = 4 + (sidx % 2) * 2
        stream_x2 = dw - 5 - (sidx % 2) * 2

        for py in range(dh):
            dist_from_bottom = dh - 1 - py
            for px in range(dw):
                if not mask[py][px]:
                    continue
                # Gentle mounding curve + micro grain texture at the top of the sand pile
                dune = math.sin((px / max(1, dw - 1)) * math.pi) * 1.6
                grain_noise = (((px * 13 + py * 29 + sidx * 7) % 11) / 11.0 - 0.5) * 1.1
                local_level = fill_height + (dune + grain_noise if progress < 0.98 else 2.0)

                if dist_from_bottom < local_level:
                    # Filled with sand!
                    depth = local_level - dist_from_bottom
                    if depth < 1.8 and progress < 0.99:
                        c = 7 if (px + tick) % 4 == 0 else 6
                    elif depth < 6.0:
                        c = 6 if ((px * 7 + py * 11) % 7 == 0) else 5
                    else:
                        c = 5 if ((px * 5 + py * 13) % 3 != 0) else 4
                    set_px(buf, sx + px, sy + py, c)
                else:
                    # Recessed hollow glass digit shell
                    set_px(buf, sx + px, sy + py, 3 if (px, py) in outline else 2)
                    # Falling bright sand grains trickling down into the empty part of the digit
                    if progress < 0.99 and px in (stream_x1, stream_x2, dw // 2):
                        if (py - tick * 2 + px * 3) % 7 == 0:
                            set_px(buf, sx + px, sy + py, 6)

    # Bottom crisp date & build % / seconds readout
    draw_hline(buf, 5, 58, 86, 10)
    draw_text(buf, 5, 89, f"{sc['month_str']} {sc['day']}", 8)
    pct = int(round(progress * 100))
    draw_text(buf, 29, 89, f"{pct:3d}%", 5 if pct < 100 else 6)
    draw_text(buf, 47, 89, f":{sec:02d}", 8)

    return pal, buf


# ---------------------------------------------------------------------------
# OPTION D — Pixel Weaver / Laser Scan (Architectural Row-by-Row Builder)
# ---------------------------------------------------------------------------


def render_option_d(sc: dict, tick: int, mode: str):
    h12, m, sec, ampm, progress, _ = clock_state(sc, tick, mode)
    phase = sc["phase"]

    if phase == "morning":
        beam_core, beam_glow = (0xFF, 0xF5, 0xB8), (0xFF, 0xA9, 0x33)
        digit_hi, digit_lo = (0xFF, 0xFC, 0xF0), (0xFF, 0xB8, 0x4D)
    elif phase == "sunset":
        beam_core, beam_glow = (0xFF, 0xD6, 0xE7), (0xFF, 0x4D, 0x79)
        digit_hi, digit_lo = (0xFF, 0xEC, 0xE5), (0xFF, 0x6B, 0x6B)
    elif phase == "night":
        beam_core, beam_glow = (0xC7, 0xFE, 0xFF), (0x38, 0xBD, 0xF8)
        digit_hi, digit_lo = (0xE6, 0xF2, 0xFF), (0x60, 0xA5, 0xFA)
    else:
        beam_core, beam_glow = (0xB8, 0xFF, 0xDC), (0x10, 0xB9, 0x81)
        digit_hi, digit_lo = (0xF0, 0xFD, 0xF4), (0x34, 0xD3, 0x99)

    pal = (
        (0x00, 0x00, 0x00),  # 0: Black
        (0x06, 0x09, 0x10),  # 1: Blueprint dark bg
        (0x10, 0x18, 0x26),  # 2: Blueprint subtle grid
        (0x21, 0x30, 0x47),  # 3: Dotted blueprint outline
        digit_hi,            # 4: Printed hours bright
        digit_lo,            # 5: Printed minutes accent
        beam_glow,           # 6: Laser trail / active row glow
        beam_core,           # 7: Hot laser print-head spark
        (0xFF, 0xFF, 0xFF),  # 8: Pure white flash
        (0x94, 0xA3, 0xB8),  # 9: Crisp metadata
        (0x47, 0x55, 0x69),  # 10: Dim metadata
        (0x18, 0x26, 0x3A),  # 11: Laser faint guide beam
        (0xFF, 0xFF, 0xFF),  # 12
        (0xFF, 0xFF, 0xFF),  # 13
        (0xFF, 0xFF, 0xFF),  # 14
        (0xFF, 0xFF, 0xFF),  # 15
    )

    buf = [1] * (WIDTH * HEIGHT)

    # Subtle architectural blueprint crosshairs in background
    for gy in range(16, 84, 8):
        for gx in range(8, 60, 8):
            set_px(buf, gx, gy, 2)

    # Top header
    draw_text(buf, 5, 4, f"{sc['dow_str']} {sc['month_str']} {sc['day']}", 9)
    draw_text(buf, 52, 4, ampm, 5)

    # Build combined pixel list of the 4 giant stacked numerals, scanned row-by-row from bottom up!
    dw, dh, dt = 22, 32, 6
    hh = f"{h12:02d}"
    mm = f"{m:02d}"
    slots = [
        (hh[0], 6, 14, 4),
        (hh[1], 36, 14, 4),
        (mm[0], 6, 50, 5),
        (mm[1], 36, 50, 5),
    ]

    # Map every digit pixel into screen coordinates grouped by scanline y (bottom-to-top)
    rows_map: dict[int, list[tuple[int, int]]] = {}
    outline_pts: list[tuple[int, int]] = []
    for ch, sx, sy, col in slots:
        mask = build_geo_mask(ch, dw, dh, dt, bevel=2)
        for ox, oy in mask_outline(mask):
            outline_pts.append((sx + ox, sy + oy))
        for py in range(dh):
            for px in range(dw):
                if mask[py][px]:
                    rows_map.setdefault(sy + py, []).append((sx + px, col))

    # Draw subtle dotted blueprint outline first
    for ox, oy in outline_pts:
        if (ox + oy) % 2 == 0:
            set_px(buf, ox, oy, 3)

    # Order pixels in crisp boustrophedon (back-and-forth) scan order from bottom row up!
    ordered_pixels: list[tuple[int, int, int]] = []
    sorted_ys = sorted(rows_map.keys(), reverse=True)
    for r_idx, y in enumerate(sorted_ys):
        row_pts = sorted(rows_map[y], key=lambda item: item[0], reverse=(r_idx % 2 == 1))
        for x, col in row_pts:
            ordered_pixels.append((x, y, col))

    total_px = len(ordered_pixels)
    built_count = int(round(progress * total_px))

    # Draw already-woven pixels
    for idx in range(built_count):
        x, y, col = ordered_pixels[idx]
        # Freshly printed trailing pixels glow hot before cooling to final color
        tail = built_count - idx
        if progress < 0.995 and tail <= 4:
            c = 8 if tail == 1 else (7 if tail == 2 else 6)
        else:
            c = col
        set_px(buf, x, y, c)

    # Active laser print-head spark + subtle vertical beam from top rail
    if 0 < built_count < total_px:
        hx, hy, _ = ordered_pixels[built_count - 1]
        # Subtle vertical laser guide beam above the spark
        for by in range(11, hy):
            if buf[by * WIDTH + hx] in (1, 2, 3):
                set_px(buf, hx, by, 11)
        # Bright hot print-head cross spark
        set_px(buf, hx, hy, 8)
        for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            if 0 <= hx + dx < WIDTH and 12 <= hy + dy < 85:
                set_px(buf, hx + dx, hy + dy, 7)

    # Bottom clean progress bar + status
    ry = 86
    draw_hline(buf, 5, 58, ry, 3)
    lit = int(round(progress * 53))
    for i in range(lit + 1):
        set_px(buf, 5 + i, ry, 6 if i >= lit - 3 else 5)
    set_px(buf, 5 + lit, ry, 8)
    draw_text(buf, 5, 89, "WEAVE", 10)
    draw_text(buf, 47, 89, f":{sec:02d}", 9)

    return pal, buf


# ---------------------------------------------------------------------------
# Gallery registry, PNG export & Interactive 4-board HTML5 HUB75 Emulator
# ---------------------------------------------------------------------------

DESIGNS = (
    (
        "A",
        "Tetris Time (Classic)",
        "Real color-coded tetrominoes (I, O, T, S, Z, J, L) drop from above and snap into stacked HH / MM digits with crisp grout.",
        render_option_a,
    ),
    (
        "B",
        "Pixel Drop (Minimal)",
        "Clean two-tone aesthetic — luminous 2×2 pixel blocks rain down with comet tails to assemble giant rounded numerals bottom-up.",
        render_option_b,
    ),
    (
        "C",
        "Sand Hourglass Build",
        "Live hourglass at the top trickles glowing sand grains into recessed digit shells, filling them from 0% to 100% each minute.",
        render_option_c,
    ),
    (
        "D",
        "Pixel Weaver (Laser)",
        "Faint blueprint digits appear first, then a glowing laser print-head zips back and forth weaving the time row-by-row from the ground up.",
        render_option_d,
    ),
)


def render_masked(design_id: str, scenario_id: str, tick: int, mode: str = "demo"):
    sc = SCENARIOS[scenario_id]
    fn = dict((d[0], d[3]) for d in DESIGNS)[design_id]
    pal, buf = fn(sc, tick, mode)
    if DISABLED_PIXELS:
        buf = apply_pixel_mask(buf, WIDTH, HEIGHT, DISABLED_PIXELS, darkest_palette_index(pal))
    return pal, buf


def export_png(out_path: Path, scenario_id: str = "afternoon", tick: int = 45, scale: int = 5) -> None:
    gap, pad = 12, 12
    bw, bh = WIDTH * scale, HEIGHT * scale
    tw, th = pad * 2 + bw * 4 + gap * 3, pad * 2 + bh
    rgb = bytearray([14, 18, 26] * (tw * th))
    for idx, (did, _, _, _) in enumerate(DESIGNS):
        pal, buf = render_masked(did, scenario_id, tick, mode="demo")
        ox, oy = pad + idx * (bw + gap), pad
        for py in range(HEIGHT):
            for px in range(WIDTH):
                r, g, b = pal[buf[py * WIDTH + px] & 0x0F]
                if r == 0 and g == 0 and b == 0:
                    r, g, b = 14, 18, 25
                for dy in range(scale - 1):
                    row_off = ((oy + py * scale + dy) * tw + (ox + px * scale)) * 3
                    for dx in range(scale - 1):
                        p = row_off + dx * 3
                        rgb[p], rgb[p + 1], rgb[p + 2] = r, g, b
    out_path.parent.mkdir(parents=True, exist_ok=True)
    write_png(out_path, tw, th, bytes(rgb))


HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <title>Tidbyt Build-Up Clock Mockups — 4 HUB75 Designs</title>
  <style>
    :root { --bg:#0c1017; --panel:#151b26; --border:#263144; --text:#e6edf7; --muted:#8b9bb4; --accent:#38bdf8; --warm:#f59e0b; }
    * { box-sizing:border-box; }
    body { margin:0; min-height:100vh; background:radial-gradient(circle at top,#172033 0%,var(--bg) 60%); color:var(--text); font-family:ui-sans-serif,system-ui,sans-serif; padding:20px 24px 36px; }
    header { max-width:1360px; margin:0 auto 18px; display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:12px; background:var(--panel); border:1px solid var(--border); border-radius:14px; padding:14px 18px; }
    h1 { margin:0; font-size:17px; }
    .sub { font-size:12px; color:var(--muted); margin-top:2px; }
    .controls { display:flex; flex-wrap:wrap; align-items:center; gap:8px; }
    .divider { width:1px; height:22px; background:var(--border); margin:0 2px; }
    button.pill { border:1px solid var(--border); background:#1d2534; color:var(--text); padding:7px 12px; border-radius:999px; font-size:12px; font-weight:600; cursor:pointer; }
    button.pill.active { background:var(--accent); color:#06121e; border-color:var(--accent); }
    button.pill.action { background:#292218; border-color:#784d15; color:#fbbf24; }
    button.pill.action:hover { background:#3b2f1c; }
    .grid { max-width:1360px; margin:0 auto; display:grid; grid-template-columns:repeat(4,minmax(260px,1fr)); gap:18px; }
    @media (max-width:1180px){ .grid{ grid-template-columns:repeat(2,minmax(260px,1fr)); } }
    .card { background:var(--panel); border:1px solid var(--border); border-radius:14px; padding:14px; display:flex; flex-direction:column; align-items:center; gap:10px; }
    .card-head { width:100%; display:flex; align-items:center; gap:8px; }
    .tag { background:#233046; color:var(--accent); font-weight:800; font-size:12px; padding:3px 8px; border-radius:6px; font-family:ui-monospace,monospace; }
    .title { font-size:14px; font-weight:700; }
    .desc { width:100%; font-size:12px; color:var(--muted); line-height:1.4; min-height:48px; }
    .bezel { background:#080a0e; padding:10px; border-radius:10px; border:2px solid #222938; }
    canvas { display:block; width:256px; height:384px; image-rendering:pixelated; }
  </style>
</head>
<body>
  <header>
    <div>
      <h1>Tidbyt Build-Up Clocks — 4 HUB75 Mockups (64×96)</h1>
      <div class="sub">Authentic 16-color 64×96 LED frames at 10 FPS. Watch each clock assemble the time, hold, then advance to the next minute.</div>
    </div>
    <div class="controls" id="controls"></div>
  </header>
  <main class="grid" id="grid"></main>
  <script>
    const W=64, H=96, META=__META__;
    let scenario="afternoon", mode="demo", tick=0, inflight=false;
    const canvases={};
    const ctrl=document.getElementById("controls");
    const scBtns=[];
    for(const s of META.scenarios){
      const b=document.createElement("button");
      b.className="pill"+(s.id===scenario?" active":"");
      b.textContent=s.name;
      b.onclick=()=>{ scenario=s.id; tick=0; scBtns.forEach(el=>el.classList.remove("active")); b.classList.add("active"); poll(); };
      scBtns.push(b); ctrl.appendChild(b);
    }
    const div=document.createElement("span"); div.className="divider"; ctrl.appendChild(div);
    const modeBtn=document.createElement("button");
    modeBtn.className="pill";
    modeBtn.textContent="Pace: Demo (14s)";
    modeBtn.onclick=()=>{
      mode = (mode==="demo") ? "realtime" : "demo";
      modeBtn.textContent = (mode==="demo") ? "Pace: Demo (14s)" : "Pace: Real 60s";
      tick = 0; poll();
    };
    ctrl.appendChild(modeBtn);
    const replayBtn=document.createElement("button");
    replayBtn.className="pill action";
    replayBtn.textContent="Replay Build";
    replayBtn.onclick=()=>{ tick=0; poll(); };
    ctrl.appendChild(replayBtn);

    const grid=document.getElementById("grid");
    for(const d of META.designs){
      const card=document.createElement("div");
      card.className="card";
      card.innerHTML=`<div class="card-head"><span class="tag">Option ${d.id}</span><span class="title">${d.title}</span></div><div class="desc">${d.desc}</div><div class="bezel"><canvas width="384" height="576"></canvas></div>`;
      canvases[d.id]=card.querySelector("canvas").getContext("2d",{alpha:false});
      grid.appendChild(card);
    }
    function decode(b64){
      const bin=atob(b64), out=new Uint8Array(W*H); let p=0;
      for(let i=0;i<bin.length&&p<out.length;i++){ const v=bin.charCodeAt(i); out[p++]=(v>>4)&15; if(p<out.length) out[p++]=v&15; }
      return out;
    }
    function draw(ctx, pal, px){
      const cell=6, r=cell*0.37, half=cell*0.5;
      ctx.fillStyle="#06080b"; ctx.fillRect(0,0,W*cell,H*cell);
      for(let y=0;y<H;y++){
        const row=y*W, cy=y*cell+half;
        for(let x=0;x<W;x++){
          const [R,G,B]=pal[px[row+x]]; const cx=x*cell+half;
          ctx.fillStyle=(R===0&&G===0&&B===0)?"#12161d":`rgb(${R},${G},${B})`;
          ctx.beginPath(); ctx.arc(cx,cy,r,0,Math.PI*2); ctx.fill();
        }
      }
    }
    async function poll(){
      if(inflight) return;
      inflight=true;
      try {
        const res=await fetch(`/api/frames?scenario=${encodeURIComponent(scenario)}&mode=${encodeURIComponent(mode)}&tick=${tick}`);
        const data=await res.json();
        for(const [id,f] of Object.entries(data)) draw(canvases[id], f.palette, decode(f.packed));
      } finally { inflight=false; }
    }
    poll(); setInterval(()=>{ tick=(tick+1)%6000; poll(); }, 100);
  </script>
</body>
</html>
"""


class ReusableServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=8081)
    p.add_argument("--no-open", action="store_true")
    p.add_argument("--export-png", type=Path)
    p.add_argument("--scenario", default="afternoon")
    p.add_argument("--tick", type=int, default=55)
    args = p.parse_args()

    if args.export_png:
        export_png(args.export_png, args.scenario, tick=args.tick)
        print(f"Exported {args.export_png}")
        return

    meta = {
        "scenarios": [{"id": k, "name": v["name"]} for k, v in SCENARIOS.items()],
        "designs": [{"id": d[0], "title": d[1], "desc": d[2]} for d in DESIGNS],
    }
    html_bytes = HTML.replace("__META__", json.dumps(meta)).encode("utf-8")

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            u = urlparse(self.path)
            if u.path in ("/", "/index.html"):
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html_bytes)))
                self.end_headers()
                self.wfile.write(html_bytes)
                return
            if u.path == "/api/frames":
                qs = parse_qs(u.query)
                sc_id = qs.get("scenario", ["afternoon"])[0]
                if sc_id not in SCENARIOS:
                    sc_id = "afternoon"
                mode = qs.get("mode", ["demo"])[0]
                if mode not in ("demo", "realtime"):
                    mode = "demo"
                tick = int(qs.get("tick", ["0"])[0])
                out = {}
                for did, _, _, _ in DESIGNS:
                    pal, buf = render_masked(did, sc_id, tick, mode=mode)
                    packed = encode_frame(tick, WIDTH, HEIGHT, buf)[5:]
                    out[did] = {"palette": [list(c) for c in pal], "packed": base64.b64encode(packed).decode("ascii")}
                body = json.dumps(out).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_error(404)

        def log_message(self, fmt, *args):
            return

    url = f"http://127.0.0.1:{args.port}"
    with ReusableServer(("127.0.0.1", args.port), H) as srv:
        print(f"Build-up clock mockups running at {url}", flush=True)
        if not args.no_open:
            webbrowser.open(url)
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
