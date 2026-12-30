#!/usr/bin/env python3
"""Print on an Alere Pima / GeBE GPT-4352 under Linux without CUPS.

Examples
  ./pima.py --list
  ./pima.py -d fritz.box --test
  ./pima.py -t "Hello world"
  date | ./pima.py
  ./pima.py -i photo.jpg --preview sample.png
  ./pima.py -i c64.png --original --threshold 128

The printer fits 24 characters per line in ASCII mode. Non-ASCII text
and previews use a bitmap font. Use --render to match the preview.
The print area is 384 pixels (48 mm) wide. Try --protocol g if the
default graphics command produces garbled output.
"""

if __name__ == "__main__":
    from settings import use_local_venv

    use_local_venv()

import argparse
import sys
import textwrap
from pathlib import Path

from transport import encode, printers, send_job


def raster(text, args):
    try:
        from PIL import Image, ImageDraw, ImageFont, ImageOps
    except ImportError:
        raise ValueError("Install Pillow and the DejaVu fonts first.")
    parts = []
    if text:
        font = ImageFont.truetype(args.font, args.size)
        step = sum(font.getmetrics()) + 3
        lines = []
        for line in text.splitlines():
            buf = ""
            for char in line:
                if buf and font.getbbox(buf + char)[2] > 380:
                    lines.append(buf)
                    buf = ""
                buf += char
            lines.append(buf)
        page = Image.new("1", (384, step * len(lines)), 1)
        draw = ImageDraw.Draw(page)
        for y, line in enumerate(lines):
            draw.text((2, y * step), line, font=font, fill=0)
        parts.append(page)
    if args.image:
        with Image.open(args.image) as src:
            im = ImageOps.exif_transpose(src).convert("RGBA")
        gray = Image.new("L", im.size, 255)
        gray.paste(im.convert("L"), mask=im.getchannel("A"))
        if args.original:
            if gray.width > 384:
                raise ValueError(
                    "Image wider than 384 pixels. Omit --original to resize it."
                )
        else:
            h = max(1, round(gray.height * args.width / gray.width))
            gray = gray.resize((args.width, h), Image.LANCZOS)
        if args.invert:
            gray = ImageOps.invert(gray)
        if args.threshold is None:
            bw = gray.convert("1")
        else:
            bw = gray.point(lambda v: 255 if v >= args.threshold else 0, "1")
        page = Image.new("1", (384, bw.height), 1)
        page.paste(bw, ((384 - bw.width) // 2, 0))
        parts.append(page)
    if args.test:
        page = Image.new("1", (384, 64), 1)
        draw = ImageDraw.Draw(page)
        draw.rectangle((0, 0, 383, 63), outline=0)
        draw.line((0, 0, 383, 63), fill=0)
        draw.line((0, 63, 383, 0), fill=0)
        for x in range(0, 384, 8):
            draw.line((x, 0, x, 10 if x % 40 == 0 else 5), fill=0)
        parts.append(page)
    out = Image.new("1", (384, sum(p.height for p in parts)), 1)
    y = 0
    for part in parts:
        out.paste(part, (0, y))
        y += part.height
    return out


def main():
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--list", action="store_true", help="list USB printers"
    )
    parser.add_argument(
        "-d",
        "--device",
        help="usb, /dev/usb/lp1, fritz.box or tcp://HOST:PORT",
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument("-t", "--text", help="text to print")
    group.add_argument("--text-file", type=Path, help="UTF-8 text file")
    parser.add_argument("-i", "--image", help="image file, e.g. PNG or JPEG")
    parser.add_argument(
        "--render",
        action="store_true",
        help="render ASCII text as graphics too",
    )
    parser.add_argument(
        "--size", type=int, default=22, help="font size in pixels (22)"
    )
    parser.add_argument(
        "--font", default="DejaVuSansMono.ttf", help="TrueType font file"
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--width",
        type=int,
        default=384,
        help="image width in pixels (1 to 384)",
    )
    group.add_argument(
        "--original", action="store_true", help="center without resizing"
    )
    parser.add_argument(
        "--invert", action="store_true", help="invert the image"
    )
    parser.add_argument(
        "--threshold",
        type=int,
        help="use a threshold from 0 to 255 instead of dithering",
    )
    parser.add_argument(
        "--test",
        action="store_true",
        help="print a short text and graphics test",
    )
    parser.add_argument(
        "--feed", type=int, default=3, help="blank lines after printing (3)"
    )
    parser.add_argument(
        "--protocol", choices=["G", "g"], default="G", help="ESC G or ESC g"
    )
    parser.add_argument(
        "--preview", metavar="PNG", help="save a PNG without printing"
    )
    args = parser.parse_args()
    if args.list:
        for path, ids in printers():
            print(path, ids, "GeBE" if ids == "19db:0265" else "")
        return
    if not (
        1 <= args.width <= 384
        and 6 <= args.size <= 120
        and 0 <= args.feed <= 100
        and (args.threshold is None or 0 <= args.threshold <= 255)
    ):
        parser.error(
            "Check font size (6–120), feed (0–100), width and threshold."
        )
    text = args.text
    if args.text_file:
        text = args.text_file.read_text(encoding="utf-8-sig")
    if text is None and not (args.test or args.image):
        if sys.stdin.isatty():
            parser.print_help()
            return
        text = sys.stdin.read()
    text = (text or ("PIMA  384 px / 48 mm" if args.test else "")).expandtabs(
        4
    )
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if any(ord(c) < 32 and c != "\n" or ord(c) == 127 for c in text):
        parser.error("Control characters in input. Use plain text.")
    if not (text or args.image or args.test):
        parser.error("Empty input.")
    job = b""
    if text and text.isascii() and not (args.render or args.preview):
        for line in text.splitlines():
            for chunk in textwrap.wrap(line, 24, replace_whitespace=False) or [
                ""
            ]:
                job += chunk.encode("ascii") + b"\n"
        text = ""
    if text or args.image or args.test:
        page = raster(text, args)
        print(
            f"Image: 384 x {page.height} pixels, {page.height / 8:.1f} mm",
            file=sys.stderr,
        )
        if args.preview:
            with open(args.preview, "xb") as f:
                page.save(f, format="PNG")
            return
        job += encode(page, args.protocol)
    job += b"\n" * args.feed
    send_job(job, args.device)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as e:
        sys.exit(f"Pima: {e}")
