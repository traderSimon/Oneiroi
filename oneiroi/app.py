"""Local, single-operator workbench and HTTP endpoint for same-machine MCP tools."""
import argparse
import errno
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import re
from pathlib import Path
import secrets
import signal
import sqlite3
import sys
import webbrowser
from urllib.request import urlopen

import agents
import branches
import branch_cli
import profiles
import code_search
import deliverables
import knowledge
import retrospective
from board import required, check, find, active_task, latest_attempt, verification_record, same_version
from projects import Projects, inspect_repo, inspect_repositories, paths_for, organize
from roster import HOME, ROLES
from staffing import Staffing
from remote_git import Imports


def annotate_tests(topic):
    """Use the same evidence rules for legacy receipts in the UI and for PM verification."""
    for version in [topic, *topic["archive"]]:
        for task in version["tasks"]:
            for attempt in task.get("attempts", []):
                for row in (attempt.get("git") or {}).get("checks", []):
                    row["testRun"] = branch_cli.functional_test(row)


def idea_title(goal, title=None):
    if isinstance(title, str) and title.strip():
        return title.strip()[:100]
    first = re.split(r"[。！？!?]|(?<=\.)\s", goal.strip().splitlines()[0], maxsplit=1)[0].strip()
    line = first or goal.strip().splitlines()[0]
    return line if len(line) <= 42 else line[:41].rstrip() + "…"


ROOT = Path(__file__).resolve().parent
ASSETS = {"/guide": ("guide.html","text/html"), "/": ("index.html", "text/html"), "/style.css": ("style.css", "text/css"),
          "/library.js": ("library.js", "application/javascript"), "/library.css": ("library.css", "text/css"),
          "/talk.js": ("talk.js","application/javascript"), "/talk.css": ("talk.css", "text/css"),
          "/desk.js": ("desk.js", "application/javascript"), "/desk.css": ("desk.css", "text/css"),
          "/branches.js": ("branches.js", "application/javascript"),
          "/drive.js": ("drive.js", "application/javascript"), "/drive.css": ("drive.css","text/css"),
          "/choices.js": ("choices.js", "application/javascript"), "/choices.css": ("choices.css","text/css"),
          "/repos.js": ("repos.js", "application/javascript"), "/staff.js": ("staff.js", "application/javascript"), "/theme.css": ("theme.css", "text/css"),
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
        self.send_header("X-Oneiroi-Version", "0.7.0")
        self.send_header("X-Content-Type-Options", "nosniff")
        embedded = self.path == "/native"
        self.send_header("Cross-Origin-Resource-Policy", "cross-origin" if embedded else "same-origin")
        parents = "file: http://localhost:* http://127.0.0.1:*" if embedded else "'none'"
        if self.path == "/guide":
            self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'self' file: http://localhost:* http://127.0.0.1:*")
        else:
            self.send_header("Content-Security-Policy", f"default-src 'self'; style-src 'self'; object-src 'none'; frame-ancestors {parents}; base-uri 'none'; form-action 'self'")
        self.end_headers()
        try:
            self.wfile.write(content)
        except (BrokenPipeError, ConnectionResetError):
            pass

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
        self.member = self.headers.get("X-Oneiroi-Actor")
        if self.member is None:
            return hmac.compare_digest(header.encode(), ("Bearer " + self.server.token).encode())
        pid = self.headers.get("X-Oneiroi-Project", "")
        if self.path not in ("/api/action", "/api/state"):
            return False
        try:
            registry = self.server.projects
            with registry.lock:
                project = registry.load(pid)
                if not any(m["id"] == self.member for m in project["members"]):
                    return False
                file = registry.root / pid / "people" / self.member / "mcp.token"
                return hmac.compare_digest(header.encode(), ("Bearer " + file.read_text().strip()).encode())
        except (ValueError, OSError):
            return False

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
                intakes = self.server.staffing.listing() if not self.member else []
                with registry.lock:
                    service = registry.service(pid)
                    topics = service.board.read(metadata_only=True, preview_reports=not self.member)
                    project = registry.load(pid)
                    entries = knowledge.records(project, topics)
                    if self.member:
                        check(self.member in ROLES, "该成员已离队")
                        from team_mcp import member_view
                        return self.send(dict(topics=[member_view(t, self.member) for t in topics], knowledge=entries))
                    for topic in topics:
                        annotate_tests(topic)
                        if topic.get("progress") and not topic["job"] and not topic.get("sample"):
                            topic["retrospective"] = retrospective.summarize(dict(topic, project=pid))
                    peer = self.headers.get("X-Oneiroi-Peer")
                    thread = dict(peer=peer, **service.inbox.items(peer=peer, limit=40)) if peer in ROLES else None
                    return self.send(dict(topics=topics, knowledge=entries, roles=dict(ROLES), modes=agents.available(),
                            catalog=profiles.catalog(), mail=service.inbox.items(), thread=thread, schedule=service.schedule(),
                            project=project, intakes=intakes, home=str(registry.home), projects=registry.listing(), directory=str(registry.root/pid),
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
            if self.member:
                allowed = ["project_code_search", "message", "review", "complete", "draft", "pause",
                           "inbox_send", "inbox_read", "meeting_request", "task_claim", "task_start", "artifact_read"]
                if self.member == "pm":
                    allowed.extend(["open", "revise", "publish", "team_state", "team_adjust"])
                if op not in allowed or self.member != data.get("actor"):
                    return self.send({"error":"该操作不属于当前成员"}, 403)
            elif data.get("actor") != "human":
                return self.send({"error":"成员操作须使用本人凭据，工作台以所有者身份记录"}, 403)
            if op == "inbox_stream":
                check(not self.member and data.get("actor") == "human", "仅项目所有者可读取即时回复")
                since = data.get("since", -1)
                check(type(since) is int and -1 <= since < 2**53, "无效的回复位置")
                with registry.lock:
                    service = registry.service(pid)
                    registry.load(pid)
                    peer = required(data, "peer", 31)
                    check(peer in ROLES, "该成员已离队")
                    live = service.inbox.stream(required(data, "id", 32), peer)
                # Never hold a project lock while waiting for a token or a cancellation.
                return self.send(live.read(since) if live else dict(done=True))
            if op in ("inbox_read", "inbox_send", "inbox_stop", "meeting_request", "drive", "idea",
                      "task_claim", "task_start", "artifact_read"):
                with registry.lock:
                    service = registry.service(pid)
                    p = registry.load(pid)
                    actor = self.member or "human"
                    check(actor == data.get("actor") and (not self.member or actor in ROLES), "请确认团队身份")
                    if op == "artifact_read":
                        topic = find(service.board.read(), data.get("id"))
                        result = deliverables.read(topic, data, operator=not self.member)
                    elif op == "inbox_read":
                        result = service.inbox.items(actor, data.get("before", 0), 12 if self.member else 60,
                                                     peer=data.get("peer", ""))
                    elif op == "inbox_send":
                        result = dict(id=service.inbox.send(data))
                    elif op == "inbox_stop":
                        service.inbox.stop(required(data, "id", 32))
                        result = {}
                    elif op in ("task_claim", "task_start"):
                        check(self.member, "仅成员执行端可接手或回报开工")
                        result = service.board.claim(data) if op == "task_claim" else service.board.start_task(data)
                    elif op == "meeting_request":
                        check(self.member, "仅接入本项目的成员可以发起")
                        result = dict(id=registry.begin(pid, data.get("id"), data.get("version"), actor,
                                                       required(data, "reason", 1600), invited=data.get("invite"), member=True))
                    else:
                        check(p["teamVersion"] == data.get("teamVersion"), "团队设置已更新，请刷新重试")
                        check(p["autonomy"].get("autopilot"), "请先授权 PM 自主推进")
                        if op == "idea":
                            goal = required(data, "goal")
                            if data.get("continueFrom") is not None:
                                check(p["autonomy"].get("branches"), "继续迭代需要当前团队的 Git 分支开发权限")
                            key = service.board.act(dict(actor="human", action="idea",
                                title=idea_title(goal, data.get("title")),
                                goal=goal, depends=data.get("depends", []), continueFrom=data.get("continueFrom")))
                            registry.begin(pid, key, 1, "pm", "接到新想法，按需组织并交付", kickoff=True)
                        else:
                            key = registry.begin(pid, data.get("id"), data.get("version"), actor,
                                "结合目前已知的需求、讨论和异议推进工作", answer=data.get("answer", ""))
                        result = dict(id=key)
                    if op in ("meeting_request", "drive", "idea"):
                        waiting = service.schedule()["waiting"]
                        result["queuePosition"] = waiting.index(result["id"]) + 1 if result["id"] in waiting else 0
                return self.send(dict(ok=True, **result))
            if op in ("git_info", "git_diff"):
                check(not self.member and data.get("actor") == "human", "只有负责人能在工作台查看本地仓库")
                with registry.lock:
                    p = registry.load(pid)
                    if op == "git_diff":
                        topics = registry.board(pid).read(metadata_only=True)
                try:
                    if op == "git_info":
                        return self.send(dict(repositories=branches.info(p)))
                    return self.send(branches.diff(p, topics, data))
                except OSError:
                    raise ValueError("无法读取本机仓库，请核对路径和权限") from None
            if op == "models_refresh":
                check(data.get("actor") == "human", "请在工作台刷新模型列表")
                return self.send(dict(ok=True, catalog=profiles.refresh()))
            if op == "project_profiles":
                check(data.get("actor") == "human", "只有负责人可以设置权限和锁定配置")
                project = registry.revise_settings(pid, data)
                return self.send(dict(ok=True, version=project["teamVersion"]))
            if op in ("member_context", "member_briefing"):
                check(not self.member and data.get("actor") == "human", "仅项目负责人可查看或设置成员记忆")
                if op == "member_context":
                    return self.send(registry.member_context(pid, data))
                return self.send(registry.member_briefing(pid, data))
            if op == "verification_preview":
                check(not self.member and data.get("actor") == "human", "仅项目负责人可导入复测回执")
                with registry.lock:
                    board = registry.board(pid)
                    topic = find(board.read(metadata_only=True), data.get("id"))
                    check(not topic["job"] and same_version(topic, data), "任务已变化，请重新打开")
                    task = active_task(pid, topic, data)
                    attempt = latest_attempt(task, data)
                    proof = verification_record(pid, topic, task, attempt, data.get("report"))
                return self.send(proof)
            if op in ("team_state", "team_adjust"):
                check(self.member == "pm", "仅本团队 PM 的身份可以调配")
                if op == "team_state":
                    return self.send(registry.staff_state(pid))
                return self.send(registry.pm_adjust(pid, data))
            if op == "backtest_sample":
                from demo import backtest
                return self.send(dict(ok=True, **backtest(registry.home)))
            if op == "inspect_local":
                check(data.get("actor")=="human", "仅项目负责人可添加本机仓库")
                repo, dirs = inspect_repo(required(data, "repo", 4096))
                try:
                    ref = branches.reference(repo)
                except ValueError:
                    ref = {}
                return self.send(dict(ok=True, repo=repo, directories=dirs, **ref))
            if op == "import_git":
                return self.send(dict(ok=True, repository=self.server.imports.dispatch(data)))
            if op == "project_repos":
                check(data.get("actor") == "human", "仅项目负责人可配置仓库")
                project = registry.repositories(pid, data)
                return self.send(dict(ok=True, repositories=project["repositories"]))
            if op == "project_code_search":
                with registry.lock:
                    project = registry.load(pid)
                    check(self.member and self.member in ROLES and project.get("allowCodeSearch"),
                          "团队尚未开通 MCP 代码检索")
                    repos = project["repositories"]
                return self.send(code_search.across(repos, data))
            if op == "code_search":
                check(data.get("actor")=="human", "仅项目负责人可选取代码")
                return self.send(code_search.across(inspect_repositories(paths_for(data)), data))
            if op == "staffing":
                return self.send(dict(ok=True, job=self.server.staffing.dispatch(data)))
            if op in ("project_create","staff","project_update"):
                check(data.get("actor")=="human","由项目拥有者执行")
                if op == "staff":
                    _, dirs = inspect_repo(data.get("repo",""))
                    mode = data.get("mode")
                    check(mode in agents.MODES, "未知模型")
                    plan = agents.staff(mode, required(data,"title",120)+"\n"+required(data,"brief"), dirs)
                    plan = organize(plan)
                    return self.send(dict(ok=True, plan=plan))
                project = registry.create(organize(data)) if op=="project_create" else registry.update(pid,data.get("members"),data.get("teamVersion"),data.get("profiles"))
                return self.send(dict(ok=True,id=project["id"]))
            with registry.lock:
                service = registry.service(pid)
                if op == "meeting":
                    result = service.start(data)
                elif op == "meeting_stop":
                    result = service.stop(data)
                elif op == "complete" and data.get("resume") is True:
                    check(not self.member and data.get("actor") == "human", "仅负责人可授权继续")
                    project = registry.load(pid)
                    check(project["teamVersion"] == data.get("teamVersion") and project["autonomy"]["autopilot"],
                          "团队配置或权限已变化，请重新核对")
                    result = service.board.act(data)
                    topic = find(service.board.read(metadata_only=True), result)
                    if any(not x["done"] and all(topic["tasks"][n - 1]["done"] for n in x.get("after", []))
                           and (x.get("attempts") or [{}])[-1].get("state") != "claimed" for x in topic["tasks"]):
                        registry.begin(pid, result, topic["version"], "human", "已补充交付证据，沿原分工继续", kickoff=True)
                else:
                    result = service.board.act(data)
                    if op in ("pause", "revise"):
                        service.prune()
            self.send(dict(ok=True, id=result))
        except (ValueError, RecursionError, TypeError, agents.AgentError) as exc:
            self.send({"error":str(exc)[:240]}, 400)


class HomeBusy(RuntimeError):
    pass


class TeamServer(ThreadingHTTPServer):
    # A second port must not run startup recovery over another instance's live jobs.
    # SQLite releases this separate, empty database lock even after a crash.
    lease = None

    def claim(self, home):
        self.lease = sqlite3.connect(home / "service.sqlite3", timeout=0, check_same_thread=False)
        try:
            self.lease.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc).lower():
                raise
            raise HomeBusy("团队数据目录正在使用。请回到已打开的 Oneiroi，或为另一个实例指定独立的 ONEIROI_HOME。") from None

    def server_close(self):
        try:
            super().server_close()
        finally:
            if self.lease is not None:
                self.lease.close()
                self.lease = None


def create_server(home=HOME, port=19827, demo=False):
    home = Path(home)
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    server = TeamServer(("127.0.0.1", port), Handler)
    try:
        server.claim(home)
        server.token = credential(home)
        server.projects = Projects(home, demo=demo)
        server.staffing = Staffing(server.projects)
        server.imports = Imports(home)
        server.meetings = server.projects.service("demo")
        server.board = server.meetings.board
        return server
    except BaseException:
        server.server_close()
        raise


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
    except HomeBusy as exc:
        print(exc, file=sys.stderr)
        raise SystemExit(75) from None
    except OSError as exc:
        if exc.errno == errno.EADDRINUSE and (args.open or args.native):
            with urlopen(url + "/health", timeout=2) as r:
                if json.load(r) == {"app":"oneiroi"}:
                    if args.open:
                        webbrowser.open(url)
                    return
        raise
    print(f"Oneiroi  {url}    数据保存在 {HOME}    Ctrl+C 停止服务", flush=True)
    if args.open:
        webbrowser.open(url)
    def stop(*_args):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    with server:
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            with server.projects.lock:
                for service in server.projects.services.values():
                    service.closing = True
            server.staffing.close()
            server.imports.close()
            for service in list(server.projects.services.values()):
                service.close()


if __name__ == "__main__":
    main()
