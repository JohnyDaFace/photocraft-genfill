"""Retouch skin's local part (genfill/retouch.py): the skin mask and the real skin grain added back."""
import numpy as np
from PIL import Image, ImageDraw

from genfill import retouch

SKIN = (205, 160, 135)


def _face():
    """(picture, face mask, eyes/brows/lips mask): an oval face with fine grain and red spots, two dark eyes."""
    rng = np.random.default_rng(1)
    img = Image.new("RGB", (600, 700), (90, 90, 90))
    face, feats = Image.new("L", img.size, 0), Image.new("L", img.size, 0)
    ImageDraw.Draw(img).ellipse((100, 80, 500, 640), fill=SKIN)
    ImageDraw.Draw(face).ellipse((100, 80, 500, 640), fill=255)
    a = np.asarray(img).astype(np.int16)
    a = np.where(np.asarray(face)[..., None] > 0, a + rng.integers(-6, 7, a.shape[:2])[..., None], a)
    img = Image.fromarray(np.clip(a, 0, 255).astype(np.uint8))
    d = ImageDraw.Draw(img)
    for x, y in ((180, 450), (400, 470), (250, 540), (360, 400)):
        d.ellipse((x - 6, y - 6, x + 6, y + 6), fill=(185, 90, 85))
    for x in (200, 360):
        d.ellipse((x, 280, x + 60, 305), fill=(40, 30, 25))
        ImageDraw.Draw(feats).ellipse((x, 280, x + 60, 305), fill=255)
    return img, face, feats


def test_the_skin_mask_leaves_out_the_eyes_and_everything_outside_the_face():
    _, face, feats = _face()
    m = np.asarray(retouch.skin_mask(face, feats))
    assert m[450, 300] == 255          # cheek
    assert m[292, 230] == 0            # an eye
    assert m[20, 20] == 0              # outside


def test_grain_is_added_back_without_the_spots():
    img, face, feats = _face()
    flat = Image.new("RGB", img.size, SKIN)  # what the model drew: clean, but airbrushed
    out = np.asarray(retouch.add_grain(flat, img, face, feats)).astype(int)
    cheek = out[420:460, 260:340]
    assert cheek.std() > 1.5                                   # grain again, not a flat colour
    spot = out[444:457, 174:187]
    assert np.abs(spot.mean((0, 1)) - SKIN).max() < 12         # the spot did not come back


def test_makeup_leaves_the_skin_under_the_eyes_and_the_eyeballs_alone():
    _, face, feats = _face()
    eyes = feats  # the made-up face's features are just the two eyes
    m = np.asarray(retouch.makeup_mask(face, eyes))
    assert m[292, 230] < 40            # the eyeball
    assert m[270, 230] > 200           # the eyelid above it (eyeshadow)
    assert m[330, 230] < 60            # under the eye
    assert m[560, 300] > 200           # the chin, lips and cheeks are open


def test_under_the_eyes_old_makeup_comes_off_but_new_colour_does_not_go_on():
    _, face, feats = _face()
    band = np.asarray(retouch.under_eyes(face, feats)) > 128
    skin = np.full((*band.shape, 3), (200, 150, 130), np.uint8)
    worn = skin.copy(); worn[band] = (60, 60, 70)        # dark smoky makeup the person wore
    green = skin.copy(); green[band] = (60, 140, 70)     # eyeshadow the model ran under the eye
    take = lambda o, g: np.asarray(retouch.bare_under_eyes(  # noqa: E731
        Image.fromarray(o), Image.fromarray(g), face, feats, feats))
    assert take(worn, skin)[band].mean() > 150
    assert take(skin, green)[band].max() == 0
