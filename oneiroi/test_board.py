"""Exercise the board through its database boundary. No model calls or network."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import threading
import unittest

from board import Board, current, find


class TestBoard(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "board.sqlite"
        self.board = Board(self.path)

    def spec(self):
        return dict(summary="优惠按实付分摊", reviewers=["arch", "qa"],
                    tasks=[dict(title="实现分摊", owner="dev")])

    def open(self, title="退款", depends=()):
        return self.board.act(dict(action="open", actor="pm", title=title,
                                   goal="核对退款金额", depends=list(depends), **self.spec()))

    def topic(self, key):
        return find(self.board.read(), key)

    def act(self, key, action, actor="pm", version=1, **fields):
        return self.board.act(dict(action=action, id=key, version=version, actor=actor, **fields))

    def vote(self, key, actor, verdict="agree", version=1):
        self.act(key, "review", actor, version, verdict=verdict, reason="已核对样例")

    def publish(self, key, version=1, actor="pm"):
        self.act(key, "publish", actor, version, conclusion="按实付退款",
                 impact="账单与报表", revisit="新增优惠方式")

    def decide(self, key, version=1):
        self.vote(key, "arch", version=version)
        self.vote(key, "qa", version=version)
        self.publish(key, version)

    def rejected(self, operation, *args, **kwargs):
        before = self.board.read()
        with self.assertRaises(ValueError):
            operation(*args, **kwargs)
        self.assertEqual(self.board.read(), before, "拒绝操作后不应留下部分写入")

    def test_unanimous_unaffected_is_not_approval(self):
        key = self.open()
        self.assertIsNone(current(self.topic(key)))
        self.vote(key, "arch", "unaffected")
        self.vote(key, "qa", "unaffected")
        self.assertFalse(self.topic(key)["canPublish"])
        self.rejected(self.publish, key)
        self.vote(key, "arch")
        self.assertTrue(self.topic(key)["canPublish"])
        self.publish(key, actor="human")
        self.assertEqual(current(self.topic(key))["author"], "human")
        self.rejected(self.publish, key)
        self.rejected(self.vote, key, "qa")

    def test_strict_version_on_actions_and_meetings(self):
        key = self.open()
        for version in (True, 1.0, "1", None, 0, 2):
            with self.subTest(version=version):
                self.rejected(self.vote, key, "qa", version=version)
                self.rejected(self.board.start, dict(id=key, version=version, mode="demo"))

    def test_prevent_self_review_and_duplicate_seats(self):
        for seats in ([], ["pm"], ["arch", "pm"], ["qa", "qa"]):
            with self.subTest(seats=seats):
                data = dict(action="open", actor="pm", title="退款", goal="核对金额", **self.spec())
                data["reviewers"] = seats
                self.rejected(self.board.act, data)

    def test_objection_and_missing_vote_block_publication(self):
        key = self.open()
        self.vote(key, "arch")
        self.rejected(self.publish, key)
        self.vote(key, "qa", "change")
        self.assertFalse(self.topic(key)["canPublish"])
        self.rejected(self.publish, key)
        self.vote(key, "qa")
        self.publish(key)
        topic = self.topic(key)
        self.assertEqual(topic["status"], "decided")
        self.assertIn("change", [m["kind"] for m in topic["messages"]])
        self.assertEqual(current(topic)["version"], 1)

    def test_permissions_and_delivery_evidence(self):
        self.rejected(self.board.act, dict(action="open", actor="dev", title="越权",
                                           goal="测试", **self.spec()))
        key = self.open()
        for actor in ("pm", "human", "dev", "unknown!"):
            self.rejected(self.vote, key, actor)
        self.rejected(self.act, key, "revise", "qa", **self.spec())
        self.vote(key, "arch")
        self.vote(key, "qa")
        self.rejected(self.publish, key, actor="arch")
        proof = dict(task="v1-1", evidence="核对两次退款共 170 元")
        self.rejected(self.act, key, "complete", "dev", **proof)
        self.publish(key)
        self.rejected(self.act, key, "complete", "qa", **proof)
        self.rejected(self.act, key, "complete", "dev", task="v1-1", evidence=" ")
        self.act(key, "complete", "dev", **proof)
        self.rejected(self.act, key, "complete", "dev", **proof)
        topic = self.topic(key)
        self.assertTrue(topic["tasks"][0]["done"])
        self.assertEqual([d["body"] for d in topic["drafts"]], [proof["evidence"]])
        self.assertEqual(len(topic["decisions"]), 1)

    def test_revision_archives_votes_and_proof_and_rejects_old_actions(self):
        key = self.open()
        self.decide(key)
        self.act(key, "complete", "dev", task="v1-1", evidence="原始样例")
        self.act(key, "revise", "human", **self.spec())
        topic = self.topic(key)
        self.assertEqual(topic["version"], 2)
        self.assertIsNone(current(topic))
        self.assertEqual(topic["reviews"], {})
        self.assertFalse(topic["tasks"][0]["done"])
        self.assertEqual(topic["archive"][0]["tasks"][0]["evidence"], "原始样例")
        self.assertEqual(set(topic["archive"][0]["reviews"]), {"arch", "qa"})
        self.rejected(self.vote, key, "qa", version=1)
        self.rejected(self.act, key, "message", "qa", 1, body="迟到的意见", to="dev")
        self.rejected(self.publish, key, version=2)
        self.decide(key, 2)
        self.rejected(self.act, key, "complete", "dev", 2, task="v1-1", evidence="沿用旧证据")
        self.assertEqual([d["version"] for d in self.topic(key)["decisions"]], [1, 2])

    def test_dependency_pause_and_separate_reapproval(self):
        upstream = self.open()
        self.rejected(self.open, "依赖未发布", [upstream])
        self.rejected(self.open, "依赖不存在", ["T-999"])
        self.decide(upstream)
        child = self.open("客户端", [upstream, upstream])
        self.assertEqual(self.topic(child)["depends"], [upstream])
        self.decide(child)
        assignment = dict(id=child, version=1, task="v1-1", actor="dev", executor="isolated")
        old = dict(self.board.claim(assignment), actor="dev")
        started = self.board.start_task(old)
        leaf = self.open("报表", [child])
        legacy = self.open("历史订单")
        self.decide(legacy)
        before = self.topic(legacy)
        self.act(upstream, "pause", "qa", reason="发现超退")
        for key in (upstream, child, leaf):
            self.assertEqual(self.topic(key)["status"], "paused")
            self.assertIsNone(current(self.topic(key)))
            self.assertFalse(self.topic(key)["canPublish"])
        self.rejected(self.act, child, "complete", "dev", task="v1-1", attempt=old["attempt"], evidence="过期证据")
        self.rejected(self.board.start_task, old)
        self.rejected(self.act, child, "revise", **self.spec())
        self.rejected(self.vote, leaf, "qa")
        self.act(upstream, "revise", **self.spec())
        self.decide(upstream, 2)
        self.assertEqual(self.topic(child)["status"], "paused")
        self.rejected(self.board.start_task, old)
        self.rejected(self.board.claim, dict(assignment, previous=old["attempt"]))
        self.rejected(self.act, leaf, "revise", **self.spec())
        self.act(child, "revise", **self.spec())
        updated = dict(assignment, version=2, task="v2-1")
        self.rejected(self.board.claim, updated)
        self.decide(child, 2)
        archived = self.topic(child)["archive"][0]["tasks"][0]["attempts"][0]
        self.assertEqual(archived["executionStartedAt"], started["executionStartedAt"])
        self.rejected(self.board.start_task, old)
        self.rejected(self.board.start_task, dict(updated, attempt=old["attempt"]))
        new = self.board.claim(updated)
        self.assertNotEqual(new["attempt"], old["attempt"])
        self.board.start_task(dict(new, actor="dev"))
        self.assertEqual([d["sources"] for d in self.topic(child)["decisions"]],
                         [{upstream: 1}, {upstream: 2}])
        self.act(leaf, "revise", **self.spec())
        self.decide(leaf, 2)
        self.assertEqual(current(self.topic(leaf))["sources"], {child: 2})
        self.assertEqual(self.topic(legacy), before)

    def test_revision_cancels_downstream_meeting(self):
        first = self.open()
        self.decide(first)
        child = self.open("报表", [first])
        self.vote(child, "qa")
        self.vote(child, "arch")
        data = dict(id=child, version=1, mode="demo")
        self.board.start(data)
        self.assertFalse(self.topic(child)["canPublish"])
        self.rejected(self.board.start, data)
        self.rejected(self.publish, child)
        self.rejected(self.act, child, "revise", **self.spec())
        self.act(first, "revise", **self.spec())
        self.assertIsNone(self.topic(child)["job"])
        self.assertEqual(self.topic(child)["status"], "paused")
        self.rejected(self.board.start, data)

    def test_concurrent_direct_messages_are_not_lost(self):
        key = self.open()
        barrier = threading.Barrier(6, timeout=10)

        def writer(i):
            barrier.wait()
            for j in range(4):
                self.act(key, "message", "qa", body=f"样例 {i}-{j}", to="dev")

        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(writer, range(6)))
        saved = find(Board(self.path).read(), key)
        messages = [m for m in saved["messages"] if m["kind"] == "message"]
        self.assertCountEqual([m["body"] for m in messages],
                              [f"样例 {i}-{j}" for i in range(6) for j in range(4)])
        for m in messages:
            self.assertEqual((m["author"], m["to"], m["version"]), ("qa", "dev", 1))
        self.assertEqual(saved["reviews"], {})
        self.assertIsNone(current(saved))


if __name__ == "__main__":
    unittest.main()
