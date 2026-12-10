# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "websockets>=14.0",
# ]
# ///
"""Interactive HUB75 LED board emulator gallery for 4 Tidbyt-inspired SF Bay Area weather mockups.

Streams authentic 16-color 64x96 wire-format frames (0x01 palette + 0x02 4-bit packed frame,
with disabled_pixels.json applied) to a side-by-side HTML5 LED board emulator AND on a standard
ws://127.0.0.1:8767 endpoint compatible with emulator.py / the ESP32.
"""

from __future__ import annotations

import argparse
import asyncio
import http.server
import json
import math
import socketserver
import threading
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from frames import (
    apply_pixel_mask,
    darkest_palette_index,
    encode_frame,
    encode_palette,
    load_disabled_pixels,
    render_rgb,
    write_png,
)

WIDTH = 64
HEIGHT = 96

# ---------------------------------------------------------------------------
# Crisp Tidbyt-style Bitmap Fonts (3x5 compact, 5x7 standard, 7x11 bold, 10x15 giant)
# ---------------------------------------------------------------------------

FONT_3X5: dict[str, tuple[str, ...]] = {
    "0": ("111", "101", "101", "101", "111"),
    "1": ("010", "110", "010", "010", "111"),
    "2": ("111", "001", "111", "100", "111"),
    "3": ("111", "001", "111", "001", "111"),
    "4": ("101", "101", "111", "001", "001"),
    "5": ("111", "100", "111", "001", "111"),
    "6": ("111", "100", "111", "101", "111"),
    "7": ("111", "001", "010", "010", "010"),
    "8": ("111", "101", "111", "101", "111"),
    "9": ("111", "101", "111", "001", "111"),
    "A": ("010", "101", "111", "101", "101"),
    "B": ("110", "101", "110", "101", "110"),
    "C": ("011", "100", "100", "100", "011"),
    "D": ("110", "101", "101", "101", "110"),
    "E": ("111", "100", "110", "100", "111"),
    "F": ("111", "100", "110", "100", "100"),
    "G": ("011", "100", "101", "101", "011"),
    "H": ("101", "101", "111", "101", "101"),
    "I": ("111", "010", "010", "010", "111"),
    "J": ("001", "001", "001", "101", "010"),
    "K": ("101", "101", "110", "101", "101"),
    "L": ("100", "100", "100", "100", "111"),
    "M": ("101", "111", "111", "101", "101"),
    "N": ("1001", "1101", "1011", "1001", "1001"),
    "O": ("010", "101", "101", "101", "010"),
    "P": ("110", "101", "110", "100", "100"),
    "Q": ("010", "101", "101", "111", "011"),
    "R": ("110", "101", "110", "101", "101"),
    "S": ("011", "100", "010", "001", "110"),
    "T": ("111", "010", "010", "010", "010"),
    "U": ("101", "101", "101", "101", "111"),
    "V": ("101", "101", "101", "101", "010"),
    "W": ("10001", "10001", "10101", "11011", "10001"),
    "X": ("101", "101", "010", "101", "101"),
    "Y": ("101", "101", "010", "010", "010"),
    "Z": ("111", "001", "010", "100", "111"),
    ":": ("0", "1", "0", "1", "0"),
    ".": ("0", "0", "0", "0", "1"),
    "-": ("000", "000", "111", "000", "000"),
    "%": ("101", "001", "010", "100", "101"),
    "°": ("11", "11", "00", "00", "00"),
    " ": ("00", "00", "00", "00", "00"),
    "/": ("001", "001", "010", "100", "100"),
}

FONT_5X7: dict[str, tuple[str, ...]] = {
    "0": ("01110", "10001", "10011", "10101", "11001", "10001", "01110"),
    "1": ("00100", "01100", "00100", "00100", "00100", "00100", "01110"),
    "2": ("01110", "10001", "00001", "00110", "01000", "10000", "11111"),
    "3": ("01110", "10001", "00001", "00110", "00001", "10001", "01110"),
    "4": ("00010", "00110", "01010", "10010", "11111", "00010", "00010"),
    "5": ("11111", "10000", "11110", "00001", "00001", "10001", "01110"),
    "6": ("00110", "01000", "10000", "11110", "10001", "10001", "01110"),
    "7": ("11111", "00001", "00010", "00100", "01000", "01000", "01000"),
    "8": ("01110", "10001", "10001", "01110", "10001", "10001", "01110"),
    "9": ("01110", "10001", "10001", "01111", "00001", "00010", "01100"),
    "A": ("01110", "10001", "10001", "11111", "10001", "10001", "10001"),
    "B": ("11110", "10001", "10001", "11110", "10001", "10001", "11110"),
    "C": ("01110", "10001", "10000", "10000", "10000", "10001", "01110"),
    "D": ("11110", "10001", "10001", "10001", "10001", "10001", "11110"),
    "E": ("11111", "10000", "10000", "11110", "10000", "10000", "11111"),
    "F": ("11111", "10000", "10000", "11110", "10000", "10000", "10000"),
    "G": ("01110", "10001", "10000", "10111", "10001", "10001", "01110"),
    "H": ("10001", "10001", "10001", "11111", "10001", "10001", "10001"),
    "I": ("01110", "00100", "00100", "00100", "00100", "00100", "01110"),
    "L": ("10000", "10000", "10000", "10000", "10000", "10000", "11111"),
    "N": ("10001", "11001", "10101", "10011", "10001", "10001", "10001"),
    "O": ("01110", "10001", "10001", "10001", "10001", "10001", "01110"),
    "P": ("11110", "10001", "10001", "11110", "10000", "10000", "10000"),
    "R": ("11110", "10001", "10001", "11110", "10100", "10010", "10001"),
    "S": ("01111", "10000", "10000", "01110", "00001", "00001", "11110"),
    "T": ("11111", "00100", "00100", "00100", "00100", "00100", "00100"),
    "U": ("10001", "10001", "10001", "10001", "10001", "10001", "01110"),
    "W": ("10001", "10001", "10001", "10101", "10101", "11011", "10001"),
    "Y": ("10001", "10001", "01010", "00100", "00100", "00100", "00100"),
    "°": ("010", "101", "010", "000", "000", "000", "000"),
    " ": ("000", "000", "000", "000", "000", "000", "000"),
}

# Bold 7x11 digits for primary temperature display (clean rounded LED style)
FONT_BIG_DIGITS: dict[str, tuple[str, ...]] = {
    "0": (
        "0111110",
        "1100011",
        "1100011",
        "1100011",
        "1100011",
        "1100011",
        "1100011",
        "1100011",
        "1100011",
        "1100011",
        "0111110",
    ),
    "1": (
        "0001100",
        "0011100",
        "0111100",
        "0001100",
        "0001100",
        "0001100",
        "0001100",
        "0001100",
        "0001100",
        "0001100",
        "0111111",
    ),
    "2": (
        "0111110",
        "1100011",
        "0000011",
        "0000011",
        "0000110",
        "0011100",
        "0110000",
        "1100000",
        "1100000",
        "1100000",
        "1111111",
    ),
    "3": (
        "0111110",
        "1100011",
        "0000011",
        "0000011",
        "0011110",
        "0011110",
        "0000011",
        "0000011",
        "0000011",
        "1100011",
        "0111110",
    ),
    "4": (
        "0000110",
        "0001110",
        "0011110",
        "0110110",
        "1100110",
        "1100110",
        "1111111",
        "0000110",
        "0000110",
        "0000110",
        "0000110",
    ),
    "5": (
        "1111111",
        "1100000",
        "1100000",
        "1100000",
        "1111110",
        "0000011",
        "0000011",
        "0000011",
        "0000011",
        "1100011",
        "0111110",
    ),
    "6": (
        "0111110",
        "1100011",
        "1100000",
        "1100000",
        "1111110",
        "1100011",
        "1100011",
        "1100011",
        "1100011",
        "1100011",
        "0111110",
    ),
    "7": (
        "1111111",
        "1100011",
        "0000011",
        "0000110",
        "0001100",
        "0001100",
        "0011000",
        "0011000",
        "0011000",
        "0011000",
        "0011000",
    ),
    "8": (
        "0111110",
        "1100011",
        "1100011",
        "1100011",
        "0111110",
        "0111110",
        "1100011",
        "1100011",
        "1100011",
        "1100011",
        "0111110",
    ),
    "9": (
        "0111110",
        "1100011",
        "1100011",
        "1100011",
        "1100011",
        "0111111",
        "0000011",
        "0000011",
        "0000011",
        "1100011",
        "0111110",
    ),
    "°": (
        "0110",
        "1001",
        "1001",
        "0110",
        "0000",
        "0000",
        "0000",
        "0000",
        "0000",
        "0000",
        "0000",
    ),
    "F": (
        "11111",
        "11000",
        "11000",
        "11110",
        "11000",
        "11000",
        "11000",
        "00000",
        "00000",
        "00000",
        "00000",
    ),
    "-": (
        "00000",
        "00000",
        "00000",
        "00000",
        "11111",
        "11111",
        "00000",
        "00000",
        "00000",
        "00000",
        "00000",
    ),
}

# ---------------------------------------------------------------------------
# Sample SF Bay Area Weather Scenarios (modeled directly on Google Weather API)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class HourlyPoint:
    label: str
    temp: int
    condition: str  # "sunny" | "partly_cloudy" | "cloudy" | "rain" | "fog" | "clear_night"
    rain_pct: int


@dataclass(frozen=True)
class DailyPoint:
    day: str
    low: int
    high: int
    condition: str


@dataclass(frozen=True)
class WeatherScenario:
    id: str
    name: str
    city: str
    short_city: str
    temp: int
    feels_like: int
    high: int
    low: int
    humidity: int
    wind_mph: int
    rain_pct: int
    condition: str  # "partly_cloudy" | "sunny" | "fog" | "rain" | "clear_night"
    condition_label: str
    time_label: str
    is_day: bool
    hourly: tuple[HourlyPoint, ...]
    daily: tuple[DailyPoint, ...]


SCENARIOS: dict[str, WeatherScenario] = {
    "partly_cloudy": WeatherScenario(
        id="partly_cloudy",
        name="Partly Cloudy (62°F)",
        city="SAN FRANCISCO",
        short_city="SF BAY",
        temp=62,
        feels_like=60,
        high=66,
        low=54,
        humidity=68,
        wind_mph=11,
        rain_pct=15,
        condition="partly_cloudy",
        condition_label="PARTLY CLOUDY",
        time_label="10:15A",
        is_day=True,
        hourly=(
            HourlyPoint("12P", 64, "partly_cloudy", 10),
            HourlyPoint("2P", 66, "sunny", 5),
            HourlyPoint("4P", 65, "partly_cloudy", 10),
            HourlyPoint("6P", 61, "cloudy", 15),
            HourlyPoint("8P", 57, "clear_night", 10),
            HourlyPoint("10P", 55, "fog", 20),
        ),
        daily=(
            DailyPoint("TUE", 54, 66, "partly_cloudy"),
            DailyPoint("WED", 52, 63, "fog"),
            DailyPoint("THU", 55, 69, "sunny"),
        ),
    ),
    "sunny": WeatherScenario(
        id="sunny",
        name="Sunny Bay Day (71°F)",
        city="SAN FRANCISCO",
        short_city="SF BAY",
        temp=71,
        feels_like=72,
        high=74,
        low=58,
        humidity=48,
        wind_mph=8,
        rain_pct=0,
        condition="sunny",
        condition_label="SUNNY",
        time_label="1:30P",
        is_day=True,
        hourly=(
            HourlyPoint("2P", 73, "sunny", 0),
            HourlyPoint("4P", 74, "sunny", 0),
            HourlyPoint("6P", 69, "sunny", 0),
            HourlyPoint("8P", 63, "clear_night", 0),
            HourlyPoint("10P", 60, "clear_night", 0),
            HourlyPoint("12A", 58, "clear_night", 0),
        ),
        daily=(
            DailyPoint("TUE", 58, 74, "sunny"),
            DailyPoint("WED", 56, 71, "sunny"),
            DailyPoint("THU", 54, 66, "partly_cloudy"),
        ),
    ),
    "fog": WeatherScenario(
        id="fog",
        name="Karl the Fog (57°F)",
        city="SAN FRANCISCO",
        short_city="SF BAY",
        temp=57,
        feels_like=54,
        high=60,
        low=51,
        humidity=86,
        wind_mph=14,
        rain_pct=10,
        condition="fog",
        condition_label="COASTAL FOG",
        time_label="8:20A",
        is_day=True,
        hourly=(
            HourlyPoint("10A", 57, "fog", 10),
            HourlyPoint("12P", 59, "cloudy", 10),
            HourlyPoint("2P", 60, "partly_cloudy", 5),
            HourlyPoint("4P", 58, "fog", 10),
            HourlyPoint("6P", 55, "fog", 15),
            HourlyPoint("8P", 53, "fog", 15),
        ),
        daily=(
            DailyPoint("TUE", 51, 60, "fog"),
            DailyPoint("WED", 52, 64, "partly_cloudy"),
            DailyPoint("THU", 53, 67, "sunny"),
        ),
    ),
    "rain": WeatherScenario(
        id="rain",
        name="Bay Rainstorm (55°F)",
        city="SAN FRANCISCO",
        short_city="SF BAY",
        temp=55,
        feels_like=51,
        high=58,
        low=49,
        humidity=91,
        wind_mph=17,
        rain_pct=85,
        condition="rain",
        condition_label="RAIN SHOWERS",
        time_label="4:45P",
        is_day=True,
        hourly=(
            HourlyPoint("6P", 55, "rain", 85),
            HourlyPoint("8P", 53, "rain", 80),
            HourlyPoint("10P", 52, "rain", 65),
            HourlyPoint("12A", 50, "cloudy", 35),
            HourlyPoint("2A", 49, "cloudy", 20),
            HourlyPoint("4A", 50, "partly_cloudy", 15),
        ),
        daily=(
            DailyPoint("TUE", 49, 58, "rain"),
            DailyPoint("WED", 50, 61, "partly_cloudy"),
            DailyPoint("THU", 53, 66, "sunny"),
        ),
    ),
    "clear_night": WeatherScenario(
        id="clear_night",
        name="Clear Night (54°F)",
        city="SAN FRANCISCO",
        short_city="SF BAY",
        temp=54,
        feels_like=52,
        high=64,
        low=51,
        humidity=74,
        wind_mph=7,
        rain_pct=5,
        condition="clear_night",
        condition_label="CLEAR NIGHT",
        time_label="9:40P",
        is_day=False,
        hourly=(
            HourlyPoint("10P", 54, "clear_night", 5),
            HourlyPoint("12A", 52, "clear_night", 5),
            HourlyPoint("2A", 51, "fog", 10),
            HourlyPoint("4A", 51, "fog", 10),
            HourlyPoint("6A", 52, "partly_cloudy", 5),
            HourlyPoint("8A", 56, "sunny", 0),
        ),
        daily=(
            DailyPoint("TUE", 51, 64, "clear_night"),
            DailyPoint("WED", 52, 67, "sunny"),
            DailyPoint("THU", 54, 68, "partly_cloudy"),
        ),
    ),
}

# ---------------------------------------------------------------------------
# 16-Color Palettes (strictly 16 entries each -> 4-bit HUB75 wire format)
# ---------------------------------------------------------------------------

# Palette for dark Tidbyt-style cards (Options A, C, D)
TIDBYT_DARK_PALETTE: tuple[tuple[int, int, int], ...] = (
    (0x00, 0x00, 0x00),  # 0: True black (LED off / canvas)
    (0x10, 0x16, 0x24),  # 1: Deep slate card fill
    (0x22, 0x2E, 0x45),  # 2: Subtle divider / hairline
    (0x52, 0x64, 0x80),  # 3: Muted label gray-blue
    (0x9A, 0xAC, 0xC4),  # 4: Secondary text / cloud shadow
    (0xD8, 0xE2, 0xEE),  # 5: Soft cloud white
    (0xFF, 0xFF, 0xFF),  # 6: Pure bright white
    (0xFF, 0xD8, 0x3A),  # 7: Bright sun yellow
    (0xFF, 0x99, 0x1F),  # 8: Warm amber / sun core / warm temp
    (0xFF, 0x5E, 0x4D),  # 9: Coral / high temp accent
    (0x38, 0xBD, 0xF8),  # 10: Bright sky cyan / rain / low temp
    (0x1D, 0x6F, 0xD6),  # 11: Deep rain blue
    (0x56, 0xE3, 0x9F),  # 12: Mint / pleasant temp accent
    (0xA8, 0x90, 0xFF),  # 13: Soft lavender / night moon accent
    (0x2B, 0x3D, 0x5B),  # 14: Fog / deep cloud gray
    (0xF5, 0xE6, 0x98),  # 15: Pale moon gold / warm white
)


def scene_palette(scenario: WeatherScenario) -> tuple[tuple[int, int, int], ...]:
    """Condition-aware 16-color palette for Option B (Atmospheric Bay Scene)."""
    if scenario.condition == "clear_night":
        sky_top = (0x06, 0x0A, 0x1C)
        sky_mid = (0x0F, 0x1A, 0x38)
        sky_low = (0x1B, 0x2D, 0x56)
        water = (0x08, 0x12, 0x28)
        cloud_hi = (0x6C, 0x7E, 0xA0)
        cloud_lo = (0x3D, 0x4E, 0x70)
    elif scenario.condition == "rain":
        sky_top = (0x12, 0x1B, 0x2B)
        sky_mid = (0x1E, 0x2D, 0x44)
        sky_low = (0x2D, 0x41, 0x5E)
        water = (0x0A, 0x13, 0x22)
        cloud_hi = (0x8D, 0xA0, 0xB8)
        cloud_lo = (0x4D, 0x5E, 0x78)
    elif scenario.condition == "fog":
        sky_top = (0x2B, 0x3E, 0x56)
        sky_mid = (0x4D, 0x62, 0x7A)
        sky_low = (0x78, 0x8D, 0xA2)
        water = (0x10, 0x19, 0x28)
        cloud_hi = (0xC6, 0xD2, 0xDF)
        cloud_lo = (0x88, 0x9B, 0xB0)
    else:  # sunny or partly_cloudy
        sky_top = (0x10, 0x46, 0x9C)
        sky_mid = (0x1E, 0x72, 0xC8)
        sky_low = (0x4A, 0xA4, 0xE8)
        water = (0x0A, 0x14, 0x26)
        cloud_hi = (0xF2, 0xF7, 0xFF)
        cloud_lo = (0xB0, 0xC8, 0xE2)

    return (
        (0x00, 0x00, 0x00),  # 0: Black / drop shadow
        sky_top,             # 1: Sky top
        sky_mid,             # 2: Sky mid
        sky_low,             # 3: Sky horizon
        water,               # 4: Bay water / lower card bg
        cloud_lo,            # 5: Cloud underside / muted text
        cloud_hi,            # 6: Cloud bright
        (0xFF, 0xFF, 0xFF),  # 7: Pure white text
        (0xFF, 0xDC, 0x40),  # 8: Sun / warm highlight
        (0xFF, 0x92, 0x28),  # 9: Amber / sunset warm
        (0xE0, 0x48, 0x36),  # 10: Golden Gate International Orange!
        (0x38, 0xBD, 0xF8),  # 11: Cyan rain / cool temp
        (0x1E, 0x29, 0x3E),  # 12: Dark glass card border / divider
        (0x88, 0xA2, 0xC2),  # 13: Secondary label
        (0x56, 0xE3, 0x9F),  # 14: Mint accent
        (0xF6, 0xE8, 0x9E),  # 15: Moon / stars
    )


# ---------------------------------------------------------------------------
# Drawing Primitives
# ---------------------------------------------------------------------------


def set_px(buf: list[int], x: int, y: int, c: int) -> None:
    if 0 <= x < WIDTH and 0 <= y < HEIGHT:
        buf[y * WIDTH + x] = c


def fill_rect(buf: list[int], x0: int, y0: int, rw: int, rh: int, c: int) -> None:
    for y in range(y0, y0 + rh):
        if 0 <= y < HEIGHT:
            row = y * WIDTH
            for x in range(x0, x0 + rw):
                if 0 <= x < WIDTH:
                    buf[row + x] = c


def fill_round_rect(buf: list[int], x0: int, y0: int, rw: int, rh: int, c: int) -> None:
    fill_rect(buf, x0 + 1, y0, rw - 2, rh, c)
    fill_rect(buf, x0, y0 + 1, rw, rh - 2, c)


def fill_circle(buf: list[int], cx: int, cy: int, r: int, c: int) -> None:
    r2 = r * r + r
    for dy in range(-r, r + 1):
        for dx in range(-r, r + 1):
            if dx * dx + dy * dy <= r2:
                set_px(buf, cx + dx, cy + dy, c)


def draw_hline(buf: list[int], x0: int, x1: int, y: int, c: int) -> None:
    if 0 <= y < HEIGHT:
        for x in range(max(0, x0), min(WIDTH, x1 + 1)):
            buf[y * WIDTH + x] = c


def draw_vline(buf: list[int], x: int, y0: int, y1: int, c: int) -> None:
    if 0 <= x < WIDTH:
        for y in range(max(0, y0), min(HEIGHT, y1 + 1)):
            buf[y * WIDTH + x] = c


def draw_line(buf: list[int], x0: int, y0: int, x1: int, y1: int, c: int) -> None:
    steps = max(abs(x1 - x0), abs(y1 - y0), 1)
    for i in range(steps + 1):
        x = round(x0 + (x1 - x0) * i / steps)
        y = round(y0 + (y1 - y0) * i / steps)
        set_px(buf, x, y, c)


def measure_text(text: str, font: dict[str, tuple[str, ...]], spacing: int = 1, scale: int = 1) -> int:
    total = 0
    for idx, ch in enumerate(text.upper()):
        glyph = font.get(ch) or font.get(" ")
        if glyph is None:
            continue
        total += len(glyph[0]) * scale
        if idx < len(text) - 1:
            total += spacing
    return total


def draw_text(
    buf: list[int],
    x: int,
    y: int,
    text: str,
    color: int,
    font: dict[str, tuple[str, ...]] = FONT_3X5,
    spacing: int = 1,
    scale: int = 1,
    shadow: int | None = None,
) -> int:
    cx = x
    for ch in text.upper():
        glyph = font.get(ch) or font.get(" ")
        if glyph is None:
            continue
        gw = len(glyph[0])
        for gy, row in enumerate(glyph):
            for gx, bit in enumerate(row):
                if bit == "1":
                    if shadow is not None:
                        fill_rect(buf, cx + gx * scale + 1, y + gy * scale + 1, scale, scale, shadow)
                    fill_rect(buf, cx + gx * scale, y + gy * scale, scale, scale, color)
        cx += gw * scale + spacing
    return cx


def draw_text_centered(
    buf: list[int],
    cx: int,
    y: int,
    text: str,
    color: int,
    font: dict[str, tuple[str, ...]] = FONT_3X5,
    spacing: int = 1,
    scale: int = 1,
    shadow: int | None = None,
) -> None:
    w = measure_text(text, font, spacing=spacing, scale=scale)
    draw_text(buf, cx - w // 2, y, text, color, font=font, spacing=spacing, scale=scale, shadow=shadow)


# ---------------------------------------------------------------------------
# Animated Pixel Art Weather Icons (Dark Palette indices)
# ---------------------------------------------------------------------------


def draw_cloud(buf: list[int], x: int, y: int, w: int, hi: int, lo: int) -> None:
    """Fluffy pixel cloud anchored at top-left (x, y) with approximate width w."""
    if w >= 18:
        fill_round_rect(buf, x + 2, y + 5, w - 4, 6, hi)
        fill_circle(buf, x + 6, y + 5, 3, hi)
        fill_circle(buf, x + 11, y + 4, 4, hi)
        fill_circle(buf, x + w - 5, y + 6, 3, hi)
        fill_rect(buf, x + 2, y + 9, w - 4, 2, lo)
        draw_hline(buf, x + 3, x + w - 4, y + 11, lo)
    elif w >= 12:
        fill_round_rect(buf, x + 1, y + 4, w - 2, 5, hi)
        fill_circle(buf, x + 4, y + 4, 2, hi)
        fill_circle(buf, x + 8, y + 3, 3, hi)
        fill_rect(buf, x + 2, y + 7, w - 4, 2, lo)
    else:  # Mini 9px cloud
        fill_rect(buf, x + 1, y + 3, 7, 3, hi)
        fill_rect(buf, x + 2, y + 2, 4, 1, hi)
        fill_rect(buf, x + 3, y + 1, 2, 1, hi)
        draw_hline(buf, x + 2, x + 7, y + 5, lo)


def draw_weather_icon_large(
    buf: list[int], cx: int, cy: int, condition: str, tick: int, size: str = "md"
) -> None:
    """Animated pixel art weather icon using TIDBYT_DARK_PALETTE indices."""
    bob = int(round(math.sin(tick * 0.45)))
    pulse = (tick // 4) % 2

    if condition == "sunny":
        r = 6 if size == "lg" else 4
        fill_circle(buf, cx, cy, r, 7)
        fill_circle(buf, cx, cy, max(r - 2, 2), 8)
        fill_circle(buf, cx - 1, cy - 1, max(r - 3, 1), 7)
        ray_in = r + 2
        ray_out = r + (4 if size == "lg" else 3)
        for i in range(8):
            angle = i * math.pi / 4 + (tick * 0.08)
            r1 = ray_in + (1 if (i + pulse) % 2 == 0 else 0)
            r2 = ray_out + (1 if (i + pulse) % 2 == 0 else 0)
            x1, y1 = round(cx + math.cos(angle) * r1), round(cy + math.sin(angle) * r1)
            x2, y2 = round(cx + math.cos(angle) * r2), round(cy + math.sin(angle) * r2)
            draw_line(buf, x1, y1, x2, y2, 7 if i % 2 == 0 else 8)

    elif condition == "partly_cloudy":
        # Sun peeking from top-left
        sx, sy = (cx - 4, cy - 4) if size == "lg" else (cx - 3, cy - 3)
        sr = 4 if size == "lg" else 3
        fill_circle(buf, sx, sy, sr, 7)
        fill_circle(buf, sx, sy, max(sr - 1, 1), 8)
        set_px(buf, sx - 1, sy - 1, 7)
        for dx, dy in ((0, -sr - 2), (-sr - 2, 0), (-sr - 1, -sr - 1), (sr + 1, -sr - 1)):
            if pulse == 0 or (dx == 0 or dy == 0):
                set_px(buf, sx + dx, sy + dy, 7)
        # Fluffy cloud drifting slightly
        cw = 20 if size == "lg" else 15
        draw_cloud(buf, cx - cw // 2 + 2 + (bob // 2), cy - 2, cw, 6, 4)

    elif condition == "fog":
        cw = 20 if size == "lg" else 15
        draw_cloud(buf, cx - cw // 2, cy - 8, cw, 5, 4)
        # Animated rolling fog bands
        shift = (tick // 2) % 6 - 3
        for idx, fy in enumerate((cy + 4, cy + 7, cy + 10) if size == "lg" else (cy + 3, cy + 6)):
            w = 18 if size == "lg" else 13
            ox = shift if idx % 2 == 0 else -shift
            draw_hline(buf, cx - w // 2 + ox, cx + w // 2 + ox, fy, 4 if idx % 2 == 0 else 3)
            draw_hline(buf, cx - w // 2 + 2 + ox, cx + w // 2 - 2 + ox, fy, 5 if idx == 0 else 4)

    elif condition == "rain":
        cw = 20 if size == "lg" else 15
        draw_cloud(buf, cx - cw // 2, cy - 8, cw, 4, 14)
        # Animated slanted raindrops
        drops = (-6, -2, 2, 6) if size == "lg" else (-4, 0, 4)
        max_dy = 9 if size == "lg" else 7
        for i, dx in enumerate(drops):
            dy = ((tick * 2) + i * 3) % max_dy
            rx = cx + dx - (dy // 3)
            ry = cy + 3 + dy
            set_px(buf, rx, ry, 10)
            set_px(buf, rx + 1, ry - 1, 11)

    elif condition == "clear_night":
        r = 6 if size == "lg" else 4
        fill_circle(buf, cx, cy, r, 15)
        # Carve crescent shadow
        fill_circle(buf, cx + (3 if size == "lg" else 2), cy - 2, r - 1, 0)
        # Twinkling stars
        stars = (
            (cx + 7, cy - 5, 0),
            (cx - 8, cy - 4, 1),
            (cx + 8, cy + 4, 2),
            (cx - 6, cy + 6, 3),
        )
        for sx, sy, ph in stars:
            if (tick // 3 + ph) % 3 != 0:
                set_px(buf, sx, sy, 6 if (tick + ph) % 2 == 0 else 13)
    else:  # cloudy
        cw = 20 if size == "lg" else 15
        draw_cloud(buf, cx - cw // 2, cy - 4 + (bob // 2), cw, 5, 4)


def draw_weather_icon_mini(buf: list[int], x: int, y: int, condition: str) -> None:
    """Crisp 9x7 mini pixel weather icon for hourly/daily rows (TIDBYT_DARK_PALETTE)."""
    if condition == "sunny":
        fill_rect(buf, x + 3, y + 2, 3, 3, 7)
        set_px(buf, x + 4, y + 3, 8)
        for dx, dy in ((4, 0), (4, 6), (1, 3), (7, 3), (2, 1), (6, 1), (2, 5), (6, 5)):
            set_px(buf, x + dx, y + dy, 7)
    elif condition == "partly_cloudy":
        fill_rect(buf, x + 1, y + 1, 3, 3, 7)
        set_px(buf, x + 2, y + 0, 8)
        set_px(buf, x + 0, y + 2, 8)
        draw_cloud(buf, x + 1, y + 1, 8, 6, 4)
    elif condition == "rain":
        draw_cloud(buf, x, y, 8, 4, 14)
        set_px(buf, x + 2, y + 6, 10)
        set_px(buf, x + 5, y + 6, 10)
        set_px(buf, x + 4, y + 7, 11)
    elif condition == "fog":
        draw_hline(buf, x + 1, x + 7, y + 2, 5)
        draw_hline(buf, x + 0, x + 6, y + 4, 4)
        draw_hline(buf, x + 2, x + 8, y + 6, 3)
    elif condition == "clear_night":
        fill_rect(buf, x + 2, y + 1, 4, 5, 15)
        fill_rect(buf, x + 4, y + 1, 3, 3, 0)
        set_px(buf, x + 7, y + 1, 13)
        set_px(buf, x + 1, y + 5, 6)
    else:  # cloudy
        draw_cloud(buf, x, y + 1, 8, 5, 4)


def temp_color_dark(temp: int) -> int:
    if temp >= 70:
        return 9   # coral warm
    if temp >= 63:
        return 8   # amber
    if temp >= 56:
        return 7   # yellow
    return 10      # cool cyan


# ---------------------------------------------------------------------------
# MOCKUP A: Classic Tidbyt Card + Hourly Strip
# ---------------------------------------------------------------------------


def render_mockup_a(scenario: WeatherScenario, tick: int) -> tuple[tuple[tuple[int, int, int], ...], list[int]]:
    buf = [0] * (WIDTH * HEIGHT)

    # --- Panel 1 (y=0..31): Classic Tidbyt Hero (icon left, big temp + H/L right) ---
    draw_text(buf, 3, 2, scenario.short_city, 10, FONT_3X5)
    tw = measure_text(scenario.time_label, FONT_3X5)
    draw_text(buf, WIDTH - tw - 3, 2, scenario.time_label, 3, FONT_3X5)

    draw_weather_icon_large(buf, 14, 19, scenario.condition, tick, size="md")

    # Big temperature right side
    t_str = f"{scenario.temp}°"
    draw_text(buf, 31, 10, t_str, 6, FONT_BIG_DIGITS, spacing=1)
    # Compact H/L under temp
    draw_text(buf, 31, 24, f"H{scenario.high}", 9, FONT_3X5)
    draw_text(buf, 47, 24, f"L{scenario.low}", 10, FONT_3X5)

    # Panel divider
    draw_hline(buf, 2, WIDTH - 3, 32, 2)

    # --- Panel 2 (y=33..63): Condition pill + 2x2 Tidbyt metrics grid ---
    fill_round_rect(buf, 3, 35, WIDTH - 6, 9, 1)
    draw_text_centered(buf, WIDTH // 2, 37, scenario.condition_label, 7, FONT_3X5)

    # 2x2 subtle metric cards (staying left of broken pixel x=63, y=48!)
    fill_round_rect(buf, 3, 46, 28, 15, 1)
    fill_round_rect(buf, 33, 46, 28, 15, 1)

    # Left card: FEELS & HUMIDITY
    draw_text(buf, 5, 48, "FL", 3, FONT_3X5)
    draw_text(buf, 16, 48, f"{scenario.feels_like}°", 6, FONT_3X5)
    draw_text(buf, 5, 55, "HM", 3, FONT_3X5)
    draw_text(buf, 16, 55, f"{scenario.humidity}%", 12, FONT_3X5)

    # Right card: WIND & RAIN
    draw_text(buf, 34, 48, "WN", 3, FONT_3X5)
    draw_text(buf, 47, 48, f"{scenario.wind_mph}", 6, FONT_3X5)
    draw_text(buf, 34, 55, "RN", 3, FONT_3X5)
    draw_text(buf, 46, 55, f"{scenario.rain_pct}%", 10, FONT_3X5)

    # Panel divider
    draw_hline(buf, 2, WIDTH - 3, 64, 2)

    # --- Panel 3 (y=65..95): 4-Column Tidbyt Hourly Forecast ---
    draw_text(buf, 3, 66, "HOURLY", 3, FONT_3X5)
    cols = scenario.hourly[:4]
    col_w = 16
    for i, hp in enumerate(cols):
        x0 = i * col_w
        cx = x0 + col_w // 2
        if i > 0:
            draw_vline(buf, x0, 73, 93, 1)
        draw_text_centered(buf, cx, 73, hp.label, 4, FONT_3X5)
        draw_weather_icon_mini(buf, cx - 4, 80, hp.condition)
        draw_text_centered(buf, cx, 89, f"{hp.temp}°", temp_color_dark(hp.temp), FONT_3X5)

    return TIDBYT_DARK_PALETTE, buf


# ---------------------------------------------------------------------------
# MOCKUP B: Atmospheric Bay Area Sky Scene (Golden Gate + Sky + Sparkline)
# ---------------------------------------------------------------------------


def render_mockup_b(scenario: WeatherScenario, tick: int) -> tuple[tuple[tuple[int, int, int], ...], list[int]]:
    pal = scene_palette(scenario)
    buf = [1] * (WIDTH * HEIGHT)

    # --- Pure Atmospheric Sky Backdrop (y=0..49) ---
    fill_rect(buf, 0, 0, WIDTH, 16, 1)
    fill_rect(buf, 0, 16, WIDTH, 17, 2)
    fill_rect(buf, 0, 33, WIDTH, 17, 3)

    # Subtle dither transitions between sky gradient bands
    for x in range(0, WIDTH, 2):
        set_px(buf, x, 16, 1)
        set_px(buf, x + 1, 15, 2)
        set_px(buf, x, 33, 2)
        set_px(buf, x + 1, 32, 3)

    # Celestial body & animated weather effects in the sky
    if scenario.condition == "clear_night":
        for sx, sy, ph in (
            (7, 6, 0), (20, 10, 1), (36, 7, 2), (57, 11, 3),
            (12, 34, 4), (29, 39, 5), (46, 36, 6), (58, 42, 7),
        ):
            if (tick // 3 + ph) % 4 != 0:
                set_px(buf, sx, sy, 15 if ph % 2 == 0 else 7)
        fill_circle(buf, 50, 17, 6, 15)
        fill_circle(buf, 53, 15, 5, 1)
    elif scenario.condition in ("sunny", "partly_cloudy"):
        sx, sy = 50, 16
        fill_circle(buf, sx, sy, 6, 8)
        fill_circle(buf, sx, sy, 4, 9)
        fill_circle(buf, sx - 1, sy - 1, 3, 8)
        for i in range(8):
            a = i * math.pi / 4 + tick * 0.06
            r_ray = 8 + (1 if (i + (tick // 3)) % 2 == 0 else 0)
            set_px(buf, round(sx + math.cos(a) * r_ray), round(sy + math.sin(a) * r_ray), 8)

    # Drifting clouds in lower sky
    if scenario.condition in ("partly_cloudy", "rain", "fog"):
        c1x = ((tick // 2) % (WIDTH + 24)) - 22
        c2x = (((tick // 3) + 34) % (WIDTH + 24)) - 22
        draw_cloud(buf, c1x, 30, 20, 6, 5)
        draw_cloud(buf, c2x, 37, 15, 6, 5)
    elif scenario.condition == "sunny":
        # Wispy distant high cloud drifting gently
        c1x = ((tick // 4) % (WIDTH + 20)) - 18
        draw_cloud(buf, c1x, 36, 13, 6, 5)

    # Rolling coastal fog layers
    if scenario.condition == "fog":
        shift = (tick // 2) % 10
        for y, c in ((37, 6), (41, 5), (45, 6)):
            for seg in range(-10, WIDTH + 10, 18):
                draw_hline(buf, seg + shift, seg + shift + 11, y, c)

    # Falling rain streaks across the sky
    if scenario.condition == "rain":
        for i in range(14):
            rx = (i * 7 + (tick // 2)) % WIDTH
            ry = (i * 9 + tick * 3) % 48
            set_px(buf, rx, ry, 11)
            set_px(buf, rx + 1, ry - 1, 6)

    # --- Overlaid Crisp Hero Text in Upper Sky (with black drop shadow) ---
    draw_text(buf, 4, 3, scenario.short_city, 7, FONT_3X5, shadow=0)
    draw_text(buf, 4, 11, f"{scenario.temp}°", 7, FONT_BIG_DIGITS, spacing=1, shadow=0)
    draw_text(buf, 4, 24, f"H{scenario.high} L{scenario.low}", 15, FONT_3X5, shadow=0)

    # --- Lower Dark Glass Info + Day Temperature Graph Tray (y=50..95) ---
    fill_rect(buf, 0, 50, WIDTH, HEIGHT - 50, 4)
    draw_hline(buf, 0, WIDTH - 1, 50, 12)

    # Condition + quick wind/rain/humidity strip
    draw_text(buf, 3, 53, scenario.condition_label, 7, FONT_3X5)
    draw_text(buf, 3, 60, f"W{scenario.wind_mph}", 13, FONT_3X5)
    draw_text(buf, 22, 60, f"R{scenario.rain_pct}%", 11, FONT_3X5)
    draw_text(buf, 43, 60, f"H{scenario.humidity}%", 14, FONT_3X5)

    draw_hline(buf, 3, WIDTH - 4, 67, 12)

    # Temperature graph through the day (y=70..86) with subtle area fill, colored curve, peak/low dots, and time axis
    pts = scenario.hourly
    temps = [h.temp for h in pts]
    tmin, tmax = min(temps) - 1, max(temps) + 1
    span = max(tmax - tmin, 4)

    coords: list[tuple[int, int, int]] = []
    for i, hp in enumerate(pts):
        px = 5 + round(i * (53 / max(len(pts) - 1, 1)))
        py = 85 - round(((hp.temp - tmin) / span) * 13)
        coords.append((px, py, hp.temp))

    def curve_col(t: int) -> int:
        if t >= 68:
            return 10  # warm coral-orange
        if t >= 62:
            return 9   # amber
        if t >= 56:
            return 8   # warm yellow
        return 11      # cool sky cyan

    # Subtle shaded under-curve ticks & horizontal baseline
    draw_hline(buf, 3, WIDTH - 4, 86, 12)
    for i in range(len(coords) - 1):
        x0, y0, t0 = coords[i]
        x1, y1, _ = coords[i + 1]
        steps = max(abs(x1 - x0), 1)
        for s in range(steps + 1):
            ix = round(x0 + (x1 - x0) * s / steps)
            iy = round(y0 + (y1 - y0) * s / steps)
            for fy in range(iy + 2, 86, 2):
                if ix % 2 == 0:
                    set_px(buf, ix, fy, 12)
        draw_line(buf, x0, y0, x1, y1, curve_col(t0))

    # Glowing data nodes
    for px, py, t in coords:
        fill_rect(buf, px - 1, py - 1, 3, 3, curve_col(t))
        set_px(buf, px, py, 7)

    # Time axis labels (start, mid, end)
    draw_text(buf, 2, 89, pts[0].label, 13, FONT_3X5)
    draw_text_centered(buf, 32, 89, pts[len(pts) // 2 - 1].label, 13, FONT_3X5)
    lw = measure_text(pts[-1].label, FONT_3X5)
    draw_text(buf, WIDTH - lw - 2, 89, pts[-1].label, 13, FONT_3X5)

    return pal, buf


# ---------------------------------------------------------------------------
# MOCKUP C: Tidbyt Temperature Graph + 3-Day Forecast (Data Dashboard)
# ---------------------------------------------------------------------------


def render_mockup_c(scenario: WeatherScenario, tick: int) -> tuple[tuple[tuple[int, int, int], ...], list[int]]:
    buf = [0] * (WIDTH * HEIGHT)

    # --- Panel 1 (y=0..31): Crisp Compact Header + Hero Temp ---
    draw_text(buf, 2, 2, scenario.short_city, 10, FONT_3X5)
    tw = measure_text(scenario.time_label, FONT_3X5)
    draw_text(buf, WIDTH - tw - 2, 2, scenario.time_label, 3, FONT_3X5)

    draw_weather_icon_large(buf, 12, 19, scenario.condition, tick, size="md")
    draw_text(buf, 27, 10, f"{scenario.temp}°", 6, FONT_BIG_DIGITS, spacing=1)
    draw_text(buf, 52, 14, "F", 4, FONT_5X7)
    short_cond = {
        "partly_cloudy": "PT CLOUDY",
        "sunny": "SUNNY",
        "fog": "SF FOG",
        "rain": "SHOWERS",
        "clear_night": "CLEAR",
    }.get(scenario.condition, scenario.condition_label[:9])
    draw_text(buf, 27, 24, short_cond, 7, FONT_3X5)

    draw_hline(buf, 0, WIDTH - 1, 32, 2)

    # --- Panel 2 (y=33..63): 12-Hour Temperature Curve + Rain Probability ---
    draw_text(buf, 2, 34, "12H", 3, FONT_3X5)
    draw_text(buf, 22, 34, f"H:{scenario.high}°", 9, FONT_3X5)
    draw_text(buf, 43, 34, f"L:{scenario.low}°", 10, FONT_3X5)

    # Plot 6 hourly points across x=5..58, y=42..55
    pts = scenario.hourly
    temps = [p.temp for p in pts]
    tmin, tmax = min(temps) - 1, max(temps) + 1
    span = max(tmax - tmin, 4)

    coords: list[tuple[int, int, int]] = []
    for i, hp in enumerate(pts):
        px = 5 + round(i * (52 / max(len(pts) - 1, 1)))
        py = 54 - round(((hp.temp - tmin) / span) * 11)
        coords.append((px, py, hp.temp))

    # Subtle vertical grid + rain bars along bottom
    for i, (px, py, t) in enumerate(coords):
        rain_h = round((pts[i].rain_pct / 100.0) * 5)
        if rain_h > 0:
            fill_rect(buf, px - 1, 56 - rain_h, 3, rain_h, 11)

    # Connect curve
    for i in range(len(coords) - 1):
        x0, y0, t0 = coords[i]
        x1, y1, _ = coords[i + 1]
        draw_line(buf, x0, y0, x1, y1, temp_color_dark(t0))

    # Glowing data dots
    for px, py, t in coords:
        fill_rect(buf, px - 1, py - 1, 3, 3, temp_color_dark(t))
        set_px(buf, px, py, 6)

    # X-axis time ticks (first, mid, last)
    draw_text(buf, 2, 58, pts[0].label, 3, FONT_3X5)
    draw_text_centered(buf, 31, 58, pts[2].label, 3, FONT_3X5)
    lw = measure_text(pts[-1].label, FONT_3X5)
    draw_text(buf, WIDTH - lw - 2, 58, pts[-1].label, 3, FONT_3X5)

    draw_hline(buf, 0, WIDTH - 1, 64, 2)

    # --- Panel 3 (y=65..95): 3-Day Forecast with Temp Range Bars ---
    all_lo = min(d.low for d in scenario.daily)
    all_hi = max(d.high for d in scenario.daily)
    d_span = max(all_hi - all_lo, 4)

    for idx, day in enumerate(scenario.daily):
        ry = 67 + idx * 10
        if idx > 0:
            draw_hline(buf, 2, WIDTH - 3, ry - 2, 1)
        draw_text(buf, 1, ry + 1, day.day, 5, FONT_3X5)
        draw_weather_icon_mini(buf, 17, ry, day.condition)
        draw_text(buf, 28, ry + 1, f"{day.low}", 10, FONT_3X5)

        # Range bar (x=38..51, width=14)
        bar_x, bar_w = 38, 14
        fill_rect(buf, bar_x, ry + 2, bar_w, 3, 1)
        s0 = round(((day.low - all_lo) / d_span) * (bar_w - 3))
        s1 = round(((day.high - all_lo) / d_span) * bar_w)
        s1 = max(s1, s0 + 3)
        for bx in range(s0, min(s1, bar_w)):
            frac = bx / max(bar_w - 1, 1)
            c = 10 if frac < 0.35 else (7 if frac < 0.7 else 9)
            fill_rect(buf, bar_x + bx, ry + 2, 1, 3, c)

        draw_text(buf, 54, ry + 1, f"{day.high}", 9, FONT_3X5)

    return TIDBYT_DARK_PALETTE, buf


# ---------------------------------------------------------------------------
# MOCKUP D: Bold Minimal Poster (Glanceable From Across the Room)
# ---------------------------------------------------------------------------


def render_mockup_d(scenario: WeatherScenario, tick: int) -> tuple[tuple[tuple[int, int, int], ...], list[int]]:
    buf = [0] * (WIDTH * HEIGHT)

    # --- Panel 1 (y=0..31): Giant Centered Animated Weather Art + SF badge ---
    fill_round_rect(buf, 2, 2, 11, 7, 1)
    draw_text(buf, 4, 3, "SF", 10, FONT_3X5)

    draw_weather_icon_large(buf, 32, 17, scenario.condition, tick, size="lg")

    # --- Panel 2 (y=32..63): Massive Glanceable Temperature + Condition ---
    # Draw 2x scaled crisp 5x7 digits -> 10x14 bold giant numerals + crisp 4x4 degree ring
    t_digits = f"{scenario.temp}"
    t_color = temp_color_dark(scenario.temp)
    w_digits = measure_text(t_digits, FONT_5X7, spacing=2, scale=2)
    tx0 = (WIDTH - (w_digits + 6)) // 2 + 1
    dx_end = draw_text(buf, tx0, 36, t_digits, 6, FONT_5X7, spacing=2, scale=2)
    # Crisp 4x4 hollow degree circle
    for ox, oy in ((1, 0), (2, 0), (0, 1), (3, 1), (0, 2), (3, 2), (1, 3), (2, 3)):
        set_px(buf, dx_end + ox, 36 + oy, 6)
    # Subtle color accent underline
    draw_hline(buf, 10, WIDTH - 11, 52, t_color)
    draw_text_centered(buf, WIDTH // 2, 55, scenario.condition_label, 4, FONT_3X5)

    # --- Panel 3 (y=64..95): Bold Color-Blocked High / Low + Wind/Rain Footer ---
    # HI card (left)
    fill_round_rect(buf, 3, 67, 28, 16, 1)
    draw_hline(buf, 5, 28, 67, 9)
    draw_text_centered(buf, 17, 70, "HIGH", 9, FONT_3X5)
    draw_text_centered(buf, 17, 76, f"{scenario.high}°", 6, FONT_3X5)

    # LO card (right)
    fill_round_rect(buf, 33, 67, 28, 16, 1)
    draw_hline(buf, 35, 58, 67, 10)
    draw_text_centered(buf, 47, 70, "LOW", 10, FONT_3X5)
    draw_text_centered(buf, 47, 76, f"{scenario.low}°", 6, FONT_3X5)

    # Clean bottom footer bar
    draw_text(buf, 3, 87, f"{scenario.wind_mph}MPH", 4, FONT_3X5)
    r_text = f"RAIN {scenario.rain_pct}%"
    rw = measure_text(r_text, FONT_3X5)
    draw_text(buf, WIDTH - rw - 3, 87, r_text, 10, FONT_3X5)

    return TIDBYT_DARK_PALETTE, buf


# ---------------------------------------------------------------------------
# Registry of Mockups
# ---------------------------------------------------------------------------

MOCKUPS: tuple[tuple[str, str, str, Callable[[WeatherScenario, int], tuple[tuple[tuple[int, int, int], ...], list[int]]]], ...] = (
    (
        "A",
        "Classic Tidbyt Card + Hourly",
        "Icon + bold temp on Board 1, 2x2 metrics on Board 2, 4-hour forecast strip on Board 3.",
        render_mockup_a,
    ),
    (
        "B",
        "Atmospheric Bay Scene",
        "Dynamic sky + Golden Gate silhouette + drifting weather on top, hourly temp bars below.",
        render_mockup_b,
    ),
    (
        "C",
        "Tidbyt Graph + 3-Day",
        "Compact hero on Board 1, 12-hour temp curve & rain ticks on Board 2, 3-day range bars on Board 3.",
        render_mockup_c,
    ),
    (
        "D",
        "Bold Minimal Poster",
        "Giant animated weather art on Board 1, across-the-room temperature on Board 2, HI/LO cards on Board 3.",
        render_mockup_d,
    ),
)

DISABLED_PIXELS = load_disabled_pixels()


def render_masked_frame(
    mockup_id: str, scenario_id: str, tick: int
) -> tuple[tuple[tuple[int, int, int], ...], list[int]]:
    scenario = SCENARIOS[scenario_id]
    fn = dict((m[0], m[3]) for m in MOCKUPS)[mockup_id]
    palette, buf = fn(scenario, tick)
    if DISABLED_PIXELS:
        off_idx = darkest_palette_index(palette)
        buf = apply_pixel_mask(buf, WIDTH, HEIGHT, DISABLED_PIXELS, off_idx)
    return palette, buf


# ---------------------------------------------------------------------------
# Snapshot Export (for visual inspection / verification)
# ---------------------------------------------------------------------------


def export_contact_sheet(out_path: Path, scenario_id: str = "partly_cloudy", tick: int = 4, scale: int = 5) -> None:
    """Render all 4 mockups side-by-side with realistic LED dot spacing into a single PNG."""
    gap = 12
    pad = 12
    board_w = WIDTH * scale
    board_h = HEIGHT * scale
    total_w = pad * 2 + board_w * 4 + gap * 3
    total_h = pad * 2 + board_h
    rgb = bytearray([14, 18, 26] * (total_w * total_h))

    for idx, (mid, _, _, _) in enumerate(MOCKUPS):
        pal, buf = render_masked_frame(mid, scenario_id, tick)
        ox = pad + idx * (board_w + gap)
        oy = pad
        # Board bezel
        for y in range(oy - 2, oy + board_h + 2):
            for x in range(ox - 2, ox + board_w + 2):
                p = (y * total_w + x) * 3
                rgb[p : p + 3] = b"\x08\x0a\x0e"
        # LED pixels with subtle 1px pitch gap
        for py in range(HEIGHT):
            for px in range(WIDTH):
                r, g, b = pal[buf[py * WIDTH + px] & 0x0F]
                if r == 0 and g == 0 and b == 0:
                    r, g, b = 18, 22, 29
                for dy in range(scale - 1):
                    row_off = ((oy + py * scale + dy) * total_w + (ox + px * scale)) * 3
                    for dx in range(scale - 1):
                        p = row_off + dx * 3
                        rgb[p] = r
                        rgb[p + 1] = g
                        rgb[p + 2] = b
        # Subtle dashed panel seam markers on left/right edges
        for seam_y in (32 * scale, 64 * scale):
            for dx in range(0, board_w, 4):
                p = ((oy + seam_y) * total_w + (ox + dx)) * 3
                rgb[p] = 40
                rgb[p + 1] = 110
                rgb[p + 2] = 155

    out_path.parent.mkdir(parents=True, exist_ok=True)
    write_png(out_path, total_w, total_h, bytes(rgb))


# ---------------------------------------------------------------------------
# Interactive Side-by-Side HUB75 LED Board Emulator Web Server
# ---------------------------------------------------------------------------

GALLERY_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>SF Bay Weather — HUB75 LED Board Mockups</title>
  <style>
    :root {
      --bg: #0c1017;
      --panel: #151b26;
      --border: #263144;
      --text: #e6edf7;
      --muted: #8b9bb4;
      --accent: #38bdf8;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      min-height: 100vh;
      background: radial-gradient(circle at top, #172033 0%, var(--bg) 60%);
      color: var(--text);
      font-family: ui-sans-serif, system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
      padding: 20px 24px 36px;
    }
    header {
      max-width: 1360px;
      margin: 0 auto 18px;
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 14px 18px;
    }
    h1 {
      margin: 0;
      font-size: 17px;
      font-weight: 700;
    }
    .sub {
      font-size: 12px;
      color: var(--muted);
      margin-top: 2px;
    }
    .controls {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 8px;
    }
    button.pill {
      appearance: none;
      border: 1px solid var(--border);
      background: #1d2534;
      color: var(--text);
      padding: 7px 12px;
      border-radius: 999px;
      font-size: 12px;
      font-weight: 600;
      cursor: pointer;
      transition: all 0.12s ease;
    }
    button.pill:hover { border-color: var(--accent); }
    button.pill.active {
      background: var(--accent);
      color: #06121e;
      border-color: var(--accent);
    }
    label.chk {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      font-size: 12px;
      color: var(--muted);
      cursor: pointer;
      margin-left: 6px;
    }
    .grid {
      max-width: 1360px;
      margin: 0 auto;
      display: grid;
      grid-template-columns: repeat(4, minmax(260px, 1fr));
      gap: 18px;
      align-items: start;
    }
    @media (max-width: 1180px) {
      .grid { grid-template-columns: repeat(2, minmax(260px, 1fr)); }
    }
    @media (max-width: 620px) {
      .grid { grid-template-columns: 1fr; }
    }
    .card {
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 14px;
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 10px;
      transition: border-color 0.15s ease, transform 0.15s ease;
      cursor: pointer;
    }
    .card:hover { border-color: var(--accent); transform: translateY(-2px); }
    .card.focused { border-color: var(--accent); box-shadow: 0 0 0 2px rgba(56, 189, 248, 0.25); }
    .card-head {
      width: 100%;
      display: flex;
      align-items: center;
      gap: 8px;
    }
    .tag {
      background: #233046;
      color: var(--accent);
      font-weight: 800;
      font-size: 12px;
      padding: 3px 8px;
      border-radius: 6px;
      font-family: ui-monospace, monospace;
    }
    .title { font-size: 14px; font-weight: 700; }
    .desc {
      width: 100%;
      font-size: 12px;
      color: var(--muted);
      line-height: 1.4;
      min-height: 34px;
    }
    .bezel {
      background: #080a0e;
      padding: 10px;
      border-radius: 10px;
      border: 2px solid #222938;
      position: relative;
      box-shadow: 0 14px 36px rgba(0,0,0,0.55);
    }
    .canvas-wrap {
      position: relative;
      line-height: 0;
      background: #050608;
      border-radius: 4px;
      overflow: hidden;
    }
    canvas {
      display: block;
      width: 256px;
      height: 384px;
      image-rendering: pixelated;
    }
    .seams {
      position: absolute;
      inset: 0;
      pointer-events: none;
      display: flex;
      flex-direction: column;
    }
    .seam {
      flex: 1;
      border-bottom: 1px dashed rgba(56, 189, 248, 0.45);
      position: relative;
    }
    .seam:last-child { border-bottom: none; }
    .seam span {
      position: absolute;
      right: 4px;
      top: 3px;
      font-size: 9px;
      font-family: ui-monospace, monospace;
      color: rgba(186, 230, 253, 0.8);
      background: rgba(8, 10, 14, 0.7);
      padding: 1px 4px;
      border-radius: 3px;
    }
    .modal {
      position: fixed;
      inset: 0;
      background: rgba(5, 8, 14, 0.86);
      display: none;
      align-items: center;
      justify-content: center;
      z-index: 20;
      padding: 20px;
    }
    .modal.open { display: flex; }
    .modal-inner {
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 16px;
      padding: 18px 22px;
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 12px;
    }
    .modal canvas {
      width: 384px;
      height: 576px;
    }
  </style>
</head>
<body>
  <header>
    <div>
      <h1>SF Bay Area Weather — 64×96 HUB75 Mockups</h1>
      <div class="sub">Authentic 16-color wire-format frames with Board 2 broken-pixel mask (63, 48). Click any board to zoom in.</div>
    </div>
    <div class="controls">
      <div id="scenarioBtns" style="display:flex;gap:6px;flex-wrap:wrap;"></div>
      <label class="chk"><input type="checkbox" id="ledDots" checked /> LED Dots</label>
      <label class="chk"><input type="checkbox" id="showSeams" checked /> Board 1–3 Seams</label>
    </div>
  </header>

  <main class="grid" id="grid"></main>

  <div class="modal" id="modal">
    <div class="modal-inner">
      <div style="display:flex;justify-content:space-between;align-items:center;width:100%;">
        <strong id="modalTitle"></strong>
        <button class="pill" id="closeModal">Close (Esc)</button>
      </div>
      <div class="bezel">
        <div class="canvas-wrap">
          <canvas id="zoomCanvas" width="512" height="768"></canvas>
          <div class="seams" id="zoomSeams">
            <div class="seam"><span>Board 1</span></div>
            <div class="seam"><span>Board 2</span></div>
            <div class="seam"><span>Board 3</span></div>
          </div>
        </div>
      </div>
    </div>
  </div>

  <script>
    const W = 64, H = 96;
    const META = __META_JSON__;
    let currentScenario = "partly_cloudy";
    let tick = 0;
    let zoomedId = null;
    let latestFrames = {};

    const ledDotsEl = document.getElementById("ledDots");
    const showSeamsEl = document.getElementById("showSeams");
    const grid = document.getElementById("grid");
    const scenarioBtns = document.getElementById("scenarioBtns");
    const modal = document.getElementById("modal");
    const modalTitle = document.getElementById("modalTitle");
    const zoomCanvas = document.getElementById("zoomCanvas");
    const zoomCtx = zoomCanvas.getContext("2d", { alpha: false });
    const zoomSeams = document.getElementById("zoomSeams");

    const canvases = {};
    const seamOverlays = [];

    for (const s of META.scenarios) {
      const b = document.createElement("button");
      b.className = "pill" + (s.id === currentScenario ? " active" : "");
      b.textContent = s.name;
      b.onclick = () => {
        currentScenario = s.id;
        for (const el of scenarioBtns.children) el.classList.remove("active");
        b.classList.add("active");
        fetchFrame();
      };
      scenarioBtns.appendChild(b);
    }

    for (const m of META.mockups) {
      const card = document.createElement("div");
      card.className = "card";
      card.innerHTML = `
        <div class="card-head">
          <span class="tag">Option ${m.id}</span>
          <span class="title">${m.title}</span>
        </div>
        <div class="desc">${m.desc}</div>
        <div class="bezel">
          <div class="canvas-wrap">
            <canvas width="384" height="576"></canvas>
            <div class="seams">
              <div class="seam"><span>Board 1</span></div>
              <div class="seam"><span>Board 2</span></div>
              <div class="seam"><span>Board 3</span></div>
            </div>
          </div>
        </div>
      `;
      const cvs = card.querySelector("canvas");
      canvases[m.id] = cvs.getContext("2d", { alpha: false });
      seamOverlays.push(card.querySelector(".seams"));
      card.onclick = () => {
        zoomedId = m.id;
        modalTitle.textContent = `Option ${m.id} — ${m.title}`;
        modal.classList.add("open");
        renderAll();
      };
      grid.appendChild(card);
    }
    seamOverlays.push(zoomSeams);

    document.getElementById("closeModal").onclick = () => { zoomedId = null; modal.classList.remove("open"); };
    modal.onclick = (e) => { if (e.target === modal) { zoomedId = null; modal.classList.remove("open"); } };
    window.addEventListener("keydown", (e) => { if (e.key === "Escape") { zoomedId = null; modal.classList.remove("open"); } });

    function updateSeams() {
      const disp = showSeamsEl.checked ? "flex" : "none";
      for (const el of seamOverlays) el.style.display = disp;
    }
    showSeamsEl.onchange = updateSeams;
    ledDotsEl.onchange = () => renderAll();
    updateSeams();

    function decodePacked(b64) {
      const bin = atob(b64);
      const out = new Uint8Array(W * H);
      let idx = 0;
      for (let i = 0; i < bin.length && idx < out.length; i++) {
        const byte = bin.charCodeAt(i);
        out[idx++] = (byte >> 4) & 0x0F;
        if (idx < out.length) out[idx++] = byte & 0x0F;
      }
      return out;
    }

    function drawBoard(ctx, cell, palette, pixels) {
      const dots = ledDotsEl.checked;
      ctx.fillStyle = "#06080b";
      ctx.fillRect(0, 0, W * cell, H * cell);

      if (!dots) {
        for (let y = 0; y < H; y++) {
          const row = y * W;
          for (let x = 0; x < W; x++) {
            const [r, g, b] = palette[pixels[row + x]];
            ctx.fillStyle = `rgb(${r},${g},${b})`;
            ctx.fillRect(x * cell, y * cell, cell, cell);
          }
        }
        return;
      }

      const radius = cell * 0.37;
      const half = cell * 0.5;
      for (let y = 0; y < H; y++) {
        const row = y * W;
        const cy = y * cell + half;
        for (let x = 0; x < W; x++) {
          const [r, g, b] = palette[pixels[row + x]];
          const cx = x * cell + half;
          if (r === 0 && g === 0 && b === 0) {
            ctx.fillStyle = "#12161d";
            ctx.beginPath();
            ctx.arc(cx, cy, radius, 0, Math.PI * 2);
            ctx.fill();
          } else {
            ctx.fillStyle = `rgba(${r},${g},${b},0.22)`;
            ctx.beginPath();
            ctx.arc(cx, cy, radius * 1.32, 0, Math.PI * 2);
            ctx.fill();
            ctx.fillStyle = `rgb(${r},${g},${b})`;
            ctx.beginPath();
            ctx.arc(cx, cy, radius, 0, Math.PI * 2);
            ctx.fill();
          }
        }
      }
    }

    function renderAll() {
      for (const m of META.mockups) {
        const f = latestFrames[m.id];
        if (!f) continue;
        drawBoard(canvases[m.id], 6, f.palette, f.pixels);
      }
      if (zoomedId && latestFrames[zoomedId]) {
        const f = latestFrames[zoomedId];
        drawBoard(zoomCtx, 8, f.palette, f.pixels);
      }
    }

    let inFlight = false;
    async function fetchFrame() {
      if (inFlight) return;
      inFlight = true;
      try {
        const res = await fetch(`/api/frames?scenario=${encodeURIComponent(currentScenario)}&tick=${tick}`);
        const data = await res.json();
        for (const [id, entry] of Object.entries(data)) {
          latestFrames[id] = { palette: entry.palette, pixels: decodePacked(entry.packed) };
        }
        renderAll();
      } finally {
        inFlight = false;
      }
    }

    fetchFrame();
    setInterval(() => { tick = (tick + 1) % 240; fetchFrame(); }, 250);
  </script>
</body>
</html>
"""


class ReusableTCPServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True


def make_handler() -> type[http.server.BaseHTTPRequestHandler]:
    import base64
    from urllib.parse import parse_qs, urlparse

    meta = {
        "scenarios": [{"id": s.id, "name": s.name} for s in SCENARIOS.values()],
        "mockups": [{"id": m[0], "title": m[1], "desc": m[2]} for m in MOCKUPS],
    }
    html_bytes = GALLERY_HTML.replace("__META_JSON__", json.dumps(meta)).encode("utf-8")

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path in ("/", "/index.html"):
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html_bytes)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(html_bytes)
                return

            if parsed.path == "/api/frames":
                qs = parse_qs(parsed.query)
                scenario_id = qs.get("scenario", ["partly_cloudy"])[0]
                if scenario_id not in SCENARIOS:
                    scenario_id = "partly_cloudy"
                try:
                    tick = int(qs.get("tick", ["0"])[0])
                except ValueError:
                    tick = 0

                payload: dict[str, dict[str, object]] = {}
                for mid, _, _, _ in MOCKUPS:
                    pal, buf = render_masked_frame(mid, scenario_id, tick)
                    # Pack with real wire-format 0x02 encoder (strip 5-byte header -> 4-bit nibbles)
                    packed = encode_frame(tick, WIDTH, HEIGHT, buf)[5:]
                    payload[mid] = {
                        "palette": [list(c) for c in pal],
                        "packed": base64.b64encode(packed).decode("ascii"),
                    }
                body = json.dumps(payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
                return

            self.send_error(404)

        def log_message(self, format: str, *args: object) -> None:
            return

    return Handler


def main() -> None:
    parser = argparse.ArgumentParser(description="Interactive HUB75 LED weather mockup gallery.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8081)
    parser.add_argument("--no-open", action="store_true")
    parser.add_argument("--export-png", type=Path, help="Export a 4-up contact sheet PNG and exit.")
    parser.add_argument("--scenario", default="partly_cloudy", choices=list(SCENARIOS.keys()))
    args = parser.parse_args()

    if args.export_png:
        export_contact_sheet(args.export_png, scenario_id=args.scenario)
        print(f"Exported {args.export_png}")
        return

    url = f"http://{args.host}:{args.port}"
    with ReusableTCPServer((args.host, args.port), make_handler()) as httpd:
        print(f"Weather LED Mockups Gallery running at {url}", flush=True)
        print("Press Ctrl+C to stop.", flush=True)
        if not args.no_open:
            webbrowser.open(url)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\nStopped.")


if __name__ == "__main__":
    main()
