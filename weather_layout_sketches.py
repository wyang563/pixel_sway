"""Interactive 4-board HUB75 emulator comparing discreet condition-text placements for Option B Weather."""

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
    FONT_BIG_DIGITS,
    HEIGHT,
    WIDTH,
    draw_cloud,
    draw_hline,
    draw_line,
    fill_circle,
    fill_rect,
    measure_text,
    set_px,
)

DISABLED_PIXELS = load_disabled_pixels()

SCENARIOS = {
    "mostly_clear": {
        "name": "Mostly Clear (52°F)",
        "city": "SAN MATEO",
        "temp": 52,
        "high": 59,
        "low": 49,
        "condition": "sunny",
        "label": "MOSTLY CLEAR",
        "hourly": [("8A", 52), ("11A", 57), ("2P", 59), ("5P", 56), ("8P", 51)],
    },
    "partly_cloudy": {
        "name": "Partly Cloudy (62°F)",
        "city": "SAN MATEO",
        "temp": 62,
        "high": 66,
        "low": 54,
        "condition": "partly_cloudy",
        "label": "PARTLY CLOUDY",
        "hourly": [("9A", 58), ("12P", 64), ("3P", 66), ("6P", 60), ("9P", 55)],
    },
    "fog": {
        "name": "Coastal Fog (57°F)",
        "city": "SF BAY",
        "temp": 57,
        "high": 60,
        "low": 51,
        "condition": "fog",
        "label": "COASTAL FOG",
        "hourly": [("8A", 54), ("11A", 57), ("2P", 60), ("5P", 56), ("8P", 52)],
    },
    "clear_night": {
        "name": "Clear Night (54°F)",
        "city": "SAN MATEO",
        "temp": 54,
        "high": 64,
        "low": 51,
        "condition": "clear_night",
        "label": "CLEAR NIGHT",
        "hourly": [("9P", 54), ("12A", 52), ("3A", 51), ("6A", 52), ("9A", 58)],
    },
}


def palette_for(cond: str) -> tuple[tuple[int, int, int], ...]:
    if cond == "clear_night":
        sky = ((0x06, 0x0A, 0x1C), (0x0F, 0x1A, 0x38), (0x1B, 0x2D, 0x56))
        tray = (0x08, 0x10, 0x22)
        cloud = ((0x6C, 0x7E, 0xA0), (0x3D, 0x4E, 0x70))
    elif cond == "fog":
        sky = ((0x1C, 0x2B, 0x40), (0x33, 0x46, 0x5C), (0x54, 0x6A, 0x80))
        tray = (0x09, 0x10, 0x1C)
        cloud = ((0xC0, 0xCE, 0xDC), (0x7E, 0x92, 0xA8))
    else:
        sky = ((0x09, 0x22, 0x54), (0x12, 0x40, 0x84), (0x24, 0x68, 0xB4))
        tray = (0x07, 0x0D, 0x1A)
        cloud = ((0xEB, 0xF2, 0xFC), (0x9E, 0xB8, 0xD6))

    return (
        (0x00, 0x00, 0x00),  # 0: Black outline
        sky[0],              # 1: Sky top
        sky[1],              # 2: Sky mid
        sky[2],              # 3: Sky low
        tray,                # 4: Dark tray bg
        cloud[1],            # 5: Cloud shadow
        cloud[0],            # 6: Cloud bright
        (0xFF, 0xFF, 0xFF),  # 7: Pure white
        (0xFF, 0xDC, 0x40),  # 8: Sun / yellow
        (0xFF, 0x92, 0x28),  # 9: Amber
        (0xFF, 0x5A, 0x46),  # 10: Coral high
        (0x38, 0xBD, 0xF8),  # 11: Cyan low
        (0x1E, 0x29, 0x3E),  # 12: Hairline / grid
        (0x6D, 0x85, 0xA6),  # 13: Muted slate text (discreet!)
        (0x49, 0x5E, 0x7B),  # 14: Extra-quiet dim slate
        (0xF6, 0xE8, 0x9E),  # 15: Moon / stars
    )


def draw_outlined(
    buf: list[int],
    x: int,
    y: int,
    text: str,
    color: int,
    font: dict[str, tuple[str, ...]] = FONT_3X5,
    outline: int | None = 0,
) -> int:
    upper = text.upper()
    if outline is not None:
        ox = x
        for ch in upper:
            glyph = font.get(ch) or font.get(" ")
            if not glyph:
                continue
            for gy, row in enumerate(glyph):
                for gx, bit in enumerate(row):
                    if bit == "1":
                        for dy in (-1, 0, 1):
                            for dx in (-1, 0, 1):
                                if dx or dy:
                                    set_px(buf, ox + gx + dx, y + gy + dy, outline)
            ox += len(glyph[0]) + 1
    cx = x
    for ch in upper:
        glyph = font.get(ch) or font.get(" ")
        if not glyph:
            continue
        for gy, row in enumerate(glyph):
            for gx, bit in enumerate(row):
                if bit == "1":
                    set_px(buf, cx + gx, y + gy, color)
        cx += len(glyph[0]) + 1
    return cx


def draw_sky(buf: list[int], sky_h: int, cond: str, tick: int) -> None:
    b1, b2 = sky_h // 3, (sky_h * 2) // 3
    fill_rect(buf, 0, 0, WIDTH, b1, 1)
    fill_rect(buf, 0, b1, WIDTH, b2 - b1, 2)
    fill_rect(buf, 0, b2, WIDTH, sky_h - b2, 3)
    for x in range(0, WIDTH, 2):
        set_px(buf, x, b1, 1)
        set_px(buf, x + 1, b1 - 1, 2)
        set_px(buf, x, b2, 2)
        set_px(buf, x + 1, b2 - 1, 3)

    if cond == "clear_night":
        for sx, sy, ph in ((7, 6, 0), (22, 9, 1), (36, 7, 2), (58, 10, 3), (14, 35, 4), (47, 36, 5)):
            if (tick // 3 + ph) % 4 != 0:
                set_px(buf, sx, sy, 15 if ph % 2 == 0 else 7)
        fill_circle(buf, 51, 16, 5, 15)
        fill_circle(buf, 54, 14, 4, 1)
    elif cond in ("sunny", "partly_cloudy"):
        sx, sy = 51, 15
        fill_circle(buf, sx, sy, 5, 8)
        fill_circle(buf, sx, sy, 3, 9)
        fill_circle(buf, sx - 1, sy - 1, 2, 8)
        for i in range(8):
            a = i * math.pi / 4 + tick * 0.06
            rr = 7 + (1 if (i + tick // 3) % 2 == 0 else 0)
            set_px(buf, round(sx + math.cos(a) * rr), round(sy + math.sin(a) * rr), 8)

    if cond in ("partly_cloudy", "fog"):
        c1x = ((tick // 2) % (WIDTH + 24)) - 22
        draw_cloud(buf, c1x, 29, 19, 6, 5)
    if cond == "fog":
        shift = (tick // 2) % 10
        for fy, fc in ((35, 6), (39, 5), (43, 6)):
            for seg in range(-10, WIDTH + 10, 18):
                draw_hline(buf, seg + shift, seg + shift + 11, fy, fc)


def curve_color(temp: int) -> int:
    if temp >= 70:
        return 10
    if temp >= 62:
        return 9
    if temp >= 56:
        return 8
    return 11


def draw_day_graph(buf: list[int], hourly: list[tuple[str, int]], top_y: int, bottom_y: int, label_y: int) -> None:
    label_limit = top_y
    g_top = top_y + 8
    g_h = max(8, bottom_y - g_top)
    draw_hline(buf, 3, WIDTH - 4, bottom_y + 1, 12)

    temps = [t for _, t in hourly]
    tmin, tmax = min(temps), max(temps)
    span = max(tmax - tmin, 4)

    coords = []
    for i, (lbl, t) in enumerate(hourly):
        px = 5 + round(i * (WIDTH - 11) / max(len(hourly) - 1, 1))
        norm = 0.5 if tmax == tmin else (t - tmin) / span
        py = bottom_y - 1 - round(norm * (g_h - 1))
        coords.append((px, py, t, lbl))

    for i in range(len(coords) - 1):
        x0, y0, t0, _ = coords[i]
        x1, y1, _, _ = coords[i + 1]
        steps = max(abs(x1 - x0), 1)
        for s in range(steps + 1):
            ix = round(x0 + (x1 - x0) * s / steps)
            iy = round(y0 + (y1 - y0) * s / steps)
            if ix % 2 == 0:
                for fy in range(iy + 2, bottom_y + 1, 2):
                    set_px(buf, ix, fy, 12)
        draw_line(buf, x0, y0, x1, y1, curve_color(t0))

    for px, py, t, _ in coords:
        fill_rect(buf, px - 1, py - 1, 3, 3, curve_color(t))
        set_px(buf, px, py, 7)
        s = str(t)
        tw = measure_text(s, FONT_3X5)
        tx = max(1, min(WIDTH - tw - 1, px - tw // 2))
        ty = max(label_limit, py - 8)
        draw_outlined(buf, tx, ty, s, 7, FONT_3X5, outline=4)

    # Time axis (start, mid, end)
    draw_outlined(buf, 2, label_y, hourly[0][0], 13, FONT_3X5, outline=None)
    mid_lbl = hourly[len(hourly) // 2][0]
    mw = measure_text(mid_lbl, FONT_3X5)
    draw_outlined(buf, WIDTH // 2 - mw // 2, label_y, mid_lbl, 13, FONT_3X5, outline=None)
    end_lbl = hourly[-1][0]
    ew = measure_text(end_lbl, FONT_3X5)
    draw_outlined(buf, WIDTH - ew - 2, label_y, end_lbl, 13, FONT_3X5, outline=None)


# ---------------------------------------------------------------------------
# 4 Discreet Condition-Text Layout Sketches
# ---------------------------------------------------------------------------


def draw_shadowed(
    buf: list[int],
    x: int,
    y: int,
    text: str,
    color: int,
    shadow: int = 0,
) -> int:
    cx = x
    for ch in text.upper():
        glyph = FONT_3X5.get(ch) or FONT_3X5.get(" ")
        if not glyph:
            continue
        for gy, row in enumerate(glyph):
            for gx, bit in enumerate(row):
                if bit == "1":
                    set_px(buf, cx + gx + 1, y + gy + 1, shadow)
                    set_px(buf, cx + gx, y + gy, color)
        cx += len(glyph[0]) + 1
    return cx


def render_design_1(sc: dict, tick: int):
    """1. Muted Left Sub-Header (soft slate left-aligned above graph, no bright banner or divider)."""
    pal = palette_for(sc["condition"])
    buf = [1] * (WIDTH * HEIGHT)
    sky_h = 46
    draw_sky(buf, sky_h, sc["condition"], tick)
    fill_rect(buf, 0, sky_h, WIDTH, HEIGHT - sky_h, 4)
    draw_hline(buf, 0, WIDTH - 1, sky_h, 12)

    draw_outlined(buf, 4, 3, sc["city"], 7, FONT_3X5, outline=0)
    draw_outlined(buf, 4, 11, f"{sc['temp']}°", 7, FONT_BIG_DIGITS, outline=0)
    draw_outlined(buf, 4, 25, f"H{sc['high']}", 10, FONT_3X5, outline=0)
    draw_outlined(buf, 21, 25, f"L{sc['low']}", 11, FONT_3X5, outline=0)

    # Discreet muted left-aligned condition above the graph
    draw_outlined(buf, 3, 49, sc["label"], 13, FONT_3X5, outline=None)

    draw_day_graph(buf, sc["hourly"], top_y=58, bottom_y=85, label_y=89)
    return pal, buf


def render_design_2(sc: dict, tick: int):
    """2. Airy Sky-Edge Caption (light drop-shadow in bottom-left sky; bottom half is pure spacious graph)."""
    pal = palette_for(sc["condition"])
    buf = [1] * (WIDTH * HEIGHT)
    sky_h = 50
    draw_sky(buf, sky_h, sc["condition"], tick)
    fill_rect(buf, 0, sky_h, WIDTH, HEIGHT - sky_h, 4)
    draw_hline(buf, 0, WIDTH - 1, sky_h, 12)

    draw_outlined(buf, 4, 3, sc["city"], 7, FONT_3X5, outline=0)
    draw_outlined(buf, 4, 11, f"{sc['temp']}°", 7, FONT_BIG_DIGITS, outline=0)
    draw_outlined(buf, 4, 25, f"H{sc['high']}", 10, FONT_3X5, outline=0)
    draw_outlined(buf, 21, 25, f"L{sc['low']}", 11, FONT_3X5, outline=0)

    # Light airy caption with subtle 1px drop-shadow (no heavy black box) along bottom-left sky
    draw_shadowed(buf, 4, 42, sc["label"], 6, shadow=1)

    # Spacious pure graph filling the entire lower half!
    draw_day_graph(buf, sc["hourly"], top_y=54, bottom_y=85, label_y=89)
    return pal, buf


def render_design_3(sc: dict, tick: int):
    """3. No Condition Text (let the animated sky speak for itself + pure airy day graph)."""
    pal = palette_for(sc["condition"])
    buf = [1] * (WIDTH * HEIGHT)
    sky_h = 48
    draw_sky(buf, sky_h, sc["condition"], tick)
    fill_rect(buf, 0, sky_h, WIDTH, HEIGHT - sky_h, 4)
    draw_hline(buf, 0, WIDTH - 1, sky_h, 12)

    draw_outlined(buf, 4, 3, sc["city"], 7, FONT_3X5, outline=0)
    draw_outlined(buf, 4, 11, f"{sc['temp']}°", 7, FONT_BIG_DIGITS, outline=0)
    draw_outlined(buf, 4, 25, f"H{sc['high']}", 10, FONT_3X5, outline=0)
    draw_outlined(buf, 21, 25, f"L{sc['low']}", 11, FONT_3X5, outline=0)

    # Bottom half: pure temperature curve with generous breathing room
    draw_day_graph(buf, sc["hourly"], top_y=53, bottom_y=85, label_y=89)
    return pal, buf


def render_design_4(sc: dict, tick: int):
    """4. Dim Footer Whisper (sky flows straight into the graph; ultra-quiet dim caption at the very bottom)."""
    pal = palette_for(sc["condition"])
    buf = [1] * (WIDTH * HEIGHT)
    sky_h = 43
    draw_sky(buf, sky_h, sc["condition"], tick)
    fill_rect(buf, 0, sky_h, WIDTH, HEIGHT - sky_h, 4)
    draw_hline(buf, 0, WIDTH - 1, sky_h, 12)

    draw_outlined(buf, 4, 3, sc["city"], 7, FONT_3X5, outline=0)
    draw_outlined(buf, 4, 11, f"{sc['temp']}°", 7, FONT_BIG_DIGITS, outline=0)
    draw_outlined(buf, 4, 25, f"H{sc['high']}", 10, FONT_3X5, outline=0)
    draw_outlined(buf, 21, 25, f"L{sc['low']}", 11, FONT_3X5, outline=0)

    # Graph sits high and clean right below sky
    draw_day_graph(buf, sc["hourly"], top_y=47, bottom_y=76, label_y=80)

    # Ultra-discrete dim footer caption at the very bottom edge (with 2px bottom breathing room)
    draw_hline(buf, 3, WIDTH - 4, 87, 12)
    draw_outlined(buf, 3, 89, sc["label"], 14, FONT_3X5, outline=None)
    return pal, buf


DESIGNS = (
    ("1", "Muted Left Sub-Header", "Soft slate left-aligned condition quietly tucked above the graph (no loud white banner).", render_design_1),
    ("2", "Airy Sky-Edge Caption", "Soft caption along the bottom-left sky edge; entire dark tray is pure spacious graph.", render_design_2),
    ("3", "Pure Visual (No Text)", "Drop the condition text altogether—let the animated sky tell the story + pure graph below.", render_design_3),
    ("4", "Dim Footer Whisper", "Sky flows straight into the graph; ultra-quiet dim condition caption at the very bottom.", render_design_4),
)


def render_masked(design_id: str, scenario_id: str, tick: int):
    sc = SCENARIOS[scenario_id]
    fn = dict((d[0], d[3]) for d in DESIGNS)[design_id]
    pal, buf = fn(sc, tick)
    if DISABLED_PIXELS:
        buf = apply_pixel_mask(buf, WIDTH, HEIGHT, DISABLED_PIXELS, darkest_palette_index(pal))
    return pal, buf


def export_png(out_path: Path, scenario_id: str = "mostly_clear", tick: int = 6, scale: int = 5) -> None:
    gap, pad = 12, 12
    bw, bh = WIDTH * scale, HEIGHT * scale
    tw, th = pad * 2 + bw * 4 + gap * 3, pad * 2 + bh
    rgb = bytearray([14, 18, 26] * (tw * th))
    for idx, (did, _, _, _) in enumerate(DESIGNS):
        pal, buf = render_masked(did, scenario_id, tick)
        ox, oy = pad + idx * (bw + gap), pad
        for py in range(HEIGHT):
            for px in range(WIDTH):
                r, g, b = pal[buf[py * WIDTH + px] & 0x0F]
                if r == 0 and g == 0 and b == 0:
                    r, g, b = 15, 19, 26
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
  <title>Weather Condition Text — 4 Discreet Sketches</title>
  <style>
    :root { --bg:#0c1017; --panel:#151b26; --border:#263144; --text:#e6edf7; --muted:#8b9bb4; --accent:#38bdf8; }
    * { box-sizing:border-box; }
    body { margin:0; min-height:100vh; background:radial-gradient(circle at top,#172033 0%,var(--bg) 60%); color:var(--text); font-family:ui-sans-serif,system-ui,sans-serif; padding:20px 24px 36px; }
    header { max-width:1360px; margin:0 auto 18px; display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:12px; background:var(--panel); border:1px solid var(--border); border-radius:14px; padding:14px 18px; }
    h1 { margin:0; font-size:17px; }
    .sub { font-size:12px; color:var(--muted); margin-top:2px; }
    .controls { display:flex; flex-wrap:wrap; align-items:center; gap:8px; }
    button.pill { border:1px solid var(--border); background:#1d2534; color:var(--text); padding:7px 12px; border-radius:999px; font-size:12px; font-weight:600; cursor:pointer; }
    button.pill.active { background:var(--accent); color:#06121e; border-color:var(--accent); }
    .grid { max-width:1360px; margin:0 auto; display:grid; grid-template-columns:repeat(4,minmax(260px,1fr)); gap:18px; }
    @media (max-width:1180px){ .grid{ grid-template-columns:repeat(2,minmax(260px,1fr)); } }
    .card { background:var(--panel); border:1px solid var(--border); border-radius:14px; padding:14px; display:flex; flex-direction:column; align-items:center; gap:10px; }
    .card-head { width:100%; display:flex; align-items:center; gap:8px; }
    .tag { background:#233046; color:var(--accent); font-weight:800; font-size:12px; padding:3px 8px; border-radius:6px; font-family:ui-monospace,monospace; }
    .title { font-size:14px; font-weight:700; }
    .desc { width:100%; font-size:12px; color:var(--muted); line-height:1.4; min-height:34px; }
    .bezel { background:#080a0e; padding:10px; border-radius:10px; border:2px solid #222938; }
    canvas { display:block; width:256px; height:384px; image-rendering:pixelated; }
  </style>
</head>
<body>
  <header>
    <div>
      <h1>Weather Condition Text — 4 Discreet Placement Sketches</h1>
      <div class="sub">Authentic 64×96 16-color HUB75 frames. Switch conditions to compare contrast across day, fog, and night.</div>
    </div>
    <div class="controls" id="scenarioBtns"></div>
  </header>
  <main class="grid" id="grid"></main>
  <script>
    const W=64, H=96, META=__META__;
    let scenario="mostly_clear", tick=0;
    const canvases={};
    const sb=document.getElementById("scenarioBtns");
    for(const s of META.scenarios){
      const b=document.createElement("button");
      b.className="pill"+(s.id===scenario?" active":"");
      b.textContent=s.name;
      b.onclick=()=>{ scenario=s.id; for(const el of sb.children) el.classList.remove("active"); b.classList.add("active"); poll(); };
      sb.appendChild(b);
    }
    const grid=document.getElementById("grid");
    for(const d of META.designs){
      const card=document.createElement("div");
      card.className="card";
      card.innerHTML=`<div class="card-head"><span class="tag">Design ${d.id}</span><span class="title">${d.title}</span></div><div class="desc">${d.desc}</div><div class="bezel"><canvas width="384" height="576"></canvas></div>`;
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
      const res=await fetch(`/api/frames?scenario=${encodeURIComponent(scenario)}&tick=${tick}`);
      const data=await res.json();
      for(const [id,f] of Object.entries(data)) draw(canvases[id], f.palette, decode(f.packed));
    }
    poll(); setInterval(()=>{ tick=(tick+1)%240; poll(); }, 250);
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
    p.add_argument("--scenario", default="mostly_clear")
    args = p.parse_args()

    if args.export_png:
        export_png(args.export_png, args.scenario)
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
                sc_id = qs.get("scenario", ["mostly_clear"])[0]
                if sc_id not in SCENARIOS:
                    sc_id = "mostly_clear"
                tick = int(qs.get("tick", ["0"])[0])
                out = {}
                for did, _, _, _ in DESIGNS:
                    pal, buf = render_masked(did, sc_id, tick)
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
        print(f"Weather sketches running at {url}", flush=True)
        if not args.no_open:
            webbrowser.open(url)
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
