#!/usr/bin/env python3
"""A stand-in for a printer on the network, to test what OrcaSlicer does with one. See printer-host.md.

    fake_printer.py [--port 7125] [--log FILE] [--save DIR] [--upload-delay SECONDS] [--root DIR]

It answers as Moonraker (host type moonraker) and as OctoPrint (octoprint): the connection test, an upload,
an upload and print. It logs each request with its time, and keeps the uploaded files in --save. Its page for
the Device tab counts the clicks it gets; --root serves the files of a folder there instead, such as an
unzipped Mainsail release. It listens on this machine only, and prints its address once it is ready.
"""

import argparse
import json
import os
import re
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

PAGE = b"""<!doctype html><title>Stand-in printer</title>
<body style="margin:0;height:100vh;background:#123;color:#fff;font:24px sans-serif">
<div style="padding:160px 60px">Stand-in printer page<br>clicks: <span id=n>0</span>, last at <span id=at>-</span></div>
<script>addEventListener('click', e => { n.textContent = +n.textContent + 1; at.textContent = e.clientX + ', ' + e.clientY;
fetch('/log?click=' + e.clientX + ',' + e.clientY) })</script>"""

REPLIES = {
    "/server/info": {"result": {"klippy_connected": True, "klippy_state": "ready", "moonraker_version": "stand-in"}},
    "/printer/info": {"result": {"state": "ready", "hostname": "stand-in", "software_version": "stand-in"}},
    "/server/files/roots": {"result": [{"name": "gcodes", "path": "/gcodes", "permissions": "rw"}]},
    "/api/version": {"api": "0.1", "server": "1.10.0", "text": "OctoPrint 1.10.0 (stand-in)"},
    "/log": {},
}


def handler(opts):
    class Printer(SimpleHTTPRequestHandler):
        def __init__(self, *args):
            super().__init__(*args, directory=opts.root or os.devnull)

        def log_message(self, *args):
            pass

        def note(self, text):
            if opts.log:
                with open(opts.log, "a", encoding="utf-8") as f:
                    f.write(f"{time.time():.3f} {text}\n")

        def reply(self, body, kind="application/json", status=200):
            body = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self.note(f"GET {self.path}")
            path = self.path.split("?")[0]
            if path in REPLIES:
                self.reply(REPLIES[path])
            elif opts.root:
                super().do_GET()
            elif path == "/":
                self.reply(PAGE, "text/html; charset=utf-8")
            else:
                self.reply({"error": {"code": 404, "message": "not in the stand-in"}}, status=404)

        def do_POST(self):
            self.note(f"POST {self.path} started")
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            path = self.path.split("?")[0]
            if path not in ("/server/files/upload", "/api/files/local"):
                self.note(f"POST {self.path} {body[:200]!r}")
                return self.reply({"result": "ok"})
            name, starts = self.uploaded(body)
            time.sleep(opts.upload_delay)
            self.note(f"POST {self.path} done: {name}, {len(body)} bytes, print={starts}")
            self.reply({"done": True, "item": {"path": name, "root": "gcodes"}, "action": "create_file",
                        "print_started": starts, "files": {"local": {"name": name, "origin": "local"}}}, status=201)

        def uploaded(self, body):
            """(name, whether it is to be printed) of the file in a multipart form, saved when asked."""
            m = re.search(r'boundary="?([^";]+)', self.headers.get("Content-Type") or "")
            name, starts = "upload.gcode", False
            for part in body.split(b"--" + m.group(1).encode()) if m else []:
                head, _, content = part.partition(b"\r\n\r\n")
                file = re.search(rb'filename="([^"]*)"', head)
                if file:
                    name = os.path.basename(file.group(1).decode("utf-8", "replace").replace("\\", "/")) or name
                    if opts.save:
                        os.makedirs(opts.save, exist_ok=True)
                        with open(os.path.join(opts.save, name), "wb") as f:
                            f.write(content.removesuffix(b"\r\n"))
                elif b'name="print"' in head:
                    starts = content.strip() == b"true"
            return name, starts
    return Printer


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=7125, help="0 takes a free one")
    ap.add_argument("--log")
    ap.add_argument("--save", help="folder for the uploaded files")
    ap.add_argument("--upload-delay", type=float, default=0, help="seconds an upload takes, to act during it")
    ap.add_argument("--root", help="folder to serve in the Device tab instead of the stand-in's page")
    opts = ap.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", opts.port), handler(opts))
    print(f"http://127.0.0.1:{server.server_port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
