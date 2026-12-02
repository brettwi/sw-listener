"""Draws swlistener.ico (a radio dial with waves).  Run once; the .ico is committed."""
from PIL import Image, ImageDraw

def frame(n):
    im = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    s = n / 64
    d.rounded_rectangle((4*s, 22*s, 60*s, 58*s), radius=6*s, fill=(38, 70, 110, 255))
    d.ellipse((36*s, 30*s, 54*s, 48*s), fill=(230, 236, 242, 255))
    d.ellipse((42*s, 36*s, 48*s, 42*s), fill=(38, 70, 110, 255))
    for i in range(3):
        y = (30 + 6*i) * s
        d.line((10*s, y, 30*s, y), fill=(120, 200, 255, 255), width=max(1, int(2*s)))
    d.line((14*s, 22*s, 30*s, 6*s), fill=(38, 70, 110, 255), width=max(1, int(3*s)))
    for r in (6, 11):
        d.arc(((30-r)*s, (6-r)*s, (30+r)*s, (6+r)*s), 200, 340,
              fill=(255, 170, 40, 255), width=max(1, int(2*s)))
    return im

frame(256).save("swlistener.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (256, 256)])
print("swlistener.ico written")
