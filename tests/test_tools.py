"""Offline checks. No printer, personal certificate or mailbox needed."""

import os
import socket
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import kanji
import misfin
from transport import encode

ROOT = Path(__file__).resolve().parents[1]


class Tools(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)

    def cli(self, name, *args, success=True):
        env = dict(os.environ, HOME=str(self.home), PIMA_DEVICE="usb")
        result = subprocess.run(
            [ROOT / (name + ".py"), *args],
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode == 0, success, result.stderr)
        return result.stdout

    def test_graphics(self):
        image = Image.new("1", (384, 1), 1)
        image.putpixel((0, 0), 0)
        image.putpixel((383, 0), 0)
        row = b"\x80" + bytes(46) + b"\x01"
        self.assertEqual(encode(image, "G"), b"\x1bG" + row)
        self.assertEqual(encode(image, "g"), b"\x1bg\x30" + row)

    def test_cards(self):
        deck = kanji.load_deck(ROOT / "kanji.txt")
        self.assertEqual(len(deck), 60)
        for card in deck.values():
            self.assertIn(card.reading, card.kana)
            self.assertNotRegex(card.kana, "[一-鿿]")

    def test_preview(self):
        for name, flag in [("pima", "--test"), ("woche", "--algol-only")]:
            path = self.home / (name + ".png")
            self.cli(name, flag, "--preview", path)
            with Image.open(path) as image:
                self.assertEqual(image.width, 384)

    def test_network(self):
        preview = self.home / "preview.png"
        self.cli("kanji", "--set", "1", "--preview", preview)
        with socket.socket() as server:
            server.bind(("127.0.0.1", 0))
            server.listen()
            server.settimeout(4)
            port = server.getsockname()[1]
            self.cli("kanji", "--set", "1", "-d", f"127.0.0.1:{port}")
            conn, _ = server.accept()
            with (
                conn,
                conn.makefile("rb") as stream,
                Image.open(preview) as image,
            ):
                self.assertEqual(stream.read(), encode(image, "G") + b"\n" * 3)

    def test_failed_clear(self):
        self.cli("misfin", "--list")
        path = self.home / ".local/state/pima-misfin/mail.sqlite"
        db = sqlite3.connect(path)
        self.addCleanup(db.close)
        with db:
            for n in range(3):
                db.execute(
                    "INSERT INTO messages(key,stamp,data) VALUES(?,?,?)",
                    (str(n), n, b"< test@example.org\nHello"),
                )
        with patch.object(misfin, "fetch", side_effect=OSError("test")):
            with self.assertRaises(OSError):
                from argparse import Namespace

                args = Namespace(
                    trust=False,
                    index=False,
                    send=None,
                    fetch=False,
                    list=False,
                    read=None,
                    selection=None,
                    print_last=None,
                    skip_current=False,
                    clear=True,
                    offline=False,
                )
                misfin.cycle(args, db, None)
        self.assertEqual(self.cli("misfin", "--list").count("pending"), 3)
        self.cli("misfin", "--print", "1,9", "-d", "/dev/null", success=False)
        self.cli(
            "misfin",
            "--print",
            "2",
            "-d",
            self.home / "missing",
            success=False,
        )
        self.assertEqual(self.cli("misfin", "--list").count("pending"), 3)
        self.cli("misfin", "--skip-current")
        self.cli("misfin", "--print", "2", "-d", "/dev/null")
        self.assertEqual(self.cli("misfin", "--list").count("sent"), 1)
