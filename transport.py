"""USB and RAW TCP transport for 384-dot GeBE printers."""

import fcntl
import os
import socket
import stat
from pathlib import Path
from urllib.parse import urlsplit

from settings import config


def printers():
    for path in sorted(Path("/dev/usb").glob("lp[0-9]*")):
        if not path.is_char_device():
            continue
        dev = path.stat().st_rdev
        node = Path(
            "/sys/dev/char/%d:%d" % (os.major(dev), os.minor(dev))
        ).resolve()
        ids = "?"
        for parent in node.parents:
            if (parent / "idVendor").exists():
                ids = ":".join(
                    (parent / k).read_text().strip()
                    for k in ("idVendor", "idProduct")
                )
                break
        yield str(path), ids.lower()


def encode(page, protocol):
    # Pillow uses 1 for white, GeBE for black. MSB first.
    data = page.tobytes().translate(bytes(range(255, -1, -1)))
    prefix = b"\x1bG" if protocol == "G" else b"\x1bg\x30"
    return b"".join(prefix + data[i : i + 48] for i in range(0, len(data), 48))


def send_job(job, device=None):
    target = (
        device
        or os.environ.get("PIMA_DEVICE")
        or config("printer").get("device", "usb")
    )
    if target == "usb":
        devices = [d for d, i in printers() if i == "19db:0265"]
        if len(devices) != 1:
            raise OSError(
                "Expected one USB Pima. For network printing use -d fritz.box."
            )
        target = devices[0]
    lock = Path.home() / ".cache/pima-print.lock"
    lock.parent.mkdir(exist_ok=True)
    with lock.open("a") as fp:
        fcntl.flock(fp, fcntl.LOCK_EX)
        if not target.startswith("/"):
            url = urlsplit(target if "://" in target else "tcp://" + target)
            if (
                url.scheme not in ("tcp", "socket")
                or not url.hostname
                or url.username is not None
                or url.path not in ("", "/")
                or url.query
                or url.fragment
                or url.port == 0
            ):
                raise ValueError(
                    "Check the printer address. Try -d fritz.box or -d usb."
                )
            host, port = url.hostname, url.port or 9100
            try:
                with socket.create_connection((host, port), timeout=6) as sock:
                    sock.settimeout(30)
                    sock.sendall(job)
                    sock.shutdown(socket.SHUT_WR)
            except OSError as exc:
                raise OSError(f"Pima at {host}:{port} failed: {exc}") from exc
            return
        if not stat.S_ISCHR(os.stat(target).st_mode):
            raise OSError("Expected a character device")
        fd = os.open(target, os.O_WRONLY)
        try:
            data = memoryview(job)
            while data:
                written = os.write(fd, data)
                if not written:
                    raise OSError("Printing interrupted")
                data = data[written:]
        finally:
            os.close(fd)
