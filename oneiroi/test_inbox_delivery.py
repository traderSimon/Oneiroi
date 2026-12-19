"""Direct questions read only the current team's authorized Git deliveries."""
import json
from pathlib import Path
import shutil
import tempfile
from threading import Event
import unittest
from unittest.mock import patch
from uuid import uuid4

import branches
from branches import git, oid
from projects import Projects
from roster import ACTIVE
import test_branches


STUB = "def answer():\n    pass\n"
IMPLEMENTATION = '"""Answers."""\n\n\ndef answer():\n    return 42\n'


@unittest.skipUnless(shutil.which("git"), "requires Git")
class InboxDelivery(unittest.TestCase):
    def setUp(self):
        self.addCleanup(ACTIVE.reset, ACTIVE.set(None))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.source = test_branches.GitDelivery.repo(self, "source")
        (self.source / "main.py").write_text(STUB)
        git(self.source, "commit", "-qam", "placeholder")
        self.projects = Projects(self.root / "home")
        self.pid = self.projects.create(dict(
            title="Local", brief="Review answers", repos=[str(self.source)],
            members=[dict(id=r, name=r, role=r, scope=r) for r in ("arch", "dev", "qa", "api")],
            autonomy=dict(talk=True, autopilot=True, branches=True),
        ))["id"]
        self.project = self.projects.load(self.pid)
        self.room = self.projects.service(self.pid)
        self.board = self.room.board
        self.cancel = Event()
        self.repos = branches.repositories(self.project)
        test_branches.GitDelivery.start(self, [
            dict(owner="dev", kind="code", title="First answer"),
            dict(owner="qa", kind="test", title="Second answer"),
        ])
        self.dev = self.publish(0, IMPLEMENTATION)
        self.qa = self.publish(1, "# QA\n" + IMPLEMENTATION)
        (self.source / "main.py").write_text("staged\n")
        git(self.source, "add", "--", "main.py")
        (self.source / "main.py").write_text("unstaged\n")
        (self.source / "local-only").write_text("untracked\n")

    def publish(self, index, content):
        with self.board.transaction() as topics:
            topic = topics[0]
            task = topic["tasks"][index]
            attempt = uuid4().hex
            owner = task["owner"]
            branch = branches.branch_name(self.pid, owner, topic["id"], task["id"], attempt)
            with branches.checkout(self.repos, self.pid, self.cancel, branch=branch, role=owner) as space:
                (space.code / "r1/main.py").write_text(content)
                rows = space.stage(["r1/main.py"], topic["id"], task)
                space.export(rows, self.cancel)
                space.publish(rows[0])
                task.update(done=True, attempts=[dict(id=attempt, branch=branch, owner=owner,
                            version=1, state="accepted", project=self.pid, topic=topic["id"],
                            task=task["id"], git=dict(commits=rows, bases=space.describe()))])
        return rows[0]

    def snapshot(self):
        return (git(self.source, "show-ref"), *[(self.source / p).read_bytes()
                for p in (".git/HEAD", ".git/index", "main.py", "other/base", "local-only")])

    def ask(self, role):
        observed = {}
        before = self.snapshot()

        def reply(role, author, body, context):
            observed["context"] = json.loads(context)
            space = branches.CURRENT.get()
            if space:
                folder = space.code / "r1"
                observed["head"] = oid(folder)
                observed["baseline"] = (folder / "main.py").read_text().splitlines()
                observed["untracked"] = (folder / "local-only").exists()
                available = observed["available"] = {}
                for row in (self.dev, self.qa):
                    commit = row["commit"]
                    try:
                        data = git(folder, "show", commit + ":main.py")
                    except ValueError:
                        continue
                    available[commit] = data.decode().splitlines()
            return dict(answer="checked")

        inbox = self.room.inbox
        key = inbox.post("human", role, "Which line?", "question")
        with patch("inbox.reply_to", reply):
            inbox.respond(key, "human", role, "Which line?", "test", self.cancel)
        with inbox.connection() as db:
            self.assertEqual(db.execute("SELECT state FROM inbox WHERE id=?", (key,)).fetchone()[0], "answered")
        self.assertEqual(self.snapshot(), before)
        if "head" in observed:
            self.assertEqual(observed["head"], self.dev["base"])
            self.assertEqual(observed["baseline"], ["def answer():", "    pass"])
            self.assertFalse(observed["untracked"])
        return observed

    def test_owner_can_read_exact_delivery_lines(self):
        result = self.ask("dev")
        commit = self.dev["commit"]
        self.assertIn(commit, result["available"], "delivery main.py:4 missing from direct-question checkout")
        self.assertEqual(result["available"][commit][3:5], ["def answer():", "    return 42"])
        self.assert_visible(result, [self.dev])

    def assert_visible(self, result, rows):
        visible = {r["commit"] for r in rows}
        entries = result["context"]["交付版本"]
        self.assertEqual({e["commit"] for e in entries if e["status"] == "可核实"}, visible)
        self.assertEqual(set(result["available"]), visible)
        return entries

    def test_team_roles(self):
        for role, rows in (("pm", [self.dev, self.qa]), ("arch", [self.dev, self.qa]), ("qa", [self.qa]),
                           ("api", [])):
            with self.subTest(role=role):
                entries = self.assert_visible(self.ask(role), rows)
                self.assertEqual(len(entries), len(rows))

    def test_moved_and_deleted_ref_leave_other_delivery_readable(self):
        ref = "refs/heads/" + self.dev["branch"]
        for args in ((ref, self.dev["base"]), ("-d", ref)):
            git(self.source, "update-ref", *args)
            with self.subTest(args=args):
                entries = self.assert_visible(self.ask("pm"), [self.qa])
                self.assertCountEqual([(e["owner"], e["status"]) for e in entries],
                                 [("dev", "不可核实"), ("qa", "可核实")])

    def test_old_version_and_foreign_team_receipts(self):
        for field, value in (("version", 0), ("project", "p-0000000000")):
            with self.board.transaction() as topics:
                attempt = topics[0]["tasks"][0]["attempts"][0]
                attempt.update(version=1)
                attempt[field] = value
            with self.subTest(field=field):
                entries = self.assert_visible(self.ask("pm"), [self.qa])
                self.assertCountEqual([(e["owner"], e["status"]) for e in entries],
                                      [("dev", "不可核实"), ("qa", "可核实")])

    def test_branch_access_disabled(self):
        self.projects.revise_settings(self.pid, dict(teamVersion=1, autonomy=dict(talk=True)))
        ACTIVE.set(self.projects.load(self.pid))
        result = self.ask("dev")
        self.assertNotIn("available", result)
        self.assertNotIn("交付版本", result["context"])


if __name__ == "__main__":
    unittest.main()
