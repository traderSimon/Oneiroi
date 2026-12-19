"""Persistence and race invariants for a PM conversation."""

import json
from pathlib import Path
import tempfile
from threading import Event
import unittest
from uuid import uuid4

from agents import AgentError
from pm_cli import parse_reply
from roster import ACTIVE
from projects import Projects
from staffing import Staffing


def proposal():
    return dict(
        members=[dict(id="dev", name="dev", role="工程师", scope="验证离线编辑")],
        kickoff="刷新后保留笔记。",
        summary="仅需一个开发岗位。",
    )


class IntakeTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(ACTIVE.reset, ACTIVE.set(None))
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.projects = Projects(Path(folder.name))
        self.request = dict(actor="human", id=uuid4().hex, title="笔记", brief="支持搜索", mode="codex")

    def conversation(self, respond):
        manager = Staffing(self.projects, respond)
        self.addCleanup(manager.close)
        return manager

    def perform(self, manager, op, **kw):
        return manager.dispatch({**self.request, "op": op, **kw})

    def result(self, manager):
        with manager.lock:
            active = manager.workers.get(self.request["id"])
        if active:
            active[1].join(5)
            self.assertFalse(active[1].is_alive())
        return self.perform(manager, "read")

    def test_question_survives_restart_and_replayed_answer_and_accept_create_once(self):
        def respond(data, context, note, cancel):
            if not data["replies"]:
                return dict(summary="影响选人", question="需要协作吗？", options=["个人", "团队"])
            return proposal()

        manager = self.conversation(respond)
        self.perform(manager, "start")
        asked = self.result(manager)
        self.assertEqual(asked["state"], "question")
        manager = self.conversation(respond)
        for _ in range(2):
            self.perform(manager, "answer", rev=asked["rev"], answer="仅个人")
        ready = self.result(manager)
        self.assertEqual(ready["state"], "ready")
        self.assertEqual([r["answer"] for r in ready["replies"]], ["仅个人"])
        self.perform(manager, "accept", rev=ready["rev"])
        created = self.result(manager)
        self.assertEqual(created["state"], "created")
        self.perform(manager, "accept", rev=ready["rev"])
        self.perform(manager, "start")
        self.assertEqual(len(self.projects.listing()), 2)
        tasks = self.projects.board(created["projectId"]).read()
        self.assertEqual(len(tasks), 1)
        self.assertIn("仅个人", tasks[0]["goal"])

    def test_cancelled_answer_cannot_create_or_overwrite_retried_project(self):
        blocked, release = Event(), Event()

        def respond(data, context, note, cancel):
            if not blocked.is_set():
                blocked.set()
                release.wait(5)
                return dict(proposal(), summary="迟到的方案")
            return proposal()

        manager = self.conversation(respond)
        first = self.perform(manager, "start", auto=True)
        self.assertTrue(blocked.wait(3))
        old = manager.workers[first["id"]][1]
        stopped = self.perform(manager, "cancel", attempt=first["attempt"])
        self.assertEqual(stopped["state"], "cancelled")
        self.perform(manager, "retry", rev=stopped["rev"])
        self.perform(manager, "cancel", attempt=first["attempt"])
        created = self.result(manager)
        release.set()
        old.join(3)
        self.assertEqual(self.result(manager)["state"], "created")
        self.assertEqual(self.projects.load(created["projectId"])["summary"], "仅需一个开发岗位。")
        self.assertEqual(len(self.projects.listing()), 2)

    def test_cli_error_leaves_draft_and_manual_recovery_uses_same_input(self):
        def fail(*args):
            raise AgentError("连接中断")

        manager = self.conversation(fail)
        self.perform(manager, "start", auto=True)
        failure = self.result(manager)
        self.assertEqual(failure["state"], "failed")
        self.assertEqual(len(self.projects.listing()), 1)
        self.perform(manager, "retry", rev=failure["rev"], mode="manual")
        draft = self.result(manager)
        self.assertEqual(draft["state"], "ready")
        self.assertEqual(draft["brief"], "支持搜索")
        self.assertFalse(draft["auto"])

    def test_role_id_is_the_display_name_even_if_provider_invents_a_person(self):
        result = proposal()
        result["members"][0]["name"] = "不使用"
        payload = dict(mode="codex", replies=[])
        self.assertEqual(parse_reply(json.dumps(result), payload)["members"][0]["name"], "dev")
        with self.assertRaises(AgentError):
            parse_reply(
                json.dumps(dict(question="是否继续？", action="question", summary="缺失")),
                {**payload, "decide": True},
            )
