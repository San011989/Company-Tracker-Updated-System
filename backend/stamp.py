"""Draw the proof-of-attendance overlay on a photo:
mini OpenStreetMap bottom-left, date/time and place bottom-right."""
import io
import math
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont

TILE = 256
UA = "LabronicsAttendance/1.0 (staff attendance app)"  # OpenStreetMap asks for a real User-Agent


def _font(size: int):
    for f in ("DejaVuSans-Bold.ttf", "DejaVuSans.ttf", "arial.ttf"):
        try:
            return ImageFont.truetype(f, size)
        except Exception:
            pass
    return ImageFont.load_default(size)


@lru_cache(maxsize=256)
def _tile(z: int, x: int, y: int) -> bytes:
    import urllib.request
    req = urllib.request.Request(f"https://tile.openstreetmap.org/{z}/{x}/{y}.png", headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=4) as r:
        return r.read()


def minimap(lat: float, lon: float, w: int, h: int, zoom: int = 16):
    """Map picture centred on lat/lon with a red pin, or None if tiles can't be fetched."""
    n = 2 ** zoom
    px = (lon + 180) / 360 * n * TILE
    py = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n * TILE
    x0, y0 = px - w / 2, py - h / 2
    tx0, tx1 = int(x0 // TILE), int((x0 + w) // TILE)
    ty0, ty1 = int(y0 // TILE), int((y0 + h) // TILE)
    coords = [(tx, ty) for tx in range(tx0, tx1 + 1) for ty in range(ty0, ty1 + 1)]

    def get(c):
        try:
            return c, _tile(zoom, c[0] % n, c[1])
        except Exception:
            return c, None

    canvas = Image.new("RGB", ((tx1 - tx0 + 1) * TILE, (ty1 - ty0 + 1) * TILE), (222, 226, 234))
    got = 0
    with ThreadPoolExecutor(4) as ex:
        for (tx, ty), data in ex.map(get, coords):
            if data:
                canvas.paste(Image.open(io.BytesIO(data)).convert("RGB"), ((tx - tx0) * TILE, (ty - ty0) * TILE))
                got += 1
    if not got:
        return None
    ox, oy = int(x0 - tx0 * TILE), int(y0 - ty0 * TILE)
    m = canvas.crop((ox, oy, ox + w, oy + h))
    d = ImageDraw.Draw(m)
    cx, cy = w // 2, h // 2
    r = max(9, w // 16)                      # red teardrop pin, tip on the exact spot
    head = (cx, cy - r * 2)
    d.polygon([(cx - r * 0.8, cy - r * 1.55), (cx + r * 0.8, cy - r * 1.55), (cx, cy)], fill=(214, 40, 40))
    d.ellipse([head[0] - r, head[1] - r, head[0] + r, head[1] + r], fill=(214, 40, 40))
    d.ellipse([head[0] - r * 0.4, head[1] - r * 0.4, head[0] + r * 0.4, head[1] + r * 0.4], fill=(120, 20, 20))
    f = _font(10)
    label = "(c) OpenStreetMap"
    tw = d.textlength(label, font=f)
    d.rectangle([w - tw - 8, h - 16, w, h], fill=(255, 255, 255))
    d.text((w - tw - 4, h - 15), label, font=f, fill=(60, 60, 60))
    return m


def _when_text(when: datetime) -> str:
    h = when.hour % 12 or 12
    return f"{when.day:02d} {when:%b %Y} {h}:{when:%M:%S} {'am' if when.hour < 12 else 'pm'}"


def stamp_photo(raw: bytes, *, name: str = "", kind: str = "", when: datetime, lat: float, lon: float,
                city: str = "", state: str = "") -> bytes:
    """Layout (like a geo-tag camera app): map bottom-left, date/time + place bottom-right."""
    img = Image.open(io.BytesIO(raw)).convert("RGB")
    if img.width > 800:
        img = img.resize((800, round(img.height * 800 / img.width)))
    W, H = img.size
    has_loc = abs(lat) > 1e-4 or abs(lon) > 1e-4
    pad = max(8, W // 60)

    # map, flush to the bottom-left corner
    mw = round(W * 0.30)
    mh = round(mw * 0.85)
    mp = minimap(lat, lon, mw, mh) if has_loc else None
    if mp:
        img.paste(mp, (0, H - mh))

    # text, right-aligned in the bottom-right corner, white with a dark outline
    place = [p for p in (city, state) if p]
    lines = [_when_text(when)] + (place or (["Unknown place"] if has_loc else ["Location unavailable"]))
    room = W - (mw if mp else 0) - 3 * pad
    fs = max(16, W // 26)
    d = ImageDraw.Draw(img)
    while fs > 12 and max(d.textlength(l, font=_font(fs)) for l in lines) > room:
        fs -= 1
    font = _font(fs)
    lh = round(fs * 1.25)
    y = H - pad - lh * len(lines)
    for l in lines:
        x = W - pad - d.textlength(l, font=font)
        d.text((x, y), l, font=font, fill=(255, 255, 255), stroke_width=max(2, fs // 12), stroke_fill=(0, 0, 0))
        y += lh

    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=88)
    return buf.getvalue()
