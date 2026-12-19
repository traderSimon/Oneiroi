"""Durable boundaries for team messages, delegated decisions and execution receipts."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

import agents
import branch_cli
from board import Board, apply, can_publish
from coordination import Coordination, MAX_CALLS
import deliverables
import repair
from meeting import Stopped, context
from pm_cli import consume
from projects import Projects
from roster import ACTIVE
from staffing import Staffing
from team_mcp import my_tasks


class CorrectionGuard(unittest.TestCase):
    def test_extra_correction_requires_new_tested_work_and_new_evidence(self):
        def attempt(state, sha, reason, ran=True):
            return dict(state=state, architecture=dict(decision="retry", reason=sha + " " + reason),
                        git=dict(commits=[dict(key="r1", commit=sha)],
                                 checks=[dict(argv=["pytest"], exit=0, testRun=ran)]))

        first = attempt("revise", "a" * 40, "输出为空")
        for commit, reason, ran, expected in [("a", "未检查异常", True, False),
                                               ("b", "输出为空", True, False),
                                               ("b", "未检查异常", False, False),
                                               ("b", "未检查异常", True, True)]:
            second = attempt("submitted", commit * 40, reason, ran)
            with self.subTest(commit=commit, reason=reason, ran=ran):
                self.assertEqual(repair.new_finding(dict(kind="code", attempts=[first, second])), expected)


class ScopedScheduling(unittest.TestCase):
    def setUp(self):
        self.addCleanup(ACTIVE.reset, ACTIVE.set(None))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        registry = Projects(Path(tmp.name))
        project = registry.create(dict(title="报表", brief="导出", leadership="pm-arch",
            members=[dict(id=k, name=k, role=k, scope=k) for k in ("arch", "dev", "qa")],
            autonomy=dict(autopilot=True, branches=True)),
            inspected=[dict(name=k, path=str(Path(tmp.name) / k), directories="") for k in ("a", "b")])
        room = registry.service(project["id"])
        self.board = room.board
        tid = self.board.act(dict(action="idea", actor="human", title="导出", goal="修复文件重名"))
        spec = dict(id=tid, version=1, job="drive", actor="human", mode="codex", invited=[],
                    member=False, reason="保留原文件", teamVersion=1)
        self.flow = Coordination(room, spec, self.board.start(spec), Event())
        self.repos = [SimpleNamespace(key="r1", id="first"), SimpleNamespace(key="r2", id="second")]
        self.flow.snapshot_space = SimpleNamespace(project=project["id"], repos=self.repos)
        self.plan = dict(summary="只修复重名，可回退，不改接口", risk="local", repoKey="r2",
                         impact="仅 r2", revisit="旧文件被覆盖", reviewers=["dev"],
                         tasks=[dict(owner="dev", title="修复导出", kind="code", after=[])])

    def test_explicit_unchanged_scope_cannot_mask_another_requested_change(self):
        for extra, risk in (("", "local"), ("，但新增权限", "architecture"),
                            ("，再引入第三方依赖", "architecture"), ("，还要改 r1", "architecture")):
            with self.subTest(extra=extra):
                topics = self.board.read()
                topic, = topics
                topic["goal"] += "，不变更公共接口和权限" + extra
                plan = dict(self.plan, impact="仅 r2，保持现有文件、接口及依赖不变。")
                self.flow.plan(topics, topic, plan, None)
                self.assertEqual(topic["routing"]["risk"], risk)

    def test_selection_survives_publication_and_rejects_reassigned_key_before_retry(self):
        with self.flow.active() as (topics, topic):
            self.flow.plan(topics, topic, self.plan, None)
            self.assertEqual(topic["reviewers"], [])
            self.assertTrue(can_publish(topic))
            self.flow.publish(topics, topic, topic["routing"]["decision"])
        topic, = self.board.read()
        route = topic["routing"]
        self.assertEqual((route["risk"], route["repoKey"], route["repoId"]), ("local", "r2", "second"))
        selected, = self.flow.execution_repos(topic)
        self.assertIs(selected, self.repos[1])
        self.repos[1].id = "replacement"
        with self.assertRaises(ValueError):
            self.flow.prepare("v2-1", "重试")
        self.assertNotIn("attempts", self.board.read()[0]["tasks"][0])

    def test_unknown_key_never_defaults_to_all_repositories(self):
        for key in ("r3", " r2", "", None, ["r2"]):
            with self.subTest(key=key), self.assertRaises(ValueError):
                with self.flow.active() as (topics, topic):
                    self.flow.plan(topics, topic, dict(self.plan, repoKey=key), None)
        self.assertEqual(self.board.read()[0]["version"], 1)

    def test_legacy_single_repository_plan_keeps_implicit_scope(self):
        with self.flow.active() as (topics, topic):
            ACTIVE.get()["repositories"].pop()
            self.repos.pop()
            self.plan.pop("repoKey")
            self.plan["impact"] = "仅导出"
            self.flow.plan(topics, topic, self.plan, None)
            self.assertTrue(can_publish(topic))
            self.assertNotIn("repoKey", topic["routing"])
            self.assertEqual(self.flow.execution_repos(topic), self.repos)

    def test_revised_selection_keeps_objector_and_arch(self):
        topics = self.board.read()
        topic, = topics
        topic["reviews"]["qa"] = dict(verdict="change", reason="会覆盖旧文件")
        self.flow.plan(topics, topic, self.plan, None)
        self.assertEqual(topic["reviewers"], ["arch", "qa", "dev"])
        self.assertFalse(can_publish(topic))

    def verify_direct(self, checks):
        self.flow.snapshot_space.import_ref = lambda repo, row: None
        with self.flow.active() as (topics, topic):
            self.flow.plan(topics, topic, self.plan, None)
            self.assertEqual(topic["reviewers"], [])
            self.flow.publish(topics, topic, topic["routing"]["decision"])
            task, = topic["tasks"]
            commit = dict(key="r2", repoId="second", repository="b", branch="dev", base="a" * 40, commit="b" * 40)
            result = dict(summary="修复导出", content="调整重名逻辑", needsExecution=False)
            runs = [dict(repo="r2", commit=commit["commit"], exit=0, testRun=True) | row for row in checks]
            artifact = branch_cli.receipt(task, result, [commit], runs, [])
            artifact["path"] = "delivery.md"
            proof = dict(commits=[commit], parents=[], checks=runs, replayGap=artifact["replayGap"])
            task["attempts"] = [dict(id=uuid4().hex, state="submitted", git=proof, file=artifact)]
        approval = dict(summary="已通过", results=[dict(id="v2-1", decision="accept", reason="已检查")])
        with patch.object(deliverables, "assess", return_value=approval):
            self.flow.verify(False)
        task, = self.board.read()[0]["tasks"]
        return task

    def test_pm_cannot_accept_supplementary_checks_as_direct_delivery(self):
        # One valid test would be enough to close the task. Each zero-exit row below must be excluded.
        commands = [
            "node --check export.js", "go build ./...", "npm run build", "cargo check", "cargo test --no-run",
            "pytest --collect-only", "go test -c", "go test -list .", "go test -list=.", "go test -args -test.list=.",
            "go test -count=0", "go test --count 0", "go test -args -test.count=0",
        ]
        for flag in ("-n", "-sn", "--just-print", "-i", "-si", "--ignore-errors", "-sh", "-hs",
                     "-sBhk", "-sv", "--hel", "--vers", "-Wtest", "--assume-new=test"):
            commands.append("make test " + flag)
        task = self.verify_direct([dict(argv=command.split()) for command in commands])
        self.assertFalse(task["done"])
        self.assertEqual(task["attempts"][-1]["state"], "external")
        self.assertIn("实际测试", task["attempts"][-1]["detail"])

    def test_directory_verbosity_and_positive_count_can_still_supply_evidence(self):
        for command in ("make test -Ctests", "make test -sCchecks", "make test --silent --directory=checks -j2",
                        "go test -count=1 ./..."):
            with self.subTest(command=command):
                self.assertTrue(branch_cli.functional_test(dict(argv=command.split(), testRun=True)))

    def test_other_repository_test_cannot_cover_selected_build(self):
        task = self.verify_direct([dict(argv=["go", "build"]), dict(repo="r1", argv=["go", "test"])])
        self.assertFalse(task["done"])

    def test_passing_test_cannot_override_a_failed_check(self):
        task = self.verify_direct([dict(argv=["go", "test"]), dict(argv=["go", "test", "./..."], exit=1)])
        self.assertFalse(task["done"])

    def test_pm_accepts_direct_code_after_selected_repository_test(self):
        self.plan["impact"] = "仅 r2，不引入第三方依赖"
        task = self.verify_direct([dict(argv=["go", "build", "./..."]), dict(argv=["go", "test", "./..."])])
        self.assertTrue(task["done"])
        self.assertEqual(task["attempts"][-1]["state"], "accepted")

    def test_ambiguous_or_risky_local_plan_requires_arch_agreement(self):
        unscoped = {k: v for k, v in self.plan.items() if k != "repoKey"}
        for plan in (unscoped, dict(self.plan, revisit=""), dict(self.plan, impact="修改对外接口"),
                     dict(self.plan, summary="同时改 r1 和 r2"), dict(self.plan, summary="新增权限"),
                     dict(self.plan, summary="不可回退"), dict(self.plan, summary="无法撤回"),
                     dict(self.plan, impact="新增第三方依赖"),
                     dict(self.plan, tasks=[dict(self.plan["tasks"][0], kind="test")])):
            with self.subTest(plan=plan):
                topics = self.board.read()
                topic, = topics
                self.flow.plan(topics, topic, plan, None)
                self.assertIn("arch", topic["reviewers"])
                topic["reviews"] = dict(dev=dict(verdict="agree"), arch=dict(verdict="unaffected"))
                self.assertFalse(can_publish(topic))


class CoordinationBoundaries(unittest.TestCase):
    def setUp(self):
        self.addCleanup(ACTIVE.reset, ACTIVE.set(None))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.registry = Projects(self.home)
        self.project = dict(
            title="报表", brief="处理导出重名", members=[
                dict(id=k, name=k, role=k, scope="负责 " + k) for k in ("dev", "qa", "ops")
            ], autonomy=dict(autopilot=True, staffing=True, talk=True)
        )
        self.pid = self.registry.create(self.project)["id"]
        self.room = self.registry.service(self.pid)
        self.board = self.room.board
        tid = self.board.act(dict(action="open", actor="human", goal="导出时保留旧文件", title="导出",
                                  tasks=[dict(owner="dev", title="编写样例")], reviewers=["qa"]))
        self.target = dict(id=tid, version=1)

    def flow(self, actor="human", **extra):
        spec = dict(**self.target, job="drive", actor=actor, mode="codex", invited=[],
                    member=actor != "human", reason="解决重名问题", teamVersion=1)
        spec.update(extra)
        key = self.board.start(spec)
        return Coordination(self.room, spec, key, Event())

    def publish(self):
        self.board.act(dict(**self.target, actor="qa", action="review", verdict="agree", reason="可复查"))
        self.board.act(dict(**self.target, actor="pm", action="publish", conclusion="保留旧文件",
                            impact="仅导出路径", revisit="旧文件丢失时"))

    def reject_start(self, request):
        before = self.board.read()
        with self.assertRaises(ValueError):
            self.board.start_task(request)
        self.assertEqual(self.board.read(), before)

    def test_mail_does_not_require_a_topic_and_does_not_leak_between_members_or_teams(self):
        other = self.registry.create(self.project)["id"]
        box = self.registry.service(other).inbox
        self.assertEqual(box.board.read(), [])
        message = box.send(dict(actor="dev", to="qa", body="请确认后缀"))
        question = box.post("qa", "dev", "是否保留历史版本", "question")
        with self.assertRaises(ValueError):
            box.answer(question, "ops", "不可代答", "")
        box.answer(question, "dev", "是", "")
        with self.assertRaises(ValueError):
            box.answer(question, "dev", "不能重复", "")
        self.assertFalse(box.items("pm")["items"])
        self.assertEqual(box.items("qa")["items"][-1]["id"], message)
        self.registry.revise_settings(other, dict(teamVersion=1, autonomy=dict(talk=False)))
        with self.assertRaises(ValueError):
            box.send(dict(actor="qa", to="dev", body="仍需确认", ask=True))
        broadcast = box.send(dict(actor="qa", to="all", body="已保留后缀"))
        self.assertEqual([x["id"] for x in box.items("ops")["items"]], [broadcast])
        restored = Projects(self.home)
        self.assertEqual(restored.service(other).inbox.items()["items"], box.items()["items"])
        self.assertEqual(restored.service(self.pid).inbox.items("dev")["items"], [])

    def test_pm_can_see_team_work_without_receiving_other_members_direct_conversations(self):
        self.publish()
        box = self.room.inbox
        box.post("human", "qa", "仅发给 QA")
        box.post("dev", "qa", "同事的定向消息")
        box.post("human", "pm", "只给 PM")
        self.assertEqual([m["body"] for m in box.items(peer="qa")["items"]], ["仅发给 QA"])
        with self.assertRaises(ValueError):
            box.items("dev", peer="qa")
        pm = box.briefing("pm", direct=True)
        self.assertEqual([(x["owner"], x["id"]) for x in pm["团队任务"]], [("dev", "v1-1")])
        self.assertNotIn("仅发给 QA", str(pm))
        self.assertNotIn("同事的定向消息", str(pm))
        qa = box.briefing("qa", direct=True)
        self.assertFalse(qa["本人任务"])
        self.assertNotIn("团队任务", qa)
        self.assertNotIn("只给 PM", str(qa))

    def test_objections_survive_reassignment_without_leaking_votes_to_independent_review(self):
        self.board.act(dict(**self.target, actor="qa", action="review", verdict="change", reason="会覆盖旧版"))
        flow = self.flow()
        with flow.active() as (topics, topic):
            flow.plan(topics, topic, dict(summary="重名时递增序号", reviewers=["dev"],
                      tasks=[dict(owner="dev", title="编写样例")],
                      team=dict(add=[], remove=[], set=[], reason="")), True)
            self.assertEqual(topic["reviewers"], ["qa", "dev"])
            self.assertEqual(topic["archive"][0]["reviews"]["qa"]["verdict"], "change")
            self.assertFalse(topic["reviews"])
            apply(topics, dict(id=topic["id"], version=2, action="review", actor="dev",
                               verdict="agree", reason="可以实现"))
            self.assertFalse(can_publish(topic))
            self.assertNotIn("各领域意见", json.loads(context(topics, topic)))
            self.assertIn("dev", json.loads(context(topics, topic, True))["各领域意见"])

    def test_autonomous_plan_keeps_long_acceptance_criteria_across_revisions(self):
        flow = self.flow()
        body = "修改导出路径。" + "甲" * 300 + "最后验证历史文件未覆盖"
        plan = dict(summary="交付独立副本", reviewers=["qa"], topic="导出",
                    tasks=[dict(owner="dev", title=body, requirements="另查并发保存")])
        with flow.active() as (topics, topic):
            flow.plan(topics, topic, plan, None)
        topic = self.board.read()[0]
        self.assertEqual(topic["tasks"][0]["title"], "修改导出路径")
        self.assertEqual(topic["tasks"][0]["requirements"], body + "\n另查并发保存")
        self.assertEqual(json.loads(context([topic], topic))["任务"][0]["requirements"], body + "\n另查并发保存")

    def test_call_limit_and_replaced_or_revoked_runs_cannot_start_work(self):
        flow = self.flow()
        with flow.active() as (_, topic):
            topic["progress"]["used"] = MAX_CALLS - 1
        self.assertEqual(flow.call("dev", "最后一个", lambda: 7), 7)
        with self.assertRaises(ValueError):
            flow.call("qa", "超额", self.fail)
        self.room.stop(dict(actor="human", key=flow.key, **self.target))
        next_flow = self.flow()
        with self.assertRaises(Stopped):
            flow.call("dev", "失效", self.fail)
        self.registry.revise_settings(self.pid, dict(teamVersion=1, autonomy={}))
        with self.assertRaises(ValueError):
            next_flow.call("dev", "已撤回", self.fail)

    def test_only_involved_members_can_initiate_once_or_resolve_a_human_question(self):
        with self.assertRaises(ValueError):
            self.flow("ops")
        flow = self.flow("dev")
        with flow.active() as (_, t):
            t["job"] = None
        with self.assertRaises(ValueError):
            self.flow("qa")
        follow = self.flow()
        with follow.active() as (_, t):
            follow.question(t, dict(question="保留哪些格式？", options=["文本", "表格"]))
        with self.assertRaises(ValueError):
            self.flow("pm", answer="表格")
        self.flow(answer="文本")
        answer = self.board.read()[0]["progress"]["answers"][-1]
        self.assertEqual((answer["answer"], answer["options"]["2"]), ("文本", "表格"))

    def test_plan_limit_keeps_objections_without_assigning_a_technical_decision_to_owner(self):
        flow = self.flow()
        with flow.active() as (topics, t):
            apply(topics, dict(**self.target, actor="qa", action="review",
                               verdict="change", reason="导出仍会覆盖同名文件"))
            t["progress"]["plans"] = 3
        self.assertFalse(flow.decide())
        t = self.board.read()[0]
        self.assertIsNone(t["job"])
        self.assertFalse(t["canPublish"])
        self.assertEqual(t["progress"]["phase"], "blocked")
        self.assertIn("导出仍会覆盖同名文件", t["progress"]["summary"])
        self.assertFalse(t["progress"]["question"])
        self.assertFalse(any(m["to"] == "human" for m in t["messages"]))

    def test_concurrent_start_keeps_one_receipt_across_restart(self):
        self.publish()
        data = dict(**self.target, actor="dev", task="v1-1")
        with patch("board.now", return_value="2026-12-19T09:00:00+08:00"):
            attempt = self.board.claim(dict(data, executor="isolated"))["attempt"]
        request = dict(data, attempt=attempt)
        with patch("board.now", return_value="2026-12-19T09:05:00+08:00"), ThreadPoolExecutor(2) as pool:
            first, duplicate = pool.map(self.board.start_task, [request, request])
        self.assertEqual(first, duplicate)
        self.assertEqual(first["executionStartedAt"], "2026-12-19T09:05:00+08:00")
        before = self.board.read()
        record, = before[0]["tasks"][0]["attempts"]
        self.assertEqual(record["claimedAt"], "2026-12-19T09:00:00+08:00")
        self.assertEqual(record["started"], record["claimedAt"])
        self.assertEqual(record["executionStartedAt"], first["executionStartedAt"])
        self.assertEqual([m["kind"] for m in before[0]["messages"]].count("task_start"), 1)
        self.board = Board(self.board.path)
        with patch("board.now", return_value="2026-12-19T09:30:00+08:00"):
            self.assertEqual(self.board.start_task(request), first)
        self.assertEqual(self.board.read(), before)
        self.board.act(dict(request, action="complete", evidence="输出已核对"))
        self.reject_start(request)

    def test_start_requires_the_current_owners_matching_claim(self):
        self.publish()
        data = dict(**self.target, actor="dev", task="v1-1")
        self.reject_start(dict(data, attempt="unknown"))
        request = dict(data, attempt=self.board.claim(dict(data, executor="isolated"))["attempt"])
        for invalid in (dict(project="demo"), dict(actor="qa"), dict(version=True), dict(version=1.0),
                        dict(task="v1-2"), dict(attempt="")):
            with self.subTest(invalid=invalid):
                self.reject_start(dict(request, **invalid))
        self.board.start_task(request)
        claim = self.board.read()[0]["tasks"][0]["attempts"][0]
        conflicts = (dict(project="demo"), dict(topic="T-002"), dict(task="v1-2"), dict(owner="qa"),
                     dict(version=2), dict(version=True), dict(state="working"), dict(state="external"))
        unbound = {k: v for k, v in claim.items() if k not in ("project", "topic", "task")}
        for invalid in [unbound, *(dict(claim, **change) for change in conflicts)]:
            with self.subTest(invalid=invalid):
                with self.board.transaction() as topics:
                    topics[0]["tasks"][0]["attempts"] = [invalid]
                self.reject_start(request)
                with self.assertRaises(ValueError):
                    self.board.act(dict(request, action="complete", evidence="不匹配"))

    def test_legacy_claim_can_deliver_without_inventing_start_evidence(self):
        self.publish()
        old = dict(id=uuid4().hex, owner="dev", version=1, state="claimed", profile="外部执行端 · old",
                   started="2026-12-18T10:00:00+08:00", detail="已确认接手，等待执行端提交证据")
        with self.board.transaction() as topics:
            topics[0]["tasks"][0]["attempts"] = [old]
        request = dict(**self.target, actor="dev", task="v1-1", attempt=old["id"])
        self.reject_start(request)
        task = my_tasks(self.board.read(), "dev", 0, {})["items"][0]["tasks"][0]
        self.assertEqual(task["latest"], old)
        self.board.act(dict(request, action="complete", evidence="旧客户端已核对"))
        done = my_tasks(self.board.read(), "dev", 0, {})["items"][0]["tasks"][0]
        self.assertEqual((done["done"], done["evidence"]), (True, "旧客户端已核对"))
        self.assertTrue(done["at"])
        self.assertNotIn("executionStartedAt", done["latest"])

    def test_same_owner_retry_requires_its_own_start(self):
        self.publish()
        data = dict(**self.target, actor="dev", task="v1-1", executor="isolated")
        first = self.board.claim(data)
        old = dict(first, actor="dev")
        started = self.board.start_task(old)
        second = self.board.claim(dict(data, previous=first["attempt"]))
        self.reject_start(old)
        task = my_tasks(self.board.read(), "dev", 0, {})["items"][0]["tasks"][0]
        self.assertEqual(task["latest"]["id"], second["attempt"])
        self.assertNotIn("executionStartedAt", task["latest"])
        self.board.start_task(dict(second, actor="dev"))
        self.reject_start(old)
        topic = self.board.read()[0]
        a, b = topic["tasks"][0]["attempts"]
        self.assertEqual((a["state"], a["executionStartedAt"]), ("superseded", started["executionStartedAt"]))
        self.assertEqual(b["state"], "claimed")
        self.assertEqual([m["kind"] for m in topic["messages"]].count("task_start"), 2)

    def test_pause_and_reassignment_do_not_revive_an_old_start(self):
        self.publish()
        first = self.board.claim(dict(**self.target, actor="dev", task="v1-1", executor="isolated"))
        old = dict(first, actor="dev")
        started = self.board.start_task(old)
        self.board.act(dict(**self.target, action="pause", actor="qa", reason="旧样例无效"))
        self.reject_start(old)
        self.board.act(dict(**self.target, actor="pm", action="revise", summary="请运维重做样例",
                            tasks=[dict(owner="ops", title="新样例")], reviewers=["qa"]))
        self.target["version"] = 2
        self.publish()
        second = self.board.claim(dict(**self.target, actor="ops", task="v2-1", executor="new"))
        for stale in (old, dict(second, actor="dev"), dict(second, actor="ops", attempt=first["attempt"])):
            self.reject_start(stale)
        topic = self.board.read()[0]
        archived = topic["archive"][0]["tasks"][0]["attempts"][0]
        self.assertEqual(archived["executionStartedAt"], started["executionStartedAt"])
        self.assertNotIn("executionStartedAt", topic["tasks"][0]["attempts"][0])
        self.board.start_task(dict(second, actor="ops"))
        self.reject_start(old)

    def test_report_is_rechecked_inside_the_delivery_transaction(self):
        self.publish()
        attempt = uuid4().hex
        sha = "c" * 40
        with self.board.transaction() as topics:
            topics[0]["tasks"][0]["attempts"] = [
                dict(id=attempt, owner="dev", version=1, state="external", git=dict(commits=[dict(commit=sha)]))]
        record = dict(format="oneiroi-verification-v1", project=self.pid, topic=self.target["id"], owner="dev",
                      task="v1-1", attempt=attempt, commits=[sha], version=1, exit=0,
                      command="python3 -m unittest", summary="已复核")
        spec = dict(**self.target, action="complete", actor="human", task="v1-1", attempt=attempt, evidence="复核记录")
        for key, value in (("attempt", uuid4().hex), ("version", 2), ("project", "demo"),
                           ("exit", 1), ("exit", False), ("owner", "qa"), ("commits", []), ("commits", ["d"*40])):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.board.act(dict(spec, report={**record, key: value}))
            self.assertFalse(self.board.read()[0]["tasks"][0]["done"])
        self.board.act(dict(spec, report=record))
        task = self.board.read()[0]["tasks"][0]
        self.assertEqual(task["externalCheck"]["confirmedBy"], "human")
        self.assertTrue(task["done"])

    def test_manual_and_external_receipts_cannot_skip_an_unfinished_dependency(self):
        topic = self.board.act(dict(action="open", actor="human", goal="复测", title="测试", reviewers=["qa"],
                                   tasks=[dict(owner="dev", title="实现"), dict(owner="qa", title="复测", after=[1])]))
        target = dict(id=topic, version=1)
        self.board.act(dict(**target, actor="qa", action="review", verdict="agree", reason="可行"))
        self.board.act(dict(**target, actor="pm", action="publish", conclusion="已核对", impact="测试", revisit="缺陷"))
        claim = dict(**target, actor="qa", task="v1-2", executor="qa")
        with self.assertRaisesRegex(ValueError, "前置"):
            self.board.claim(claim)
        with self.assertRaisesRegex(ValueError, "前置"):
            self.board.act(dict(claim, actor="human", action="complete", evidence="提前登记"))
        self.board.act(dict(**target, actor="dev", task="v1-1", action="complete", evidence="验收样例"))
        self.board.start_task(dict(**self.board.claim(claim), actor="qa"))

    def test_superseded_executor_cannot_close_a_task_or_claim_a_stale_attempt(self):
        data = dict(**self.target, actor="dev", task="v1-1", executor="isolated")
        with self.assertRaises(ValueError):
            self.board.claim(data)
        self.publish()
        with self.assertRaises(ValueError):
            self.board.claim({**data, "actor": "qa"})
        first = self.board.claim(data)["attempt"]
        with self.assertRaises(ValueError):
            self.board.claim(data)
        second = self.board.claim(dict(data, previous=first))["attempt"]
        self.reject_start(dict(data, attempt=first))
        done = dict(data, action="complete", evidence="已核对输出")
        for stale in ("", first):
            with self.assertRaises(ValueError):
                self.board.act(dict(done, attempt=stale))
        self.assertFalse(self.board.read()[0]["tasks"][0]["done"])
        self.board.act(dict(done, attempt=second))
        task = self.board.read()[0]["tasks"][0]
        self.assertTrue(task["done"])
        self.assertEqual([a["state"] for a in task["attempts"]], ["superseded", "accepted"])
        self.assertNotIn("executionStartedAt", task["attempts"][-1])
        self.assertNotIn("attempts", json.loads(context(self.board.read(), self.board.read()[0]))["任务"][0])

    def test_drafts_are_immutable_and_cannot_escape_member_workspace(self):
        root = self.board.path.parent
        file = dict(content="  1\n", format="json", summary="小样", needsExecution=False)
        key = uuid4().hex
        artifact = deliverables.store(root, "dev", key, file)
        self.assertEqual((root / artifact["path"]).read_bytes(), b"  1\n")
        with self.assertRaises(FileExistsError):
            deliverables.store(root, "dev", key, file)
        with self.assertRaises(ValueError):
            deliverables.store(root, "dev", uuid4().hex, dict(file, format="../txt"))
        folder = root / "people" / "qa" / "workspace"
        folder.rmdir()
        folder.symlink_to(root / "people" / "dev" / "workspace")
        with self.assertRaises(ValueError):
            deliverables.store(root, "qa", uuid4().hex, file)

    def test_new_repositories_do_not_inherit_autonomous_source_access(self):
        self.registry.revise_settings(self.pid, dict(teamVersion=1, autonomy=dict(autopilot=True, sources=True)))
        repo = self.home / "new"
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        updated = self.registry.repositories(self.pid, dict(previous=[], repos=[str(repo)]))
        self.assertFalse(updated["autonomy"]["sources"])
        self.assertTrue(updated["autonomy"]["autopilot"])
        self.assertEqual(updated["teamVersion"], 3)

    def test_old_numeric_answers_have_meaning_after_restart_with_no_automatic_opt_in(self):
        key = uuid4().hex
        folder = self.home / "intakes"
        folder.mkdir()
        old = self.registry.create(dict(self.project, autonomy={}, kickoff="启动"))["id"]
        (folder / (key + ".json")).write_text(json.dumps(dict(id=key, projectId=old, state="created",
            replies=[dict(question="格式", options=["普通文本", "表格"], answer="1和2")])))
        restored = Projects(self.home)
        Staffing(restored)
        self.assertFalse(restored.load(old)["autonomy"].get("autopilot"))
        saved = restored.board(old).read()
        self.assertIsNone(saved[0]["job"])
        inputs = json.loads(context(saved, saved[0]))["组队确认（数字对应选项编号）"][0]
        self.assertEqual((inputs["answer"], inputs["options"]["2"]), ("1和2", "表格"))

    def test_files_are_fetched_on_demand_and_old_versions_require_the_operator(self):
        self.publish()
        record = dict(id=uuid4().hex, state="external", owner="dev", version=1)
        record["file"] = deliverables.store(self.board.path.parent, "dev", record["id"], dict(
            content="样" * 8001, summary="导出样例", format="txt", needsExecution=True))
        with self.board.transaction() as topics:
            topics[0]["tasks"][0]["attempts"] = [record]
        request = dict(**self.target, task="v1-1", attempt=record["id"])
        with self.assertRaises(ValueError):
            self.board.act(dict(request, action="complete", actor="dev", evidence="没有接手"))
        self.assertNotIn("content", self.board.read(metadata_only=True)[0]["tasks"][0]["attempts"][0]["file"])
        topic = self.board.read()[0]
        self.assertEqual(next(deliverables.summaries(topic))["attempt"], record["id"])
        self.assertEqual(deliverables.read(topic, request)["next_offset"], 8000)
        self.assertEqual(deliverables.read(topic, dict(request, offset=8000))["text"], "样")
        self.board.act(dict(**self.target, actor="pm", action="revise", summary="调整格式",
                            tasks=[dict(owner="dev", title="新样例")], reviewers=["qa"]))
        topic = self.board.read()[0]
        with self.assertRaises(ValueError):
            deliverables.read(topic, request)
        self.assertEqual(deliverables.read(topic, request, operator=True)["text"], "样" * 8001)

    def test_waiting_drives_start_in_order_once_and_skip_canceled_or_paused_requests(self):
        self.room.capacity = 1
        gate = Event()
        calls = []
        workers = []

        def answer(goal, *_):
            calls.append((ACTIVE.get()["id"], goal))
            if goal == "first":
                gate.wait(timeout=10)
            return dict(action="ask", question="需确认兼容期")

        with patch.object(agents, "available", return_value={"codex": True}), \
                patch.object(deliverables, "lead", side_effect=answer):
            for name in ("first", "second", "canceled", "paused", "last"):
                key = self.board.act(dict(action="idea", actor="human", title=name, goal=name))
                self.registry.begin(self.pid, key, 1, "human", name)
            try:
                topics = {t["goal"]: t for t in self.board.read()}
                self.assertEqual(self.room.schedule()["waiting"], ["T-003", "T-004", "T-005", "T-006"])
                second = topics["second"]
                self.assertEqual((second["progress"]["used"], second["tasks"], second["reviewers"]), (0, [], []))
                with self.assertRaises(ValueError):
                    self.registry.begin(self.pid, second["id"], 1, "human", "duplicate")
                item = topics["canceled"]
                self.room.stop(dict(actor="human", id=item["id"], key=item["job"]["key"]))
                self.board.act(dict(action="pause", actor="human", id=topics["paused"]["id"], version=1,
                                    reason="上游契约失效"))
                self.room.prune()
                self.assertEqual(self.room.schedule()["waiting"], ["T-003", "T-006"])
                self.registry.create(self.project)
            finally:
                gate.set()
            for _ in range(3):
                with self.room.lock:
                    workers = [worker for _, worker in self.room.jobs.values()]
                for worker in workers:
                    worker.join(timeout=5)
            self.assertEqual(calls, [(self.pid, name) for name in ("first", "second", "last")])
            self.assertFalse(self.room.schedule()["waiting"])
            self.assertFalse(any(t["job"] for t in self.board.read()))

    def test_no_implicit_restart_or_spend_after_queue_interruption_or_revocation(self):
        self.room.capacity = 0
        with patch.object(agents, "available", return_value={"codex": True}):
            self.registry.begin(self.pid, self.target["id"], 1, "human", "等待授权")
            self.registry.revise_settings(self.pid, dict(teamVersion=1, autonomy={}))
            self.assertEqual(self.room.schedule()["waiting"], [])
            self.assertIsNone(self.board.read()[0]["job"])
            self.registry.revise_settings(self.pid, dict(teamVersion=2, autonomy=dict(autopilot=True)))
            self.registry.begin(self.pid, self.target["id"], 1, "human", "新请求")
            self.assertTrue(self.board.read()[0]["job"]["queued"])
        self.assertTrue(Board(self.board.path).read()[0]["job"]["queued"])
        restored = Board(self.board.path, recover=True).read()[0]
        self.assertIsNone(restored["job"])
        self.assertEqual(restored["progress"]["used"], 0)
        self.assertEqual(restored["progress"]["phase"], "stopped")

    def test_work_signals_belong_to_actual_executor_and_count_only_completions(self):
        self.publish()
        flow = self.flow()
        def output(role, task, ctx):
            notify = agents.MILESTONE.get()
            notify("waiting", "")
            self.assertNotIn("executed", self.board.read()[0]["tasks"][0]["attempts"][0])
            notify("turn", "")
            notify("shell", "start")
            notify("shell", "done")
            notify("edit", "done")
            notify("reconnect", "")
            return dict(action="blocked", reason="需要复核")
        with patch("deliverables.produce", output):
            flow.run()
        topic = self.board.read()[0]
        record = topic["tasks"][0]["attempts"][0]
        self.assertEqual((record["operations"], record["edits"]), (1, 1))
        self.assertTrue(record["started"] <= record["executed"] <= record["returned"])
        self.assertFalse(topic["progress"]["active"])

    def test_progress_exposes_only_known_public_events_and_returns_only_final_output(self):
        events = [
            {"type": "thread.started", "thread_id": "not-public"},
            {"type": "turn.started"},
            {"type": "error", "message": "Reconnecting not-public"},
            {"type": "item.started", "item": {"type": "command_execution", "command": "not-public"}},
            {"type": "item.completed", "item": {"type": "command_execution", "output": "not-public"}},
            {"type": "item.completed", "item": {"type": "file_change", "path": "not-public"}},
            {"type": "item.completed", "item": {"type": "reasoning", "text": "not-public"}},
            {"type": "item.completed", "item": {"type": "agent_message", "text": "result"}},
        ]
        notices = []
        with subprocess.Popen([sys.executable, "-c", "import sys; sys.stdout.write(sys.argv[1])",
                               "\n".join(json.dumps(x) for x in events)], stdout=subprocess.PIPE) as child:
            answer, _ = consume(child, "codex", lambda event, note: notices.append((event, note)), Event(), 5)
        self.assertEqual(answer, "result")
        self.assertEqual([event for event, _ in notices],
                         ["waiting", "turn", "reconnect", "shell", "shell", "edit", "response"])
        self.assertEqual(notices[3:6], [("shell", "start"), ("shell", "done"), ("edit", "done")])
        self.assertNotIn("not-public", repr(notices))
