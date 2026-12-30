"""Exercise the actual TLS connection using a temporary local server."""

import hashlib
import shutil
import socket
import ssl
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which("openssl"), "openssl not installed")
class Mailbox(unittest.TestCase):
    def test_sync(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        state = Path(tmp.name)
        cert = state / "test.crt"
        key = state / "test.key"
        subprocess.run(
            [
                "openssl",
                "req",
                "-new",
                "-newkey",
                "rsa:2048",
                "-x509",
                "-days",
                "1",
                "-nodes",
                "-subj",
                "/CN=localhost",
                "-out",
                cert,
                "-keyout",
                key,
            ],
            check=True,
            stderr=subprocess.DEVNULL,
        )
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(cert, key)
        ctx.verify_mode = ssl.CERT_REQUIRED
        ctx.load_verify_locations(cert)
        server = socket.socket()
        self.addCleanup(server.close)
        server.bind(("127.0.0.1", 0))
        port = server.getsockname()[1]
        server.listen()
        server.settimeout(10)
        der = ssl.PEM_cert_to_DER_cert(cert.read_text())
        pin = state / f"127.0.0.1-{port}.sha256"
        pin.write_text(hashlib.sha256(der).hexdigest())
        mailid = "1700000000.M123P456.example"
        routes = []

        def serve():
            for _ in range(3):
                conn, _ = server.accept()
                with ctx.wrap_socket(conn, server_side=True) as tls:
                    with tls.makefile("rb") as stream:
                        path = (
                            stream.readline()
                            .decode()
                            .strip()
                            .split(str(port), 1)[1]
                        )
                    routes.append(path)
                    body = (
                        mailid
                        if path == "/msgid"
                        else "< test@example.org\nHello"
                    )
                    tls.sendall(b"20 text/gemini\r\n" + body.encode())

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        cmd = [
            ROOT / "misfin.py",
            "--state",
            state,
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--cert",
            cert,
            "--key",
            key,
        ]
        for action in ["--fetch", "--clear"]:
            subprocess.run(
                [*cmd, action], capture_output=True, check=True, timeout=12
            )
        thread.join(timeout=3)
        self.assertEqual(routes, ["/msgid", "/msgid/" + mailid, "/msgid"])
        listing = subprocess.check_output([*cmd, "--list"], text=True)
        self.assertEqual(listing.count("skipped"), 1)
