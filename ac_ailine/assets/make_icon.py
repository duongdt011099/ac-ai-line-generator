"""Draws the app icon (icon.png, icon.ico) next to this file.

    py ac_ailine/assets/make_icon.py
"""
import os

import numpy as np
from PIL import Image, ImageDraw, ImageFilter
from scipy.interpolate import splev, splprep

HERE = os.path.dirname(os.path.abspath(__file__))
S = 1024                      # drawn large, scaled down for each icon size


def lerp(a, b, t):
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(len(a)))


def rounded_mask(size, radius):
    m = Image.new("L", (size, size), 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, size - 1, size - 1), radius, fill=255)
    return m


def circuit(n=900):
    # a compact, recognisable circuit: long straight, hairpin, esses, sweeper
    pts = np.array([
        (0.22, 0.74), (0.50, 0.77), (0.74, 0.76), (0.82, 0.68), (0.78, 0.58),
        (0.64, 0.55), (0.60, 0.46), (0.70, 0.37), (0.80, 0.30), (0.76, 0.21),
        (0.60, 0.20), (0.44, 0.27), (0.36, 0.38), (0.24, 0.42), (0.17, 0.52),
        (0.16, 0.64),
    ])
    tck, _ = splprep([pts[:, 0], pts[:, 1]], s=0.0004, per=True)
    u = np.linspace(0, 1, n, endpoint=False)
    x, y = splev(u, tck)
    c = np.stack([x, y], 1)
    c -= (c.min(0) + c.max(0)) / 2                 # centre it and fill ~68 % of the icon
    c *= 0.68 / (c.max(0) - c.min(0)).max()
    return (c + 0.5) * S


def racing_line(c, road_w):
    # shift the centre line toward the inside of corners (apex) and outside elsewhere
    d = np.roll(c, -1, 0) - np.roll(c, 1, 0)
    t = d / np.linalg.norm(d, axis=1, keepdims=True)
    nrm = np.stack([-t[:, 1], t[:, 0]], 1)
    dd = np.roll(t, -1, 0) - np.roll(t, 1, 0)
    k = (t[:, 0] * dd[:, 1] - t[:, 1] * dd[:, 0])
    k = np.convolve(np.r_[k[-40:], k, k[:40]], np.ones(41) / 41, "same")[40:-40]
    off = np.clip(k / (np.abs(k).max() + 1e-9) * 1.6, -1, 1) * road_w * 0.30
    return c + nrm * off[:, None]


def draw():
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))

    # background: deep blue-grey vertical gradient with a soft top highlight
    bg = Image.new("RGB", (S, S))
    top, bot = (38, 48, 66), (14, 18, 27)
    px = bg.load()
    for yy in range(S):
        col = lerp(top, bot, (yy / (S - 1)) ** 0.9)
        for xx in range(S):
            px[xx, yy] = col
    glow = Image.new("L", (S, S), 0)
    ImageDraw.Draw(glow).ellipse((-S * 0.2, -S * 0.75, S * 1.2, S * 0.35), fill=70)
    glow = glow.filter(ImageFilter.GaussianBlur(S * 0.08))
    bg = Image.composite(Image.new("RGB", (S, S), (120, 150, 200)), bg, glow)
    img.paste(bg, (0, 0), rounded_mask(S, int(S * 0.22)))

    c = circuit()
    road_w = S * 0.085
    closed = [tuple(p) for p in np.r_[c, c[:1]]]

    # soft shadow under the road
    sh = Image.new("L", (S, S), 0)
    ImageDraw.Draw(sh).line([(x + S * 0.012, y + S * 0.022) for x, y in closed], fill=150,
                            width=int(road_w * 1.15), joint="curve")
    sh = sh.filter(ImageFilter.GaussianBlur(S * 0.02))
    img.paste((0, 0, 0, 255), (0, 0), Image.composite(sh, Image.new("L", (S, S), 0), rounded_mask(S, int(S * 0.22))))

    d = ImageDraw.Draw(img)
    # kerb edge (white), asphalt, then the racing line
    def band(width, col):                          # round stamps: smooth edges on tight bends
        r = width / 2
        for x, y in c:
            d.ellipse((x - r, y - r, x + r, y + r), fill=col)
    band(road_w * 1.18, (232, 236, 242, 255))
    band(road_w, (66, 74, 88, 255))

    # start / finish: checkered band across the main straight
    i0 = 70
    p, q = c[i0], c[i0 + 1]
    t = (q - p) / np.linalg.norm(q - p)
    nrm = np.array([-t[1], t[0]])
    cells, sq = 4, road_w / 4
    for a in range(cells):
        for b in range(2):
            col = (245, 245, 245, 255) if (a + b) % 2 == 0 else (20, 20, 24, 255)
            o = p + nrm * (-road_w / 2 + a * sq) + t * (b * sq)
            poly = [tuple(o), tuple(o + nrm * sq), tuple(o + nrm * sq + t * sq), tuple(o + t * sq)]
            d.polygon(poly, fill=col)

    # racing line: colour by curvature (green on straights, amber/red where the car brakes)
    rl = racing_line(c, road_w)
    dd = np.roll(rl, -3, 0) - 2 * rl + np.roll(rl, 3, 0)
    k = np.linalg.norm(dd, axis=1)
    k = np.convolve(np.r_[k[-30:], k, k[:30]], np.ones(31) / 31, "same")[30:-30]
    k = np.clip(k / np.percentile(k, 92), 0, 1) ** 1.6
    green, amber, red = (60, 220, 120), (255, 190, 40), (240, 60, 50)
    lw = int(S * 0.026)
    for i in range(len(rl)):
        a, b = rl[i], rl[(i + 1) % len(rl)]
        kk = k[i]
        col = lerp(green, amber, kk * 2) if kk < 0.5 else lerp(amber, red, (kk - 0.5) * 2)
        d.line([tuple(a), tuple(b)], fill=col + (255,), width=lw)
        d.ellipse((a[0] - lw / 2, a[1] - lw / 2, a[0] + lw / 2, a[1] + lw / 2), fill=col + (255,))

    # thin light rim so the icon reads on dark taskbars
    rim = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(rim).rounded_rectangle((3, 3, S - 4, S - 4), int(S * 0.22), outline=(255, 255, 255, 40),
                                          width=6)
    img = Image.alpha_composite(img, rim)
    return img


def main():
    big = draw()
    big.resize((256, 256), Image.LANCZOS).save(os.path.join(HERE, "icon.png"))
    sizes = [(16, 16), (20, 20), (24, 24), (32, 32), (40, 40), (48, 48), (64, 64), (128, 128), (256, 256)]
    big.resize((256, 256), Image.LANCZOS).save(os.path.join(HERE, "icon.ico"), sizes=sizes)
    print("wrote icon.png and icon.ico")


if __name__ == "__main__":
    main()
