"""Receipt layout and local PNG previews."""

from PIL import Image, ImageDraw, ImageFont

from transport import encode, send_job


def font(size, jp=False, bold=False):
    if jp:
        return ImageFont.truetype(
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
            size,
            index=0,
        )
    return ImageFont.truetype(
        "DejaVuSans" + ("-Bold" if bold else "") + ".ttf", size
    )


class Bon:
    def __init__(self, title):
        self.lines = []
        self.line(title, 24, bold=True, black=True)

    def line(self, text, size=20, jp=False, bold=False, black=False):
        f = font(size, jp, bold)
        for part in str(text).split("\n"):
            while True:
                n = min(len(part), 60)
                while n > 1 and f.getlength(part[:n]) > 370:
                    n -= 1
                if n < len(part) and not jp and part.rfind(" ", 0, n) > n // 2:
                    n = part.rfind(" ", 0, n)
                s = part[:n]
                top, bottom = f.getbbox("あ国Ag" if jp else "Agj")[1::2]
                box = f.getbbox(s)
                top, bottom = min(top, box[1]), max(bottom, box[3])
                im = Image.new("1", (384, bottom - top + 7), int(not black))
                ImageDraw.Draw(im).text(
                    (6, 3 - top), s, font=f, fill=int(black)
                )
                self.lines.append(im)
                part = part[n:].lstrip()
                if not part:
                    break

    def rule(self):
        im = Image.new("1", (384, 11), 1)
        ImageDraw.Draw(im).line((5, 5, 378, 5), fill=0)
        self.lines.append(im)

    def image(self):
        im = Image.new("1", (384, sum(i.height for i in self.lines)), 1)
        y = 0
        for line in self.lines:
            im.paste(line, (0, y))
            y += line.height
        return im

    def output(self, args):
        im = self.image()
        if args.preview:
            with open(args.preview, "xb") as f:
                im.save(f, "PNG")
            return
        send_job(encode(im, "G") + b"\n" * 3, args.device)


def options(p):
    p.add_argument(
        "-d",
        "--device",
        help="fritz.box, tcp://IP:9100, usb or /dev/usb/lp1",
    )
    p.add_argument("--preview", help="save a PNG without printing")
