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

    def test_subset_requires_original_snapshot_repository_and_scopes_replay(self):
        item = dict(name="sibling", path=str(self.repo("sibling")))
        first, second = self.repos[0], branches.Repository(item, 2)
        with checkout([first, second], self.pid, self.cancel) as snapshot:
            for invalid in ([], ["r2"], [second, second],
                            [branches.Repository(item, 1)], [branches.Repository(item, 2)]):
                with self.assertRaises(ValueError), checkout(invalid, self.pid, self.cancel, template=snapshot):
                    self.fail("invalid snapshot selection")
            self.repos = [second]
            with self.task(template=snapshot) as work:
                with self.assertRaises(ValueError):
                    work.copy_index(snapshot, first)
                self.assertEqual(work.describe(), [dict(second.describe(), start=second.base)])
                (work.code / "r2/main.py").write_text("value = 4\n")
                task = dict(id="v1-1", title="实现")
                with self.assertRaises(ValueError):
                    work.stage(["r2/main.py", "r1/main.py"], "T-001", task)
                row, = work.stage(["r2/main.py"], "T-001", task)
                with tempfile.TemporaryDirectory() as directory:
                    clean = work.clean_copy(directory, self.cancel)
                    for space in (work, clean):
                        self.assertEqual({p.name for p in space.code.iterdir()}, {"r2"})
                        self.assertEqual({p.name for p in space.meta.iterdir()}, {"r2"})
                    self.assertEqual(clean.starts, {"r2": row["commit"]})
                    run = dict(repo="r2", argv=["python3", "-m", "unittest"])
                    self.assertEqual(branch_cli.validate_check(run, clean)[3], clean.code / "r2")
                    for bad in (dict(repo="r1"), dict(repo=" r2"), dict(repoId=first.id), dict(withRepos=["r1"])):
                        with self.subTest(bad=bad), self.assertRaises(ValueError):
                            branch_cli.validate_check(dict(run, **bad), clean)
                failed, = branch_cli.verify(work, [dict(run, withRepos=["r1"])], self.cancel, lambda _: None)
                self.assertFalse(branch_cli.passed(failed))

    def test_subset_rejects_foreign_receipts_before_export_publish_and_retry(self):
        first = self.repos[0]
        second = branches.Repository(dict(name="sibling", path=str(self.repo("sibling"))), 2)
        self.repos = [second]
        with self.task() as work:
            (work.code / "r2/main.py").write_text("value = 5\n")
            row, = work.stage(["r2/main.py"], "T-001", dict(id="v1-1", title="实现"))
            forged = [dict(row, key="r1"), dict(row, repoId=first.id), dict(row, commit=second.base),
                      dict(row, files=["other/base"])]
            for bad in forged:
                with self.assertRaises(ValueError):
                    work.export([row, bad], self.cancel)
            with self.assertRaises(ValueError):
                oid(second.source, row["commit"])
            work.export([row], self.cancel)
            for bad in forged:
                with self.assertRaises(ValueError):
                    work.publish(bad)
            work.publish(row)
            with self.assertRaises(ValueError):
                oid(first.source, work.branch)
        for bad in forged:
            with self.assertRaises(ValueError), self.task(parents=[bad]):
                self.fail("foreign parent accepted")
        with self.task(parents=[row]) as retry:
            self.assertEqual(retry.starts, {"r2": row["commit"]})
            self.assertEqual(retry.inherited, [row])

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

    def test_exit_zero_and_listing_are_not_runner_evidence(self):
        cli = ["python3", "-m", "unittest"]
        old = dict(argv=cli, exit=0, note="Ran 2 tests in 0.08s · OK")
        self.assertTrue(branch_cli.functional_test(old))
        self.assertFalse(branch_cli.functional_test(dict(old, testRun=False)))
        for text in ("", "Ran 0 tests in 0.01s · OK", "Ran 1 test in 0.02s · OK (skipped=1)",
                     "Ran 1 test in 0.02s", "3 tests collected", "# pass 0\n# skipped 1"):
            self.assertFalse(branch_cli.observed_tests(text), text)
        self.assertTrue(branch_cli.observed_tests("Ran 1 test in 0.03s\nFAILED (failures=1)"))
        self.assertTrue(branch_cli.observed_tests("ℹ pass 2\nℹ fail 0"))
        self.assertTrue(branch_cli.observed_tests("11 passed in 1.31s"))

    def test_joint_receipt_needs_separate_runs_on_the_same_two_tips(self):
        tips = {"r1": "a" * 40, "r2": "b" * 40}
        rows = [dict(key=k, repository=k, commit=v, base="c" * 40, branch="ref") for k, v in tips.items()]
        one, two = [dict(repo=k, commit=v, argv=["python3", "-m", "unittest"], exit=0, testRun=True) for k, v in tips.items()]
        both = dict(one, argv=one["argv"] + ["test_integration"], withRepos=tips)

        def gap(*checks):
            return branch_cli.receipt(dict(id="v2-3", kind="test"),
                                      dict(summary="完成", content="验收", needsExecution=False),
                                      [], checks, rows, checkouts=tips)["needsExecution"]

        self.assertFalse(gap(one, two, both))
        self.assertTrue(gap(two, both))
        self.assertTrue(gap(one, two, dict(both, withRepos=dict(tips, r2="d" * 40))))
        self.assertTrue(gap(one, two, dict(both, argv=["cargo", "build"])))
        self.assertTrue(gap(dict(one, argv=["pytest", "--collect-only"]), two, both))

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

    def test_direct_retry_only_reuses_a_matching_original_receipt(self):
        self.start([dict(owner="dev", kind="code", title="实现")])
        first, last = uuid4().hex, uuid4().hex
        branch = branches.branch_name(self.pid, "dev", "T-001", "v1-1", first)
        retry = branches.branch_name(self.pid, "dev", "T-001", "v1-1", last)
        with checkout(self.repos, self.pid, self.cancel, branch=branch, role="dev") as dev:
            row = self.publish(dev, "main.py", "delivered\n")
        for original in (False, True):
            with self.board.transaction() as topics:
                task = topics[0]["tasks"][0]
                task.update(done=True, attempts=[
                    dict(id=first, branch=branch, owner="dev", version=1, state="revise",
                         git=dict(commits=[row] if original else [])),
                    dict(id=last, branch=retry, owner="dev", version=1, state="accepted",
                         git=dict(commits=[], parents=[row])),
                ])
            with self.subTest(original=original), checkout(self.repos, self.pid, self.cancel) as review:
                ctx = self.room.inbox.briefing("dev", direct=True, space=review, cancel=self.cancel)
                entry, = ctx["交付版本"]
                if original:
                    self.assertEqual(entry["commit"], row["commit"])
                    self.assertEqual(git(review.code / "r1", "show", entry["commit"] + ":main.py"), b"delivered\n")
                else:
                    self.assertEqual(entry["status"], "不可核实")
                    with self.assertRaises(ValueError):
                        oid(review.code / "r1", row["commit"])

    def test_direct_retry_keeps_each_repository_until_superseded(self):
        sibling = self.repo("sibling")
        self.repos.append(branches.Repository(dict(name="sibling", path=str(sibling)), 2))
        self.start([dict(owner="dev", kind="code", title="实现")])
        with self.board.transaction() as topics:
            task = topics[0]["tasks"][0]
            task["attempts"] = []
            for state, files in (("revise", ["r1/main.py", "r2/main.py"]), ("accepted", ["r1/main.py"])):
                attempt = uuid4().hex
                branch = branches.branch_name(self.pid, "dev", "T-001", task["id"], attempt)
                parents = branches.predecessors(topics[0], task)
                with checkout(self.repos, self.pid, self.cancel, branch=branch, role="dev", parents=parents) as dev:
                    for name in files:
                        (dev.code / name).write_text(f"# {name} {state}\n")
                    rows = dev.stage(files, "T-001", task)
                    dev.export(rows, self.cancel)
                    for row in rows:
                        dev.publish(row)
                    task["attempts"].append(dict(
                        id=attempt, branch=branch, owner="dev", version=1, state=state,
                        git=dict(commits=rows, parents=dev.inherited, bases=dev.describe()),
                    ))
            task["done"] = True
        first, last = task["attempts"]
        old, inherited = first["git"]["commits"]
        current, = last["git"]["commits"]

        def verify(unavailable=None):
            with checkout(self.repos, self.pid, self.cancel) as review:
                ctx = self.room.inbox.briefing("dev", direct=True, space=review, cancel=self.cancel)
                entries = ctx["交付版本"]
                self.assertEqual(len(entries), 2)
                visible = {e["key"]: e["commit"] for e in entries if e["status"] == "可核实"}
                self.assertEqual(sum(e["status"] == "不可核实" for e in entries), int(unavailable is not None))
                for row in (current, inherited):
                    folder = review.code / row["key"]
                    self.assertEqual(oid(folder), row["base"])
                    if row is unavailable:
                        self.assertNotIn(row["key"], visible)
                        with self.assertRaises(ValueError):
                            oid(folder, row["commit"])
                    else:
                        self.assertEqual(visible[row["key"]], row["commit"])
                        expected = b"# r1/main.py accepted\n" if row is current else b"# r2/main.py revise\n"
                        self.assertEqual(git(folder, "show", row["commit"] + ":main.py"), expected)
                with self.assertRaises(ValueError):
                    oid(review.code / "r1", old["commit"])

        verify()
        ref = "refs/heads/" + current["branch"]
        git(self.source, "update-ref", ref, old["commit"])
        verify(current)
        git(self.source, "update-ref", ref, current["commit"])
        with self.board.transaction() as topics:
            topics[0]["tasks"][0]["attempts"][0]["git"]["commits"] = [old]
        verify(inherited)
        with self.board.transaction() as topics:
            topics[0]["tasks"][0]["attempts"][0]["git"]["commits"] = [old, inherited]
        git(sibling, "update-ref", "-d", "refs/heads/" + inherited["branch"])
        verify(inherited)

    def test_sparse_readback_checks_new_paths_before_importing_objects(self):
        with self.task() as dev:
            new = self.publish(dev, "guide.txt", "delivered\n")
        with self.task() as dev:
            excluded = self.publish(dev, "other/secret.txt", "outside checkout\n")
        git(self.source, "sparse-checkout", "set", "--no-cone", "/main.py", "/guide.txt")
        repo = branches.Repository(self.project["repositories"][0], 1)
        with checkout([repo], self.pid, self.cancel) as review:
            review.import_ref(repo, new, readonly=True)
            with self.assertRaises(ValueError):
                review.import_ref(repo, excluded, readonly=True)
            folder = review.code / "r1"
            self.assertEqual(git(folder, "show", new["commit"] + ":guide.txt"), b"delivered\n")
            with self.assertRaises(ValueError):
                git(folder, "show", excluded["commit"] + ":other/secret.txt")

    def test_failed_integration_reopens_only_producer_and_replays_original_test(self):
        import repair
        from handoff import accepted_tips
        flow = self.start([dict(owner="dev", kind="code", title="实现"),
                           dict(owner="qa", kind="test", title="验证", after=[1])])
        test = "from main import value\nassert value == 9\n"
        command = dict(repo="r1", path=".", argv=["python3", "-m", "unittest", "test_value"])

        def produce(role, task, context):
            root = branches.CURRENT.get().code / "r1"
            retry = "保留的失败用例" in context
            if retry:
                self.assertEqual((root / "test_value.py").read_text(), test)
                case = context["保留的失败用例"]
                self.assertEqual(case["checks"], [command])
                with self.assertRaises(ValueError):
                    repair.preserve(case, ["r1/TEST_VALUE.py"], [])
            if role == "dev":
                (root / "main.py").write_text("value = 9\n" if retry else "value = 8\n")
                files = ["r1/main.py"]
            elif not retry:
                (root / "test_value.py").write_text(test)
                files = ["r1/test_value.py"]
            else:
                files = []
            # No replacement tests proposed after the failure. Replaying the original is mandatory.
            return dict(action="deliver", files=files, checks=[] if retry else [command],
                        summary="准备验收", content="等待核验", needsExecution=False)

        def run_check(space, item, stop):
            root = space.code / "r1"
            failed = (root / "test_value.py").exists() and (root / "main.py").read_text() != "value = 9\n"
            return dict(item, commit=space.starts["r1"], exit=int(failed), testRun=True)

        def assess(raw):
            item, = json.loads(raw)["待核验"]
            verdict = dict(id=item["id"], decision="accept", reason="已复测")
            if item["git"]["checks"][0]["exit"] == 1:
                self.assertEqual(item["repairCandidates"], ["v1-1"])
                verdict.update(decision="retry", fixTask="v1-1", reason="业务值错误")
            return dict(summary="复测", results=[verdict])

        with (patch("deliverables.produce", produce), patch("branch_cli.run_check", run_check),
              patch("deliverables.assess", assess)):
            flow.run()
        topic = self.board.read()[0]
        dev, qa = topic["tasks"]
        for task in (dev, qa):
            self.assertTrue(task["done"])
            self.assertEqual([a["state"] for a in task["attempts"]], ["revise", "accepted"])
        self.assertEqual(dev["repair"]["failure"], qa["attempts"][0]["id"])
        self.assertEqual(qa["attempts"][0]["git"]["checks"][0]["exit"], 1)
        self.assertEqual(qa["attempts"][1]["git"]["commits"], [])
        topic["job"] = None
        proof = dev["attempts"][-1]["git"]
        tip = proof["commits"][0]["commit"]
        proof["checks"][0]["syntaxOnly"] = True
        selected, = accepted_tips(self.pid, self.repos, topic, self.cancel)
        self.assertEqual(selected["commit"], tip)
        self.assertEqual(git(self.source, "show", tip + ":test_value.py"), test.encode())
        # A different revision's green check must not authorize this handoff.
        qa["attempts"][1]["git"]["checks"][0]["commit"] = oid(self.source)
        with self.assertRaises(ValueError):
            accepted_tips(self.pid, self.repos, topic, self.cancel)


    def test_readonly_delivery_excludes_prior_attempt_and_sparse_blobs(self):
        with self.task() as dev:
            prior = self.publish(dev, "main.py", "draft\n")
        with self.task(parents=[prior]) as dev:
            row = self.publish(dev, "main.py", "delivered\n")
        for sparse in (False, True):
            if sparse:
                git(self.source, "sparse-checkout", "set", "--no-cone", "/main.py")
            repo = branches.Repository(self.project["repositories"][0], 1)
            with self.subTest(sparse=sparse), checkout([repo], self.pid, self.cancel) as review:
                review.import_ref(repo, row, readonly=True)
                folder = review.code / "r1"
                self.assertEqual(oid(folder), row["base"])
                self.assertEqual(git(folder, "show", row["commit"] + ":main.py"), b"delivered\n")
                with self.assertRaises(ValueError):
                    oid(folder, prior["commit"])
                if sparse:
                    with self.assertRaises(ValueError):
                        git(folder, "show", row["commit"] + ":other/base")

    def test_iteration_uses_verified_descendant_in_every_checkout_and_freezes_with_source(self):
        from handoff import accepted_tips
        self.start([dict(owner="dev", kind="code", title="实现"),
                    dict(owner="qa", kind="test", title="验证", after=[1])])
        with self.board.transaction() as topics:
            topic = topics[0]
            topic["job"] = None
            for task in topic["tasks"]:
                role, attempt = task["owner"], uuid4().hex
                name = branches.branch_name(self.pid, role, topic["id"], task["id"], attempt)
                with checkout(self.repos, self.pid, self.cancel, branch=name, role=role,
                              parents=branches.predecessors(topic, task)) as work:
                    path = "main.py" if role == "dev" else "test_main.py"
                    (work.code / "r1" / path).write_text("value = 12\n")
                    commits = work.stage(["r1/" + path], topic["id"], task)
                    work.export(commits, self.cancel)
                    work.publish(commits[0])
                    test = dict(exit=0, repo="r1", commit=commits[0]["commit"],
                                argv=["python3", "-m", "unittest"], note="Ran 1 test in 0.002s · OK")
                    proof = dict(commits=commits, bases=work.describe(), parents=work.inherited, checks=[test])
                    task.update(done=True, attempts=[dict(id=attempt, owner=role, branch=name, version=1,
                                                          state="accepted", git=proof)])
        def tips():
            return accepted_tips(self.pid, self.repos, topic, self.cancel)
        selected, = tips()
        self.assertEqual(selected["commit"], commits[0]["commit"])
        with checkout(self.repos, self.pid, self.cancel, parents=[selected]) as origin:
            with self.task("qa", template=origin) as fresh:
                self.assertEqual(oid(fresh.code / "r1"), selected["commit"])
                self.assertEqual((fresh.code / "r1/main.py").read_text(), "value = 12\n")
                self.assertTrue((fresh.code / "r1/test_main.py").is_file())
                self.assertFalse(fresh.stage([], "T-002", dict(kind="test", id="v1-1")))
        self.assertEqual(oid(self.source), selected["base"])
        for invalid in (dict(exit=1), dict(commit=selected["base"]), dict(syntaxOnly=True)):
            with self.subTest(invalid=invalid):
                prior = test.copy()
                test.update(invalid)
                with self.assertRaises(ValueError):
                    tips()
                test.clear()
                test.update(prior)
        self.board.act(dict(action="idea", actor="human", title="迭代", goal="沿用前次提交",
                            continueFrom=dict(id="T-001", version=1, branch="main")))
        child = self.board.read()[0]
        self.assertEqual(child["continueFrom"], dict(id="T-001", version=1))
        self.assertEqual(child["depends"], ["T-001"])
        self.board.act(dict(action="pause", actor="dev", id="T-001", version=1, reason="接口变化"))
        self.assertEqual([t["status"] for t in self.board.read()], ["paused", "paused"])
        with self.assertRaises(ValueError):
            self.board.act(dict(action="idea", actor="human", title="过期", goal="拒绝起步",
                                continueFrom=dict(id="T-001", version=1)))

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
