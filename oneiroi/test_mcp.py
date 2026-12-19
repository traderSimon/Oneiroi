"""Exercise stdin/stdout and a local HTTP workbench without a running Bot or model."""
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app import Handler as WorkbenchHandler, create_server
from projects import Projects
from roster import ACTIVE
from team_mcp import DEFAULT_URL, LEGACY, MODERN, PREFIX, TeamError, Workbench, invoke


TOKEN = "test-only-local-token"
TARGET = {"id": "T1", "version": 2}
OPEN = {"title": "退款", "goal": "确定优惠如何分摊", "reviewers": ["arch", "qa"],
        "tasks": [{"title": "调整接口", "owner": "dev"}]}
PROJECT = "p-0123456789"


def project_fixture(home):
    folder = Path(home) / "projects" / PROJECT
    folder.mkdir(parents=True)
    data = {"id": PROJECT, "title": "编辑部", "brief": "准备周报", "repo": "", "directories": "",
            "created": "2026-12-19", "sample": False, "summary": "", "kickoff": "", "members": [
        {"id": "pm", "name": "总编", "role": "项目负责人", "scope": "统筹"},
        {"id": "writer", "name": "小余", "role": "撰稿人", "scope": "初稿"},
        {"id": "editor", "name": "小林", "role": "编辑", "scope": "校对"},
    ]}
    (folder / "project.json").write_text(json.dumps(data), encoding="utf-8")


def fixture():
    return {**TARGET, **OPEN, "owner": "pm", "status": "review", "summary": "按实付额分摊",
            "tasks": [{"id": "a", "title": "验算", "owner": "qa", "done": False, "version": 2},
                      {"id": "b", "title": "实现", "owner": "dev", "done": False, "version": 2}],
            "messages": [{"author": "dev", "to": "qa", "body": f"第{i}条", "at": i} for i in range(9)],
            "reviews": {"arch": {"version": 2, "verdict": "agree", "reason": "尚未公开的意见"}},
            "decisions": [{"version": 1, "conclusion": "历史口径", "revisit": "再次调整", "impact": "报表", "at": 1}],
            "drafts": [{"author": "arch", "body": "未确认的草稿", "source": "测试", "version": 2}]}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send_json(self, payload, status=200):
        raw = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(raw)))
        if status == 307:
            self.send_header("Location", "/redirect-not-allowed")
        self.end_headers()
        self.wfile.write(raw)

    def valid(self):
        self.server.paths.append(self.path)
        self.server.projects.append(self.headers.get("X-Oneiroi-Project"))
        if self.headers.get("Authorization") != "Bearer " + TOKEN:
            self.send_json({"error": TOKEN}, 401)
            return False
        return True

    def do_GET(self):
        if self.valid():
            self.send_json({"topics": self.server.topics, "config": TOKEN}, self.server.reply_code)

    def do_POST(self):
        if self.valid():
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.server.writes.append(data)
            if data["action"] != "open" and data["version"] != 2:
                self.send_json({"error": "版本冲突，请重新阅读。"}, 400)
            else:
                self.send_json({"ok": True, "id": data.get("id", "T2"), "private": TOKEN})


def call(name, **arguments):
    return ("tools/call", {"name": name, "arguments": arguments})


def output(msg):
    result = msg["result"]
    if result.get("isError"):
        raise AssertionError(result)
    return json.loads(result["content"][0]["text"])


class TestReceiptAccess(unittest.TestCase):
    def test_known_attempt_does_not_grant_permission_to_start(self):
        self.addCleanup(ACTIVE.reset, ACTIVE.set(None))
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        projects = Projects(home.name)
        board = projects.board("demo")
        key = board.act(dict(action="open", actor="pm", **OPEN))
        target = dict(id=key, version=1)
        for actor in OPEN["reviewers"]:
            board.act(dict(target, action="review", actor=actor, verdict="agree", reason="已核对"))
        board.act(dict(target, action="publish", actor="pm", conclusion="按实付", impact="账单", revisit="新增优惠"))

        # Keep both HTTP endpoints and the member authentication checks, without a listening socket.
        def connect(client):
            request = BytesIO()

            def response(mode):
                reply = BytesIO()
                stream = SimpleNamespace(makefile=lambda *args: BytesIO(request.getvalue()), sendall=reply.write)
                server = SimpleNamespace(server_port=client.port, token=TOKEN, projects=projects)
                WorkbenchHandler(stream, ("127.0.0.1", 0), server)
                return BytesIO(reply.getvalue())

            client.sock = SimpleNamespace(sendall=request.write, makefile=response, close=lambda: None)

        with patch("team_mcp.select_project", return_value=None):
            operator = Workbench("dev", DEFAULT_URL, TOKEN)
        with patch("team_mcp.HOME", Path(home.name)), patch("team_mcp.select_project", projects.load), \
                patch("http.client.HTTPConnection.connect", connect):
            dev = Workbench("dev", DEFAULT_URL, "member")
            qa = Workbench("qa", DEFAULT_URL, "member")
            claim = invoke(dev, "task_claim", dict(target, task="v1-1", executor="isolated"))
            receipt = dict(target, task="v1-1", attempt=claim["attempt"])
            request = dict(receipt, action="task_start", actor="dev")
            before = board.read()
            for caller, data in ((operator, request), (operator, dict(request, actor="human")),
                                 (qa, request), (dev, dict(request, project=PROJECT))):
                with self.assertRaises(TeamError):
                    caller._request(data)
                self.assertEqual(board.read(), before)
            started = invoke(dev, "task_start", receipt)
            self.assertEqual(invoke(dev, "task_start", receipt), started)
            latest = invoke(dev, "my_tasks", {})["items"][0]["tasks"][0]["latest"]
            self.assertEqual(latest["executionStartedAt"], started["executionStartedAt"])


class TestMCP(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.url = f"http://127.0.0.1:{cls.server.server_port}"
        thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        thread.start()
        cls.addClassCleanup(cls.server.server_close)
        cls.addClassCleanup(cls.server.shutdown)

    def setUp(self):
        self.addCleanup(ACTIVE.reset, ACTIVE.set(None))
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = home.name
        self.server.topics = [fixture()]
        self.server.paths = []
        self.server.projects = []
        self.server.writes = []
        self.server.reply_code = 200

    def exchange(self, *methods, role="qa", modern=False, home=None, token=TOKEN,
                 project=None, env_project=None):
        packets = []
        for i, (method, params) in enumerate(methods):
            if modern:
                params = {**params, "_meta": {PREFIX + "protocolVersion": MODERN,
                                              PREFIX + "clientCapabilities": {}}}
            req = {"jsonrpc": "2.0", "method": method, "params": params}
            if not method.startswith("notifications/"):
                req["id"] = i + 1
            packets.append(json.dumps(req))
        env = dict(os.environ, ONEIROI_URL=self.url, ONEIROI_TOKEN=token, ONEIROI_HOME=self.home)
        env.pop("ONEIROI_PROJECT", None)
        if env_project:
            env["ONEIROI_PROJECT"] = env_project
        if home is not None:
            del env["ONEIROI_TOKEN"]
            env["ONEIROI_HOME"] = home
        script = Path(__file__).with_name("team_mcp.py")
        command = [sys.executable, "-B", str(script), "--role", role]
        if project is not None:
            command.extend(("--project", project))
        process = subprocess.run(command,
                                 env=env, input="\n".join(packets) + "\n", capture_output=True,
                                 text=True, encoding="utf-8", check=True, timeout=10)
        self.assertNotIn(TOKEN, process.stdout + process.stderr)
        return [json.loads(line) for line in process.stdout.splitlines()]

    def test_discovery_and_token_file(self):
        with tempfile.TemporaryDirectory() as home:
            (Path(home) / "token").write_text(TOKEN + "\n", encoding="utf-8")
            handshake, listing, tasks = self.exchange(
                ("initialize", {"protocolVersion": LEGACY}), ("notifications/initialized", {}),
                ("tools/list", {}), call("my_tasks"), home=home)
        self.assertEqual(handshake["result"]["protocolVersion"], LEGACY)
        names = {t["name"] for t in listing["result"]["tools"]}
        self.assertEqual(names, {"my_tasks", "knowledge_search", "decision_history", "discussion_read",
                                 "message_send", "review_submit", "task_complete", "draft_submit", "change_request"})
        row = output(tasks)["items"][0]
        self.assertTrue(row["review_needed"])
        self.assertEqual([t["id"] for t in row["tasks"]], ["a"])
        self.assertEqual(self.server.paths, ["/api/state"])
        self.assertEqual(self.server.projects, ["demo"])
        discovery, listing = self.exchange(("server/discover", {}), ("tools/list", {}), role="pm", modern=True)
        self.assertIn(MODERN, discovery["result"]["supportedVersions"])
        for reply in (discovery["result"], listing["result"]):
            self.assertEqual(reply["resultType"], "complete")
            self.assertEqual(reply["ttlMs"], 0)
            self.assertEqual(reply["cacheScope"], "private")
            self.assertEqual(reply["_meta"][PREFIX + "serverInfo"]["name"], "oneiroi")
        self.assertNotIn("ttlMs", handshake["result"])
        self.assertEqual({t["name"] for t in listing["result"]["tools"]},
                         names | {"topic_open", "topic_revise", "decision_publish"})

    def test_project_headers_and_role_schemas(self):
        project_fixture(self.home)
        self.server.topics = []
        listing, tasks, sent, denied = self.exchange(
            ("tools/list", {}), call("my_tasks"),
            call("message_send", **TARGET, to="writer", body="确认稿件"),
            call("message_send", **TARGET, to="qa", body="未知成员"),
            role="pm", project=PROJECT, env_project="demo")
        schemas = {t["name"]: t["inputSchema"]["properties"] for t in listing["result"]["tools"]}
        self.assertEqual(set(schemas["message_send"]["to"]["enum"]), {"pm", "editor", "writer", "all"})
        self.assertEqual(set(schemas["topic_open"]["reviewers"]["items"]["enum"]), {"writer", "editor"})
        self.assertEqual(set(schemas["topic_revise"]["tasks"]["items"]["properties"]["owner"]["enum"]),
                         {"pm", "writer", "editor"})
        self.assertEqual(set(output(tasks)["roster"]), {"pm", "writer", "editor"})
        self.assertEqual(output(sent)["project"], PROJECT)
        self.assertTrue(denied["result"]["isError"])
        self.assertEqual(self.server.projects, [PROJECT, PROJECT])
        env_read, = self.exchange(call("my_tasks"), role="writer", env_project=PROJECT)
        self.assertEqual(output(env_read)["project"], PROJECT)
        self.assertEqual(output(env_read)["member"]["scope"], "初稿")
        self.assertEqual(output(env_read)["member"]["name"], "小余")
        with self.assertRaises(subprocess.CalledProcessError):
            self.exchange(call("my_tasks"), role="qa", project=PROJECT)
        with self.assertRaises(subprocess.CalledProcessError):
            self.exchange(call("my_tasks"), role="pm", project="../demo")
        self.assertEqual(self.server.projects, [PROJECT] * 3)

    def test_custom_role_receives_unassigned_message(self):
        (Path(self.home) / "roles.json").write_text('{"data":"数据分析"}', encoding="utf-8")
        topic = self.server.topics[0]
        topic["messages"].append({"to": "data", "author": "qa", "body": "确认报表", "at": "2026-12-19"})
        result = output(self.exchange(call("my_tasks"), role="data")[0])
        self.assertEqual(result["roster"]["data"], "数据分析")
        self.assertFalse(result["items"][0]["tasks"])
        self.assertEqual(result["items"][0]["last_message_at"], "2026-12-19")
        self.assertEqual(result["items"][0]["last_message_from"], "qa")

    def test_scoped_discussion_and_independent_reviews(self):
        for kind in ("change", "agree", "unaffected", "minutes"):
            self.server.topics[0]["messages"].append(
                {"kind": kind, "author": "arch", "body": "尚未公开的意见", "version": 2, "to": "all", "at": 12})
        self.server.topics.append({**fixture(), "id": "T2", "summary": "无关资料"})
        first, last = self.exchange(call("discussion_read", id="T1"), call("discussion_read", id="T1", offset=8))
        row = output(first)
        self.assertEqual(row["summary"], "按实付额分摊")
        self.assertTrue(row["reviews_hidden"])
        self.assertNotIn("无关资料", str(row))
        self.assertNotIn("尚未公开的意见", str(row))
        self.assertEqual(row["recent_messages"]["next_offset"], 8)
        self.assertEqual(output(last)["recent_messages"]["items"][0]["body"], "第0条")
        pm = output(self.exchange(call("discussion_read", id="T1"), role="pm")[0])
        self.assertEqual(pm["reviews"]["arch"]["verdict"], "agree")
        tasks = output(self.exchange(call("my_tasks", id="T1"))[0])
        self.assertEqual(tasks["items"][0]["last_message_from"], "dev")

    def test_ignore_unrelated_automatic_updates_but_keep_broadcast_chat(self):
        topic = self.server.topics[0]
        topic.update(owner="pm", reviewers=["arch"], tasks=[], sample=True, messages=[])
        for kind in ("plan", "event", "agree", "change", "unaffected", "minutes", "publish", "complete", "pause"):
            topic["messages"].append({"author": "arch", "to": "all", "body": "自动动态", "at": 1, "kind": kind})
        self.assertEqual(output(self.exchange(call("my_tasks"))[0])["items"], [])
        topic["messages"].append({"author": "dev", "to": "all", "body": "请关注", "at": 2, "kind": "message"})
        item, = output(self.exchange(call("my_tasks"))[0])["items"]
        self.assertEqual(item["last_message_at"], 2)
        self.assertTrue(item["sample"])

    def test_drafts_opt_in_independent_review_and_sample_labels(self):
        topic = self.server.topics[0]
        topic["sample"] = True
        for version in (1, 2):
            topic["drafts"].append({"author": "pm", "source": "demo 会议纪要", "version": version,
                                    "body": f"独立结论 v{version}"})
        plain, enabled, bad = self.exchange(
            call("knowledge_search", query="T1"), call("knowledge_search", query="T1", include_drafts=True),
            call("knowledge_search", include_drafts="false"))
        self.assertTrue(bad["result"]["isError"])
        self.assertTrue(output(plain)["items"][0]["sample"])
        self.assertNotIn("unverified_drafts", output(plain))
        drafts = output(enabled)["unverified_drafts"]["items"]
        self.assertTrue(all(row["sample"] for row in drafts))
        self.assertIn("独立结论 v1", str(drafts))
        self.assertIn("未确认的草稿", str(drafts))
        self.assertNotIn("独立结论 v2", str(output(enabled)))
        topic["reviews"]["qa"] = {"version": 2, "verdict": "agree", "reason": "已复核"}
        hit = output(self.exchange(call("knowledge_search", query="独立结论 v2", include_drafts=True))[0])
        self.assertEqual(hit["items"], [])
        self.assertEqual(hit["unverified_drafts"]["items"][0]["draft"]["body"], "独立结论 v2")
        topic.update(status="paused", pauseReason="累计金额异常")
        discussion, history = self.exchange(call("discussion_read", id="T1"), call("decision_history", id="T1"))
        self.assertEqual(output(discussion)["pauseReason"], "累计金额异常")
        self.assertTrue(output(discussion)["sample"])
        self.assertTrue(output(history)["sample"])

    def test_active_only_and_explicit_history(self):
        topic = self.server.topics[0]
        topic["status"] = "decided"
        topic["decisions"].append({"version": 2, "conclusion": "按分摊实付退款"})
        found, past = self.exchange(call("knowledge_search", query="按分摊实付"), call("decision_history", id="T1"))
        self.assertEqual(output(found)["items"][0]["current_decision"]["conclusion"], "按分摊实付退款")
        self.assertNotIn("未确认的草稿", str(output(found)))
        self.assertEqual([x["version"] for x in output(past)["history"]["items"]], [2, 1])
        topic["status"] = "paused"
        row = output(self.exchange(call("knowledge_search", query="T1"))[0])["items"][0]
        self.assertIsNone(row["current_decision"])
        self.assertEqual(row["status"], "paused")

    def test_writes_are_bound_to_role_and_version(self):
        actions = [call("message_send", **TARGET, to="dev", body="请确认边界"),
                   call("review_submit", **TARGET, verdict="change", reason="累计超额"),
                   call("task_complete", **TARGET, task="a", evidence="case-17"),
                   call("draft_submit", **TARGET, body="折扣分摊", source="case-17"),
                   call("change_request", **TARGET, reason="历史订单不适用此规则")]
        for response in self.exchange(*actions, modern=True):
            self.assertTrue(output(response)["ok"])
        self.assertEqual([d["action"] for d in self.server.writes], ["message", "review", "complete", "draft", "pause"])
        for req, (_, params) in zip(self.server.writes, actions, strict=True):
            self.assertEqual(req, {"action": req["action"], "actor": "qa", **params["arguments"]})
        opened = output(self.exchange(call("topic_open", **OPEN), role="pm")[0])
        self.assertEqual(opened["id"], "T2")
        self.assertEqual(self.server.writes[-1], {"actor": "pm", "action": "open", **OPEN})
        self.assertEqual(self.server.paths, ["/api/action"] * 6)

    def test_publish_only_after_all_reviewers(self):
        publish = call("decision_publish", **TARGET, conclusion="按实付分摊", impact="报表", revisit="优惠规则变化")
        self.assertIn("error", self.exchange(publish)[0])
        votes = self.server.topics[0]["reviews"]
        self.assertTrue(self.exchange(publish, role="pm")[0]["result"]["isError"])
        for version, arch_vote, qa_vote in ((1, "agree", "agree"), (2, "agree", "change"),
                                           (2, "unaffected", "unaffected")):
            votes["arch"]["verdict"] = arch_vote
            votes["qa"] = {"version": version, "verdict": qa_vote, "reason": "用例核对"}
            self.assertTrue(self.exchange(publish, role="pm")[0]["result"]["isError"])
        self.assertEqual(self.server.writes, [])
        votes["qa"]["verdict"] = "agree"
        self.assertTrue(output(self.exchange(publish, role="pm")[0])["ok"])
        self.assertEqual(self.server.writes, [{"actor": "pm", "action": "publish", **publish[1]["arguments"]}])

    def test_disallowed_actions_and_arguments(self):
        responses = self.exchange(
            call("topic_open", **OPEN), call("approve"), call("execute"), call("mode"),
            call("message_send", **TARGET, actor="pm", to="all", body="x"),
            call("message_send", **TARGET, action="open", to="all", body="x"),
            call("review_submit", id="T1", reason="x", verdict="agree"),
            call("review_submit", id="T1", version=True, reason="x", verdict="agree"))
        for item in responses[:4]:
            self.assertIn("error", item)
        for item in responses[4:]:
            self.assertTrue(item["result"]["isError"])
        nested = {**OPEN, "tasks": [{"owner": "dev", "title": "x", "action": "approve"}]}
        self.assertTrue(self.exchange(call("topic_open", **nested), role="pm")[0]["result"]["isError"])
        self.assertFalse(self.server.paths)

    def test_conflict_never_retries(self):
        row = self.exchange(call("review_submit", id="T1", version=1, verdict="agree", reason="通过"))[0]
        self.assertTrue(row["result"]["isError"])
        self.assertIn("版本冲突", row["result"]["content"][0]["text"])
        self.assertEqual(self.server.paths, ["/api/action"])
        self.assertEqual(self.server.writes[0]["version"], 1)

    def test_reject_redirect_and_auth_failure(self):
        self.server.reply_code = 307
        self.assertTrue(self.exchange(call("my_tasks"))[0]["result"]["isError"])
        self.assertTrue(self.exchange(call("my_tasks"), token="wrong")[0]["result"]["isError"])
        self.assertEqual(self.server.paths, ["/api/state", "/api/state"])

    def test_reject_nonlocal_routes(self):
        for address in ("http://localhost", "http://127.0.0.1@other", "https://127.0.0.1",
                        "http://127.0.0.1:65536", "http://127.0.0.1:0", "http://127.0.0.1/a",
                        "http://127.0.0.1.example", "http://127.0.0.1?redirect"):
            with self.subTest(address=address), self.assertRaises(TeamError):
                Workbench("qa", address, TOKEN)

    def start_workbench(self):
        # Temporary board, ephemeral port, real HTTP + SQLite + four MCP roles.
        with patch.dict(os.environ, {"ONEIROI_TOKEN": ""}):
            server = create_server(self.home, port=0, demo=False)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
        self.url = f"http://127.0.0.1:{server.server_port}"
        return server

    def test_projects_keep_identical_topic_ids_separate(self):
        server = self.start_workbench()
        pid = server.projects.create({"title": "编辑部", "brief": "准备周报", "repo": "", "members": [
            {"id": "writer", "name": "小余", "role": "撰稿人", "scope": "初稿"},
            {"id": "editor", "name": "小林", "role": "编辑", "scope": "校对"},
        ]})["id"]

        def run(project, role, name, **args):
            msg, = self.exchange(call(name, **args), role=role, home=self.home, project=project)
            result = output(msg)
            self.assertEqual(result["project"], project)
            return result

        demo = run("demo", "pm", "topic_open", **OPEN)
        real = run(pid, "pm", "topic_open", title="城市周报", goal="校对数字", reviewers=["editor"],
                   tasks=[{"title": "核对初稿", "owner": "writer"}])
        self.assertEqual(demo["id"], real["id"])
        key = real["id"]
        run(pid, "writer", "message_send", id=key, version=1, to="editor", body="核对采访录音")
        self.assertTrue(run(pid, "editor", "my_tasks")["items"][0]["review_needed"])
        self.assertIn("核对采访录音", str(run(pid, "editor", "discussion_read", id=key)))
        self.assertNotIn("采访", str(run("demo", "qa", "discussion_read", id=key)))
        self.assertFalse(run("demo", "qa", "knowledge_search", query="城市周报")["items"])
        self.assertFalse(run(pid, "pm", "knowledge_search", query="退款")["items"])

    def test_only_the_claiming_project_member_can_report_start_and_read_back_proof(self):
        server = self.start_workbench()
        other = server.projects.create(dict(title="另一个项目", brief="相同的职责和任务编号", members=[
            dict(id=k, name=k, role=k, scope=k) for k in ("dev", "qa")]))["id"]
        target = dict(id="T-001", version=1)
        task = dict(target, task="v1-1")
        attempts = {}
        for pid in ("demo", other):
            board = server.projects.board(pid)
            board.act(dict(action="open", actor="pm", title="退款", goal="验算", reviewers=["qa"],
                           tasks=[dict(title="编写样例", owner="dev")]))
            board.act(dict(target, action="review", actor="qa", verdict="agree", reason="可验算"))
            board.act(dict(target, action="publish", actor="pm", conclusion="按实付", impact="账单", revisit="新增折扣"))
            claimed, tasks = self.exchange(call("task_claim", **task, executor="isolated"), call("my_tasks"),
                                           role="dev", home=self.home, project=pid)
            attempts[pid] = output(claimed)["attempt"]
            latest = output(tasks)["items"][0]["tasks"][0]["latest"]
            self.assertEqual((latest["project"], latest["owner"], latest["state"]), (pid, "dev", "claimed"))
            self.assertEqual(latest["claimedAt"], latest["started"])
            self.assertNotIn("executionStartedAt", latest)

        receipt = dict(task, attempt=attempts[other])
        for pid, role in (("demo", "dev"), (other, "qa")):
            denied, = self.exchange(call("task_start", **receipt), role=role, home=self.home, project=pid)
            self.assertTrue(denied["result"]["isError"])
        missing, forged, started, repeated, tasks, completed, done = self.exchange(
            call("task_start", **task), call("task_start", **receipt, actor="dev"),
            call("task_start", **receipt), call("task_start", **receipt), call("my_tasks"),
            call("task_complete", **receipt, evidence="样例符合实付金额"), call("my_tasks"),
            role="dev", project=other, home=self.home, modern=True)
        for denied in (missing, forged):
            self.assertTrue(denied["result"]["isError"])
        self.assertEqual(output(started), output(repeated))
        latest = output(tasks)["items"][0]["tasks"][0]["latest"]
        self.assertEqual((latest["id"], latest["topic"], latest["task"], latest["version"]),
                         (attempts[other], "T-001", "v1-1", 1))
        self.assertEqual(latest["executionStartedAt"], output(started)["executionStartedAt"])
        self.assertTrue(output(completed)["ok"])
        result = output(done)["items"][0]["tasks"][0]
        self.assertEqual((result["done"], result["evidence"]), (True, "样例符合实付金额"))
        self.assertEqual(result["latest"]["executionStartedAt"], latest["executionStartedAt"])
        self.assertNotIn("executionStartedAt", server.board.read()[0]["tasks"][0]["attempts"][0])

    def test_real_workbench_review_revise_deliver_pause(self):
        server = self.start_workbench()

        def invoke(role, tool, **args):
            answer, = self.exchange(call(tool, **args), role=role, home=self.home)
            self.assertNotIn(server.token, str(answer))
            self.assertNotIn(str(Path(__file__).parent), str(answer))
            return answer

        def run(role, tool, **args):
            return output(invoke(role, tool, **args))

        key = run("pm", "topic_open", **OPEN, summary="按标价退")["id"]
        first = {"id": key, "version": 1}
        run("arch", "review_submit", **first, verdict="change", reason="全退会超额")
        discussion = run("qa", "discussion_read", id=key)
        self.assertTrue(discussion["reviews_hidden"])
        self.assertNotIn("全退会超额", str(discussion))
        run("qa", "review_submit", **first, verdict="agree", reason="界面通过")
        self.assertIn("全退会超额", str(run("qa", "discussion_read", id=key)))
        decision = {"conclusion": "优惠分摊", "impact": "订单和报表", "revisit": "新增折扣"}
        self.assertTrue(invoke("pm", "decision_publish", **first, **decision)["result"]["isError"])
        run("pm", "topic_revise", **first, summary="按实付退", tasks=OPEN["tasks"], reviewers=OPEN["reviewers"])
        self.assertTrue(invoke("dev", "message_send", **first, to="qa", body="旧版更新")["result"]["isError"])
        second = {"id": key, "version": 2}
        run("dev", "message_send", **second, to="qa", body="请复核分摊")
        self.assertTrue(run("qa", "my_tasks")["items"][0]["review_needed"])
        self.assertIn("请复核分摊", str(run("qa", "discussion_read", id=key)))
        for role in OPEN["reviewers"]:
            run(role, "review_submit", **second, verdict="agree", reason="累计未超实付")
        run("pm", "decision_publish", **second, **decision)
        task = run("dev", "my_tasks")["items"][0]["tasks"][0]
        self.assertEqual(task["version"], 2)
        self.assertTrue(invoke("qa", "task_complete", **second, task=task["id"], evidence="x")["result"]["isError"])
        run("dev", "task_complete", **second, task=task["id"], evidence="85 + 85 = 170")
        run("qa", "draft_submit", **second, body="候选草稿", source="case-17")
        self.assertEqual(server.board.read()[0]["drafts"][-1]["author"], "qa")
        self.assertEqual(run("qa", "knowledge_search", query="候选草稿")["items"], [])
        doc = run("qa", "knowledge_search", query="候选草稿", include_drafts=True)
        self.assertEqual(doc["unverified_drafts"]["items"][0]["draft"]["author"], "qa")
        child = run("pm", "topic_open", **{**OPEN, "title": "报表"}, depends=[key])["id"]
        run("qa", "change_request", **second, reason="新反例")
        for topic_id in (key, child):
            result = run("dev", "knowledge_search", query=topic_id)["items"][0]
            self.assertEqual(result["status"], "paused")
            self.assertIsNone(result["current_decision"])
            self.assertIn("新反例", run("dev", "discussion_read", id=topic_id)["pauseReason"])
        history = run("qa", "decision_history", id=key)["history"]["items"]
        self.assertEqual(history[0]["conclusion"], "优惠分摊")


if __name__ == "__main__":
    unittest.main()
