"""Exercise the generated manifests as stdio clients, without an Orca installation."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


HERE = Path(__file__).resolve().parent


class PluginTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="team plugins ")
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.target = self.home / "generated"
        self.env = {**os.environ, "ONEIROI_TOKEN": "test-do-not-copy",
                    "ONEIROI_HOME": str(self.home),
                    "ONEIROI_URL": "http://127.0.0.1:19828"}
        self.env.pop("ONEIROI_PROJECT", None)
        (self.home / "roles.json").write_text('{"mobile_qa":"移动测试"}', encoding="utf-8")
        (self.home / "token").write_text("test-token", encoding="utf-8")

    def build(self, *options):
        return subprocess.run([sys.executable, str(HERE / "build_plugins.py"),
                               "--output", str(self.target), *options],
                              cwd=self.home, env=self.env, capture_output=True,
                              encoding="utf-8", timeout=10)

    def test_roles_start_as_unrelated_processes(self):
        result = self.build()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual({p.name for p in self.target.iterdir()},
                         {"pm", "arch", "dev", "qa", "mobile_qa"})
        for folder in self.target.iterdir():
            with self.subTest(folder=folder.name):
                raw = (folder / "orca-plugin.json").read_text(encoding="utf-8")
                self.assertNotIn("test-do-not-copy", raw)
                self.assertNotIn("test-token", raw)
                manifest = json.loads(raw)
                self.assertRegex(manifest["id"], "^[a-z]+(?:-[a-z0-9]+)*$")
                self.assertEqual(manifest["execution"], "declarative")
                server, = manifest["contributes"]["mcpServers"]
                self.assertEqual(server["args"][1:3], ["--project", "demo"])
                self.assertEqual(server["args"][-2:], ["--role", folder.name])
                self.assertEqual(server["env"]["ONEIROI_URL"], self.env["ONEIROI_URL"])
                self.assertNotIn("ONEIROI_TOKEN", server["env"])
                env = {**os.environ, **server["env"]}
                env.pop("ONEIROI_TOKEN", None)
                prompts = [dict(jsonrpc="2.0", id=1, method="initialize",
                                params={"protocolVersion": "2025-11-25"}),
                           dict(jsonrpc="2.0", method="notifications/initialized"),
                           dict(jsonrpc="2.0", id=2, method="tools/list")]
                lines = "".join(json.dumps(row) + "\n" for row in prompts)
                calls = subprocess.run([server["command"], *server["args"]], env=env,
                                       input=lines, encoding="utf-8", capture_output=True,
                                       timeout=10, cwd=self.home)
                self.assertEqual(calls.returncode, 0, calls.stderr)
                hello, reply = map(json.loads, calls.stdout.splitlines())
                self.assertIn("tools", hello["result"]["capabilities"])
                tools = {tool["name"] for tool in reply["result"]["tools"]}
                self.assertTrue({"my_tasks", "knowledge_search"} <= tools)
                self.assertEqual("decision_publish" in tools, folder.name == "pm")

    def test_only_project_members_and_separate_manifests(self):
        key = "p-a012345678"
        folder = self.home / "projects" / key
        folder.mkdir(parents=True)
        data = {"id": key, "title": "城市采访", "brief": "写现场报道", "repo": "", "directories": "",
                "created": "2026-12-19", "sample": False, "summary": "", "kickoff": "", "members": [
            {"id": "pm", "name": "主编", "role": "协调", "scope": "选题"},
            {"id": "reporter", "name": "阿夏", "role": "记者", "scope": "采访"},
        ]}
        (folder / "project.json").write_text(json.dumps(data), encoding="utf-8")
        self.assertNotEqual(self.build("--project", key, "--role", "qa").returncode, 0)
        self.assertFalse(self.target.exists())
        self.env["ONEIROI_PROJECT"] = "demo"
        result = self.build("--project", key)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual({p.name for p in self.target.iterdir()}, {"pm", "reporter"})
        generated = self.target / "reporter" / "orca-plugin.json"
        manifest = json.loads(generated.read_text(encoding="utf-8"))
        self.assertIn(key, manifest["id"])
        server, = manifest["contributes"]["mcpServers"]
        self.assertIn(key, server["name"])
        self.assertEqual(server["args"][1:], ["--project", key, "--role", "reporter"])
        self.assertNotIn("ONEIROI_TOKEN", server["env"])
        request = {"jsonrpc": "2.0", "method": "tools/list", "id": 1}
        proc = subprocess.run([server["command"], *server["args"]],
                              input=json.dumps(request) + "\n", cwd=self.home,
                              env={**self.env, **server["env"]},
                              capture_output=True, encoding="utf-8", timeout=10)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        tools = {t["name"]: t for t in json.loads(proc.stdout)["result"]["tools"]}
        self.assertNotIn("topic_open", tools)
        self.assertEqual(set(tools["message_send"]["inputSchema"]["properties"]["to"]["enum"]),
                         {"pm", "reporter", "all"})
        self.env["ONEIROI_PROJECT"] = key
        self.assertEqual(self.build("--role", "reporter").returncode, 0)
        self.assertNotEqual(self.build("--project", "demo", "--role", "pm").returncode, 0)

    def test_generated_command_reads_real_board(self):
        # A temporary home and ephemeral loopback port, independent of any live board.
        self.env.pop("ONEIROI_TOKEN")
        code = ("from app import create_server; "
                "server=create_server(port=0); "
                "server.board.act(dict(action='open', actor='pm', title='Review', goal='test', "
                "reviewers=['qa'], tasks=[dict(owner='qa', title='verify')])); "
                "print(server.server_port, flush=True); server.serve_forever()")
        with subprocess.Popen([sys.executable, "-c", code], cwd=HERE.parent,
                              env=self.env, stdout=subprocess.PIPE, text=True) as process:
            try:
                port = int(process.stdout.readline())
                result = self.build("--role", "qa", "--url", f"http://127.0.0.1:{port}")
                self.assertEqual(result.returncode, 0, result.stderr)
                manifest = self.target / "qa" / "orca-plugin.json"
                server, = json.loads(manifest.read_text(encoding="utf-8"))["contributes"]["mcpServers"]
                prompts = [dict(jsonrpc="2.0", id=1, method="initialize",
                                params={"protocolVersion": "2025-11-25"}),
                           dict(jsonrpc="2.0", method="notifications/initialized"),
                           dict(jsonrpc="2.0", id=2, method="tools/call",
                                params={"name": "my_tasks", "arguments": {}})]
                reply = subprocess.run([server["command"], *server["args"]],
                                       env={**self.env, **server["env"]}, cwd=self.home,
                                       capture_output=True, encoding="utf-8", timeout=10,
                                       input="".join(json.dumps(row) + "\n" for row in prompts))
                self.assertEqual(reply.returncode, 0, reply.stderr)
                answer = json.loads(reply.stdout.splitlines()[-1])["result"]
                self.assertFalse(answer.get("isError"), answer)
                state = json.loads(answer["content"][0]["text"])
                self.assertEqual(state["role"], "qa")
                self.assertTrue(state["items"])
            finally:
                process.terminate()

    def test_endpoint_and_selection(self):
        for url in ["https://example.com", "http://127.0.0.1:0", "http://127.0.0.1/?secret"]:
            self.assertNotEqual(self.build("--url", url).returncode, 0)
        self.assertFalse(self.target.exists())
        self.assertEqual(self.build("--role", "qa").returncode, 0)
        self.assertEqual([p.name for p in self.target.iterdir()], ["qa"])


if __name__ == "__main__":
    unittest.main()
