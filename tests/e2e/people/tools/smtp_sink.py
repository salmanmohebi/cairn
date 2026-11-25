"""A tiny SMTP sink for tests: every mail is saved as <dir>/<n>.eml.

usage: python smtp_sink.py PORT DIR
"""

import socketserver
import sys
import time
from pathlib import Path

OUT = Path(sys.argv[2])
OUT.mkdir(parents=True, exist_ok=True)


class Handler(socketserver.StreamRequestHandler):
    def send(self, line: str) -> None:
        self.wfile.write((line + "\r\n").encode())
        self.wfile.flush()

    def handle(self) -> None:
        self.send("220 sink ESMTP")
        data_mode = False
        buf: list[bytes] = []
        while True:
            raw = self.rfile.readline()
            if not raw:
                return
            if data_mode:
                if raw in (b".\r\n", b".\n"):
                    data_mode = False
                    name = OUT / f"{time.time_ns()}.eml"
                    name.write_bytes(b"".join(buf))
                    buf = []
                    self.send("250 OK")
                else:
                    buf.append(raw[1:] if raw.startswith(b"..") else raw)
                continue
            cmd = raw.decode(errors="replace").strip().upper()
            if cmd.startswith(("EHLO", "HELO")):
                self.send("250 sink")
            elif cmd.startswith("DATA"):
                data_mode = True
                self.send("354 go")
            elif cmd.startswith("QUIT"):
                self.send("221 bye")
                return
            else:
                self.send("250 OK")


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


Server(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()
