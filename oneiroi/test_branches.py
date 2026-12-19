"""New refs, evidence and authorization are the durable boundaries of branch development."""

from pathlib import Path
import json
import shutil
from threading import Event
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

import branch_cli
import branches
from board import proposal
from branches import checkout, git, oid
from coordination import Coordination
from projects import Projects
from roster import ACTIVE


@unittest.skipUnless(shutil.which("git"), "requires Git")
class GitDelivery(unittest.TestCase):
    def setUp(self):
        self.addCleanup(ACTIVE.reset, ACTIVE.set(None))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.source = self.repo("example")
        self.projects = Projects(self.root / "home")
        self.pid = self.projects.create(
            dict(
                title="离线笔记",
                brief="验收文件导出",
                repos=[str(self.source)],
                members=[dict(id=k, name=k, role=k, scope=k) for k in ("dev", "qa", "api")],
                autonomy=dict(autopilot=True, branches=True),
            )
        )["id"]
        self.project = self.projects.load(self.pid)
        self.repos = branches.repositories(self.project)
        self.room = self.projects.service(self.pid)
        self.board = self.room.board
        self.cancel = Event()

    def repo(self, name):
        folder = self.root / name
        folder.mkdir()
        git(folder, "init", "-q", "--template=")
        (folder / "main.py").write_text("value = 1\n")
        (folder / "other").mkdir()
        (folder / "other" / "base").write_text("tracked")
        git(folder, "add", "--", "main.py", "other/base")
        git(folder, "commit", "-qm", "base")
        return folder

    def task(self, role="dev", n=1, **kwargs):
        branch = branches.branch_name(self.pid, role, "T-001", f"v1-{n}", uuid4().hex)
        return checkout(self.repos, self.pid, self.cancel, branch=branch, role=role, **kwargs)

    def publish(self, space, file, text):
        (space.code / "r1" / file).write_text(text)
        rows = space.stage(["r1/" + file], "T-001", dict(id="v1-1", title="改动"))
        space.export(rows, self.cancel)
        space.publish(rows[0])
        return rows[0]

    def start(self, tasks):
        tid = self.board.act(
            dict(action="open", actor="human", title="测试", goal="交付", reviewers=["qa"], tasks=tasks)
        )
        target = dict(id=tid, version=1)
        self.board.act(dict(action="review", **target, actor="qa", verdict="agree", reason="可实施"))
        self.board.act(
            dict(action="publish", **target, actor="pm", conclusion="同意", impact="本地", revisit="异常")
        )
        request = dict(
            **target,
            job="drive",
            mode="codex",
            teamVersion=1,
            actor="human",
            invited=[],
            reason="实施",
            member=False,
        )
        return Coordination(self.room, request, self.board.start(request), self.cancel)

    def test_only_one_new_ref_and_original_index_head_and_untracked_files_untouched(self):
        p = self.source
        (p / "main.py").write_text("staged\n")
        git(p, "add", "--", "main.py")
        (p / "main.py").write_text("unstaged\n")
        (p / "secret").write_text("untracked")
        (p / ".git" / "FETCH_HEAD").write_text("leave as is")
        watched = [p / s for s in ("main.py", "secret", ".git/HEAD", ".git/index", ".git/FETCH_HEAD")]
        before = [f.read_bytes() for f in watched]
        with self.task() as w:
            self.assertFalse((w.code / "r1/secret").exists())
            self.assertEqual((w.code / "r1/main.py").read_text(), "value = 1\n")
            row = self.publish(w, "main.py", "value = 2\n")
            with self.assertRaisesRegex(ValueError, "未覆盖"):
                w.publish(row)
        self.assertEqual([f.read_bytes() for f in watched], before)
        self.assertEqual(oid(p), row["base"])
        self.assertEqual(oid(p, row["branch"]), row["commit"])
        self.assertEqual(git(p, "show", row["branch"] + ":main.py"), b"value = 2\n")

    def test_parallel_branches_integrate_only_in_disposable_checkout_and_conflict_blocks(self):
        with checkout(self.repos, self.pid, self.cancel) as review:
            with self.task(template=review) as dev:
                a = self.publish(dev, "main.py", "value = 2\n")
            with self.task("api", 2, template=review) as api:
                b = self.publish(api, "api.py", "version = 2\n")
            with self.task("qa", 3, parents=[a, b], template=review) as qa:
                self.assertEqual((qa.code / "r1/main.py").read_text(), "value = 2\n")
                self.assertTrue((qa.code / "r1/api.py").exists())
                (qa.code / "r1/local").write_text("untracked")
                with tempfile.TemporaryDirectory() as temp:
                    clean = qa.clean_copy(temp, self.cancel)
                    self.assertFalse((clean.code / "r1/local").exists())
                    self.assertEqual(clean.starts, qa.starts)
            with self.task("api", 4, template=review) as change:
                c = self.publish(change, "main.py", "value = 3\n")
            with (
                self.assertRaisesRegex(ValueError, "冲突"),
                self.task("qa", 5, parents=[a, c], template=review),
            ):
                self.fail("conflicting parents were accepted")
            self.assertFalse((self.source / "api.py").exists())
            self.assertEqual(oid(self.source), self.repos[0].base)

    def test_qa_preserves_the_exact_merged_revision_but_does_not_duplicate_fast_forwards(self):
        task = dict(id="v1-3", title="联合复测", kind="test")
        with self.task() as dev:
            a = self.publish(dev, "main.py", "value = 42\n")
        with self.task("api", 2) as api:
            b = self.publish(api, "api.py", "version = 2\n")
        with self.task("qa", 3, parents=[a]) as qa:
            self.assertEqual(qa.stage([], "T-001", task), [])
        with self.task("qa", 3, parents=[a, b]) as qa:
            rows = qa.stage([], "T-001", task)
            self.assertEqual(len(rows), 1)
            receipt = rows[0]
            self.assertTrue(receipt["integration"])
            self.assertEqual(receipt["files"], ["api.py", "main.py"])
            self.assertEqual(receipt["commit"], qa.starts["r1"])
            qa.export(rows, self.cancel)
            qa.publish(receipt)
        self.assertEqual(oid(self.source, receipt["branch"]), receipt["commit"])
        for n, parent in enumerate((a, b), 1):
            self.assertEqual(oid(self.source, receipt["branch"] + f"^{n}"), parent["commit"])
            self.assertEqual(oid(self.source, parent["branch"]), parent["commit"])
        self.assertEqual(oid(self.source), receipt["base"])
        with self.task("qa", 3, parents=[receipt, a, b]) as again:
            self.assertEqual(again.starts["r1"], receipt["commit"])
            self.assertEqual(again.stage([], "T-001", task), [])

    def test_multiple_repositories_same_identity_and_changed_branch_only(self):
        sibling = self.repo("duplicate")
        self.repos.append(branches.Repository(dict(name="duplicate", path=str(sibling)), 2))
        with self.task() as w:
            (w.code / "r2/main.py").write_text("value = 3\n")
            rows = w.stage(["r2/main.py"], "T-001", dict(id="v1-1", title="实现"))
            self.assertEqual([r["key"] for r in rows], ["r2"])
            w.export(rows, self.cancel)
            w.publish(rows[0])
            self.assertEqual(oid(sibling, w.branch), rows[0]["commit"])
            with self.assertRaises(ValueError):
                oid(self.source, w.branch)
            other = dict(rows[0], branch=w.branch.replace(self.pid, "p-0123456789"))
            with self.assertRaisesRegex(ValueError, "分支回执"):
                self.repos[1].validate(other, self.pid)

    def test_scoped_authorization_cannot_follow_repository_replacement(self):
        old = [str(self.source)]
        p = self.projects.repositories(self.pid, dict(previous=old, repos=[str(self.repo("new"))]))
        self.assertFalse(p["autonomy"]["branches"])
        grant = dict(autonomy=dict(autopilot=True, branches=True), teamVersion=p["teamVersion"])
        with self.assertRaisesRegex(ValueError, "仓库范围"):
            self.projects.revise_settings(self.pid, dict(grant, repositories=old))
        with self.assertRaisesRegex(ValueError, "分支开发"):
            branches.repositories(p)

    def test_forbidden_paths_identity_and_non_test_commands(self):
        with self.task() as work:
            cases = [
                "r1/../outside",
                "r1/.git/HEAD",
                "r1/.env",
                "r1/.codex/config.toml",
                "r1/a/../../a",
                "r1//etc",
                "r1/b\\c",
                "other/x",
            ]
            if hasattr(Path, "symlink_to"):
                try:
                    (work.code / "r1/link").symlink_to(self.root)
                    cases.append("r1/link/example/main.py")
                except OSError:
                    pass
            for name in cases:
                with self.subTest(name=name), self.assertRaises(ValueError):
                    work.stage([name], "T-001", dict(id="v1-1", title="wrong"))
            for cmd in (
                dict(repo="r1", argv=["sh", "-c", "true"]),
                dict(repo="r1", argv=["python3", "-c", "pass"]),
                dict(repo="r1", argv=["node", "--check"]),
                dict(repo="r1", argv=["node", "--check", "--version"]),
                dict(repo="r1", argv=["node", "--check", "../r1/main.py"]),
                dict(repo="r2", argv=["node", "--test"]),
                dict(repo="r1", path="..", argv=["pytest"]),
            ):
                with self.assertRaises(ValueError):
                    branch_cli.validate_check(cmd, work)
        with self.assertRaises(ValueError):
            branches.branch_name(self.pid, "../x", "T-001", "v1-1", uuid4().hex)

    def test_failure_or_incomplete_repo_coverage_cannot_be_accepted_by_pm(self):
        result = dict(summary="完成", content="自述测试已过", needsExecution=False)
        task = dict(kind="code")
        for runs in (
            [],
            [dict(repo="r1", exit=0)],
            [dict(repo="r1", exit=1), dict(repo="r2", exit=0)],
            [dict(repo="r1", exit=0, empty=True), dict(repo="r2", exit=0)],
        ):
            rows = [dict(key=k, repository=k, commit="tip", base="base", branch="name") for k in ("r1", "r2")]
            self.assertTrue(branch_cli.receipt(task, result, rows, runs, [])["needsExecution"])
        self.assertTrue(branch_cli.receipt(task, result, [], [], [])["needsExecution"])
        syntax = [dict(repo="r1", exit=0, syntaxOnly=True)]
        self.assertTrue(branch_cli.receipt(dict(kind="test"), result, [], syntax, [])["needsExecution"])

    def test_legacy_evidence_can_resume_and_failed_test_prevents_dependent_delivery(self):
        flow = self.start([dict(owner="dev", title="实现"), dict(owner="qa", title="复测")])
        with self.board.transaction() as topics:
            topics[0]["tasks"][0]["attempts"] = [
                dict(
                    state="external",
                    id=uuid4().hex,
                    owner="dev",
                    version=1,
                    file=dict(summary="材料", content="v0.4 未实测"),
                )
            ]

        def produce(role, task, ctx):
            self.assertEqual(role, "dev")
            self.assertEqual(ctx["上次成果"], "v0.4 未实测")
            (branches.CURRENT.get().code / "r1/main.py").write_text("value = 4\n")
            return dict(
                action="deliver",
                summary="改动",
                content="已处理",
                files=["r1/main.py"],
                checks=[],
                needsExecution=False,
            )

        def approve(raw):
            items = json.loads(raw)["待核验"]
            self.assertEqual([x["id"] for x in items], ["v1-1"])
            self.assertTrue(items[0]["needsExecution"])
            return dict(summary="声称通过", results=[dict(id="v1-1", decision="accept", reason="通过")])

        plan = dict(
            tasks=[
                dict(id="v1-1", kind="code", after=[], owner="qa"),
                dict(id="v1-2", kind="test", after=[1]),
            ]
        )
        with (
            patch("deliverables.produce", produce),
            patch("deliverables.assess", approve),
            patch("deliverables.resume_plan", return_value=plan),
        ):
            flow.run()
        t = self.board.read()[0]
        self.assertEqual(t["tasks"][0]["owner"], "dev")
        self.assertEqual(t["tasks"][1]["after"], [1])
        self.assertFalse(t["tasks"][0]["done"])
        self.assertNotIn("attempts", t["tasks"][1])
        last = t["tasks"][0]["attempts"][-1]
        self.assertEqual(last["state"], "external")
        row = last["git"]["commits"][0]
        self.assertEqual(oid(self.source, row["branch"]), row["commit"])
        self.assertIn(
            "+value = 4",
            branches.diff(self.project, [t], dict(attempt=last["id"], repoId=row["repoId"]))["text"],
        )
        self.assertRaises(
            ValueError, branches.diff, self.project, [], dict(attempt=last["id"], repoId=row["repoId"])
        )

    def test_no_branch_after_user_revokes_during_execution(self):
        flow = self.start([dict(owner="dev", kind="code", title="实现")])

        def revoke(role, task, ctx):
            (branches.CURRENT.get().code / "r1/main.py").write_text("value = 7")
            self.projects.revise_settings(self.pid, dict(teamVersion=1, autonomy=dict(autopilot=True)))
            return dict(
                action="deliver",
                summary="x",
                content="x",
                files=["r1/main.py"],
                checks=[],
                needsExecution=False,
            )

        with patch("deliverables.produce", revoke), self.assertRaises(ValueError):
            flow.run()
        self.assertEqual(git(self.source, "branch", "--list", "oneiroi/*"), b"")

    def test_dependency_indices_must_be_strictly_earlier(self):
        for after in ([1], [0], [-1], [True], ["1"], [2], "x"):
            with self.assertRaises(ValueError):
                proposal(
                    dict(
                        tasks=[dict(title="任务", after=after, owner="dev")], reviewers=["qa"], summary="方案"
                    ),
                    1,
                )

    def test_oversized_summary_keeps_code_on_branch_without_claiming_acceptance(self):
        flow = self.start([dict(owner="dev", kind="code", title="实现")])

        def write_large_reply(role, task, ctx):
            (branches.CURRENT.get().code / "r1/main.py").write_text("new = 99\n")
            return dict(
                action="deliver",
                summary="完成",
                content="长" * 53000,
                files=["r1/main.py"],
                checks=[],
                needsExecution=False,
            )

        def approve(raw):
            return dict(summary="已通过", results=[dict(id="v1-1", decision="accept", reason="已通过")])

        with patch("deliverables.produce", write_large_reply), patch("deliverables.assess", approve):
            flow.run()
        t = self.board.read()[0]
        self.assertEqual(t["progress"]["phase"], "external")
        self.assertIn("核验未通过", t["progress"]["summary"])
        last = t["tasks"][0]["attempts"][-1]
        self.assertTrue(last["file"]["needsExecution"])
        ref = last["git"]["commits"][0]["branch"]
        self.assertEqual(git(self.source, "show", ref + ":main.py"), b"new = 99\n")

    def test_sparse_clone_exposes_checked_out_paths_and_keeps_unavailable_objects_offline(self):
        git(self.source, "config", "uploadpack.allowFilter", "true")
        sparse = self.root / "sparse"
        git(
            self.root,
            "clone",
            "-q",
            "--no-checkout",
            "--filter=blob:none",
            "--no-local",
            "--depth=1",
            "--",
            str(self.source),
            str(sparse),
        )
        git(sparse, "config", "core.sparseCheckout", "true")
        (sparse / ".git/info").mkdir(exist_ok=True)
        (sparse / ".git/info/sparse-checkout").write_text("/main.py\n")
        git(sparse, "checkout", "-q", "HEAD")
        self.repos = [branches.Repository(dict(path=str(sparse), name="partial"), 1)]
        with checkout(self.repos, self.pid, self.cancel) as review:
            self.assertTrue(review.describe()[0]["sparse"])
            with self.task(template=review) as dev:
                self.assertFalse((dev.code / "r1/other/base").exists())
                row = self.publish(dev, "main.py", "value = 5")
            review.import_ref(self.repos[0], row)
            self.assertEqual(git(review.code / "r1", "show", row["commit"] + ":main.py"), b"value = 5")
            self.assertFalse((sparse / "other/base").exists())

    def test_continuation_starts_from_previous_submission_without_moving_the_old_ref(self):
        flow = self.start([dict(owner="dev", kind="code", title="实现")])

        def edit(role, task, ctx):
            src = branches.CURRENT.get().code / "r1/main.py"
            previous = src.read_text()
            src.write_text(previous + "change\n")
            return dict(
                action="deliver",
                content="代码",
                summary="改动",
                files=["r1/main.py"],
                checks=[],
                needsExecution=True,
            )

        def assess(raw):
            reply = "retry" if json.loads(raw)["允许退回一次"] else "external"
            return dict(summary="缺少复测", results=[dict(id="v1-1", decision=reply, reason="缺测试")])

        with patch("deliverables.produce", edit), patch("deliverables.assess", assess):
            flow.run()
        t = self.board.read()[0]
        first, second = [a["git"]["commits"][0] for a in t["tasks"][0]["attempts"]]
        self.assertNotEqual(first["branch"], second["branch"])
        self.assertEqual(oid(self.source, first["branch"]), first["commit"])
        self.assertEqual(oid(self.source, second["branch"] + "^"), first["commit"])
        self.assertEqual(git(self.source, "show", second["branch"] + ":main.py").count(b"change"), 2)
