#!/usr/bin/env python3
"""Print a Gemini page on a 384-dot thermal printer."""

if __name__ == "__main__":
    from settings import use_local_venv

    use_local_venv()

import argparse
import hashlib
import re
import shutil
import socket
import ssl
import subprocess
import sys
from email.message import Message
from io import BytesIO
from pathlib import Path
from urllib.parse import quote, urljoin, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, build_opener

from PIL import Image, ImageDraw, ImageFont, ImageOps

from bon import Bon, font, options

IMAGE_TYPES = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp")
MAX_BYTES = 8 * 1024 * 1024
WIDTH = 384


def clipboard():
    commands = [
        ["wl-paste", "--no-newline"],
        ["xclip", "-selection", "clipboard", "-o"],
        ["xsel", "--clipboard", "--output"],
    ]
    for cmd in commands:
        if not shutil.which(cmd[0]):
            continue
        try:
            text = (
                subprocess.check_output(
                    cmd, stderr=subprocess.DEVNULL, timeout=4
                )
                .decode()
                .strip()
            )
        except (subprocess.SubprocessError, UnicodeError):
            continue
        if not text.lower().startswith("gemini://"):
            raise ValueError("Copy a gemini:// URL first.")
        return text
    raise ValueError("Cannot read clipboard. Install wl-clipboard or xclip.")


def resolve(base, link):
    # urljoin only resolves relative paths for schemes it knows.
    if urlsplit(link).scheme:
        return link
    parts = urlsplit(base)
    joined = urljoin(parts._replace(scheme="https").geturl(), link)
    return urlsplit(joined)._replace(scheme=parts.scheme).geturl()


def normalize(url):
    if any(ord(c) < 32 or ord(c) == 127 for c in url):
        raise ValueError("Control character in URL")
    parts = urlsplit(url)
    if (
        parts.scheme != "gemini"
        or not parts.hostname
        or parts.username is not None
    ):
        raise ValueError("Expected a gemini:// URL without user information")
    host = parts.hostname.encode("idna").decode("ascii")
    if any(c.isspace() for c in host) or parts.port == 0:
        raise ValueError("Invalid host or port")
    authority = f"[{host}]" if ":" in host else host
    if parts.port and parts.port != 1965:
        authority += f":{parts.port}"
    safe = "/%:@!$&'()*+,;=-._~"
    path = quote(parts.path or "/", safe=safe)
    query = quote(parts.query, safe=safe + "?")
    uri = urlunsplit(("gemini", authority, path, query, ""))
    if len(uri.encode()) > 1024:
        raise ValueError("Gemini URL exceeds 1024 bytes")
    return uri


def check_peer(sock, authority):
    # Public capsules often use self-signed certificates.
    root = Path.home() / ".local/state/pima-gemini"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    name = hashlib.sha256(authority.encode()).hexdigest()
    pin = root / (name + ".sha256")
    cert = sock.getpeercert(binary_form=True)
    fingerprint = hashlib.sha256(cert).hexdigest()
    try:
        with pin.open("x") as out:
            out.write(fingerprint + "\n")
        print(
            f"First visit to {authority}, SHA-256 {fingerprint}",
            file=sys.stderr,
        )
    except FileExistsError:
        if pin.read_text().strip() != fingerprint:
            raise ValueError(
                f"Certificate changed for {authority}. New SHA-256: "
                f"{fingerprint}. Verify it before removing {pin}."
            )


def read_body(stream):
    data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("Resource exceeds 8 MiB")
    return data


def request(url):
    parts = urlsplit(url)
    address = (parts.hostname, parts.port or 1965)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    with socket.create_connection(address, timeout=12) as tcp:
        with ctx.wrap_socket(tcp, server_hostname=parts.hostname) as sock:
            check_peer(sock, parts.netloc)
            sock.sendall((url + "\r\n").encode())
            with sock.makefile("rb") as stream:
                header = stream.readline(1030)
                if not re.fullmatch(
                    rb"[1-6][0-9] [^\r\n]{0,1024}\r\n", header
                ):
                    raise ValueError("Invalid Gemini response header")
                status = int(header[:2])
                meta = header[3:-2].decode()
                if 20 <= status < 30:
                    return meta, read_body(stream)
                if 30 <= status < 40:
                    return meta, None
                if 10 <= status < 20:
                    raise ValueError(
                        "This page requires input. Open it in Lagrange first."
                    )
                if 60 <= status < 70:
                    raise ValueError(
                        "This page requires a client certificate."
                    )
                raise ValueError(f"Gemini status {status}: {meta!r}")


def fetch(url, external=False):
    url = normalize(url)
    for count in range(6):
        meta, data = request(url)
        if data is not None:
            mime = Message()
            mime["Content-Type"] = meta or "text/gemini"
            return url, mime, data
        if count == 5:
            break
        dest = normalize(resolve(url, meta))
        if not external and urlsplit(dest).netloc != urlsplit(url).netloc:
            raise ValueError(
                f"Redirect to another host. Open {dest} directly."
            )
        url = dest
    raise ValueError("Too many Gemini redirects")


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def load_image(url, external):
    if urlsplit(url).scheme == "https" and external:
        with build_opener(NoRedirects).open(url, timeout=12) as response:
            data = read_body(response)
    else:
        _, _, data = fetch(url, external)

    with Image.open(
        BytesIO(data), formats=["PNG", "JPEG", "GIF", "BMP", "WEBP"]
    ) as src:
        if src.width * src.height > 24000000:
            raise ValueError("Image exceeds 24 megapixels")
        rgba = ImageOps.exif_transpose(src).convert("RGBA")
    height = round(WIDTH * rgba.height / rgba.width)
    if height > 2400:
        raise ValueError("Image would exceed 30 cm")
    gray = Image.new("L", rgba.size, 255)
    gray.paste(rgba.convert("L"), mask=rgba.getchannel("A"))
    scaled = gray.resize((WIDTH, max(1, height)), Image.Resampling.LANCZOS)
    return scaled.convert("1", dither=Image.Dither.FLOYDSTEINBERG)


class Article(Bon):
    def __init__(self, url, args):
        self.lines = []
        self.url = url
        self.args = args
        self.notes = []
        self.pictures = 0
        self.checked = 0
        self.height = 0
        self.line(urlsplit(url).netloc, 17, bold=True)
        self.rule()

    def check_length(self):
        for row in self.lines[self.checked :]:
            self.height += row.height
        self.checked = len(self.lines)
        if self.height > self.args.max_cm * 80:
            raise ValueError(
                "Page too long. Increase --max-cm or try --no-images."
            )

    def gap(self, height=10):
        self.lines.append(Image.new("1", (WIDTH, height), 1))

    def text(self, value, size=20, bold=False, inset=0, bar=False):
        jp = any(0x3000 <= ord(c) <= 0x9FFF for c in value)
        face = font(size, jp=jp, bold=bold)
        limit = WIDTH - 12 - inset
        while value:
            n = min(len(value), 64)
            while n > 1 and face.getlength(value[:n]) > limit:
                n -= 1
            if n < len(value) and value[n] != " ":
                space = value.rfind(" ", 0, n)
                if space > 0 and not jp:
                    n = space
            part = value[:n]
            value = value[n:].lstrip()
            top, bottom = face.getbbox("あ国Ag" if jp else "Agj")[1::2]
            box = face.getbbox(part)
            top, bottom = min(top, box[1]), max(bottom, box[3])
            row = Image.new("1", (WIDTH, bottom - top + 7), 1)
            draw = ImageDraw.Draw(row)
            draw.text((6 + inset, 3 - top), part, font=face, fill=0)
            if bar:
                draw.rectangle((7, 0, 9, row.height - 1), fill=0)
            self.lines.append(row)
            self.check_length()

    def code(self, lines):
        if not lines:
            return
        cols = max(1, max(map(len, lines)))
        face = ImageFont.truetype("DejaVuSansMono.ttf", 15)
        step = sum(face.getmetrics())
        width = round(face.getlength("M") * cols) + 2
        if width > 4096:
            raise ValueError("Preformatted line too wide")
        self.gap()
        for line in lines:
            row = Image.new("1", (width, step), 1)
            ImageDraw.Draw(row).text((0, 0), line, font=face, fill=0)
            if width > 372:
                row = row.resize((372, max(1, round(step * 372 / width))))
            padded = Image.new("1", (384, row.height), 1)
            padded.paste(row, (6, 0))
            self.lines.append(padded)
            self.check_length()
        self.gap()

    def link(self, value):
        fields = value.split(maxsplit=1)
        if not fields:
            return
        ref = fields[0]
        label = fields[1] if len(fields) > 1 else ""
        try:
            addr = resolve(self.url, ref)
            parts = urlsplit(addr)
            if parts.scheme == "gemini":
                addr = normalize(addr)
                parts = urlsplit(addr)
        except ValueError:
            addr = ref
            parts = None
        if (
            parts
            and self.args.images
            and parts.path.lower().endswith(IMAGE_TYPES)
        ):
            local = parts.netloc == urlsplit(self.url).netloc
            allowed = parts.scheme == "gemini" and local
            if self.args.external_images and parts.scheme in (
                "gemini",
                "https",
            ):
                allowed = True
            if allowed and self.pictures < 16:
                self.pictures += 1
                try:
                    photo = load_image(addr, self.args.external_images)
                except (
                    OSError,
                    ValueError,
                    Image.DecompressionBombError,
                ) as exc:
                    print(f"Skipping image {ref!r}: {exc}", file=sys.stderr)
                else:
                    self.gap()
                    self.lines.append(photo)
                    if label:
                        self.text(label, 16)
                    self.gap()
                    return
        if self.args.no_links:
            return
        title = label or ref
        if self.args.footnotes and label:
            self.notes.append(addr)
            title += f" [{len(self.notes)}]"
        self.text("→ " + title, 17)

    def render(self, body, plain=False):
        block = None
        for line in body.splitlines():
            if plain:
                if line.strip():
                    self.text(line)
                else:
                    self.gap()
            elif line.startswith("```"):
                if block is None:
                    block = []
                else:
                    self.code(block)
                    block = None
            elif block is not None:
                block.append(line.expandtabs(4))
            elif line.startswith("=>"):
                self.link(line[2:])
            elif line.startswith("#"):
                level = min(3, len(line) - len(line.lstrip("#")))
                self.gap()
                self.text(line[level:].strip(), (28, 23, 20)[level - 1], True)
            elif line.startswith("* "):
                self.text("• " + line[2:].strip(), inset=8)
            elif line.startswith(">"):
                self.text(line[1:].strip(), 19, inset=19, bar=True)
            elif line.strip():
                self.text(line.strip())
            else:
                self.gap()
            self.check_length()
        self.code(block)
        if self.notes:
            self.rule()
            for n, addr in enumerate(self.notes, 1):
                self.text(f"[{n}] {addr}", 15)
        if self.args.qr:
            self.add_qr()
        self.check_length()

    def add_qr(self):
        try:
            import qrcode
        except ImportError:
            raise ValueError(
                "Install qrcode or run ./install.sh again."
            ) from None
        code = qrcode.QRCode(box_size=1, border=4)
        code.add_data(self.url)
        qr = code.make_image().get_image().convert("1")
        scale = min(5, WIDTH // qr.width)
        qr = qr.resize(
            (qr.width * scale, qr.height * scale), Image.Resampling.NEAREST
        )
        row = Image.new("1", (384, qr.height), 1)
        row.paste(qr, ((WIDTH - qr.width) // 2, 0))
        self.lines.append(row)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    options(parser)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "url", nargs="?", help="a gemini:// URL or capsule name"
    )
    source.add_argument(
        "--clipboard",
        action="store_true",
        help="read a Gemini URL from the clipboard",
    )
    images = parser.add_mutually_exclusive_group()
    images.add_argument(
        "--images",
        dest="images",
        action="store_true",
        default=True,
        help="print linked images in place (default)",
    )
    images.add_argument(
        "--no-images",
        dest="images",
        action="store_false",
        help="skip image downloads",
    )
    parser.add_argument(
        "--external-images",
        action="store_true",
        help="also fetch images on other Gemini or HTTPS hosts",
    )
    parser.add_argument(
        "--no-links",
        action="store_true",
        help="omit ordinary links, keep image captions",
    )
    parser.add_argument(
        "--footnotes",
        action="store_true",
        help="number labeled links and list their URLs at the end",
    )
    parser.add_argument(
        "--qr", action="store_true", help="add a QR code for the page"
    )
    parser.add_argument(
        "--max-cm",
        type=int,
        default=150,
        help="stop before printing if the page exceeds this length (default 150)",
    )
    args = parser.parse_args()
    try:
        url = clipboard() if args.clipboard else args.url.strip()
        if "://" not in url:
            url = "gemini://" + url
        url, mime, data = fetch(url)
        kind = mime.get_content_type()
        if kind not in ("text/gemini", "text/plain"):
            raise ValueError(f"Expected Gemtext or plain text, got {kind}")
        body = data.decode(mime.get_content_charset() or "utf-8")
        page = Article(url, args)
        page.render(body, plain=kind == "text/plain")
        print(f"{page.height / 80:.1f} cm before paper feed", file=sys.stderr)
        page.output(args)
    except (
        OSError,
        ValueError,
        LookupError,
        subprocess.SubprocessError,
    ) as exc:
        sys.exit(f"Gemini: {exc}")


if __name__ == "__main__":
    main()
