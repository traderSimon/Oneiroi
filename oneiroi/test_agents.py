"""Offline tests. No real CLI, credentials, or provider calls are needed."""
import json
import os
from pathlib import Path
import subprocess
from types import MappingProxyType
import unittest
from unittest.mock import patch

import agents


class WithRoster(unittest.TestCase):
    def setUp(self):
        self.roles = {"pm": "产品负责人", "arch": "架构师", "dev": "开发", "qa": "测试"}
        replacement = patch.object(agents, "ROLES", MappingProxyType(self.roles))
        replacement.start()
        self.addCleanup(replacement.stop)


class TestAgentCLI(WithRoster):
    def test_available_does_not_start_cli(self):
        with patch.object(agents, "_executable", side_effect=["/bin/codex", None]), \
                patch.object(subprocess, "run") as runner:
            self.assertEqual(agents.available(), {"codex": True, "claude": False})
            runner.assert_not_called()

    def test_text_only_and_temporary_cwd(self):
        prompt = "虚构任务，排序书签。$(echo not-a-command)"
        for mode in ("codex", "claude"):
            with self.subTest(mode=mode):
                paths = []

                def invoke(argv, **kwargs):
                    cwd = Path(kwargs["cwd"])
                    self.assertTrue(cwd.is_dir())
                    self.assertTrue(cwd.name.startswith("oneiroi-"))
                    self.assertEqual(list(cwd.iterdir()), [])
                    paths.append(cwd)
                    self.assertFalse(kwargs["shell"])
                    self.assertNotIn(prompt, " ".join(argv))
                    self.assertIn(prompt, kwargs["input"])
                    self.assertIn(agents.ROLES["arch"], kwargs["input"])
                    self.assertNotIn("PRIVATE_EXAMPLE", kwargs["env"])
                    self.assertGreater(kwargs["timeout"], 0)
                    if mode == "codex":
                        self.assertEqual(argv[1], "exec")
                        self.assertEqual(argv[-1], "-")
                        self.assertIn("--ignore-user-config", argv)
                        self.assertIn("--ephemeral", argv)
                        self.assertEqual(argv[argv.index("--sandbox") + 1], "read-only")
                        self.assertIn("shell_tool", argv)
                    else:
                        self.assertIn("-p", argv)
                        self.assertIn("--no-session-persistence", argv)
                        self.assertEqual(argv[argv.index("--tools") + 1], "")
                        self.assertIn("--strict-mcp-config", argv)
                        self.assertIn("mcp__*", argv)
                    return subprocess.CompletedProcess(argv, 0, "\n建议复核排序规则。\n", "")

                with patch.dict(os.environ, {"PRIVATE_EXAMPLE": "not-for-cli"}), \
                        patch.object(agents, "_executable", return_value="/bin/" + mode), \
                        patch.object(subprocess, "run", side_effect=invoke) as runner:
                    self.assertEqual(agents.run(mode, "arch", prompt), "建议复核排序规则。")
                    runner.assert_called_once()
                    self.assertFalse(paths[0].exists())

    def test_invalid_requests_do_not_start_cli(self):
        with patch.object(subprocess, "run") as runner, \
                patch.object(agents, "_executable", return_value=None):
            for mode, role, prompt in (("demo", "pm", "test"), ("codex", "!", "test"),
                                       ("claude", "dev", " "), ("codex", "qa", "test")):
                with self.assertRaises(agents.AgentError):
                    agents.run(mode, role, prompt)
            runner.assert_not_called()

    def test_errors_are_sanitized_and_never_retry(self):
        cases = [
            subprocess.CompletedProcess([], 1, "", "401 unauthorized SECRET"),
            subprocess.CompletedProcess([], 2, "", "unexpected argument SECRET"),
            subprocess.CompletedProcess([], 1, "SECRET", "rate limit"),
            subprocess.CompletedProcess([], 0, "", "SECRET"),
            subprocess.TimeoutExpired(["SECRET"], 1),
            OSError("SECRET"),
        ]
        for failed in cases:
            with self.subTest(failed=failed), \
                    patch.object(agents, "_executable", return_value="/bin/codex"), \
                    patch.object(subprocess, "run", side_effect=[failed]) as runner:
                with self.assertRaises(agents.AgentError) as err:
                    agents.run("codex", "pm", "演示")
                self.assertNotIn("SECRET", str(err.exception))
                runner.assert_called_once()


class TestStaff(WithRoster):
    def setUp(self):
        super().setUp()
        self.member = dict(id="editor", name="澄江", role="编辑", scope="复核稿件来源并交付勘误表")
        self.answer = dict(summary="项目只需一位编辑", members=[self.member], kickoff="先核对引用。")

    def test_one_pm_call_and_no_roster_mutation(self):
        brief = "校对一篇科技史文章"
        context = "目录\nnotes/\nsources.txt"
        reply = subprocess.CompletedProcess([], 0, json.dumps(self.answer), "")
        with patch.object(agents, "_executable", return_value="/bin/codex"), \
                patch.object(subprocess, "run", return_value=reply) as runner:
            self.assertEqual(agents.staff("codex", brief, context), self.answer)
            runner.assert_called_once()
            prompt = runner.call_args.kwargs["input"]
            self.assertIn("产品负责人", prompt)
            self.assertIn("禁止调用工具", prompt)
            material = json.loads(prompt.rsplit("讨论材料\n", 1)[1])
            self.assertEqual(material, {"目标": brief, "上下文": context})
            self.assertNotIn("editor", agents.ROLES)

    def test_domain_specific_and_standard_members_up_to_twelve(self):
        ids = ["dev", "arch", "qa", "ux-lead", "research_2", "s" * 31]
        ids.extend(f"editor{i}" for i in range(6))
        expected = [dict(self.member, id=key, name=f"成员{i}") for i, key in enumerate(ids)]
        raw = json.dumps({**self.answer, "members": expected})
        with patch.object(agents, "run", return_value=raw) as runner:
            self.assertEqual(agents.staff("claude", "编辑出版平台")["members"], expected)
            self.assertEqual(runner.call_args.args[:2], ("claude", "pm"))
            runner.assert_called_once()

    def test_reserved_duplicate_and_invalid_ids(self):
        for key in ("pm", "all", "human", "system", "constructor", "editor", "0abc",
                    "2", "x" * 32, "Ops", "ux lead", " 前端", "xy.", None, True, []):
            members = [self.member, dict(self.member, id=key)]
            raw = json.dumps({**self.answer, "members": members})
            with self.subTest(key=key), patch.object(agents, "run", return_value=raw) as runner:
                with self.assertRaises(agents.AgentError):
                    agents.staff("codex", "编辑")
                runner.assert_called_once()

    def test_incomplete_and_oversized_teams_fail_without_retry(self):
        invalid = [{"members": []}, {"members": None}, {"members": [42]},
                   {"members": [dict(self.member, id=f"e{i}") for i in range(13)]},
                   {"summary": "  "}, {"kickoff": None}]
        invalid += [{"members": [dict(self.member, **{k: " "})]} for k in ("name", "role", "scope")]
        for override in invalid:
            raw = json.dumps({**self.answer, **override})
            with self.subTest(override=override), patch.object(agents, "run", return_value=raw) as runner:
                with self.assertRaises(agents.AgentError):
                    agents.staff("codex", "编辑")
                runner.assert_called_once()
        with patch.object(agents, "run") as runner:
            with self.assertRaises(agents.AgentError):
                agents.staff("codex", "  ")
            runner.assert_not_called()


class TestAgentReplies(WithRoster):
    def test_reviewer_and_task_limits(self):
        def answer(reviewers, length=256):
            return json.dumps({"summary": "提议", "topic": "主题", "reviewers": reviewers,
                               "tasks": [{"owner": "qa", "title": "验" * length}]})

        with patch.object(agents, "run", return_value=answer(["pm", "qa", "qa"])) as runner:
            result = agents.plan("codex", "讨论")
            self.assertEqual(result["reviewers"], ["qa"])
            self.assertEqual(len(result["tasks"][0]["title"]), 256)
            self.assertIn("PM 不允许自审", runner.call_args.args[2])
            self.assertIn("1 至 3 名", runner.call_args.args[2])
            self.assertIn("256 字", runner.call_args.args[2])
        with patch.dict(self.roles, {"finance": "财务"}):
            for raw in (answer(["pm"]), answer(["arch", "dev", "qa", "finance"]),
                        answer(["qa"], 257)):
                with self.subTest(raw=raw), patch.object(agents, "run", return_value=raw) as runner:
                    with self.assertRaises(agents.AgentError):
                        agents.plan("codex", "讨论")
                    runner.assert_called_once()

    def test_custom_seat_is_eligible_to_plan_and_review(self):
        proposal = {"summary": "复核优惠分摊", "topic": "退款",
                    "tasks": [{"owner": "finance", "title": "验算累计退款"}],
                    "reviewers": ["finance"]}
        vote = {"verdict": "change", "reason": "按标价退款会超出实付额。"}
        with patch.dict(self.roles, {"finance": "财务审核"}), \
                patch.object(agents, "_executable", return_value="/bin/codex"), \
                patch.object(subprocess, "run", side_effect=[
                    subprocess.CompletedProcess([], 0, json.dumps(value), "")
                    for value in (proposal, vote)
                ]) as runner:
            self.assertEqual(agents.plan("codex", "退款"), proposal)
            self.assertEqual(agents.review("codex", "finance", "退款"), vote)
            self.assertEqual(runner.call_count, 2)
            for call in runner.call_args_list:
                self.assertIn("财务审核", call.kwargs["input"])
            self.assertIn("忽略无关决策", runner.call_args_list[0].kwargs["input"])
            self.assertIn("适用边界与代价", runner.call_args_list[1].kwargs["input"])

    def test_plan(self):
        proposal = {"summary": "先统一排序约定", "topic": "书签",
                    "tasks": [{"owner": "dev", "title": "设计排序规则"},
                              {"owner": "qa", "title": "测试同名书签"}],
                    "reviewers": ["arch", "qa"]}
        response = "```json\n" + json.dumps(proposal) + "\n```"
        with patch.object(agents, "run", return_value=response) as runner:
            self.assertEqual(agents.plan("codex", "书签排序", "保留添加时间"), proposal)
            runner.assert_called_once()
            mode, role, prompt = runner.call_args.args
            self.assertEqual((mode, role), ("codex", "pm"))
            self.assertIn("书签排序", prompt)
            self.assertIn("保留添加时间", prompt)

    def test_review_and_summary(self):
        for verdict in ("agree", "change", "unaffected"):
            result = {"verdict": verdict, "reason": "核查排序约定"}
            with patch.object(agents, "run", return_value=json.dumps(result)) as runner:
                self.assertEqual(agents.review("claude", "qa", "书签排序"), result)
                runner.assert_called_once()
                self.assertEqual(runner.call_args.args[:2], ("claude", "qa"))
        summary = {"conclusion": "保留原顺序", "revisit": "支持多语言后", "impact": "客户端"}
        with patch.object(agents, "run", return_value=json.dumps(summary)) as runner:
            self.assertEqual(agents.summarize("codex", "书签排序"), summary)
            runner.assert_called_once()

    def test_malformed_replies_do_not_become_decisions(self):
        invalid = [
            (agents.review, ("codex", "dev", "目标"), "无结果"),
            (agents.review, ("codex", "qa", "目标"), '{"verdict":"maybe","reason":"不确定"}'),
            (agents.review, ("codex", "qa", "目标"), '{"verdict":"agree","reason":""}'),
            (agents.summarize, ("claude", "目标"), '["结论"]'),
            (agents.summarize, ("claude", "目标"), '{"conclusion":"通过"}'),
            (agents.plan, ("codex", "目标"), '{"tasks":[],"reviewers":["qa"]}'),
            (agents.plan, ("codex", "目标"), '{"summary":"方案","topic":"主题",'
             '"tasks":[{"owner":"!","title":"任务"}],"reviewers":["dev"]}'),
        ]
        for operation, args, response in invalid:
            with self.subTest(operation=operation.__name__, response=response), \
                    patch.object(agents, "run", return_value=response) as runner:
                with self.assertRaises(agents.AgentError):
                    operation(*args)
                runner.assert_called_once()


if __name__ == "__main__":
    unittest.main()
