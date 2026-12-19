"""Offline regressions for meeting orchestration and SQLite write-back."""
from collections import Counter
import json
from pathlib import Path
import tempfile
from threading import Barrier
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import agents
from board import Board, find
import meeting


class TestMeeting(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "team.db"
        self.board = Board(self.path)
        self.meetings = meeting.Meetings(self.board)
        self.spec = dict(summary="保留原顺序", reviewers=["arch", "qa"],
                         tasks=[dict(owner="dev", title="实现书签排序")])
        self.key = self.board.act(dict(action="open", actor="pm", title="书签",
                                       goal="提供排序选项", **self.spec))
        self.minutes = dict(conclusion="按需排序", impact="书签列表", revisit="加入跨端同步时")
        self.stub(agents, "available", return_value={"codex": True, "claude": False})
        self.plan = self.stub(agents, "plan", return_value={
            **self.spec, "summary": "使用稳定排序", "topic": "书签"})
        self.review = self.stub(agents, "review", return_value={
            "verdict": "agree", "reason": "同名条目顺序稳定"})
        self.summarize = self.stub(agents, "summarize", return_value=self.minutes)
        # Await the coordinator deterministically. Its review pool still uses real threads.
        self.stub(meeting, "Thread", side_effect=lambda target, args, daemon:
                  SimpleNamespace(start=lambda: target(*args)))

    def stub(self, target, name, **kwargs):
        p = patch.object(target, name, **kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def topic(self):
        return find(self.board.read(), self.key)

    def config(self, job="review", **overrides):
        return dict({"id": self.key, "actor": "human", "mode": "codex",
                     "job": job, "version": 1}, **overrides)

    def start(self, job="review", **overrides):
        self.meetings.start(self.config(job, **overrides))

    def pause(self):
        self.board.act(dict(action="pause", id=self.key, actor="human",
                            version=1, reason="产品需求变更"))

    def test_only_operator_can_launch_and_no_synthetic_fallback(self):
        for data in ({"actor": "pm"}, {"mode": "claude"}, {"mode": "demo"},
                     {"version": 99}, {"job": "unknown"}):
            with self.assertRaises(ValueError):
                self.start(**data)
        self.start("minutes")
        self.plan.assert_not_called()
        self.review.assert_not_called()
        self.summarize.assert_not_called()
        topic = self.topic()
        self.assertTrue(topic["error"])
        self.assertFalse(topic["decisions"])
        self.assertIsNone(topic["job"])

    def test_plan_creates_new_version_without_auto_publication(self):
        self.start("plan")
        self.plan.assert_called_once()
        self.assertEqual(self.review.call_count, 2)
        self.summarize.assert_called_once()
        topic = self.topic()
        self.assertEqual(topic["archive"][0]["summary"], self.spec["summary"])
        self.assertEqual((topic["version"], topic["summary"]), (2, "使用稳定排序"))
        self.assertEqual([v["version"] for v in topic["reviews"].values()], [2, 2])
        self.assertEqual(topic["status"], "review")
        self.assertTrue(topic["canPublish"])
        self.assertEqual(topic["decisions"], [])
        self.assertEqual(topic["minutes"], self.minutes)
        self.assertEqual([d["version"] for d in topic["drafts"]], [2])
        self.assertIsNone(topic["job"])

    def test_objection_triggers_exactly_one_peer_round(self):
        def opinion(mode, seat, goal, context):
            round_two = "各领域意见" in json.loads(context)
            if seat == "qa":
                return dict(verdict="change", reason="仍缺回归用例" if round_two else "同名冲突")
            return dict(verdict="agree", reason="已考虑同名冲突" if round_two else "按需启用")

        self.review.side_effect = opinion
        self.start()
        calls = self.review.call_args_list
        self.assertEqual(len(calls), 4)
        for group in (calls[:2], calls[2:]):
            self.assertCountEqual([c.args[1] for c in group], ["qa", "arch"])
        for call in calls[:2]:
            self.assertNotIn("各领域意见", json.loads(call.args[3]))
        for call in calls[2:]:
            prior = json.loads(call.args[3])["各领域意见"]
            self.assertEqual(prior["arch"]["reason"], "按需启用")
            self.assertEqual(prior["qa"]["reason"], "同名冲突")
        topic = self.topic()
        self.assertEqual(topic["reviews"]["qa"]["verdict"], "change")
        self.assertFalse(topic["canPublish"])
        self.assertEqual(len([m for m in topic["messages"] if m["kind"] == "change"]), 2)
        self.summarize.assert_called_once()
        final = json.loads(self.summarize.call_args.args[2])["各领域意见"]
        self.assertEqual(final["qa"]["reason"], "仍缺回归用例")
        self.assertEqual(final["arch"]["reason"], "已考虑同名冲突")

    def test_failure_first_does_not_discard_later_success_and_retry_fills_gap(self):
        def fail_arch(mode, seat, goal, context):
            if seat == "arch":
                raise agents.AgentError("架构评审超时")
            return {"verdict": "agree", "reason": "已核对同名书签"}

        self.review.side_effect = fail_arch
        # Force the failed future to be consumed first regardless of OS scheduling.
        with patch.object(meeting, "as_completed", side_effect=lambda pending: list(pending)):
            self.start()
        self.assertEqual(self.review.call_count, 2)
        self.summarize.assert_not_called()
        topic = self.topic()
        self.assertIsNone(topic["job"])
        self.assertTrue(topic["error"])
        self.assertEqual(set(topic["reviews"]), {"qa"})
        self.assertFalse(topic["canPublish"])
        self.assertEqual(topic["drafts"], [])
        self.assertIsNone(topic["minutes"])
        self.review.side_effect = None
        self.start()
        self.assertEqual(Counter(c.args[1] for c in self.review.call_args_list),
                         {"arch": 2, "qa": 1})
        self.assertTrue(self.topic()["canPublish"])
        self.assertFalse(self.topic()["error"])
        self.summarize.assert_called_once()

    def test_minutes_retry_does_not_repeat_reviews_or_invent_notes(self):
        self.summarize.side_effect = agents.AgentError("未取得纪要")
        self.start()
        topic = self.topic()
        self.assertIsNone(topic["job"])
        self.assertTrue(topic["error"])
        self.assertEqual(set(topic["reviews"]), {"qa", "arch"})
        self.assertIsNone(topic["minutes"])
        self.assertEqual(topic["drafts"], [])
        self.assertFalse(any(m["kind"] == "minutes" for m in topic["messages"]))
        self.summarize.side_effect = None
        self.start("minutes")
        self.assertEqual(self.review.call_count, 2)
        self.assertEqual(self.summarize.call_count, 2)
        self.assertEqual(self.topic()["minutes"], self.minutes)
        self.assertEqual(len(self.topic()["drafts"]), 1)

    def test_pause_while_planning_discards_late_result(self):
        def delayed(*args):
            self.pause()
            return self.plan.return_value

        self.plan.side_effect = delayed
        self.start("plan")
        topic = self.topic()
        self.assertEqual((topic["status"], topic["version"]), ("paused", 1))
        self.assertIsNone(topic["job"])
        self.assertFalse(topic["error"])
        self.assertEqual(topic["archive"], [])
        self.review.assert_not_called()
        self.summarize.assert_not_called()

    def test_pause_while_reviewers_are_running_discards_votes(self):
        together = Barrier(2, action=self.pause, timeout=5)

        def delayed(*args):
            together.wait()
            return self.review.return_value

        self.review.side_effect = delayed
        self.start()
        self.assertEqual(self.review.call_count, 2)
        self.summarize.assert_not_called()
        topic = self.topic()
        self.assertEqual(topic["status"], "paused")
        self.assertEqual(topic["reviews"], {})
        self.assertIsNone(topic["job"])
        self.assertFalse(topic["error"])

    def test_thread_start_failure_releases_the_job_and_capacity(self):
        with patch.object(meeting, "Thread") as thread:
            thread.return_value.start.side_effect = RuntimeError("thread unavailable")
            for _ in range(3):
                with self.assertRaises(RuntimeError):
                    self.start()
                self.assertIsNone(self.topic()["job"])
                self.assertTrue(self.topic()["error"])
        self.review.assert_not_called()
        self.start()
        self.assertFalse(self.topic()["error"])
        self.assertEqual(self.topic()["minutes"], self.minutes)

    def test_pause_during_minutes_protects_a_replacement_job(self):
        replacement = {}

        def delayed(*args):
            self.pause()
            self.board.act(dict(action="revise", actor="human", id=self.key, version=1,
                                **self.spec))
            replacement["key"] = self.board.start(self.config(version=2))
            return self.minutes

        self.summarize.side_effect = delayed
        self.start()
        topic = self.topic()
        self.assertEqual(topic["job"]["key"], replacement["key"])
        self.assertEqual(topic["version"], 2)
        self.assertEqual(topic["reviews"], {})
        self.assertEqual(topic["drafts"], [])
        self.assertIsNone(topic["minutes"])
        self.assertFalse(topic["error"])

    def test_pause_discards_late_failure(self):
        def failed(*args):
            self.pause()
            raise agents.AgentError("过期请求超时")

        self.summarize.side_effect = failed
        self.start()
        topic = self.topic()
        self.assertEqual(topic["status"], "paused")
        self.assertEqual(topic["pauseReason"], "产品需求变更")
        self.assertFalse(topic["error"])
        self.assertIsNone(topic["job"])
        self.assertIsNone(topic["minutes"])
        self.assertEqual(topic["drafts"], [])


if __name__ == "__main__":
    unittest.main()
