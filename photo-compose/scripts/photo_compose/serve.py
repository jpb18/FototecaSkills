"""Optional local server: serve report + persist decisions to compose-decisions.json.

Localhost only; no network egress. `photo-compose serve <out_dir> [port]`.
"""
from __future__ import annotations

import json
import os
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

from .report import DECISIONS_FILENAME


def serve(out_dir: str, port: int = 8765) -> None:
    out_dir = os.path.abspath(out_dir)
    decisions_path = os.path.join(out_dir, DECISIONS_FILENAME)

    class Handler(SimpleHTTPRequestHandler):
        def __init__(self, *a, **kw):
            super().__init__(*a, directory=out_dir, **kw)

        def do_POST(self):  # noqa: N802
            if self.path != "/decision":
                self.send_response(404); self.end_headers(); return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                obj = json.loads(self.rfile.read(length) or b"{}")
                existing = _read(decisions_path)
                decisions = existing.get("decisions", []) if isinstance(existing, dict) else []
                stem = obj.get("stem")
                decisions = [d for d in decisions if d.get("stem") != stem]
                decisions.append(obj)
                _write(decisions_path, {"schema_version": 1, "tool": "photo-compose",
                                        "decisions": sorted(decisions, key=lambda d: str(d.get("stem")))})
                self.send_response(200); self.end_headers(); self.wfile.write(b'{"ok":true}')
            except Exception as exc:  # never crash server
                self.send_response(400); self.end_headers(); self.wfile.write(str(exc).encode())

        def log_message(self, *a):  # quiet
            pass

    print(f"photo-compose serving {out_dir} at http://127.0.0.1:{port}/compose-report.html")
    print(f"decisions -> {decisions_path}")
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()


def _read(p):
    try:
        with open(p, encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _write(p, obj):
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, sort_keys=True)
    os.replace(tmp, p)
