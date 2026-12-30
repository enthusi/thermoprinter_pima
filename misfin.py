#!/usr/bin/env python3
"""Misfin 1.3.7 over GMAP and TLS. Run without arguments for help."""

if __name__ == "__main__":
    from settings import use_local_venv

    use_local_venv()

import argparse
import fcntl
import getpass
import hashlib
import os
import re
import socket
import sqlite3
import ssl
import sys
import time
import unicodedata
from contextlib import closing
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from settings import config

TZ = ZoneInfo("Europe/Berlin")


def parse_args():

    cfg = config("misfin")

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--host", default=cfg.get("host", ""), help="Misfin server hostname"
    )
    parser.add_argument(
        "--port",
        type=int,
        default=cfg.get("port", 1958),
        help="server port (default 1958)",
    )
    parser.add_argument(
        "--cert",
        type=Path,
        default=cfg.get("cert", "~/.config/pima-tools/client.pem"),
        help="client certificate in PEM format",
    )
    parser.add_argument(
        "--key",
        type=Path,
        default=cfg.get("key"),
        help="separate private key file",
    )
    parser.add_argument(
        "--state",
        type=Path,
        default=Path.home() / ".local/state/pima-misfin",
        help="local mailbox and certificate pins",
    )
    parser.add_argument(
        "--hours",
        default="08-21",
        help="printing hours in Berlin time (default 08-21)",
    )
    parser.add_argument(
        "--minutes",
        type=int,
        default=60,
        help="polling interval in minutes (default 60)",
    )
    parser.add_argument(
        "-d", "--device", help="usb, fritz.box or tcp://HOST:PORT"
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="print from the local queue without fetching mail",
    )
    g = parser.add_mutually_exclusive_group()
    g.add_argument(
        "--trust",
        action="store_true",
        help="check the server certificate fingerprint",
    )
    g.add_argument(
        "--index", action="store_true", help="count messages on the server"
    )
    g.add_argument(
        "--fetch", action="store_true", help="fetch mail without printing"
    )
    g.add_argument(
        "--list", "--status", action="store_true", help="list local messages"
    )
    g.add_argument(
        "--read", type=int, metavar="ID", help="show a local message"
    )
    g.add_argument(
        "--preview",
        metavar="PNG",
        help="preview the oldest pending message as a PNG",
    )
    g.add_argument(
        "--send",
        nargs=2,
        metavar=("ADDRESS", "TEXT"),
        help="send a Misfin message",
    )
    g.add_argument(
        "--print",
        dest="selection",
        metavar="ID",
        help="print local messages now, e.g. 5, 1-5 or 2,7,10-13",
    )
    g.add_argument(
        "--print-last",
        type=int,
        metavar="N",
        help="print the N most recent local messages now",
    )
    g.add_argument(
        "--clear",
        action="store_true",
        help="fetch and skip all pending messages without deleting them",
    )
    g.add_argument(
        "--skip-current",
        action="store_true",
        help="skip pending local messages",
    )
    g.add_argument(
        "--reprint", type=int, metavar="ID", help="queue a message again"
    )
    g.add_argument(
        "--print-new",
        "--once",
        action="store_true",
        help="run once during printing hours",
    )
    g.add_argument(
        "--loop",
        action="store_true",
        help="poll and print during printing hours",
    )
    args = parser.parse_args()
    if not any(
        getattr(args, o.dest) is not None
        and getattr(args, o.dest) is not False
        for o in g._group_actions
    ):
        parser.print_help()
        sys.exit()
    args.cert = args.cert.expanduser()
    if args.key:
        args.key = args.key.expanduser()
    if not args.host and (
        args.trust
        or args.index
        or args.fetch
        or args.clear
        or ((args.loop or args.print_new) and not args.offline)
    ):
        parser.error("Set the Misfin server with --host or in config.toml")
    if (
        args.host and not re.fullmatch(r"[A-Za-z0-9.-]+", args.host)
    ) or not 1 <= args.port <= 65535:
        parser.error("Check the host and port")
    try:
        lo, hi = map(int, args.hours.split("-"))
    except ValueError:
        parser.error("Specify hours as a range such as 08-21")
    if not 0 <= lo < hi <= 24 or args.minutes < 1:
        parser.error("Check printing hours and polling interval")
    args.hours = lo, hi
    if args.send:
        address = args.send[0]
        if not re.fullmatch(r"[A-Za-z0-9_.+~-]+@[A-Za-z0-9.-]+", address):
            parser.error("Check the recipient address")
        args.host = address.split("@")[1]
    return args


def allowed(hours):
    start, stop = hours
    return start <= datetime.now(TZ).hour < stop


def safe(text):
    return "".join(
        c
        for c in text
        if c == "\n" or not unicodedata.category(c).startswith("C")
    )


class Client:
    """One account, one TLS connection per Gemini request."""

    def __init__(self, args):
        self.host = args.host.lower()
        self.port = args.port
        self.pin = args.state / f"{self.host}-{self.port}.sha256"
        self.args = args
        self.context = None

    def connect(self):
        args = self.args
        host, port = self.host, self.port
        pin = self.pin

        if self.context is None:
            if not pin.exists() and not sys.stdin.isatty():
                raise ValueError(
                    f"Run --trust --host {host} in a terminal first"
                )
            c = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            c.minimum_version = ssl.TLSVersion.TLSv1_2
            # Check the server pin before sending each request.
            c.check_hostname = False
            c.verify_mode = ssl.CERT_NONE

            def password():
                if not sys.stdin.isatty():
                    raise ValueError("The PEM file requires a password")
                return getpass.getpass("PEM password: ")

            if not args.cert.is_file():
                raise ValueError("Missing certificate: " + str(args.cert))
            c.load_cert_chain(
                str(args.cert),
                str(args.key) if args.key else None,
                password=password,
            )
            self.context = c
        with socket.create_connection((host, port), timeout=15) as tcp:
            conn = self.context.wrap_socket(tcp, server_hostname=host)
        try:
            fp = hashlib.sha256(conn.getpeercert(binary_form=True)).hexdigest()
            if not pin.exists() or args.trust:
                print(f"{host}:{port}  Server SHA-256\n{fp}")
                if not pin.exists() or pin.read_text().strip() != fp:
                    if (
                        not sys.stdin.isatty()
                        or input(
                            "Checked the server fingerprint? "
                            "Type YES to save it: "
                        )
                        != "YES"
                    ):
                        raise ValueError("Cancelled")
                    tmp = pin.with_suffix(".tmp")
                    tmp.write_text(fp + "\n")
                    tmp.replace(pin)
            if pin.read_text().strip() != fp:
                raise ValueError(
                    "Server certificate changed. Verify it before running "
                    f"--trust --host {host}."
                )
            return conn
        except BaseException:
            conn.close()
            raise

    def request(self, path=None, send=None):
        host, port = self.host, self.port
        data = (
            send
            if send is not None
            else f"gemini://{host}:{port}{path}\r\n".encode()
        )
        with self.connect() as sock, sock.makefile("rb") as f:
            sock.sendall(data)
            line = f.readline(2049)
            if not line.endswith(b"\n") or len(line) > 2048:
                raise ValueError("Invalid response header")
            status = line.decode("utf8", "replace").strip()
            if not re.match(r"^20(?: |$)", status):
                raise ValueError(safe(status))
            if send is not None:
                return status
            raw = f.read(4 * 1024 * 1024 + 1)
            if len(raw) > 4 * 1024 * 1024:
                raise ValueError("Response too large")
            return raw.decode("utf8").replace("\r\n", "\n")

    def index(self):
        ids = [
            k.strip() for k in self.request("/msgid").splitlines() if k.strip()
        ]
        if any(
            not re.fullmatch(r"[0-9]{9,12}\.[A-Za-z0-9._+=,-]+", k)
            for k in ids
        ):
            raise ValueError(
                "Unexpected /msgid response. Expected cipres 1.3.7 Maildir IDs."
            )
        return sorted(set(ids))


def fetch(client, db, args):
    ids = client.index()
    known = {k for (k,) in db.execute("SELECT key FROM messages")}
    missing = [k for k in ids if k not in known]
    print(
        f"Inbox: {len(ids)}, new on this computer: {len(missing)}",
        flush=True,
    )
    failed = 0
    for k in missing:
        if args.loop and not allowed(args.hours):
            break
        try:
            raw = client.request("/msgid/" + k)
            if not raw.startswith("< ") or "@" not in raw.splitlines()[0]:
                raise ValueError("Invalid message header")
            with db:
                db.execute(
                    "INSERT OR IGNORE INTO messages(key,stamp,data) VALUES(?,?,?)",
                    (k, int(k.split(".")[0]), raw.encode()),
                )
        except (ValueError, OSError) as exc:
            print("Fetch", k, exc, file=sys.stderr)
            failed += 1
            if failed >= 3:
                break
        time.sleep(0.15)
    if failed:
        raise ValueError("Incomplete fetch. Missing messages will be retried.")


def render(n, stamp, data):
    from bon import Bon

    b = Bon("MISFIN   /   " + str(n))
    b.line(
        datetime.fromtimestamp(stamp, TZ).strftime("%d.%m.%Y   %H:%M   %Z"), 18
    )
    lines = (
        safe(data.decode("utf8", "replace").expandtabs(2)).strip().splitlines()
    )
    if lines and lines[0].startswith("< "):
        sender = lines.pop(0)[2:]
        b.line(sender, 17, jp=any(ord(c) > 0x2FFF for c in sender))
        if lines and lines[0].startswith(": "):
            lines.pop(0)
        if lines and lines[0].startswith("@ "):
            lines.pop(0)
    b.rule()
    for line in lines:
        b.line(line, 20, jp=any(ord(c) > 0x2FFF for c in line))
    return b


def direct_print(db, args):
    # Validate the whole selection before printing anything.
    if args.print_last is not None:
        if not 1 <= args.print_last <= 2**63 - 1:
            raise ValueError("--print-last requires a positive number")
        ids = [
            r[0]
            for r in db.execute(
                "SELECT id FROM messages ORDER BY stamp DESC,id DESC LIMIT ?",
                (args.print_last,),
            )
        ]
        ids.reverse()
    else:
        known = {r[0] for r in db.execute("SELECT id FROM messages")}
        selected = {}
        for part in args.selection.split(","):
            match = re.fullmatch(r"([0-9]+)(?: *- *([0-9]+))?", part.strip())
            if not match:
                raise ValueError("Invalid selection. Try --print 1-5,8,11")
            first = int(match[1])
            last = int(match[2] or match[1])
            if not 1 <= first <= last:
                raise ValueError("Invalid range: " + part)
            for n in range(first, last + 1):
                if n not in known:
                    raise ValueError(
                        f"Message {n} is missing. Try --fetch and --list."
                    )
                selected[n] = None
        ids = list(selected)
    if not ids:
        raise ValueError("No local messages. Run --fetch first.")
    for pos, n in enumerate(ids):
        stamp, data = db.execute(
            "SELECT stamp,data FROM messages WHERE id=?", (n,)
        ).fetchone()
        if pos:
            time.sleep(2)
        render(n, stamp, data).output(args)
        with db:
            db.execute(
                "UPDATE messages SET done=? WHERE id=?", (time.time(), n)
            )
        print("Sent to printer:", n, flush=True)


def cycle(args, db, client):

    if args.trust:
        client.connect().close()
        print("Server pin verified.")
    elif args.index:
        print(len(client.index()), "messages in the inbox")
    elif args.send:
        addr, text = args.send
        payload = b"\n\n\n" + text.encode()
        if not text.strip() or len(payload) > 16384:
            raise ValueError("Message is empty or too long")
        header = f"misfin://{addr}\t{len(payload)}\r\n".encode()
        print(safe(client.request(send=header + payload)))
    elif args.fetch:
        fetch(client, db, args)
    elif args.list:
        for i, t, data, d in db.execute(
            "SELECT id,stamp,data,done FROM messages ORDER BY stamp DESC,id DESC"
        ):
            label = (
                "pending" if d is None else ("skipped" if d == 0 else "sent")
            )
            print(
                i,
                datetime.fromtimestamp(t, TZ).strftime("%d.%m.%y %H:%M"),
                label,
                safe(data.decode("utf8", "replace")).split("\n")[0][:75],
            )
    elif args.read is not None:
        row = db.execute(
            "SELECT data FROM messages WHERE id=?", (args.read,)
        ).fetchone()
        if not row:
            raise ValueError("Unknown message ID")
        print(safe(row[0].decode("utf8", "replace")))
    elif args.selection is not None or args.print_last is not None:
        direct_print(db, args)
    elif args.skip_current or args.clear:
        if args.clear:
            if args.offline:
                raise ValueError(
                    "Use --skip-current to skip local messages only."
                )
            fetch(client, db, args)
        with db:
            print(
                db.execute(
                    "UPDATE messages SET done=0 WHERE done IS NULL"
                ).rowcount,
                "skipped locally",
            )
    elif args.reprint is not None:
        with db:
            if not db.execute(
                "UPDATE messages SET done=NULL WHERE id=?", (args.reprint,)
            ).rowcount:
                raise ValueError("Unknown message ID")
    elif args.preview or args.print_new or args.loop:
        return print_pending(args, db, client)


def print_pending(args, db, client):
    if not (args.preview or allowed(args.hours)):
        return
    failed = False
    if not (args.preview or args.offline):
        try:
            fetch(client, db, args)
        except (OSError, ValueError) as e:
            print("Fetch:", e, file=sys.stderr)
            failed = True
    for n, t, data in db.execute(
        "SELECT id,stamp,data FROM messages WHERE done IS NULL ORDER BY stamp,id"
    ).fetchall():
        if not (args.preview or allowed(args.hours)):
            break
        b = render(n, t, data)
        if not (args.preview or allowed(args.hours)):
            break
        b.output(args)
        if args.preview:
            return
        with db:
            db.execute(
                "UPDATE messages SET done=? WHERE id=?", (time.time(), n)
            )
        print("Sent to printer:", n, flush=True)
        time.sleep(2)
    else:
        if args.preview:
            print("No pending messages")
    return failed


def run(args, db, lock):
    client = Client(args)
    while True:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX)
            failed = cycle(args, db, client)
        except (ValueError, OSError, sqlite3.Error) as exc:
            print("Misfin:", exc, file=sys.stderr)
            failed = True
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
        if not args.loop:
            return 1 if failed else 0
        time.sleep(60 * args.minutes if allowed(args.hours) else 60)


def main():
    os.umask(0o077)
    args = parse_args()
    args.state.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(args.state / "mail.sqlite", timeout=15)
    with closing(conn) as db, (args.state / "run.lock").open("a") as lock:
        # done = NULL: pending, 0: skipped, otherwise Unix time when sent to the printer
        db.execute("""
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY,
                key TEXT UNIQUE,
                stamp REAL,
                data BLOB,
                done REAL
            )
        """)
        return run(args, db, lock)


if __name__ == "__main__":
    sys.exit(main())
