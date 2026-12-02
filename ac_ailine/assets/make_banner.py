"""Draws the README banner (docs/banner.png): app icon, title and tagline on the app's dark palette,
with the Portimão preview faded in on the right.

    py ac_ailine/assets/make_banner.py
"""
import os

from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
W, H, K = 1280, 360, 2                 # drawn at 2x, scaled down for smooth text


def font(name, size):
    for f in (name, "segoeui.ttf"):
        try:
            return ImageFont.truetype(os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", f), size * K)
        except OSError:
            pass
    return ImageFont.load_default()


def lerp(a, b, t):
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


def main():
    w, h = W * K, H * K
    img = Image.new("RGB", (w, h))
    px = img.load()
    for x in range(w):                                     # left-to-right blue-grey gradient
        col = lerp((30, 38, 54), (17, 21, 29), x / (w - 1))
        for y in range(h):
            px[x, y] = col

    # the generated Portimão line, faded in on the right
    shot = os.path.join(ROOT, "docs", "screenshots", "2-preview.png")
    if os.path.exists(shot):
        mp = Image.open(shot).convert("RGB").crop((440, 250, 1590, 820))
        mh = int(h * 1.05)
        mp = mp.resize((int(mp.width * mh / mp.height), mh), Image.LANCZOS)
        ox = w - mp.width + int(60 * K)
        fade = Image.new("L", mp.size, 0)
        fd = ImageDraw.Draw(fade)
        for x in range(mp.width):
            fd.line([(x, 0), (x, mp.height)], fill=int(170 * min(1, max(0, x / mp.width - 0.3) / 0.4) ** 1.5))
        img.paste(mp, (ox, (h - mh) // 2), fade)

    # soft glow behind the icon
    glow = Image.new("L", (w, h), 0)
    ImageDraw.Draw(glow).ellipse((20 * K, 20 * K, 340 * K, 340 * K), fill=90)
    glow = glow.filter(ImageFilter.GaussianBlur(60 * K))
    img = Image.composite(Image.new("RGB", (w, h), (239, 90, 60)), img, glow.point(lambda v: v // 3))

    icon = Image.open(os.path.join(HERE, "icon.png")).convert("RGBA").resize((200 * K, 200 * K), Image.LANCZOS)
    img.paste(icon, (60 * K, 80 * K), icon)

    d = ImageDraw.Draw(img)
    x0 = 300 * K
    d.text((x0, 92 * K), "AC AI Line Generator", font=font("seguisb.ttf", 58), fill=(230, 233, 239))
    d.rectangle((x0 + 3 * K, 176 * K, x0 + 70 * K, 180 * K), fill=(239, 90, 60))
    d.text((x0, 196 * K), "AI racing lines for any Assetto Corsa track,", font=font("segoeui.ttf", 26),
           fill=(163, 171, 186))
    d.text((x0, 230 * K), "built from the track's own 3D model.", font=font("segoeui.ttf", 26),
           fill=(163, 171, 186))

    # rounded corners, so it sits nicely on GitHub's light and dark pages
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w - 1, h - 1), 18 * K, fill=255)
    out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    out.paste(img, (0, 0), mask)
    out = out.resize((W, H), Image.LANCZOS)
    path = os.path.join(ROOT, "docs", "banner.png")
    out.save(path)
    print("wrote", path)


if __name__ == "__main__":
    main()
