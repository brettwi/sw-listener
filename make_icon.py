"""Draws swlistener.ico (+ wizard bitmaps and a preview PNG): a shortwave radio
with a tuning dial, speaker grille, telescopic antenna and radio waves.
Drawn at 1024 px and downsampled, with a simplified design for 16-24 px.
Run once; the outputs are committed."""
import math

from PIL import Image, ImageDraw, ImageFilter

S = 1024


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(len(a)))


def vgradient(size, top, bottom):
    w, h = size
    g = Image.new("RGBA", size)
    d = ImageDraw.Draw(g)
    for y in range(h):
        d.line((0, y, w, y), fill=lerp(top, bottom, y / max(1, h - 1)))
    return g


def rounded_mask(size, box, radius):
    m = Image.new("L", size, 0)
    ImageDraw.Draw(m).rounded_rectangle(box, radius=radius, fill=255)
    return m


def draw_full() -> Image.Image:
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))

    # radio waves around the antenna tip
    tip = (300, 120)
    waves = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    wd = ImageDraw.Draw(waves)
    for i, r in enumerate((95, 175, 255)):
        a = 255 - i * 55
        box = (tip[0] - r, tip[1] - r, tip[0] + r, tip[1] + r)
        wd.arc(box, 290, 380, fill=(255, 176, 32, a), width=34)
        wd.arc(box, 160, 250, fill=(255, 176, 32, a), width=34)
    im.alpha_composite(waves)

    # telescopic antenna
    ad = ImageDraw.Draw(im)
    base = (470, 400)
    ad.line((base, tip), fill=(70, 78, 90, 255), width=26)
    ad.line(((base[0] - 4, base[1]), (tip[0] - 4, tip[1])), fill=(190, 198, 210, 255), width=10)
    ad.ellipse((tip[0] - 26, tip[1] - 26, tip[0] + 26, tip[1] + 26), fill=(60, 66, 76, 255))
    ad.ellipse((tip[0] - 14, tip[1] - 18, tip[0] + 6, tip[1] + 2), fill=(200, 208, 220, 255))

    # cabinet: drop shadow, body gradient, highlight rim
    box = (70, 360, 954, 930)
    shadow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle((box[0] + 10, box[1] + 26, box[2] + 10, box[3] + 30),
                                             radius=120, fill=(0, 0, 0, 120))
    im.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(22)))
    body = vgradient((S, S), (34, 94, 156, 255), (15, 45, 88, 255))
    im.paste(body, (0, 0), rounded_mask((S, S), box, 120))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle(box, radius=120, outline=(120, 180, 235, 255), width=10)
    d.rounded_rectangle((640, 330, 860, 372), radius=20, fill=(20, 56, 104, 255))   # handle

    # speaker grille (left)
    g = (140, 450, 470, 860)
    d.rounded_rectangle(g, radius=50, fill=(12, 34, 66, 255))
    for y in range(g[1] + 45, g[3] - 25, 52):
        d.rounded_rectangle((g[0] + 38, y - 11, g[2] - 38, y + 11), radius=11,
                            fill=(70, 120, 175, 255))

    # tuning scale window (top right) with a red needle
    w = (520, 450, 880, 590)
    d.rounded_rectangle(w, radius=34, fill=(255, 236, 190, 255), outline=(60, 40, 10, 255), width=6)
    for k in range(13):
        x = w[0] + 34 + k * (w[2] - w[0] - 68) / 12
        h = 44 if k % 3 == 0 else 24
        d.line((x, w[3] - 26, x, w[3] - 26 - h), fill=(90, 60, 20, 255), width=8)
    d.line((738, w[1] + 18, 738, w[3] - 14), fill=(230, 40, 40, 255), width=14)

    # big tuning knob (bottom right)
    c, r = (700, 750), 128
    knob_sh = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(knob_sh).ellipse((c[0] - r + 8, c[1] - r + 16, c[0] + r + 8, c[1] + r + 16),
                                    fill=(0, 0, 0, 140))
    im.alpha_composite(knob_sh.filter(ImageFilter.GaussianBlur(12)))
    knob = vgradient((S, S), (238, 242, 248, 255), (150, 160, 175, 255))
    km = Image.new("L", (S, S), 0)
    ImageDraw.Draw(km).ellipse((c[0] - r, c[1] - r, c[0] + r, c[1] + r), fill=255)
    im.paste(knob, (0, 0), km)
    d = ImageDraw.Draw(im)
    for k in range(24):                                   # knurled edge
        a = math.radians(k * 15)
        d.line((c[0] + (r - 18) * math.cos(a), c[1] + (r - 18) * math.sin(a),
                c[0] + (r - 2) * math.cos(a), c[1] + (r - 2) * math.sin(a)),
               fill=(110, 120, 135, 255), width=7)
    d.ellipse((c[0] - 70, c[1] - 70, c[0] + 70, c[1] + 70), fill=(205, 212, 222, 255))
    a = math.radians(-50)
    d.line((c[0], c[1], c[0] + 62 * math.cos(a), c[1] + 62 * math.sin(a)),
           fill=(230, 40, 40, 255), width=16)
    d.ellipse((540, 770, 610, 840), fill=(205, 212, 222, 255), outline=(110, 120, 135, 255),
              width=6)                                    # small band knob
    return im


def draw_small(n: int) -> Image.Image:
    """Bold, simple version for tiny sizes: cabinet, dial window, knob, antenna."""
    s = n * 8
    im = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    u = s / 16
    d.line((7.5 * u, 6 * u, 3 * u, 0.8 * u), fill=(255, 176, 32, 255), width=int(1.6 * u))
    d.rounded_rectangle((0.5 * u, 5.5 * u, 15.5 * u, 15.2 * u), radius=2.6 * u,
                        fill=(28, 80, 140, 255), outline=(140, 195, 245, 255), width=int(0.8 * u))
    d.rounded_rectangle((2 * u, 7.5 * u, 7 * u, 13.5 * u), radius=1 * u, fill=(12, 34, 66, 255))
    for y in (9, 11, 13):
        d.line((2.8 * u, (y - 0.5) * u, 6.2 * u, (y - 0.5) * u), fill=(90, 145, 205, 255),
               width=int(0.9 * u))
    d.rounded_rectangle((8.3 * u, 7.3 * u, 14.2 * u, 10 * u), radius=0.8 * u,
                        fill=(255, 236, 190, 255))
    d.line((11.4 * u, 7.5 * u, 11.4 * u, 9.8 * u), fill=(230, 40, 40, 255), width=int(0.9 * u))
    d.ellipse((9.6 * u, 10.7 * u, 13.4 * u, 14.5 * u), fill=(225, 230, 238, 255))
    return im.resize((n, n), Image.LANCZOS)


def main():
    full = draw_full()
    sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
    frames = [draw_small(n) if n <= 24 else full.resize((n, n), Image.LANCZOS) for n in sizes]
    frames[-1].save("swlistener.ico", sizes=[(n, n) for n in sizes], append_images=frames[:-1])
    full.resize((256, 256), Image.LANCZOS).save("swlistener.png")
    for name, n in (("installer/wizard_small.bmp", 55), ("installer/wizard_small_2x.bmp", 110)):
        bg = Image.new("RGB", (n, n), (255, 255, 255))
        icon = full.resize((n, n), Image.LANCZOS)
        bg.paste(icon, (0, 0), icon)
        bg.save(name)
    # preview sheet: every size on light and dark backgrounds
    both = Image.new("RGB", (660, 600))
    for row, color in ((0, (240, 240, 240)), (1, (32, 32, 32))):
        sheet = Image.new("RGB", (660, 300), color)
        x = 10
        for n, fr in zip(sizes, frames):
            sheet.paste(fr, (x, 290 - n), fr)
            x += n + 12
        both.paste(sheet, (0, row * 300))
    both.save("icon_preview.png")
    print("swlistener.ico, swlistener.png, wizard bitmaps, icon_preview.png written")


if __name__ == "__main__":
    main()
