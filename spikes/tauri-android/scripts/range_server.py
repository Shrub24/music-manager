#!/usr/bin/env python3
"""Range-capable static file server for the resumable-download check.

python3 http.server does not honour Range requests, so a resume would always
receive 200 and the spike would (correctly) report that resuming is impossible.
This is the smallest server that answers `Range: bytes=N-` with 206.

usage: python3 scripts/range_server.py [port] [directory]
"""

import os
import re
import sys
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

RANGE_RE = re.compile(r"^bytes=(\d+)-(\d*)$")


class RangeHandler(SimpleHTTPRequestHandler):
    def send_head(self):
        header = self.headers.get("Range")
        if not header:
            return super().send_head()
        match = RANGE_RE.match(header.strip())
        path = self.translate_path(self.path)
        if not match or not os.path.isfile(path):
            return super().send_head()
        size = os.path.getsize(path)
        start = int(match.group(1))
        end = int(match.group(2)) if match.group(2) else size - 1
        end = min(end, size - 1)
        if start > end:
            self.send_error(416, "Requested Range Not Satisfiable")
            return None
        file = open(path, "rb")
        file.seek(start)
        self.send_response(206)
        self.send_header("Content-Type", self.guess_type(path))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Content-Length", str(end - start + 1))
        self.end_headers()
        return _Bounded(file, end - start + 1)

    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))


class _Bounded:
    """File wrapper that copyfile() stops reading at the Range end."""

    def __init__(self, file, remaining):
        self.file = file
        self.remaining = remaining

    def read(self, amount=-1):
        if self.remaining <= 0:
            return b""
        if amount < 0 or amount > self.remaining:
            amount = self.remaining
        data = self.file.read(amount)
        self.remaining -= len(data)
        return data

    def close(self):
        self.file.close()


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
    directory = sys.argv[2] if len(sys.argv) > 2 else "."
    os.chdir(directory)
    print(f"serving {os.getcwd()} on http://0.0.0.0:{port} (Range supported)")
    ThreadingHTTPServer(("0.0.0.0", port), RangeHandler).serve_forever()
