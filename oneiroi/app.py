"""Local, single-operator workbench and HTTP endpoint for same-machine MCP tools."""
import argparse
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import sys
import webbrowser
from urllib.request import urlopen

import agents
from board import required, check
from projects import Projects, inspect_repo, validate
from roster import HOME, ROLES

ROOT = Path(__file__).resolve().parent
ASSETS = {"/guide": ("guide.html","text/html"), "/": ("index.html", "text/html"), "/style.css": ("style.css", "text/css"),
          "/ui.js": ("ui.js", "application/javascript"), "/mark.svg": ("mark.svg", "image/svg+xml")}


def credential(home):
    if os.environ.get("ONEIROI_TOKEN"):
        return os.environ["ONEIROI_TOKEN"]
    path = home / "token"
    if not path.exists():
        with path.open("x") as out:
            path.chmod(0o600)
            out.write(secrets.token_urlsafe(32))
    value = path.read_text().strip()
    if not value:
        raise ValueError("token 文件为空")
    return value


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, value, status=200, mime="application/json"):
        content = value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        embedded = self.path == "/native"
        self.send_header("Cross-Origin-Resource-Policy", "cross-origin" if embedded else "same-origin")
        parents = "file: http://localhost:* http://127.0.0.1:*" if embedded else "'none'"
        if self.path == "/guide":
            self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'self' file: http://localhost:* http://127.0.0.1:*")
        else:
            self.send_header("Content-Security-Policy", f"default-src 'self'; style-src 'self'; object-src 'none'; frame-ancestors {parents}; base-uri 'none'; form-action 'self'")
        self.end_headers()
        self.wfile.write(content)

    def allowed(self, auth=True):
        host = f"127.0.0.1:{self.server.server_port}"
        origin = self.headers.get("Origin")
        if self.path == "/native" and not auth and self.headers.get("Host") == host:
            return True
        if (self.headers.get("Host") != host or (origin and origin != "http://" + host)
                or self.headers.get("Sec-Fetch-Site") == "cross-site" and self.path != "/"):
            return False
        if not auth:
            return True
        header = self.headers.get("Authorization", "")
        return hmac.compare_digest(header.encode(), ("Bearer " + self.server.token).encode())

    def do_GET(self):
        if not self.allowed(self.path not in ASSETS and self.path not in ("/health", "/native")):
            return self.send({"error":"本机授权失败"}, 403)
        if self.path == "/health":
            return self.send({"app":"oneiroi"})
        if self.path in ASSETS or self.path == "/native":
            name, mime = ASSETS.get(self.path, ASSETS["/"])
            raw = (ROOT / "web" / name).read_bytes()
            if self.path in ("/","/native"):
                import html
                raw = raw.replace(b'__TEAM_TOKEN__', html.escape(self.server.token).encode())
            return self.send(raw, mime=mime)
        if self.path == "/api/state":
            try:
                pid = self.headers.get("X-Oneiroi-Project","demo")
                registry = self.server.projects
                with registry.lock:
                    topics = registry.board(pid).read()
                    project = registry.load(pid)
                    return self.send(dict(topics=topics, roles=dict(ROLES), modes=agents.available(),
                            project=project, projects=registry.listing(), directory=str(registry.root/pid),
                            python=sys.executable, adapter=str(ROOT / "team_mcp.py")))
            except ValueError as exc:
                return self.send({"error":str(exc)},400)
        return self.send({"error":"未找到"},404)

    def do_POST(self):
        if not self.allowed():
            return self.send({"error":"本机授权失败，请刷新页面"}, 403)
        if self.path != "/api/action":
            return self.send({"error":"未找到"}, 404)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 200000 or self.headers.get_content_type() != "application/json":
                raise ValueError("请提交 200 KB 内的 JSON 对象")
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise ValueError("请求须为 JSON 对象")
            registry = self.server.projects
            pid = self.headers.get("X-Oneiroi-Project","demo")
            op = data.get("action")
            if op in ("project_create","staff","project_update"):
                check(data.get("actor")=="human","由项目拥有者执行")
                if op == "staff":
                    _, dirs = inspect_repo(data.get("repo",""))
                    mode = data.get("mode")
                    check(mode in agents.MODES, "未知模型")
                    plan = agents.staff(mode, required(data,"title",120)+"\n"+required(data,"brief"), dirs)
                    validate(plan["members"])
                    return self.send(dict(ok=True, plan=plan))
                project = registry.create(data) if op=="project_create" else registry.update(pid,data.get("members"))
                return self.send(dict(ok=True,id=project["id"]))
            with registry.lock:
                service = registry.service(pid)
                perform = service.start if op == "meeting" else service.board.act
                result = perform(data)
            self.send(dict(ok=True, id=result))
        except (ValueError, RecursionError, TypeError, agents.AgentError) as exc:
            self.send({"error":str(exc)[:240]}, 400)


def create_server(home=HOME, port=19827, demo=False):
    home = Path(home)
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.token = credential(home)
    server.projects = Projects(home,demo=demo)
    server.meetings = server.projects.service("demo")
    server.board = server.meetings.board
    return server


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=19827)
    p.add_argument("--empty", action="store_true", help="不加载可交互的示例团队")
    p.add_argument("--open", action="store_true", help="打开系统默认浏览器")
    p.add_argument("--native", action="store_true")
    args = p.parse_args()
    os.umask(0o077)
    url = f"http://127.0.0.1:{args.port}"
    try:
        server = create_server(HOME, args.port, not args.empty)
    except OSError:
        if args.open or args.native:
            with urlopen(url + "/health", timeout=2) as r:
                if json.load(r) == {"app":"oneiroi"}:
                    if args.open:
                        webbrowser.open(url)
                    return
        raise
    print(f"Oneiroi  {url}    数据保存在 {HOME}    Ctrl+C 停止服务", flush=True)
    if args.open:
        webbrowser.open(url)
    with server:
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
