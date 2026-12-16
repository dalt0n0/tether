"""fetch_url can't be bounced into the internal network.  python tests/test_fetch.py"""
import asyncio
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("SECRET_KEY", "f" * 40)
from app.agent import _fetch, _ip_is_internal, _is_private_url  # noqa: E402


class H(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "http://169.254.169.254/latest/meta-data/")
            self.end_headers()
        else:
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"internal page")

    def log_message(self, *a):
        pass


def main():
    for a in ("10.0.0.1", "192.168.1.1", "127.0.0.1", "169.254.169.254", "100.64.0.1", "::1", "::ffff:10.0.0.1", "0.0.0.0", "fd00::1"):
        assert _ip_is_internal(a), a
    for a in ("1.1.1.1", "8.8.8.8", "2606:4700:4700::1111"):
        assert not _ip_is_internal(a), a
    for u in ("file:///etc/passwd", "gopher://x.example/", "http://localhost/", "http://intranet/", "http://127.0.0.1/"):
        assert _is_private_url(u), u

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"

    async def run():
        # Not approved: blocked before connecting.
        try:
            await _fetch(base + "/page", allow_internal=False)
            raise AssertionError("internal URL was fetched without approval")
        except PermissionError:
            pass
        # Approved internal URL works...
        status, _, body = await _fetch(base + "/page", allow_internal=True)
        assert status == 200 and body == "internal page"
        # ...but the approval doesn't extend to where it redirects.
        try:
            await _fetch(base + "/redirect", allow_internal=True)
            raise AssertionError("redirect to metadata address was followed")
        except PermissionError as e:
            assert "inside your network" in str(e)

    asyncio.run(run())
    srv.shutdown()

    # An internal URL always needs a person, even in Auto mode (critical, like a protected command).
    from app.agent import ConversationRunner, ToolCall
    r = ConversationRunner.__new__(ConversationRunner)
    p = r._prepare({"host_id": None, "owner_id": 1}, ToolCall("t1", "fetch_url", {"url": base + "/page"}))
    assert p.risk == "write" and p.critical == "internal-url", p
    p = r._prepare({"host_id": None, "owner_id": 1}, ToolCall("t2", "fetch_url", {"url": "https://1.1.1.1/"}))
    assert p.risk == "read" and not p.critical, p
    print("fetch tests passed")


if __name__ == "__main__":
    main()
