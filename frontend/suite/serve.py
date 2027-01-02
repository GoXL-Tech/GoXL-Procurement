#!/usr/bin/env python3
"""Development server for the whole suite. Standard library only.

Why it exists: the API has no CORS settings and sign-in uses an HttpOnly cookie, so the
page has to be served from the **same origin** as the API (see
`docs/implementation/frontend-backend-fit.md`, "Same site"). The back end serves no static
files and this task must not change it, so this little server stands in for the reverse
proxy a real deployment would have:

    /api/...  -> forwarded to the back end (default http://127.0.0.1:8000), for
                 GET, HEAD, POST, PUT, PATCH and DELETE alike
    /material-master/ and /notification-center/ -> those two screens, shown inside this one
    /prototype/ -> the final design, whose unconnected screens run as previews
    anything else -> this directory, with index.html for the page itself

It is for local development only: it binds to the loopback address, speaks plain HTTP and
has no timeouts worth the name. It is not a production proxy and is not a front-end
framework; it exists so that the page can be opened at all.

    python3 frontend/suite/serve.py            # http://127.0.0.1:5170
    python3 frontend/suite/serve.py --api http://127.0.0.1:9000 --port 8080
"""

from __future__ import annotations

import argparse
import sys
import urllib.error
import urllib.parse
import urllib.request
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
FRONTEND = HERE.parent
FOLDERS = ("suite", "material-master", "notification-center", "prototype")

# Headers worth passing on in each direction. Everything else (hop-by-hop headers,
# Content-Length, Host) is left to the two ends to work out for themselves.
TO_API = ("cookie", "content-type", "accept", "x-goxl-csrf")
FROM_API = ("content-type", "cache-control", "content-disposition")

# No proxy handler: the agent HTTPS proxy in some environments must not swallow a call to
# a loopback address.
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class Handler(SimpleHTTPRequestHandler):
    """Static files, plus /api/* forwarded to the back end."""

    api_base = "http://127.0.0.1:8000"

    # The method names are fixed by http.server: anything it has no do_<METHOD> for is
    # answered 501 by the base class, which once hid a PUT from the API entirely.
    def do_GET(self) -> None:
        if self._is_api():
            self._forward()
        else:
            self._page()
            super().do_GET()

    def do_HEAD(self) -> None:
        if self._is_api():
            self._forward()
        else:
            self._page()
            super().do_HEAD()

    def do_POST(self) -> None:
        self._write_method()

    def do_PUT(self) -> None:
        self._write_method()

    def do_PATCH(self) -> None:
        self._write_method()

    def do_DELETE(self) -> None:
        self._write_method()

    def _write_method(self) -> None:
        if self._is_api():
            self._forward()
        else:
            self.send_error(404, f"Only /api/... accepts a {self.command} here")

    def _page(self) -> None:
        """Only the three screens' folders are served. Any other address is the page itself:
        the back end's e-mails link to /reset-password, for one."""
        path = urllib.parse.urlsplit(self.path).path
        if path.strip("/").split("/")[0] not in FOLDERS:
            self.path = "/suite/index.html"

    def _is_api(self) -> bool:
        return self.path == "/api" or self.path.startswith("/api/")

    def _forward(self) -> None:
        length = int(self.headers.get("content-length") or 0)
        body = self.rfile.read(length) if length else None
        request = urllib.request.Request(  # noqa: S310 - fixed http scheme, local base
            self.api_base + self.path,
            data=body,
            method=self.command,
        )
        for name in TO_API:
            value = self.headers.get(name)
            if value is not None:
                request.add_header(name, value)

        try:
            with OPENER.open(request, timeout=30) as reply:
                self._relay(reply.status, reply.headers, reply.read())
        except urllib.error.HTTPError as err:  # 4xx and 5xx are answers, not failures
            self._relay(err.code, err.headers, err.read())
        except OSError as err:
            self.send_error(502, f"Back end at {self.api_base} did not answer: {err}")

    def _relay(self, status: int, headers: object, payload: bytes) -> None:
        self.send_response(status)
        get_all = getattr(headers, "get_all", None)
        for cookie in (get_all("set-cookie") if get_all else None) or ():
            self.send_header("Set-Cookie", cookie)  # sign-in and sign-out ride on this
        for name in FROM_API:
            value = headers.get(name) if hasattr(headers, "get") else None
            if value is not None:
                self.send_header(name, value)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)

    def end_headers(self) -> None:
        if not self._is_api():
            # The page is edited by hand; a cached copy is only confusing.
            self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, fmt: str, *args: object) -> None:
        sys.stderr.write(f"{self.address_string()} {fmt % args}\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=5170)
    parser.add_argument("--api", default="http://127.0.0.1:8000", help="back end base URL")
    args = parser.parse_args()

    Handler.api_base = args.api.rstrip("/")
    handler = partial(Handler, directory=str(FRONTEND))
    with ThreadingHTTPServer(("127.0.0.1", args.port), handler) as server:
        print(f"GoXL Procurement  http://127.0.0.1:{args.port}")
        print(f"/api/... -> {Handler.api_base}")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\nstopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
