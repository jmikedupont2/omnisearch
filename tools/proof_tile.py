#!/usr/bin/env python3
"""Exec-provider tile for the OmniSearch recording proofs.

Reads a kant-tile/1 TileRequest JSON from stdin and serves files below
proofs/. Text files go in `body`; binary artifacts (mp4/png/gz) are
base64-encoded into `body_base64` because the static provider refuses
non-text bytes.
"""
import base64
import json
import mimetypes
import os
import sys
from pathlib import Path
from urllib.parse import unquote

ROOT = Path("/home/mdupont/projects/omnisearch/proofs").resolve()

TEXT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".htm": "text/html; charset=utf-8",
    ".json": "application/json",
    ".nt": "text/plain; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".jsonl": "application/x-ndjson",
    ".log": "text/plain; charset=utf-8",
    ".rq": "text/plain; charset=utf-8",
}


def respond(status: int, ctype: str, body: str = "", body_base64: str | None = None) -> None:
    payload = {"status": status, "content_type": ctype, "headers": {}, "body": body}
    if body_base64 is not None:
        payload["body_base64"] = body_base64
    sys.stdout.write(json.dumps(payload))
    sys.stdout.flush()


def safe_path(rel: str) -> Path | None:
    rel = unquote(rel or "").lstrip("/")
    candidate = (ROOT / rel).resolve()
    if candidate != ROOT and ROOT not in candidate.parents:
        return None
    if candidate.is_dir():
        candidate = candidate / "index.html"
    return candidate


def main() -> int:
    try:
        request = json.loads(sys.stdin.read() or "{}")
    except Exception:
        respond(400, "text/plain; charset=utf-8", "bad tile request JSON\n")
        return 0
    path = request.get("path") or ""
    if path in ("", "/"):
        path = "index.html"
    target = safe_path(path)
    if target is None:
        respond(403, "text/plain; charset=utf-8", "forbidden path\n")
        return 0
    if not target.is_file():
        respond(404, "text/plain; charset=utf-8", f"not found: {path}\n")
        return 0
    ext = target.suffix.lower()
    ctype = TEXT_TYPES.get(ext) or mimetypes.guess_type(str(target))[0] or "application/octet-stream"
    data = target.read_bytes()
    if ext in TEXT_TYPES or ctype.startswith("text/") or ext == ".json":
        respond(200, ctype, data.decode("utf-8", "replace"))
    else:
        respond(200, ctype, body_base64=base64.b64encode(data).decode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
