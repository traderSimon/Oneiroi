"""Durable boundaries for team messages, delegated decisions and execution receipts."""
import json
from pathlib import Path
import subprocess
import tempfile
from threading import Event
import unittest
from uuid import uuid4

from board import apply, can_publish
from coordination import Coordination, MAX_CALLS
import deliverables
from meeting import Stopped, context
from projects import Projects
from roster import ACTIVE
from staffing import Staffing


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
        done = dict(data, action="complete", evidence="已核对输出")
        for stale in ("", first):
            with self.assertRaises(ValueError):
                self.board.act(dict(done, attempt=stale))
        self.assertFalse(self.board.read()[0]["tasks"][0]["done"])
        self.board.act(dict(done, attempt=second))
        task = self.board.read()[0]["tasks"][0]
        self.assertTrue(task["done"])
        self.assertEqual([a["state"] for a in task["attempts"]], ["superseded", "accepted"])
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
