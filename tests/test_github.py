"""GitHubBackend contra un servidor local que imita la API."""
import base64
import hashlib
import json
import re
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from satisfactosync.backend import GitHubBackend
from satisfactosync.errors import AuthError, NetworkError, NotFound, WriteConflict


class FakeGitHub(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, code, body=None, raw=None, headers=None):
        data = raw if raw is not None else json.dumps(body).encode() if body is not None else b""
        self.send_response(code)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def handle_any(self):
        s, u = self.server.state, urlparse(self.path)
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        auth = self.headers.get("Authorization")
        if u.path.startswith("/cdn/"):
            s["cdn_auth"].append(auth)
            return self.reply(200, raw=s["assets"][int(u.path[5:])]["data"])
        if s["fail"]:
            code, headers = s["fail"].pop(0)
            return self.reply(code, {"message": "fallo"}, headers=headers)
        if auth != "Bearer secreto":
            return self.reply(401, {"message": "Bad credentials"})
        p, m = u.path.removeprefix("/repos/o/r"), self.command
        if p == "":
            return self.reply(200, {})
        if p.startswith("/contents/"):
            with s["mutex"]:
                old = s["files"].get(p)
                if m == "GET":
                    return self.reply(200, {"content": base64.encodebytes(old).decode(),
                                            "sha": hashlib.sha1(old).hexdigest()}) if old else self.reply(404, {})
                b = json.loads(body)
                if old and "sha" not in b:
                    return self.reply(422, {"message": "\"sha\" wasn't supplied."})
                if old and b["sha"] != hashlib.sha1(old).hexdigest():
                    return self.reply(409, {"message": "does not match"})
                s["files"][p] = base64.b64decode(b["content"])
                return self.reply(200, {})
        port = self.server.server_port
        rel = {"id": 1, "upload_url": f"http://127.0.0.1:{port}/repos/o/r/upload{{?name,label}}"}
        if p == "/releases/tags/saves":
            return self.reply(200, rel) if s["release"] else self.reply(404, {})
        if p == "/releases":
            s["release"] = True
            return self.reply(201, rel)
        pub = lambda a: {k: a[k] for k in ("id", "name", "size", "state")}
        if p == "/releases/1/assets":
            q = parse_qs(u.query)
            n, page = int(q["per_page"][0]), int(q["page"][0])
            return self.reply(200, [pub(a) for a in s["assets"].values()][(page - 1) * n:page * n])
        if p == "/upload":
            i = max(s["assets"], default=0) + 1
            s["assets"][i] = {"id": i, "name": parse_qs(u.query)["name"][0], "data": body,
                              "size": len(body), "state": "uploaded"}
            return self.reply(201, pub(s["assets"][i]))
        i = int(re.fullmatch(r"/releases/assets/(\d+)", p)[1])
        if m == "DELETE":
            del s["assets"][i]
            return self.reply(204)
        return self.reply(302, headers={"Location": f"http://localhost:{port}/cdn/{i}"})

    do_GET = do_PUT = do_POST = do_DELETE = handle_any


class GitHubTest(unittest.TestCase):
    def setUp(self):
        self.srv = ThreadingHTTPServer(("", 0), FakeGitHub)
        self.s = self.srv.state = {"files": {}, "assets": {}, "release": False, "fail": [],
                                   "cdn_auth": [], "mutex": threading.Lock()}
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.url = f"http://127.0.0.1:{self.srv.server_port}"
        self.b = GitHubBackend("o/r", "secreto", self.url, timeout=10)
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)

    def test_documents(self):
        with self.assertRaises(NotFound):
            self.b.get_json("worlds/a.json")
        self.b.put_json("worlds/a.json", {"n": "ñ"}, None)
        with self.assertRaises(WriteConflict):
            self.b.put_json("worlds/a.json", {}, None)
        d = self.b.get_json("worlds/a.json")
        self.assertEqual(d.data, {"n": "ñ"})
        self.assertGreater(d.server_time, 1e9)
        self.b.put_json("worlds/a.json", {"n": 2}, d.token)
        with self.assertRaises(WriteConflict):
            self.b.put_json("worlds/a.json", {"n": 3}, d.token)

    def test_blobs(self):
        src, dst = self.dir / "a", self.dir / "b"
        src.write_bytes(b"datos" * 500_000)
        for i in range(1, 121):  # obliga a paginar
            self.s["assets"][i] = {"id": i, "name": f"x{i}", "data": b"", "size": 0, "state": "uploaded"}
        self.b.put_blob("m.sav", src)
        self.b.put_blob("m.sav", src)
        self.assertEqual(len(self.s["assets"]), 121)
        self.b.get_blob("m.sav", dst)
        self.assertEqual(dst.read_bytes(), src.read_bytes())
        self.assertEqual(self.s["cdn_auth"], [None], "el token no debe salir de GitHub")
        self.b.delete_blob("m.sav")
        self.b.delete_blob("m.sav")
        with self.assertRaises(NotFound):
            self.b.get_blob("m.sav", dst)

    def test_half_upload_is_replaced(self):
        src = self.dir / "a"
        src.write_bytes(b"completo")
        self.s["assets"][1] = {"id": 1, "name": "m.sav", "data": b"", "size": 0, "state": "starter"}
        self.b.put_blob("m.sav", src)
        self.assertEqual([a["data"] for a in self.s["assets"].values()], [b"completo"])

    def test_errors(self):
        for code, headers, kind in ((502, {}, NetworkError), (429, {}, NetworkError),
                                    (403, {"X-RateLimit-Remaining": "0"}, NetworkError),
                                    (403, {}, AuthError)):
            self.s["fail"].append((code, headers))
            with self.assertRaises(kind):
                self.b.get_json("x")
        with self.assertRaises(AuthError) as e:
            GitHubBackend("o/r", "malo", self.url).get_json("x")
        self.assertNotIn("malo", str(e.exception))
        with self.assertRaises(NetworkError):
            GitHubBackend("o/r", "secreto", "http://127.0.0.1:1", timeout=2).get_json("x")


if __name__ == "__main__":
    unittest.main()
