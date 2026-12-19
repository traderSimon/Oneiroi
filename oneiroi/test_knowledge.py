import copy
import json
import unittest

from knowledge import records


class KnowledgeTests(unittest.TestCase):
    def setUp(self):
        self.project = dict(id="p1", title="索引", brief="按路径查找", created="2026-12-01")
        self.sha = "a" * 40
        self.last = dict(id="run2", version=2, owner="dev", state="accepted", detail="已核对边界",
                         file=dict(summary="补齐空路径处理", content="PRIVATE"),
                         git=dict(commits=[dict(task="v2-1", commit=self.sha, files=["index.py"])],
                                  checks=[dict(exit=0, note="PRIVATE")]))
        self.task = dict(id="v2-1", version=2, title="路径校验", owner="dev", done=True,
                         evidence="交付证明\n文件 · PRIVATE", at="2026-12-03", attempts=[self.last])
        self.topic = dict(id="T-001", title="建立索引", status="decided", version=2,
                          decisions=[dict(version=2, conclusion="校验输入", at="2026-12-02")],
                          tasks=[self.task])

    def test_accepted_retry(self):
        self.task["attempts"].insert(0, dict(id="run1", version=2, owner="dev",
                                             state="revise", detail="未处理空路径"))
        before = copy.deepcopy((self.project, self.topic))
        result = records(self.project, [self.topic])
        self.assertEqual([r["kind"] for r in result], ["flow", "lesson", "plan", "goal"])
        flow, lesson, plan, goal = result
        self.assertIn("index.py", flow["body"])
        self.assertIn("补齐空路径处理", flow["body"])
        self.assertIn("未处理空路径", lesson["body"])
        self.assertIn("已核对边界", lesson["body"])
        self.assertTrue({"v2-1", "run1", "run2", self.sha} <= set(lesson["evidence"]))
        self.assertEqual((plan["topic"], plan["version"]), ("T-001", 2))
        self.assertEqual((goal["topic"], goal["version"], goal["owner"]), ("", 0, "pm"))
        self.assertNotIn("PRIVATE", json.dumps(result))
        self.assertEqual((self.project, self.topic), before)

    def test_only_last_attempt_can_confirm_delivery(self):
        self.task["attempts"].append(dict(id="run3", version=2, owner="dev", state="submitted"))
        self.assertEqual([r["kind"] for r in records(self.project, [self.topic])], ["plan", "goal"])

    def test_report_retry_only_indexes_final_shared_summary(self):
        self.task["kind"] = "report"
        self.task["attempts"].insert(0, dict(id="run1", version=2, owner="dev", state="revise",
                                             detail="PRIVATE", file=dict(summary="旧稿")))
        self.last.update(detail="PRIVATE", architecture=dict(flow="PRIVATE"),
                         file=dict(summary="  已整理上手说明  ", content="PRIVATE", preview="PRIVATE",
                                   path="people/dev/workspace/PRIVATE.md"))
        self.topic["messages"] = [dict(to="pm", body="PRIVATE")]
        expected = dict(kind="report", topic="T-001", version=2, owner="dev", title="路径校验",
                        body="已整理上手说明", evidence=["v2-1", "run2"])
        for git in ({}, self.last["git"]):
            with self.subTest(has_receipt=bool(git)):
                self.last["git"] = git
                report, plan, goal = records(self.project, [self.topic])
                self.assertEqual(report, expected)
                self.assertEqual([plan["kind"], goal["kind"]], ["plan", "goal"])
        for summary in ("  ", None, {"body": "PRIVATE"}):
            with self.subTest(summary=summary):
                self.last["file"]["summary"] = summary
                self.assertEqual([r["kind"] for r in records(self.project, [self.topic])], ["plan", "goal"])

    def test_two_reports_without_commits_keep_only_their_own_public_sources(self):
        tasks = []
        expected = []
        for i, owner in enumerate(("docs", "qa"), 1):
            task_id, run = f"v2-{i}", f"final-{i}"
            source = dict(project="p1", topic="T-001", version=2, task=task_id, owner=owner)
            summary = f"公开摘要{i}"
            artifact = dict(source, attempt=run, summary=summary, content="PRIVATE-BODY",
                            preview="PRIVATE-PREVIEW", path="people/PRIVATE/workspace")
            final = dict(source, id=run, state="accepted", file=artifact, detail="PRIVATE-REVIEW")
            prior = dict(final, id=f"retry-{i}", state="revise", detail="PRIVATE-RETRY")
            tasks.append(dict(self.task, id=task_id, owner=owner, kind="report", title=f"说明{i}",
                              attempts=[prior, final], evidence="PRIVATE-EVIDENCE"))
            expected.append(dict(kind="report", topic="T-001", version=2, owner=owner,
                                 title=f"说明{i}", body=summary, evidence=[task_id, run]))
        self.topic.update(tasks=tasks, messages=[dict(to="pm", body="PRIVATE-MESSAGE")])
        rows = records(self.project, [self.topic])
        self.assertEqual(rows[:-2], expected)
        self.assertEqual([r["kind"] for r in rows[-2:]], ["plan", "goal"])
        self.assertNotIn("PRIVATE", json.dumps(rows))
        self.topic["status"] = "paused"
        self.assertEqual([r["kind"] for r in records(self.project, [self.topic])], ["goal"])

    def test_report_requires_current_identity_and_final_acceptance(self):
        self.task.update(kind="report")
        self.last.pop("git")
        for target, changes in (
            ("task", dict(done=False)), ("task", dict(evidence="")), ("task", dict(version=1)),
            ("attempt", dict(owner="qa")), ("attempt", dict(state="submitted")),
            ("attempt", dict(project="other")), ("attempt", dict(version=1)),
            ("file", dict(summary="  ")), ("file", dict(task="other")),
            ("file", dict(attempt="prior")), ("file", dict(topic="other")),
            ("file", dict(owner="qa")), ("file", dict(version=1)),
        ):
            with self.subTest(target=target, changes=changes):
                task = copy.deepcopy(self.task)
                attempt = task["attempts"][-1]
                {"task": task, "attempt": attempt, "file": attempt["file"]}[target].update(changes)
                rows = records(self.project, [dict(self.topic, tasks=[task])])
                self.assertEqual([r["kind"] for r in rows], ["plan", "goal"])

    def test_external_check_binds_commits(self):
        self.last.update(state="external")
        self.task.update(deliveredBy="human", externalCheck=dict(
            confirmedBy="human", confirmedAt="2026-12-03", exit=0, commits=[self.sha],
            command="python3 -m unittest", summary="复核空路径通过"))
        self.assertIn("复核空路径通过", records(self.project, [self.topic])[0]["body"])
        self.task["externalCheck"]["commits"] = ["b" * 40]
        self.assertEqual([r["kind"] for r in records(self.project, [self.topic])], ["plan", "goal"])


    def test_delivery_requires_current_task_and_matching_final_claim(self):
        self.last.update(project="p1", topic="T-001", task="v2-1")
        for changes in (dict(attempts=[]), dict(done=False), dict(evidence=""),
                        dict(version=1), dict(owner="qa"), dict(id="v2-2")):
            with self.subTest(changes=changes):
                topic = dict(self.topic, tasks=[dict(self.task, **changes)])
                self.assertEqual([r["kind"] for r in records(self.project, [topic])],
                                 ["plan", "goal"])
        for changes in (dict(project="p2"), dict(topic="T-002"), dict(version=1),
                        dict(state="revise"), dict(state="external")):
            with self.subTest(changes=changes):
                task = dict(self.task, attempts=[self.last, dict(self.last, id="run3", **changes)])
                topic = dict(self.topic, tasks=[task])
                self.assertEqual([r["kind"] for r in records(self.project, [topic])],
                                 ["plan", "goal"])

    def test_only_current_decided_topics_contribute(self):
        for changes in (dict(status="paused"), dict(status="review"), dict(sample=True),
                        dict(walkthrough=True), dict(project="p2"),
                        dict(decisions=self.topic["decisions"] + [dict(version=1, conclusion="旧方案")])):
            with self.subTest(changes=changes):
                result = records(self.project, [dict(self.topic, **changes)])
                self.assertEqual([r["kind"] for r in result], ["goal"])
        for flag in ("sample", "walkthrough"):
            with self.subTest(flag=flag):
                self.assertEqual(records(dict(self.project, **{flag: True}), [self.topic]), [])

    def test_lesson_and_flow_bind_to_their_own_sources(self):
        prior = dict(id="returned", task="v2-1", version=2, owner="dev",
                     state="revise", detail="缺少边界用例",
                     architecture=dict(flow="PRIVATE"))
        self.task["attempts"] = [prior, dict(prior, id="old", version=1, detail="PRIVATE"),
                                 dict(prior, id="foreign", task="v2-2", detail="PRIVATE"), self.last]
        other = dict(self.task, id="v2-2", title="独立任务",
                     attempts=[dict(self.last, id="other", git={})])
        self.topic["tasks"].append(other)
        self.last["git"]["commits"].append(dict(task="v2-2", commit="b" * 40, files=["PRIVATE.py"]))
        result = records(self.project, [self.topic])
        lessons = [r for r in result if r["kind"] == "lesson"]
        self.assertEqual(len(lessons), 1)
        lesson, = lessons
        self.assertIn(prior["detail"], lesson["body"])
        self.assertIn(self.last["detail"], lesson["body"])
        self.assertEqual(set(lesson["evidence"]), {"returned", "v2-1", "run2", self.sha, "index.py"})
        flows = {r["title"]: r["evidence"] for r in result if r["kind"] == "flow"}
        self.assertEqual(set(flows[self.task["title"]]), {"v2-1", "run2", self.sha, "index.py"})
        self.assertEqual(set(flows[other["title"]]), {"v2-2", "other"})
        self.assertNotIn("PRIVATE", json.dumps(result))

    def test_architecture_and_public_schema_exclude_private_fields(self):
        self.project["members"] = [dict(workspace="PRIVATE")]
        self.topic.update(messages=[dict(to="dev", body="PRIVATE")], drafts=[dict(body="PRIVATE")],
                          decisions=[dict(version=1, conclusion="PRIVATE"), *self.topic["decisions"]])
        self.last["architecture"] = dict(decision="accept", reason="PRIVATE",
                                         flow="先解析输入再校验路径", convention="使用相对路径")
        topics = [self.topic]
        before = copy.deepcopy((self.project, topics))
        result = records(self.project, topics)
        flow, plan, goal = result
        self.assertEqual((flow["topic"], flow["version"], flow["owner"]), ("T-001", 2, "dev"))
        self.assertIn("先解析输入再校验路径", flow["body"])
        self.assertIn("使用相对路径", flow["body"])
        self.assertIn("校验输入", plan["body"])
        self.assertEqual(goal["body"], self.project["brief"])
        encoded = json.dumps(result, ensure_ascii=False, allow_nan=False)
        self.assertEqual(json.loads(encoded), result)
        self.assertNotIn("PRIVATE", encoded)
        for item in result:
            self.assertEqual(set(item), {"kind", "title", "body", "topic", "version", "owner", "evidence"})
            self.assertIs(type(item["version"]), int)
            self.assertIsInstance(item["evidence"], list)
            self.assertTrue(all(isinstance(v, str) for v in item["evidence"]))
            for key in ("kind", "title", "body", "topic", "owner"):
                self.assertIsInstance(item[key], str)
        self.assertEqual((self.project, topics), before)

    def test_fallback_indexes_only_receipted_facts(self):
        self.last["git"]["checks"] = [dict(exit=0, note="PRIVATE", argv=["pytest"], testRun=True),
                                      dict(exit=0, argv=["cargo", "build"]),
                                      dict(exit=0, argv=["pytest"], testRun=False),
                                      dict(task="v2-2", exit=1), dict(syntaxOnly=True, exit=0)]
        flow = records(self.project, [self.topic])[0]
        self.assertEqual(flow["body"].splitlines(), ["变更文件 · index.py", "交付摘要 · 补齐空路径处理",
                                                    "复测命令通过 1 / 1 条"])
        self.last.update(git={}, file={})
        sparse = records(self.project, [self.topic])[0]
        self.assertEqual(set(sparse["evidence"]), {"v2-1", "run2"})
        self.assertNotIn("index.py", sparse["body"])
        self.assertNotIn("复测", sparse["body"])

    def test_unverifiable_commit_cannot_supply_a_changed_path(self):
        self.last["git"]["commits"].append(dict(task="v2-1", commit=self.sha[:12],
                                                files=["unverified.py"]))
        flow = records(self.project, [self.topic])[0]
        self.assertIn("index.py", flow["evidence"])
        self.assertNotIn("unverified.py", json.dumps(flow))

    def test_unconfirmed_or_failed_external_check_is_excluded(self):
        self.last["state"] = "external"
        proof = dict(confirmedBy="human", confirmedAt=self.task["at"], command="PRIVATE",
                     commits=[self.sha], exit=0, summary="操作员复验通过")
        for changes in (dict(confirmedBy="dev"), dict(exit=1), dict(commits=[]), dict(summary="")):
            with self.subTest(changes=changes):
                task = dict(self.task, deliveredBy="human", externalCheck=dict(proof, **changes))
                result = records(self.project, [dict(self.topic, tasks=[task])])
                self.assertEqual([r["kind"] for r in result], ["plan", "goal"])

    def test_sort_uses_source_time_with_stable_ties_and_missing_times_last(self):
        self.project["created"] = "2026-12-03T08:00:00+08:00"
        self.task["at"] = "2026-12-03T00:01:00Z"
        self.topic["decisions"][-1]["at"] = "2026-12-03T00:00:00Z"
        def undated(key):
            return dict(self.topic, id=key, tasks=[], decisions=[dict(version=2, conclusion=key)])

        result = records(self.project, [undated("T-003"), self.topic, undated("T-002")])
        self.assertEqual([(r["kind"], r["topic"]) for r in result],
                         [("flow", "T-001"), ("goal", ""), ("plan", "T-001"),
                          ("plan", "T-003"), ("plan", "T-002")])

    def test_lengths_and_unique_evidence_after_truncation(self):
        self.topic["title"] = self.project["title"] = self.task["title"] = "题" * 160
        self.project["brief"] = self.topic["decisions"][-1]["conclusion"] = "文" * 1800
        self.last.update(architecture=dict(flow="流" * 1800), detail="果" * 1800)
        self.task["attempts"].insert(0, dict(id="run1", owner="dev", version=2, state="revise",
                                             detail="因" * 1800))
        prefix = "src/" + "a/" * 130
        self.last["git"]["commits"][0]["files"] = [prefix + "x", prefix + "y",
                                                   *[f"file{i}.py" for i in range(20)]]
        result = records(self.project, [self.topic])
        self.assertEqual(len(result), 4)
        for row in result:
            self.assertLessEqual(len(row["title"]), 120)
            self.assertLessEqual(len(row["body"]), 1200)
            evidence = row["evidence"]
            self.assertEqual(len(evidence), len(set(evidence)))
            self.assertLessEqual(len(evidence), 12)
            self.assertTrue(all(len(item) <= 256 for item in evidence))
        self.assertIn(self.sha, result[0]["evidence"])


if __name__ == "__main__":
    unittest.main()
