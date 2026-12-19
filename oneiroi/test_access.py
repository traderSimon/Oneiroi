"""Team isolation, Git import boundaries and opt-in cross-repository search."""

import http.client
import json
import os
from pathlib import Path
import subprocess
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch

import app
from code_search import across
from roster import ACTIVE
from projects import inspect_repositories
from remote_git import clone_command, parse_remote
import team_mcp


def repository(base, name, body):
    root = base / name
    root.mkdir()
    (root / "feature.py").write_text(body, encoding="utf-8")
    (root / "untracked.py").write_text("sharedFlag = 100", encoding="utf-8")
    (root / "private_key.py").write_text("sharedFlag = 200", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "add", "feature.py", "private_key.py"], check=True)
    return str(root)


class Guardrails(unittest.TestCase):
    def test_remote_parser_rejects_local_transports_and_embedded_credentials(self):
        self.assertEqual(
            parse_remote("git@github.com:example/ui.git")["url"], "ssh://git@github.com/example/ui.git"
        )
        self.assertEqual(parse_remote("ssh://git@example.org:2222/group/api.git")["name"], "api")
        self.assertEqual(parse_remote("https://example.org/g/ui.git")["page"], "https://example.org/g/ui")
        for url in (
            "file:///tmp/a",
            "ext::echo text",
            "git@-example.org:team/api.git",
            "https://user:pw@github.com/abc/def",
            "https://github.com/abc/def?token=x",
            "https://git.host/../repo",
            "ssh://git@host/a/%2E%2E",
            "git@host:foo/bar\nb",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                parse_remote(url)

    @unittest.skipIf(os.name == "nt", "Unix links")
    def test_worktree_link_replacement_cannot_read_untracked_or_outside_files(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            src = Path(repository(base, "code", "sharedFlag = 1"))
            outside = base / "not-project.py"
            outside.write_text("sharedFlag = 2")
            (src / "feature.py").unlink()
            (src / "feature.py").symlink_to(outside)
            repos = inspect_repositories([str(src)])
            self.assertEqual(across(repos, {"query": "sharedFlag"})["matches"], [])

    def test_branch_selector_never_becomes_a_clone_option_or_ref_expression(self):
        repo = parse_remote("git@github.com:example/ui.git")
        self.assertFalse(any(x.startswith("--branch=") for x in clone_command(repo, "out")))
        good = clone_command(dict(repo, branch="feat/client-2"), "out")
        self.assertIn("--branch=feat/client-2", good)
        for branch in ("--upload-pack=bad", "refs/heads/dev", "../main", "test.lock", "@{-1}",
                       "a\\b", "dev^", "dev~1", "bad name", "dev//ui", "dev\nx", "x:other"):
            with self.subTest(branch=branch), self.assertRaises(ValueError):
                clone_command(dict(repo, branch=branch), "out")

    def setUp(self):
        self.addCleanup(ACTIVE.reset, ACTIVE.set(None))
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()

    def test_only_the_owner_of_a_data_directory_can_recover_its_interrupted_jobs(self):
        with app.create_server(self.home, 0, demo=True) as first:
            topic = next(t for t in first.board.read() if t["status"] == "review")
            key = first.board.start(dict(id=topic["id"], version=topic["version"], mode="codex"))
            with self.assertRaises(app.HomeBusy):
                app.create_server(self.home, 0)
            self.assertEqual(app.find(first.board.read(), topic["id"])["job"]["key"], key)
        with app.create_server(self.home, 0, demo=True) as restored:
            saved = app.find(restored.board.read(), topic["id"])
            self.assertIsNone(saved["job"])
            self.assertTrue(saved["error"])

    def service(self):
        self.server = app.create_server(self.home, 0)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        self.registry = self.server.projects
        self.api = f"http://127.0.0.1:{self.server.server_port}"
        self.people = [
            dict(id="dev", name="dev", role="开发", scope="代码实现"),
            dict(id="qa", name="qa", role="测试", scope="验收"),
        ]

    def make(self, title, repos=None, enabled=False):
        return self.registry.create(
            dict(title=title, brief=title, members=self.people, repos=repos or [], allowCodeSearch=enabled)
        )

    def request(self, pid, role, token, data=None):
        client = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        headers = {
            "Authorization": "Bearer " + token,
            "X-Oneiroi-Project": pid,
            "Content-Type": "application/json",
        }
        if role is not None:
            headers["X-Oneiroi-Actor"] = role
        try:
            client.request(
                "POST" if data else "GET",
                "/api/action" if data else "/api/state",
                body=json.dumps(data) if data else None,
                headers=headers,
            )
            response = client.getresponse()
            return response.status, json.loads(response.read())
        finally:
            client.close()

    def test_same_role_in_two_teams_is_distinct_and_cannot_impersonate_or_return(self):
        self.service()
        one, two = self.make("甲"), self.make("乙")
        a, b = one["id"], two["id"]
        self.assertEqual(one["members"][0]["agentId"], a + "/pm")
        self.assertEqual(two["members"][0]["agentId"], b + "/pm")
        token = (self.registry.root / a / "people/dev/mcp.token").read_text()
        status, view = self.request(a, "dev", token)
        self.assertEqual(status, 200)
        self.assertEqual(set(view), {"topics", "knowledge"})
        self.assertEqual(view["topics"], [])
        self.assertEqual([(k["kind"], k["body"]) for k in view["knowledge"]], [("goal", "甲")])
        self.assertEqual(self.request(a, "dev", token, {"actor": "dev", "action": "backtest_sample"})[0], 403)
        self.assertFalse((self.home / "samples").exists())
        self.assertEqual(self.request(b, "dev", token)[0], 403)
        self.assertEqual(self.request(a, "pm", token)[0], 403)
        self.assertEqual(self.request(a, "dev", token, {"actor": "qa", "action": "review"})[0], 403)
        self.assertEqual(self.request(a, "dev", token, {"actor": "human", "action": "import_git"})[0], 403)
        self.registry.update(a, self.people[1:])
        self.assertEqual(self.request(a, "dev", token)[0], 403)
        with self.assertRaisesRegex(ValueError, "已离队"):
            self.registry.update(a, self.people)

    def test_operator_records_a_review_without_speaking_as_an_employee(self):
        self.service()
        pid = self.make("身份")["id"]
        token = self.server.token
        board = self.registry.board(pid)
        tid = board.act(dict(action="open", actor="human", title="费率", goal="核对计费",
                             reviewers=["dev", "qa"], tasks=[dict(owner="dev", title="实现")]))
        vote = dict(action="review", actor="dev", id=tid, version=1, verdict="agree", reason="独立意见")
        self.assertEqual(self.request(pid, None, token, vote)[0], 403)
        self.assertEqual(board.read()[0]["reviews"], {})
        recorded = dict(vote, actor="human", action="record_review", reviewer="dev")
        self.assertEqual(self.request(pid, None, token, recorded)[0], 200)
        topic = board.read()[0]
        self.assertEqual(topic["messages"][-1]["sender"]["agentId"], pid + "/human")
        self.assertEqual(topic["reviews"]["dev"]["recordedBy"], "human")
        key = (self.registry.root / pid / "people" / "qa" / "mcp.token").read_text().strip()
        status, result = self.request(pid, "qa", key)
        self.assertEqual(status, 200)
        self.assertNotIn("独立意见", str(result))
        self.assertEqual(self.request(pid, "qa", key, dict(vote, actor="qa", reason="真实意见"))[0], 200)
        self.assertEqual(self.request(pid, None, token, dict(recorded, reviewer="qa"))[0], 400)
        msg = board.read()[0]["messages"][-1]
        self.assertEqual((msg["sender"]["agentId"], msg["body"]), (pid + "/qa", "真实意见"))

    def test_member_notes_are_scoped_versioned_and_never_implicit_from_disk(self):
        self.service()
        a = self.make("甲")["id"]
        b = self.make("乙")["id"]
        folder = self.registry.root / a / "people/dev"
        note = folder / "context.md"
        token = (folder / "mcp.token").read_text()
        note.write_text("local only")
        spec = dict(member="dev", version=0, teamVersion=1, body="成员甲的约定")
        for action in ["member_context", "member_briefing"]:
            self.assertEqual(self.request(a, "dev", token, dict(spec, actor="dev", action=action))[0], 403)
        self.assertEqual(self.registry.member_context(a, spec)["text"], "local only")
        self.registry.member_briefing(a, spec)
        with self.assertRaises(ValueError):
            self.registry.member_briefing(a, dict(spec, body="stale"))
        self.assertNotIn("local only", str(self.registry.load(a)))
        self.assertNotIn("成员甲的约定", str(self.registry.staff_state(a)))
        self.assertNotIn("成员甲的约定", str(self.registry.load(b)))
        self.assertNotIn("成员甲的约定", str(self.request(a, "dev", token)))
        if os.name != "nt":
            note.unlink()
            note.symlink_to(folder / "mcp.token")
            with self.assertRaises(ValueError):
                self.registry.member_context(a, spec)
        self.registry.member_briefing(a, dict(spec, version=1, body=""))
        self.assertNotIn("成员甲的约定", str(self.registry.load(a)))

    def test_mcp_search_only_observes_authorized_team_roots_and_stops_on_revocation(self):
        self.service()
        paths = [
            repository(self.home, "api", "sharedFlag = 1"),
            repository(self.home, "ui", "sharedFlag = 2"),
        ]
        private = repository(self.home, "other", "sharedFlag = 3")
        first = self.make("甲", paths, True)
        self.make("乙", [private], False)
        pid = first["id"]
        with (
            patch.object(team_mcp, "HOME", self.home),
            patch.object(team_mcp, "select_project", self.registry.load),
        ):
            agent = team_mcp.Workbench("dev", self.api, "member", pid)
            hits = team_mcp.invoke(agent, "code_search", dict(query="sharedFlag"))
            self.assertEqual(
                [(h["repository"], h["line"]) for h in hits["matches"]], [("api", 1), ("ui", 1)]
            )
            self.assertNotIn("other", str(hits))
            self.assertNotIn(str(self.home), str(hits))
            attack = dict(actor="dev", action="project_code_search", query="sharedFlag", repos=[private])
            self.assertEqual(len(agent._request(attack)["matches"]), 2)
            with self.assertRaises(team_mcp.TeamError):
                team_mcp.invoke(agent, "code_search", {"query": "sharedFlag", "repository": "other"})
            self.registry.repositories(pid, {"repos": paths, "previous": paths, "allowCodeSearch": False})
            with self.assertRaises(team_mcp.TeamError):
                team_mcp.invoke(agent, "code_search", {"query": "sharedFlag"})
            agent.refresh_roster()
            self.assertNotIn("code_search", agent.tools)
