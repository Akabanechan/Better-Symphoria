"""Lumi HUD renderer. All coordinates refer to the original 560-unit HUD."""
import json
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image

ASSETS = Path(__file__).with_name('lumi')
LAYOUT = json.loads((ASSETS / 'layout.json').read_text(encoding='utf-8'))
FAN = LAYOUT['fan']
DURATION = FAN['duration'] / 1000
CAPTURE_FADE = .240
UNITS, HEIGHT = LAYOUT['units']
IDLE, STACK, BREATH, OFF = range(4)
BASES = ('zero-both.png', 'stack-base.png', 'breath-base.png', 'off-base.png')
FILLS = {STACK: 'stack-fill.png', BREATH: 'breath-fill.png'}


def capture_fade(source, target):
    """Capture on/off fades quietly. Gameplay phase changes use the fan."""
    return target == OFF or (source == OFF and target == IDLE)


@lru_cache(maxsize=8)
def texture(name):
    with Image.open(ASSETS / name) as src:
        return src.convert('RGBA')


@lru_cache(maxsize=20)
def glyph(digit, active):
    """Sample the original charge icon sheet with the selected edge colour."""
    x, y = digit % 5 * 40, digit // 5 * 40
    tile = texture('icona_chargeicon_hr1.png').crop((x, y, x + 40, y + 40))
    rgba = np.asarray(tile, dtype=np.float32)
    # Blue is nearly zero throughout the source halo. Its peak on the face
    # of the red zero is 74, versus 255 for the other nine glyphs.
    face = np.clip((rgba[:, :, 2:3] - (7 if digit else 2)) / (240 if digit else 72), 0, 1)
    edge = np.array(LAYOUT['colors'][int(active)], dtype=np.float32)
    rgba[:, :, :3] = edge + (255 - edge) * face
    rgba[:, :, 3] = 255 * (rgba[:, :, 3] / 255) ** (3.5 if digit else 3.1)
    return Image.fromarray(np.rint(rgba).astype(np.uint8))


@lru_cache(maxsize=48)
def scaled_glyph(digit, active, width, height):
    return glyph(digit, active).resize((width, height), Image.Resampling.LANCZOS)


def draw_label(surface, mode, label, number_size, top):
    scale = surface.width / UNITS
    k = number_size / LAYOUT['size']
    w, h = (round(v * scale * k) for v in LAYOUT['glyph'])
    x, y = LAYOUT['ones']
    for place, char in enumerate(reversed(label)):
        digit = int(char)
        # The narrow '1' is slightly left of its tile's optical centre.
        offset = (9 if place else 2.7) if digit == 1 else 0
        cx = x + (offset - LAYOUT['spacing'] * place) * k
        sprite = scaled_glyph(digit, mode == BREATH, w, h)
        surface.alpha_composite(sprite, (round(cx * scale - w * .5), top + round(y * scale - h * .5)))


@lru_cache(maxsize=6)
def scaled(name, width, height):
    return texture(name).resize((width, height), Image.Resampling.LANCZOS)


def prepare_lumi(width, height):
    """Warm all four states and both fills before a live switch."""
    texture('burst.png')
    for name in (*BASES, *FILLS.values()):
        scaled(name, width, height)


def fill_bounds(width, state):
    """Use the same pixel boundaries for compositing and for dirty checks."""
    mode, fraction, _ = state
    if mode not in FILLS or fraction <= 0:
        return None
    start = round(width * 130 / UNITS)
    stop = round(width * (130 + 350 * min(1, fraction)) / UNITS)
    return (start, stop) if stop > start else None


def state_key(width, state):
    if state is None:
        return None
    mode, _, label = state
    return mode, fill_bounds(width, state), label


def state_image(width, height, state):
    mode = state[0]
    frame = scaled(BASES[mode], width, height).copy()
    bounds = fill_bounds(width, state)
    if bounds is not None:
        start, stop = bounds
        fill = scaled(FILLS[mode], width, height)
        frame.alpha_composite(fill, (start, 0), (start, 0, stop, height))
    return frame


@lru_cache(maxsize=30)
def burst(index, width, height):
    w, h = FAN['width'] * 2, FAN['height'] * 2
    x, y = index % FAN['columns'] * w, index // FAN['columns'] * h
    tile = texture('burst.png').crop((x, y, x + w, y + h))
    return tile.resize((width, height), Image.Resampling.BILINEAR)


def render_lumi(width, height, number_size, state, previous=None, index=None):
    """Return one layered-window surface plus the extra space above the wings."""
    top = round(width * LAYOUT['top'] / UNITS)
    layer = Image.new('RGBA', (width, height + top))
    body = state_image(width, height, state)
    visible = state
    fade = previous is not None and capture_fade(previous[0], state[0])
    if previous is not None and index is not None:
        progress = index / FAN['frames']
        t = progress * DURATION / CAPTURE_FADE if fade else (progress - .041) / .203
        t = max(0, min(1, t))
        mix = t * t * (3 - 2 * t)
        if mix < 1:
            old = state_image(width, height, previous)
            body = Image.blend(old.convert('RGBa'), body.convert('RGBa'), mix).convert('RGBA')
        if mix < .5:
            visible = previous
    layer.paste(body, (0, top))
    if index is not None and not fade:
        rays = burst(index, round(width * FAN['width'] / UNITS), layer.height)
        layer.alpha_composite(rays)
    draw_label(layer, visible[0], visible[2], number_size, top)
    return layer, top
