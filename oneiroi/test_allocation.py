"""Regression tests for durable role isolation, delegation boundaries and concurrent edits."""
from pathlib import Path
import tempfile
from threading import Barrier, Thread
import unittest
from unittest.mock import patch

import app
import profiles
import team_mcp
from projects import Projects
from roster import ACTIVE


class Delegation(unittest.TestCase):
    def setUp(self):
        self.addCleanup(ACTIVE.reset, ACTIVE.set(None))
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        models = [
            dict(id="deep", efforts=["medium", "high", "persistent"], name="Deep", default="medium"),
            dict(id="fast", efforts=["low", "high"], name="Fast", default="low"),
        ]
        cache = patch.object(profiles, "_cache", dict(models=models, source="cache"))
        cache.start()
        self.addCleanup(cache.stop)
        self.projects = Projects(self.home)
        self.people = [dict(id=k, name=k, role=k, scope="负责 " + k) for k in ("dev", "qa")]
        self.pid = self.projects.create(dict(
            title="报表", brief="导出", members=self.people,
            autonomy=dict(tuning=True, staffing=True, persistent=False),
            pmProfile=dict(model="deep", effort="persistent"),
            profiles=dict(qa=dict(model="fast", effort="high", managed=False)),
        ))["id"]

    def adjust(self, version=1, **changes):
        return self.projects.pm_adjust(self.pid, dict(
            teamVersion=version, team=dict(reason="调整导出职责", **changes)
        ))

    def test_change_is_atomic_and_does_not_override_specific_or_global_locks(self):
        for item in [
            dict(id="dev", model="deep", effort="persistent"),
            dict(id="dev", model="fast", effort="persistent"),
            dict(id="qa", model="deep", effort="high"),
            dict(id="pm", model="deep", effort="medium"),
            dict(id="dev", model="fast", effort="high", managed=True),
            dict(id="dev", model="--help", effort="low"),
        ]:
            with self.subTest(item=item), self.assertRaises(ValueError):
                self.adjust(add=[dict(id="writer", role="文档", scope="说明")], set=[item])
        saved = self.projects.load(self.pid)
        self.assertEqual(saved["teamVersion"], 1)
        self.assertEqual(saved["profiles"]["pm"]["effort"], "persistent")
        self.assertFalse(saved["profiles"]["qa"]["managed"])
        self.assertFalse((self.projects.root / self.pid / "people/writer").exists())
        self.assertEqual(saved["teamLog"], [])

    def test_authority_is_scoped_and_persists_across_restarts(self):
        self.projects.revise_settings(self.pid, dict(
            teamVersion=1, autonomy=dict(staffing=False, tuning=True, persistent=True)
        ))
        self.adjust(2, set=[dict(id="dev", model="deep", effort="persistent")])
        with self.assertRaises(ValueError):
            self.adjust(3, remove=["qa"])
        other = self.projects.create(dict(title="另一队", brief="同名岗位", members=self.people))
        restored = Projects(self.home)
        self.assertEqual(restored.load(self.pid)["profiles"]["dev"]["effort"], "persistent")
        self.assertEqual(restored.load(other["id"])["profiles"]["dev"]["effort"], "medium")
        self.assertNotIn("persistent", profiles.for_pm({})["deep"])
        with self.assertRaises(ValueError):
            self.adjust(3, set=[dict(id="dev", model="fast", effort="persistent")])

    def test_concurrent_plans_do_not_overwrite_each_other(self):
        gate = Barrier(2)
        applied = []
        def submit(key):
            gate.wait()
            try:
                self.adjust(add=[dict(id=key, role="研究", scope="对比格式")])
                applied.append(key)
            except ValueError:
                pass
        workers = [Thread(target=submit, args=(key,)) for key in ("analyst", "research")]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(5)
        self.assertEqual(len(applied), 1)
        self.assertEqual(set(self.projects.load(self.pid)["profiles"]), {"pm","dev","qa", applied[0]})

    def test_paused_work_prevents_removal_and_retired_ids_never_return(self):
        work = self.projects.board(self.pid)
        key = work.act(dict(actor="pm", action="open", title="导出", goal="回归测试",
                             reviewers=["qa"], tasks=[dict(owner="dev", title="实现")]))
        work.act(dict(actor="human", action="pause", id=key, version=1, reason="等需求"))
        for role in ("qa", "dev"):
            with self.assertRaisesRegex(ValueError, "交接"):
                self.adjust(remove=[role])
        member = dict(id="ops", role="运维", scope="发布")
        self.adjust(add=[member])
        self.adjust(2, remove=["ops"])
        self.assertTrue((self.projects.root / self.pid / "people/ops/context.md").is_file())
        with self.assertRaises(ValueError):
            self.adjust(3, add=[member])

    def test_scoped_pm_cannot_elevate_or_write_after_permissions_are_revoked(self):
        server = app.create_server(self.home, 0)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        Thread(target=server.serve_forever, kwargs={"poll_interval": .05}, daemon=True).start()
        url = f"http://127.0.0.1:{server.server_port}"
        with patch.object(team_mcp, "HOME", self.home), patch.object(team_mcp, "select_project", server.projects.load):
            pm = team_mcp.Workbench("pm", url, "unused", self.pid)
            dev = team_mcp.Workbench("dev", url, "unused", self.pid)
            info = team_mcp.invoke(pm, "team_state", {})
            change = dict(teamVersion=info["version"], team=dict(
                reason="校对文档", add=[dict(id="writer", role="文档", scope="说明", model="fast", effort="low")]
            ))
            with self.assertRaises(team_mcp.TeamError):
                dev._request(dict(action="team_adjust", actor="pm", **change))
            with self.assertRaises(team_mcp.TeamError):
                pm._request(dict(action="project_profiles", actor="human", teamVersion=1))
            self.assertEqual(team_mcp.invoke(pm, "team_adjust", change)["version"], 2)
            server.projects.revise_settings(self.pid, dict(teamVersion=2, autonomy={}))
            with self.assertRaises(team_mcp.TeamError):
                team_mcp.invoke(pm, "team_adjust", dict(teamVersion=3, team=dict(reason="结束", remove=["writer"])))
            self.assertIn("writer", server.projects.load(self.pid)["profiles"])
