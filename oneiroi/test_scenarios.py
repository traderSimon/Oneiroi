"""Oneiroi 组织演练。运行 python3 -m unittest -v test_scenarios，编号见 docs/scenarios.md。"""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import agents
import meeting
import team_mcp
from board import Board, current, find
from roster import ACTIVE, ROLES


class Scenarios(unittest.TestCase):
    """Each case owns its SQLite database. No production state, login or model calls."""

    def setUp(self):
        self.addCleanup(ACTIVE.reset, ACTIVE.set(None))
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.path = self.folder / "board.db"
        self.board = Board(self.path)

    def propose(self, title, reviewers=("arch",), owner="dev", depends=()):
        return self.board.act(dict(action="open", actor="pm", title=title, goal=title,
                                   reviewers=list(reviewers), depends=list(depends),
                                   tasks=[dict(owner=owner, title="验证并提交证据 · " + title)]))

    def item(self, key):
        return find(self.board.read(), key)

    def act(self, key, action, actor, version=1, **values):
        return self.board.act(dict(id=key, action=action, actor=actor, version=version, **values))

    def vote(self, key, actor, verdict="agree", reason="已检查本领域验收样例", version=1):
        self.act(key, "review", actor, version, verdict=verdict, reason=reason)

    def publish(self, key, version=1, actor="pm"):
        topic = self.item(key)
        self.act(key, "publish", actor, version, conclusion=topic["summary"],
                 impact=topic["tasks"][0]["title"], revisit="业务边界改变或出现新反例时")

    def approve(self, key, version=1):
        for role in self.item(key)["reviewers"]:
            self.vote(key, role, version=version)
        self.publish(key, version)

    def revise(self, key, summary, version=1, reviewers=None, owner=None):
        topic = self.item(key)
        task = topic["tasks"][0]
        self.act(key, "revise", "pm", version, summary=summary,
                 reviewers=reviewers or topic["reviewers"],
                 tasks=[dict(owner=owner or task["owner"], title=task["title"])])

    def race(self, left, right):
        barrier = threading.Barrier(2, timeout=5)

        def compete(operation):
            barrier.wait()
            try:
                operation()
                return True
            except ValueError:
                return False

        with ThreadPoolExecutor(max_workers=2) as pool:
            return list(pool.map(compete, [left, right]))

    def test_01_duplicate_delivery(self):
        """抢活。同一岗位的两个终端同时交付，只有一份证据落库。"""
        key = self.propose("核对重复发货的订单")
        self.approve(key)

        def submit(proof):
            return lambda: self.act(key, "complete", "dev", task="v1-1", evidence=proof)

        self.assertCountEqual(self.race(submit("终端 A"), submit("终端 B")), [True, False])
        t = self.item(key)
        self.assertEqual([d["body"] for d in t["drafts"]], [t["tasks"][0]["evidence"]])
        self.assertEqual(sum(m["kind"] == "complete" for m in t["messages"]), 1)

    def test_02_owner_handoff(self):
        """临时交接。换负责人重开版本，老负责人无法补交新版。"""
        key = self.propose("复现跨日重试")
        self.approve(key)
        self.act(key, "message", "dev", to="qa", body="已保存跨日样本 42，尚缺并发验证")
        self.revise(key, "QA 接手样本 42 并补并发验证", owner="qa")
        self.approve(key, 2)
        with self.assertRaises(ValueError):
            self.act(key, "complete", "dev", 2, task="v2-1", evidence="旧终端回复")
        self.act(key, "complete", "qa", 2, task="v2-1", evidence="样本 42 并发验证通过")
        t = self.item(key)
        self.assertEqual(t["archive"][0]["tasks"][0]["owner"], "dev")
        self.assertTrue(t["tasks"][0]["done"])
        self.assertTrue(any("保存跨日样本" in m["body"] for m in t["messages"]))

    def test_03_missing_reviewer(self):
        """失联。没有回音时不能发布，更换代理岗位后原评审也需要重做。"""
        key = self.propose("夜间变更索引", reviewers=("arch", "qa"))
        self.vote(key, "arch")
        with self.assertRaises(ValueError):
            self.publish(key, actor="human")
        self.revise(key, "开发负责复现写入压力，架构复核锁表风险", reviewers=["arch", "dev"])
        self.vote(key, "dev", version=2)
        self.assertFalse(self.item(key)["canPublish"])
        self.vote(key, "arch", version=2)
        self.publish(key, 2)

    def test_04_interrupted_meeting(self):
        """服务中断。重新打开数据库保留已交意见，释放中断的会议占位。"""
        key = self.propose("海外订单的结算日", reviewers=("arch", "qa"))
        self.vote(key, "qa")
        self.board.start(dict(id=key, version=1, mode="codex"))
        self.assertIsNotNone(find(Board(self.path).read(), key)["job"])
        self.board = Board(self.path, recover=True)
        t = self.item(key)
        self.assertIsNone(t["job"])
        self.assertTrue(t["error"])
        self.assertEqual(list(t["reviews"]), ["qa"])
        self.vote(key, "arch")
        self.publish(key)

    def test_05_consult(self):
        """临时会诊。定向请教可进入任务视图，咨询对象不会自动变成必审人。"""
        key = self.propose("新渠道的商户号是否唯一")
        self.assertFalse(team_mcp.my_tasks(self.board.read(), "qa", 0, dict(ROLES))["items"])
        self.act(key, "message", "arch", to="qa", body="请找两个商户共用流水号的样本")
        hit, = team_mcp.my_tasks(self.board.read(), "qa", 0, dict(ROLES))["items"]
        self.assertEqual(hit["last_message_from"], "arch")
        self.assertFalse(hit["review_needed"])
        with self.assertRaises(ValueError):
            self.vote(key, "qa")
        self.revise(key, "新增跨商户样例", reviewers=["arch", "qa"])
        self.assertTrue(team_mcp.my_tasks(self.board.read(), "qa", 0, dict(ROLES))["items"][0]["review_needed"])

    def test_06_broadcast(self):
        """信息普发。逐人询问和全体公告的待办范围不同，消息仍属于议题记录。"""
        key = self.propose("对账服务维护窗口", reviewers=("dev",))
        self.act(key, "message", "dev", to="arch", body="请确认双写开关")
        self.assertFalse(team_mcp.my_tasks(self.board.read(), "qa", 0, dict(ROLES))["items"])
        history = team_mcp.discussion(self.item(key), "qa", 0, 0)["recent_messages"]["items"]
        self.assertIn("请确认双写开关", [msg["body"] for msg in history])
        self.act(key, "message", "dev", to="all", body="维护延后，暂停切流")
        self.assertEqual(team_mcp.my_tasks(self.board.read(), "qa", 0, dict(ROLES))["items"][0]["id"], key)

    def test_07_independent_review(self):
        """避免跟票。MCP 的受邀评审人在首份意见提交前看不到他人的投票。"""
        key = self.propose("删除订单缓存", reviewers=("qa", "arch"))
        self.vote(key, "arch", "change", "失去缓存后峰值读压会上升")
        before = team_mcp.discussion(self.item(key), "qa", 0, 0)
        self.assertTrue(before["reviews_hidden"])
        self.assertNotIn("峰值读压", json.dumps(before, ensure_ascii=False))
        self.vote(key, "qa", "agree", "已做压测")
        after = team_mcp.discussion(self.item(key), "qa", 0, 0)
        self.assertEqual(after["reviews"]["arch"]["verdict"], "change")
        self.assertFalse(self.item(key)["canPublish"])

    def test_08_false_consensus(self):
        """集体说不涉及。收齐回复仍缺实质同意，PM 不能替代评审人。"""
        key = self.propose("是否调整退单上限", reviewers=("arch", "qa"))
        for actor in ("arch", "qa"):
            self.vote(key, actor, "unaffected", "现有模块不负责额度")
        with self.assertRaises(ValueError):
            self.vote(key, "pm")
        with self.assertRaises(ValueError):
            self.publish(key)
        self.revise(key, "请负责额度规则的开发核对", reviewers=["dev"])
        self.approve(key, 2)

    def test_09_deadlock(self):
        """无限争论。自动会议在交叉回应后停止，未解决的异议继续阻断发布。"""
        key = self.propose("延迟三天还是全量上线", reviewers=("qa", "dev"))
        threads = []

        def observe_thread(*args, **kwargs):
            threads.append(threading.Thread(*args, **kwargs))
            return threads[-1]

        def reviewer(mode, role, goal, context):
            if role == "qa":
                return dict(verdict="change", reason="峰值样本仍缺失")
            return dict(verdict="agree", reason="开发环境已验证")

        minutes = dict(conclusion="仍有争议", impact="仅限测试", revisit="补压测后")
        with (patch.object(agents, "available", return_value={"codex": True}),
              patch.object(agents, "review", side_effect=reviewer) as votes,
              patch.object(agents, "summarize", return_value=minutes),
              patch.object(meeting, "Thread", side_effect=observe_thread)):
            meeting.Meetings(self.board).start(dict(id=key, version=1, actor="human",
                                                   mode="codex", job="review"))
            threads[0].join(timeout=10)
            self.assertFalse(threads[0].is_alive())
        self.assertEqual(votes.call_count, 4)
        self.assertEqual(self.item(key)["minutes"]["conclusion"], "仍有争议")
        self.assertFalse(self.item(key)["canPublish"])
        self.assertIsNone(current(self.item(key)))

    def test_10_architecture_reversal(self):
        """架构反复。同步改异步又改回同步，第三版不能复用第一版投票。"""
        key = self.propose("同步开票")
        self.approve(key)
        self.revise(key, "异步开票")
        self.approve(key, 2)
        self.revise(key, "同步开票", version=2)
        self.assertEqual(self.item(key)["reviews"], {})
        with self.assertRaises(ValueError):
            self.publish(key, 3)
        self.approve(key, 3)
        self.assertEqual([(d["version"], d["conclusion"]) for d in self.item(key)["decisions"]],
                         [(1, "同步开票"), (2, "异步开票"), (3, "同步开票")])

    def test_11_counterproposal(self):
        """意见翻转。最新判断参与表决，之前的异议和理由留在时间线上。"""
        key = self.propose("窗口期允许重试")
        self.vote(key, "arch", "change", "重试可能重复扣款")
        self.act(key, "message", "dev", to="arch", body="既有支付网关会按幂等键去重，见样本 27")
        self.vote(key, "arch", "agree", "已核对样本 27")
        self.publish(key)
        t = self.item(key)
        self.assertEqual(t["reviews"]["arch"]["verdict"], "agree")
        self.assertIn("重试可能重复扣款", [m["body"] for m in t["messages"]])

    def test_12_conflicting_drafts(self):
        """知识冲突。互相矛盾的草稿可以留档，不会覆盖已发布的口径。"""
        key = self.propose("退款以实付为上限")
        self.approve(key)
        for actor, body in (("dev", "按原价退"), ("qa", "按折扣后退")):
            self.act(key, "draft", actor, body=body, source="待核实的旧手册")
        topics = self.board.read()
        drafts = team_mcp.draft_search(topics, "旧手册", "arch", 0)["items"]
        self.assertEqual(len(drafts), 2)
        hit, = team_mcp.search(topics, "退款", 0)["items"]
        self.assertEqual(hit["current_decision"]["conclusion"], "退款以实付为上限")

    def test_13_stale_knowledge(self):
        """重审条件出现。普通消息不会暂停决策，正式暂停后旧结论退出生效查询。"""
        key = self.propose("一笔支付只允许一张履约单")
        self.approve(key)
        self.act(key, "message", "qa", to="pm", body="新反例，业务支持分仓发货")
        self.assertIsNotNone(current(self.item(key)))
        self.act(key, "pause", "qa", reason="分仓订单 15 需要两张履约单")
        hit, = team_mcp.search(self.board.read(), "履约单", 0)["items"]
        self.assertIsNone(hit["current_decision"])
        self.assertEqual(len(self.item(key)["decisions"]), 1)

    def test_14_rollback(self):
        """紧急回滚。暂停后停止登记下游交付，已完成的证据仍在。"""
        key = self.propose("启用新结算规则")
        self.approve(key)
        self.act(key, "complete", "dev", task="v1-1", evidence="灰度批次 12")
        child = self.propose("独立站全量切换", depends=[key])
        self.approve(child)
        self.act(key, "pause", "human", reason="灰度订单金额异常，外部回滚单 R12")
        self.assertEqual(self.item(key)["tasks"][0]["evidence"], "灰度批次 12")
        with self.assertRaises(ValueError):
            self.act(child, "complete", "dev", task="v1-1", evidence="继续发布")
        self.assertEqual(self.item(child)["status"], "paused")

    def test_15_diamond(self):
        """菱形依赖。两条路径同时影响报表，仅暂停一次，无关议题不受影响。"""
        def decided(title, *deps):
            key = self.propose(title, depends=deps)
            self.approve(key)
            return key

        source = decided("商品金额精度")
        tax = decided("税款计算", source)
        refund = decided("退货计算", source)
        report = decided("损益报表", tax, refund)
        unrelated = decided("登录页样式")
        self.act(source, "pause", "dev", reason="出现小数第三位")
        self.assertEqual(sum(m["kind"] == "pause" for m in self.item(report)["messages"]), 1)
        self.assertIsNotNone(current(self.item(unrelated)))
        for key in (source, tax):
            self.revise(key, "使用新精度")
            self.approve(key, 2)
        with self.assertRaises(ValueError):
            self.revise(report, "重新生成报表")
        self.revise(refund, "退货按新精度")
        self.approve(refund, 2)
        self.revise(report, "重新生成报表")
        self.approve(report, 2)
        self.assertEqual(current(self.item(report))["sources"], {refund: 2, tax: 2})

    def test_16_missing_dependency(self):
        """漏报依赖。相似标题不会触发关联，发现漏项后人工暂停并建立明确引用。"""
        key = self.propose("订单双币种结算")
        self.approve(key)
        missed = self.propose("双币种结算报表")
        self.approve(missed)
        self.act(key, "pause", "qa", reason="币种缺失")
        self.assertIsNotNone(current(self.item(missed)))
        self.act(missed, "pause", "human", reason="补登记受影响报表")
        self.revise(key, "明确币种")
        self.approve(key, 2)
        linked = self.propose("带币种的替代报表", depends=[key])
        self.act(key, "pause", "qa", 2, reason="增加第三种币种")
        self.assertEqual(self.item(linked)["status"], "paused")

    def test_17_racing_pause(self):
        """发布与叫停同时到达。无论谁先拿到写锁，最终均没有生效规则。"""
        key = self.propose("向所有用户开放导出")
        self.vote(key, "arch")
        results = self.race(lambda: self.publish(key),
                            lambda: self.act(key, "pause", "qa", reason="导出字段缺少脱敏"))
        self.assertTrue(results[1])
        t = self.item(key)
        self.assertEqual(t["status"], "paused")
        self.assertIsNone(current(t))
        self.assertEqual(len(t["decisions"]), int(results[0]))

    def test_18_delayed_reply(self):
        """过期回复。两个管理者同时修订，只接受一次，迟到的原版投票被拒。"""
        key = self.propose("配送策略")
        results = self.race(lambda: self.revise(key, "按仓分配"),
                            lambda: self.revise(key, "按地区分配"))
        self.assertEqual(sum(results), 1)
        with self.assertRaises(ValueError):
            self.vote(key, "arch", version=1)
        self.assertEqual(self.item(key)["version"], 2)
        self.assertEqual(len(self.item(key)["archive"]), 1)

    def test_19_project_isolation(self):
        """同号议题。两个独立项目库中的同一议题编号不能互相污染。"""
        first = self.propose("国内订单")
        self.approve(first)
        other = Board(self.folder / "other.db")
        second = other.act(dict(action="open", actor="human", title="海外订单", goal="本地时区",
                                reviewers=["qa"], tasks=[dict(owner="dev", title="时区转换")]))
        self.assertEqual(first, second)
        self.act(first, "pause", "qa", reason="国内政策变化")
        self.assertEqual(find(other.read(), second)["status"], "review")
        self.assertFalse(team_mcp.search(other.read(), "国内", 0)["items"])

    def test_20_large_inbox(self):
        """待办堆积。翻页拿齐十五个议题，旧请求不会因只读首页而被误判消失。"""
        expected = {self.propose(f"渠道 {i} 回调", reviewers=("qa",)) for i in range(15)}
        snapshot = self.board.read()
        first = team_mcp.my_tasks(snapshot, "qa", 0, dict(ROLES))
        self.assertIsNotNone(first["next_offset"])
        second = team_mcp.my_tasks(snapshot, "qa", first["next_offset"], dict(ROLES))
        self.assertCountEqual([t["id"] for t in first["items"] + second["items"]], expected)
        self.assertIsNone(second["next_offset"])

    def test_21_demo(self):
        """复盘重复发货案例。示例异议被修订处理，仍需单独执行发布。"""
        self.board = Board(self.path, demo=True)
        example, = [t for t in self.board.read() if t.get("walkthrough")]
        key = example["id"]
        self.assertFalse(example["canPublish"])
        self.act(key, "walkthrough", "human")
        revised = self.item(key)
        self.assertTrue(revised["canPublish"])
        self.assertIsNone(current(revised))
        self.assertEqual(revised["archive"][0]["reviews"]["qa"]["verdict"], "change")
        self.publish(key, 2)
        self.assertEqual(current(self.item(key))["version"], 2)


    def project_team(self):
        from projects import Projects

        registry = Projects(self.folder / "workspace", demo=False)
        people = [
            dict(id="dev", name="小安", role="开发", scope="订单写入和迁移"),
            dict(id="qa", name="小林", role="测试", scope="并发与重试"),
            dict(id="arch", name="小乔", role="架构", scope="故障恢复"),
        ]
        project = registry.create(dict(title="履约改造", repo="", brief="减少重试引起的重复订单",
                                       members=people))
        self.board = registry.board(project["id"])
        return registry, project["id"], people

    def test_22_reviewer_departure(self):
        """评审人离组。不能删掉仍需发言的人，先明确替代人再改组。"""
        registry, pid, people = self.project_team()
        key = self.propose("更换履约队列", reviewers=("qa",))
        without_qa = [p for p in people if p["id"] != "qa"]
        with self.assertRaises(ValueError):
            registry.update(pid, without_qa)
        self.revise(key, "架构接手验证重试边界", reviewers=["arch"])
        result = registry.update(pid, without_qa)
        self.assertEqual({m["id"] for m in result["members"]}, {"pm", "arch", "dev"})
        self.assertEqual(self.item(key)["archive"][0]["reviewers"], ["qa"])
        self.approve(key, 2)

    def test_23_open_work_departure(self):
        """执行人调岗。已发布但尚未交付的任务也须交接，保留旧版责任记录。"""
        registry, pid, people = self.project_team()
        key = self.propose("验证修复后的履约单")
        self.approve(key)
        without_dev = [p for p in people if p["id"] != "dev"]
        with self.assertRaises(ValueError):
            registry.update(pid, without_dev)
        self.revise(key, "由测试接管剩余验证", owner="qa")
        result = registry.update(pid, without_dev)
        self.assertNotIn("dev", [m["id"] for m in result["members"]])
        self.assertEqual(self.item(key)["archive"][0]["tasks"][0]["owner"], "dev")
        self.approve(key, 2)
        self.act(key, "complete", "qa", 2, task="v2-1", evidence="复现样例已回归")
        self.assertTrue(self.item(key)["tasks"][0]["done"])


    def test_24_large_team(self):
        """三十二名专业成员。三位必审、一位执行、一位会诊，只触达相关五岗和 PM。"""
        from projects import Projects

        registry = Projects(self.folder / "many", demo=False)
        team = [dict(id=f"site{i}", role=f"站点{i}负责人", name=f"经理{i}", scope=f"站点{i}上线验收")
                for i in range(32)]
        project = registry.create(dict(title="站点灰度", repo="", brief="从三个站点开始",
                                       members=team))
        self.board = registry.board(project["id"])
        key = self.propose("三站点同步灰度", reviewers=("site0", "site1", "site2"), owner="site3")
        self.act(key, "message", "site0", to="site4", body="请核对备用站点带宽")
        snapshot, roster = self.board.read(), dict(ROLES)
        self.assertEqual(len(roster), 33)
        reached = {role for role in roster if team_mcp.my_tasks(snapshot, role, 0, roster)["items"]}
        self.assertEqual(reached, {"pm", "site0", "site1", "site2", "site3", "site4"})

    def test_25_personal_workspace(self):
        """同岗跨项目。保留自己的交接笔记，不把它复制到另一项目或正式知识库。"""
        registry, first, people = self.project_team()
        second = registry.create(dict(title="海外履约", repo="", brief="跨时区迁移",
                                      members=people))["id"]

        def notes(pid):
            return registry.root / pid / "people" / "qa" / "context.md"

        notes(first).write_text("跨日样本 42 仍待验证", encoding="utf-8")
        registry.update(first, people + [dict(id="ops", role="运维", name="小苏", scope="灰度恢复")])
        self.assertIn("样本 42", notes(first).read_text(encoding="utf-8"))
        self.assertNotIn("样本 42", notes(second).read_text(encoding="utf-8"))
        self.assertTrue((notes(first).parent / "workspace").is_dir())
        self.assertFalse(team_mcp.search(registry.board(first).read(), "样本 42", 0)["items"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
