"""DPI-aware alpha artwork for the small Windows clipboard control."""
import math
import os
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

BALL = 48
PAD = 7
WIDTH = 226
HEIGHT = BALL + 2 * PAD
ACTION_START = .91
ACTION_RADIUS = 22
INK = "#171717"
WHITE = "#ffffff"
# Over #f5f6f8 the glass composites close to #565759, the light-background sample.
GLASS = (12, 12, 12, 173)
BADGE = "#101010"
TRACK = "#484848"


def ease(t):
    """Continuous position and zero velocity at the ends of a transition."""
    t = min(1.0, max(0.0, t))
    return t*t*(3 - 2*t)


def dimensions(scale, amount):
    return round((HEIGHT + (WIDTH - BALL) * amount) * scale), round(HEIGHT * scale)


def action_x(scale, edge, width):
    # The icon and hit area share the same fixed screen coordinate as the rail grows.
    reach = round((WIDTH - BALL + HEIGHT/2) * scale)
    return width - reach if edge == "right" else reach


def advance(amount, velocity, opened, dt):
    """Exact critically damped response, retaining velocity when the pointer reverses."""
    target = float(opened)
    rate = 52 if opened else 36
    offset = amount - target
    k = velocity + rate * offset
    decay = math.exp(-rate * dt)
    position = target + (offset + k * dt) * decay
    velocity = (velocity - rate * k * dt) * decay
    if abs(position - target) < .001 and abs(velocity) < .05:
        return target, 0.
    return max(0., min(1., position)), velocity


@lru_cache(maxsize=8)
def _mark(n):
    # Same 32-unit, twelve-ray mark as web/index.html (#ray), in white on black.
    mark = Image.new("RGBA", (n, n))
    draw = ImageDraw.Draw(mark)
    unit = n / 32
    center = (n - 1) / 2
    for angle in range(0, 360, 30):
        rad = math.radians(angle)
        cos, sin = math.cos(rad), math.sin(rad)
        points = [
            (round(center + unit * (x*cos - y*sin)), round(center + unit * (x*sin + y*cos)))
            for x, y in ((-2, -15), (3, -15), (1, -5), (-1, -5))
        ]
        draw.polygon(points, fill=WHITE)
    r = round(3.5 * unit)
    draw.ellipse((center-r, center-r, center+r, center+r), fill=WHITE)
    return mark


@lru_cache(maxsize=12)
def _font(px):
    folder = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    for name in ("msyh.ttc", "msyhbd.ttc", "simhei.ttf", "simsun.ttc"):
        try:
            return ImageFont.truetype(str(folder / name), px)
        except OSError:
            pass
    return ImageFont.load_default(size=px)


def artwork(scale, edge, amount, state, label, percent=0, hot=False, pressed=False):
    """Use the same translucent charcoal surface throughout the opening motion."""
    w, h = dimensions(scale, amount)
    ss = 2 if scale >= 1.5 else 3
    W, H = w * ss, h * ss
    u = H / HEIGHT
    def px(val):
        return round(val * u)
    pad = px(PAD)
    mid = H//2
    right = edge == "right"
    cx = W-mid if right else mid
    box = (pad, pad, W-pad-1, H-pad-1)
    shadow = Image.new("L", (W, H))
    ImageDraw.Draw(shadow).rounded_rectangle((pad, pad+px(2), W-pad, H-pad+px(2)), px(24), 57)
    img = Image.new("RGBA", (W, H), "#141414")
    shadow = shadow.filter(ImageFilter.GaussianBlur(px(3)))
    # The shadow only surrounds the capsule. Its interior lets the desktop show through.
    ImageDraw.Draw(shadow).rounded_rectangle(box, px(24), 0)
    img.putalpha(shadow)
    layer = Image.new("RGBA", (W, H))
    draw = ImageDraw.Draw(layer)
    draw.rounded_rectangle(box, px(24), fill=GLASS)
    radius = px(18 - 1.5 * amount)
    draw.ellipse((cx-radius, mid-radius, cx+radius-1, mid+radius-1), fill=BADGE)
    if state in ("running", "paused", "queued", "parsing", "done", "error", "retry", "login"):
        color = "#bdbdbd" if state == "paused" else WHITE
        arc = (cx-px(21), mid-px(21), cx+px(21), mid+px(21))
        draw.ellipse(arc, outline=TRACK, width=px(2))
        if state == "done":
            color, percent = WHITE, 100
        elif state in ("error", "retry", "login"):
            color, percent = "#ababab", 100
        elif state in ("parsing", "queued"):
            percent = 18
        if percent:
            draw.arc(arc, -90, -90+3.6*percent, fill=color, width=px(2))
    mark = _mark(px(29 - 3 * amount))
    layer.alpha_composite(mark, (cx-mark.width//2, mid-mark.height//2))
    if amount >= ACTION_START:
        reveal = ease((amount-ACTION_START)/.086)
        dx = action_x(scale, edge, w) * ss
        if reveal < 1:
            base = layer
            layer = Image.new("RGBA", (W, H))
            draw = ImageDraw.Draw(layer)
        shade = 201 if pressed else 241 + round(14 * hot)
        ink, glyph = (shade, shade, shade), INK
        if state in ("idle", "off", "parsing"):
            ink, glyph = "#494949", "#e4e4e4"
        r = px((15 if pressed else 17+hot) * (.69 + .31*reveal))
        draw.ellipse((dx-r, mid-r, dx+r-1, mid+r-1), fill=ink)
        def line(*points, thickness=1.8):
            draw.line([(dx+px(x), mid+px(y)) for x,y in points], fill=glyph,
                      width=px(thickness), joint="curve")
        if state == "paused":
            draw.polygon([(dx+px(x), mid+px(y)) for x,y in ((-4,-6),(-4,6),(6,0))],fill=glyph)
        elif state in ("running", "queued"):
            for x in (-3,3):
                line((x,-6),(x,6),thickness=3)
        elif state == "done":
            line((-8,-5),(-2,-5),(0,-3),(8,-3),(8,6),(-8,6),(-8,-5))
        elif state in ("error", "unsupported", "duplicate", "off", "login"):
            line((-5,5),(5,-5)); line((-4,-5),(5,-5),(5,4))
        elif state == "parsing":
            for x in (-5,0,5):
                draw.ellipse((dx+px(x-1.3),mid-px(1.3),dx+px(x+1.3),mid+px(1.3)),fill=glyph)
        elif state == "retry":
            draw.arc((dx-px(6),mid-px(6),dx+px(6),mid+px(6)), 5, 315, fill=glyph,width=px(2))
            line((0,-2),(6,-2),(6,-8))
        else:
            line((0,-8),(0,4)); line((-5,-1),(0,4),(5,-1)); line((-7,4),(-7,8),(7,8),(7,4))
        if reveal < 1:
            layer.putalpha(layer.getchannel("A").point(lambda a: round(a*reveal)))
            layer = Image.alpha_composite(base, layer)
    if amount > .55 and label:
        font = _font(px(13.5))
        limit = px(WIDTH - BALL - 46)
        if draw.textlength(label, font) > limit:
            while label and draw.textlength(label+"…", font) > limit:
                label = label[:-1]
            label += "…"
        # The label settles independently without squeezing the glyphs or moving the button.
        extent = draw.textlength(label, font) / 2
        clearance = px((WIDTH - BALL) * (amount - .5)) - extent
        alpha = ease((amount-.55)/.4) * ease(clearance/px(10))
        if alpha:
            center = cx + px((WIDTH-BALL)/2 - 6*(1-alpha)) * (-1 if right else 1)
            words = Image.new("RGBA", (W,H))
            ImageDraw.Draw(words).text((center, mid), label, font=font, anchor="mm",
                                       fill=(255, 255, 255, round(255*alpha)))
            layer.alpha_composite(words)
    return Image.alpha_composite(img,layer).resize((w,h), Image.Resampling.LANCZOS)
