"""For Retouch skin and Makeup (pipeline.new_skin, pipeline.makeup): where the face is redrawn, and the photo's
own fine skin grain added back to the skin the model drew, which comes out a little airbrushed. The grain is taken after the spots are healed (as a
healing brush does), so no acne comes back with it.

Sizes scale with the face (f: the side of a square as big as the face), so a small face in a group photo and a
close-up get the same treatment."""
from __future__ import annotations

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter

from .imaging import _box

SPOT = 1 / 45          # spot radius, as a share of f
DARK, RED = 0.06, 0.06  # how much darker / redder than the skin around a spot must be (0..1)
SPOT_MAX = 0.25        # more of the skin than this found as spots: the thresholds are lifted until it isn't
NOSTRIL = 0.22         # darker than this against the skin around: a nostril or a corner, not a spot
PORE = 1 / 150         # pores and skin grain are about this big (as a share of f)
GRAIN = 1 / 450        # the finest skin grain: too fine to carry the shape of a spot or a scar
WORK_SIDE = 700        # spots are looked for with the face about this big


def _blur(a: np.ndarray, sigma: float) -> np.ndarray:
    """About a Gaussian: three box blurs."""
    r = max(1, round(sigma))
    for _ in range(3):
        a = _box(a, r)
    return a


def _blur_in(a: np.ndarray, m: np.ndarray, sigma: float) -> np.ndarray:
    """Blur that only averages pixels inside `m` (0..1), so hair or eyebrows never bleed into the skin."""
    mm = m[..., None] if a.ndim == 3 else m
    return _blur(a * mm, sigma) / np.maximum(_blur(mm, sigma), 1e-4)


def _extreme(a: np.ndarray, r: int, op) -> np.ndarray:
    """Max (op=np.max) or min over a (2r+1) square, one axis at a time."""
    from numpy.lib.stride_tricks import sliding_window_view
    for axis in (0, 1):
        pad = [(0, 0)] * a.ndim
        pad[axis] = (r, r)
        a = op(sliding_window_view(np.pad(a, pad, mode="edge"), 2 * r + 1, axis=axis), axis=-1)
    return a


def _luma(rgb: np.ndarray) -> np.ndarray:
    return rgb @ np.array([0.299, 0.587, 0.114], np.float32)


def _redness(rgb: np.ndarray) -> np.ndarray:
    return rgb[..., 0] - (rgb[..., 1] + rgb[..., 2]) / 2


def _grow(m: np.ndarray, r: int) -> np.ndarray:
    return _extreme(m.astype(np.float32), max(1, r), np.max) if r > 0 else m.astype(np.float32)


def spots(rgb: np.ndarray, skin: np.ndarray, f: float) -> np.ndarray:
    """0..1 mask of small spots darker or redder than the skin around them (worked out with the face about
    WORK_SIDE across, then brought back to full size)."""
    h, w = skin.shape
    s = min(1.0, WORK_SIDE / f)
    sw, sh = max(1, round(w * s)), max(1, round(h * s))
    small = np.asarray(Image.fromarray((rgb * 255).astype(np.uint8)).resize((sw, sh), Image.BILINEAR),
                       np.float32) / 255
    sk = np.asarray(Image.fromarray((skin * 255).astype(np.uint8)).resize((sw, sh), Image.BILINEAR),
                    np.float32) / 255 > 0.9
    r = max(2, round(f * s * SPOT))
    small = _blur(small, 1.0)  # pores are finer than spots: smoothed away first
    y, red = _luma(small), _redness(small)
    dark = _extreme(_extreme(y, r, np.max), r, np.min) - y        # closing: what a dark spot hides
    redder = red - _extreme(_extreme(red, r, np.min), r, np.max)  # opening: what a red spot adds
    # nostrils and corners: very dark but not red (acne is red), with a margin round them
    deep = _grow((dark > NOSTRIL) & (redder < RED), max(1, r // 2)) > 0
    lift = 1.0
    while True:  # a very textured or harshly lit face: only the clearest spots
        # every spot is at least a little redder: dark alone is a nostril, a nose shadow or a fold
        found = sk & ~deep & (redder > RED * 0.5 * lift) & ((dark > DARK * lift) | (redder > RED * lift))
        if found.sum() <= SPOT_MAX * max(1, sk.sum()) or lift > 4:
            break
        lift *= 1.25
    found = _grow(found, max(1, r // 3)) > 0  # the spot's rim too
    m = Image.fromarray((found * 255).astype(np.uint8)).resize((w, h), Image.BILINEAR)
    return np.clip(_blur(np.asarray(m, np.float32) / 255, max(1.0, 0.6 / s)) * skin, 0, 1)


def heal(rgb: np.ndarray, spot: np.ndarray, skin: np.ndarray, f: float) -> np.ndarray:
    """The spots filled in from the skin around them: the colour from the skin around, the pores copied
    from clear skin a little way off (as a healing brush does), so a healed spot is never a smooth patch."""
    keep = (spot < 0.05).astype(np.float32) * np.maximum(skin, 0.01)
    r = max(2.0, f * SPOT * 1.5)
    filled = _blur_in(rgb, keep, r)
    pore = max(0.8, f * PORE)
    texture = rgb - _blur(rgb, pore)
    best, score = texture, None
    step = int(round(r * 2.5))
    for dy, dx in ((0, step), (0, -step), (step, 0), (-step, 0)):  # the clearest nearby skin to copy from
        clear = np.roll(keep, (dy, dx), axis=(0, 1))
        s_ = (clear * (spot > 0.05)).sum()
        if score is None or s_ > score:
            best, score = np.roll(texture, (dy, dx), axis=(0, 1)), s_
    healed = filled + best
    w = spot[..., None]
    return np.clip(rgb * (1 - w) + healed * w, 0, 1)


def skin_mask(face: Image.Image, features: Image.Image) -> Image.Image:
    """The skin of one face: the face without the eyes, eyebrows and lips (and a margin round them), soft-edged."""
    f = max(1.0, float(np.sqrt((np.asarray(face) > 127).sum())))
    grown = features.filter(ImageFilter.MaxFilter(2 * max(1, round(f / 60)) + 1))
    skin = ImageChops.subtract(face.convert("L"), grown).filter(ImageFilter.MinFilter(5))
    return skin.filter(ImageFilter.GaussianBlur(max(1.0, f / 120)))


def makeup_mask(face: Image.Image, eyes: Image.Image) -> Image.Image:
    """Where makeup goes: the whole face (a little beyond, for brows and blush at the edge) without the eyeballs,
    which stay as they are (lids, liner and lashes do change), soft-edged."""
    f = max(1.0, float(np.sqrt((np.asarray(face) > 127).sum())))
    eyeballs = eyes.convert("L").filter(ImageFilter.MinFilter(2 * max(1, round(f / 80)) + 1))
    area = ImageChops.subtract(face.convert("L").filter(ImageFilter.MaxFilter(2 * max(1, round(f / 50)) + 1)), eyeballs)
    # below each eye stays the photo's own: asked for "green
    # eyeshadow", the model painted it under the eyes too, in 2 of 2 tries. bare_under_eyes takes the redraw
    # back there where it is bare skin, wiping makeup the person already wore
    area = ImageChops.subtract(area, under_eyes(face, eyes))
    return area.filter(ImageFilter.GaussianBlur(max(1.0, f / 100)))


def under_eyes(face: Image.Image, eyes: Image.Image) -> Image.Image:
    """A soft band below each eye, from the lower lashes down."""
    from .imaging import shapes
    f = max(1.0, float(np.sqrt((np.asarray(face) > 127).sum())))
    under = Image.new("L", face.size, 0)
    draw = ImageDraw.Draw(under)
    for x0, y0, x1, y1 in shapes(eyes)[:4]:
        ew, eh = x1 - x0, max(4, y1 - y0)
        # from the lower lashes (green painted the gap left below them) and past both corners
        draw.ellipse((x0 - ew * 0.3, y1 - eh * 0.1, x1 + ew * 0.3, y1 + eh * 1.9), fill=255)
    return under.filter(ImageFilter.GaussianBlur(max(1.0, f / 60)))


def bare_under_eyes(original: Image.Image, new: Image.Image, face: Image.Image, features: Image.Image,
                    eyes: Image.Image) -> Image.Image:
    """Where below the eyes the redraw is clearly nearer the face's own skin colour than the photo is: makeup
    the person wore there, taken off. New colour painted there (eyeshadow run under the eye) is not taken."""
    o = np.asarray(original.convert("RGB"), np.float32)
    g = np.asarray(new.convert("RGB"), np.float32)
    fm = np.asarray(face.convert("L")) > 127
    skin = fm & ~(np.asarray(features.convert("L")) > 127) & ~(np.asarray(under_eyes(face, eyes)) > 20)
    if skin.sum() < 100:
        return Image.new("L", original.size, 0)
    tone = np.median(g[skin], axis=0)
    gain = np.linalg.norm(o - tone, axis=-1) - np.linalg.norm(g - tone, axis=-1)
    f = float(np.sqrt(fm.sum()))
    take = _blur(np.clip((gain - 8) / 16, 0, 1), max(1.0, f / 80))
    band = np.asarray(under_eyes(face, eyes), np.float32)
    band *= 1 - np.clip(_blur((np.asarray(eyes.convert("L")) > 127).astype(np.float32), max(1.0, f / 100)) * 2, 0, 1)
    return Image.fromarray(np.clip(take * band + 0.5, 0, 255).astype(np.uint8), "L")


def add_grain(new: Image.Image, original: Image.Image, face: Image.Image, features: Image.Image) -> Image.Image:
    """`new` (redrawn clean skin, the same size as `original`) with the original's finest skin grain, its spots
    healed first."""
    rgb = np.asarray(original.convert("RGB"), np.float32) / 255
    g = np.asarray(new.convert("RGB"), np.float32) / 255
    fm = np.asarray(face.convert("L"), np.float32) / 255 > 0.5
    if fm.sum() < 400:  # too small to have grain worth keeping
        return new
    f = float(np.sqrt(fm.sum()))
    feat = np.asarray(features.convert("L"), np.float32) / 255 > 0.5
    hard = fm & ~(_grow(feat, max(1, round(f / 40))) > 0)
    skin = np.clip(_blur(hard.astype(np.float32), max(1.0, f / 100)), 0, 1) * fm
    spot = spots(rgb, skin, f)
    healed = heal(rgb, spot, skin, f) if spot.max() > 0.05 else rgb
    s = max(0.8, f * GRAIN)
    grain = (healed - _blur(healed, s)) - (g - _blur(g, s))
    # on the skin only: lips, brows and eyes keep what the model drew (lipstick, liner)
    return Image.fromarray((np.clip(g + 0.8 * grain * skin[..., None], 0, 1) * 255 + 0.5).astype(np.uint8))
