# Package feed: a local stand-in for Azure Artifacts, with the same addresses, sign-in and rules.
# Published versions cannot be replaced, and each token allows only what it was given.

import base64
import hashlib
import html
import json
import re
import secrets
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PERMISSIONS = {"read", "publish"}
FILE = re.compile(
    r"([A-Za-z0-9_.]+)-[A-Za-z0-9_.!+]+(-[A-Za-z0-9_.]+){3}\.whl|([A-Za-z0-9_.-]+)-[^-/\\]+\.tar\.gz"
)
LIMIT = 100 * 1024 * 1024


# Packages and hashed tokens on disk, served over HTTP while serve() is active.
class Feed:
    def __init__(self, root):
        self.root = Path(root)
        self.packages, self.tokens_file = self.root / "packages", self.root / "tokens.json"
        self.packages.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()

    def grant(self, identity, permissions):
        if unknown := set(permissions) - PERMISSIONS:
            raise ValueError(f"Unknown permissions: {', '.join(sorted(unknown))}")
        token = secrets.token_urlsafe(32)
        self.revoke(identity)  # an identity has one token, so a new one replaces the old
        tokens = self._tokens()
        tokens[_hash(token)] = {
            "identity": identity,
            "permissions": sorted(permissions),
        }  # never the token itself
        self.tokens_file.write_text(json.dumps(tokens, indent=2), encoding="utf-8")
        return token

    def revoke(self, identity):
        tokens = {k: v for k, v in self._tokens().items() if v["identity"] != identity}
        self.tokens_file.write_text(json.dumps(tokens, indent=2), encoding="utf-8")

    def permissions(self, token):
        return self._tokens().get(_hash(token), {}).get("permissions")

    def add(self, filename, content):
        match = FILE.fullmatch(filename)
        if not match:
            return 400, "Not a wheel or sdist name"
        folder = self.packages / _normal(match[1] or match[3])
        with self.lock:
            if (folder / filename).exists():
                return 409, "This version is already published and cannot be replaced"
            folder.mkdir(exist_ok=True)
            (folder / filename).write_bytes(content)
        return 200, "Published"

    def _tokens(self):
        return json.loads(self.tokens_file.read_text(encoding="utf-8")) if self.tokens_file.exists() else {}

    @contextmanager
    def serve(self, port=0):
        server = ThreadingHTTPServer(("127.0.0.1", port), _handler(self))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/pypi"
        finally:
            server.shutdown()
            server.server_close()


def _hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def _normal(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def _form(content_type, body):
    boundary = re.search(r'boundary="?([^";]+)', content_type or "")
    fields = {}
    if boundary:
        for part in body.split(b"--" + boundary[1].encode())[1:-1]:
            head, _, value = part.partition(b"\r\n\r\n")
            names = dict(re.findall(r'(\bname|filename)="([^"]*)"', head.decode("utf-8", "replace")))
            fields[names.get("name")] = (names.get("filename"), value[:-2])
    return fields


# The HTTP side: a package index to install from, and an upload address to publish to.
def _handler(feed):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if not self._allowed("read"):
                return
            parts = self.path.split("?")[0].strip("/").split("/")
            if parts == ["pypi", "simple"]:
                names = sorted(folder.name for folder in feed.packages.iterdir())
                self._page(f'<a href="{name}/">{name}</a>' for name in names)
            elif len(parts) == 3 and parts[:2] == ["pypi", "simple"]:
                folder = self._folder(parts[2])
                if folder:
                    self._page(self._link(file) for file in sorted(folder.iterdir()))
            elif len(parts) == 4 and parts[:2] == ["pypi", "files"]:
                folder = self._folder(parts[2])
                if folder:
                    found = next((file for file in folder.iterdir() if file.name == parts[3]), None)
                    self._send(200, found.read_bytes(), "application/octet-stream") if found else self._send(
                        404
                    )
            else:
                self._send(404)

        do_HEAD = do_GET

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            if not 0 < length <= LIMIT:
                self.close_connection = True
                return self._send(411 if not length else 413)
            body = self.rfile.read(length)
            if not self._allowed("publish"):
                return
            if self.path.strip("/") != "pypi/upload":
                return self._send(404)
            form = _form(self.headers.get("Content-Type"), body)
            filename, content = form.get("content", (None, b""))
            digest = form.get("sha256_digest", (None, b""))[1].decode("ascii", "replace")
            if not filename or digest != hashlib.sha256(content).hexdigest():
                return self._send(400, b"The file is missing or damaged")
            status, message = feed.add(filename, content)
            self._send(status, message.encode())

        def _allowed(self, needed):
            kind, _, value = (self.headers.get("Authorization") or "").partition(" ")
            try:
                token = base64.b64decode(value).decode().partition(":")[2] if kind == "Basic" else value
            except ValueError:
                token = ""
            permissions = feed.permissions(token)
            if permissions is None:
                self._send(401, b"Sign in with a feed token")
            elif needed not in permissions:
                self._send(403, f"This token may not {needed}".encode())
            return needed in (permissions or [])

        def _folder(self, name):
            # Matched against real folder names, so the address cannot reach other files.
            found = next((f for f in feed.packages.iterdir() if f.name == _normal(name)), None)
            if not found:
                self._send(404)
            return found

        def _link(self, file):
            digest = hashlib.sha256(file.read_bytes()).hexdigest()
            name = html.escape(file.name)
            return f'<a href="/pypi/files/{file.parent.name}/{name}#sha256={digest}">{name}</a>'

        def _page(self, links):
            self._send(200, ("<!DOCTYPE html>\n" + "<br>\n".join(links)).encode(), "text/html")

        def _send(self, status, body=b"", kind="text/plain"):
            self.send_response(status)
            if status == 401:
                self.send_header("WWW-Authenticate", 'Basic realm="feed"')
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def log_message(self, *_):
            pass

    return Handler
