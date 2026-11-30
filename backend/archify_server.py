"""Archify 后端：上传源码压缩包，返回模块依赖图。

只用 Python 标准库（对应约束「技术栈：python」）：
- GET  /            前端页面（dist 目录）
- GET  /api/health  健康检查（不校验密码，给部署探活用）
- POST /api/analyze multipart 上传 zip/tar.gz，返回依赖图 JSON

鉴权用 HTTP Basic，账号密码来自环境变量或同目录 .env，
对应约束「在线可访问（设置账号密码访问）」。
"""

from __future__ import annotations

import base64
import hmac
import json
import mimetypes
import os
import posixpath
import sys
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import analyzer  # noqa: E402

BASE_PATH = "/archify"
MAX_BODY = analyzer.MAX_UPLOAD_BYTES + 2 * 1024 * 1024

# 只信任本机 / docker 网桥来的请求：这些请求若是网关（wkeeli-sso）放行的，
# 会带 X-Auth-User 头，就不用再弹一次 Basic 认证。
TRUSTED_PREFIXES = ("127.0.0.1", "::1", "172.17.", "172.18.", "10.")

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DIST = os.path.join(os.path.dirname(HERE), "frontend", "dist")


def load_env() -> dict[str, str]:
    """读同目录 / 上级目录的 .env，环境变量优先。"""
    env: dict[str, str] = {}
    for candidate in (os.path.join(HERE, ".env"), os.path.join(os.path.dirname(HERE), ".env")):
        if not os.path.isfile(candidate):
            continue
        with open(candidate, encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                env.setdefault(key.strip(), value.strip().strip("'\""))
    env.update({k: v for k, v in os.environ.items() if k.startswith("ARCHIFY_")})
    return env


def _parse_multipart(body: bytes, content_type: str) -> tuple[bytes, str] | None:
    marker = "boundary="
    if marker not in content_type:
        return None
    boundary = content_type.split(marker, 1)[1].strip().strip('"')
    if not boundary:
        return None
    sep = b"--" + boundary.encode()
    for chunk in body.split(sep):
        if b"\r\n\r\n" not in chunk:
            continue
        head, payload = chunk.split(b"\r\n\r\n", 1)
        if b"filename=" not in head:
            continue
        payload = payload.rstrip(b"\r\n-")
        filename = ""
        for part in head.decode("utf-8", "replace").split(";"):
            part = part.strip()
            if part.startswith("filename="):
                filename = part[len("filename="):].strip('"')
        return payload, filename
    return None


class ArchifyHandler(BaseHTTPRequestHandler):
    server_version = "Archify/0.1"
    sys_version = ""

    # ------------------------------------------------------------ 工具

    @property
    def config(self) -> dict:
        return self.server.config  # type: ignore[attr-defined]

    def log_message(self, fmt: str, *args) -> None:  # 简单访问日志
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _route(self) -> str:
        path = unquote(urlsplit(self.path).path)
        if path == BASE_PATH:
            return "/"
        if path.startswith(BASE_PATH + "/"):
            path = path[len(BASE_PATH):]
        return path or "/"

    def _authorized(self) -> bool:
        user = self.config.get("user")
        password = self.config.get("password")
        if not user or not password:
            return True
        if self.headers.get("X-Auth-User") and self._trusted_client():
            return True  # 已由站点 SSO 登录
        header = self.headers.get("Authorization", "")
        if not header.startswith("Basic "):
            return False
        try:
            raw = base64.b64decode(header[6:]).decode("utf-8")
        except Exception:
            return False
        got_user, _, got_password = raw.partition(":")
        return hmac.compare_digest(got_user, user) and hmac.compare_digest(got_password, password)

    def _send(self, status: int, body: bytes, content_type: str, extra: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status: int, payload: dict) -> None:
        self._send(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def _trusted_client(self) -> bool:
        host = (self.client_address[0] or "").split("%")[0]
        return any(host == prefix or host.startswith(prefix) for prefix in TRUSTED_PREFIXES)

    def _deny(self) -> None:
        self._send(401, "需要登录".encode("utf-8"), "text/plain; charset=utf-8",
                   {"WWW-Authenticate": 'Basic realm="Archify", charset="UTF-8"'})

    # ------------------------------------------------------------ 路由

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        route = self._route()
        if route == "/api/health":
            self._json(200, {"ok": True})
            return
        if not self._authorized():
            self._deny()
            return
        if route.startswith("/api/"):
            self._json(404, {"ok": False, "error": "接口不存在"})
            return
        self._serve_static(route)

    def do_POST(self) -> None:
        route = self._route()
        if not self._authorized():
            self._deny()
            return
        if route != "/api/analyze":
            self._json(404, {"ok": False, "error": "接口不存在"})
            return

        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self._json(400, {"ok": False, "error": "Content-Length 不合法"})
            return
        if length <= 0:
            self._json(400, {"ok": False, "error": "请求体为空"})
            return
        if length > MAX_BODY:
            self._json(413, {"ok": False, "error": "压缩包超过 50 MB，先裁剪一下再上传"})
            return

        body = self.rfile.read(length)
        content_type = self.headers.get("Content-Type", "")
        filename = "upload.zip"
        blob = body
        if content_type.startswith("multipart/form-data"):
            parsed = _parse_multipart(body, content_type)
            if parsed is None:
                self._json(400, {"ok": False, "error": "没找到上传的文件字段"})
                return
            blob, filename = parsed
        elif content_type in ("application/zip", "application/gzip", "application/x-tar", "application/octet-stream"):
            filename = "upload" + (".tar.gz" if content_type == "application/gzip" else ".zip")
        else:
            self._json(415, {"ok": False, "error": "只接受 multipart 上传的 zip / tar.gz"})
            return

        try:
            result = analyzer.analyze(blob, filename)
        except analyzer.AnalyzeError as exc:
            self._json(422, {"ok": False, "error": str(exc)})
            return
        except Exception:
            traceback.print_exc()
            self._json(500, {"ok": False, "error": "分析失败，请换一个压缩包再试"})
            return

        self._json(200, {"ok": True, "graph": result})

    # ------------------------------------------------------------ 静态文件

    def _serve_static(self, route: str) -> None:
        dist = self.config["dist"]
        if not os.path.isdir(dist):
            self._json(500, {"ok": False, "error": "前端还没构建（frontend/dist 不存在）"})
            return
        target = posixpath.normpath(route).lstrip("/")
        full = os.path.join(dist, *target.split("/")) if target else os.path.join(dist, "index.html")
        if os.path.isdir(full):
            full = os.path.join(full, "index.html")
        if not os.path.isfile(full):
            full = os.path.join(dist, "index.html")
        if not os.path.isfile(full):
            self._json(404, {"ok": False, "error": "页面不存在"})
            return
        ctype, _ = mimetypes.guess_type(full)
        ctype = ctype or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        # 入口页不缓存，带 hash 的静态资源可以缓存
        cache = "no-store" if full.endswith("index.html") else "public, max-age=600"
        with open(full, "rb") as handle:
            self._send(200, handle.read(), ctype, {"Cache-Control": cache})


def main(argv: list[str]) -> int:
    host = "127.0.0.1"
    port = 8770
    dist = DEFAULT_DIST
    no_auth = False

    args = list(argv[1:])
    while args:
        arg = args.pop(0)
        if arg in ("--port", "-p") and args:
            port = int(args.pop(0))
        elif arg == "--host" and args:
            host = args.pop(0)
        elif arg in ("--dist", "-d") and args:
            dist = args.pop(0)
        elif arg == "--no-auth":
            no_auth = True
        elif arg in ("-h", "--help"):
            print(__doc__)
            return 0
        else:
            raise SystemExit(f"未知参数：{arg}")

    env = load_env()
    config = {
        "dist": os.path.abspath(dist),
        "user": "" if no_auth else env.get("ARCHIFY_USER", ""),
        "password": "" if no_auth else env.get("ARCHIFY_PASSWORD", ""),
    }
    if not config["user"] and not no_auth:
        sys.stderr.write("警告：没设置 ARCHIFY_USER / ARCHIFY_PASSWORD，页面将不需要登录。\n")

    server = ThreadingHTTPServer((host, port), ArchifyHandler)
    server.config = config  # type: ignore[attr-defined]
    server.daemon_threads = True
    print(f"archify 已启动: http://{host}:{port}{BASE_PATH}/  (dist={config['dist']})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
