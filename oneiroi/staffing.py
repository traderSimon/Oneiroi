"""Durable PM conversations. Model calls never hold the project or intake lock."""

from __future__ import annotations

from copy import deepcopy
import json
import re
import threading
import time
from uuid import uuid4

import agents
import pm_cli
import profiles
from board import check, required
from projects import clarifications, inspect_repositories, paths_for, save_json, share_overview, validate


def timestamp():
    return int(time.time() * 1000)


def prepared_brief(job):
    pairs = [f"PM：{p['question']}\n答：{p['answer']}" for p in job["replies"]]
    return "\n\n".join([job["brief"], *pairs])


def inputs(data):
    mode = data.get("mode")
    check(mode in (*agents.MODES, "manual"), "请选择组队方式")
    paths = paths_for(data)
    if mode == "codex" and profiles.policy(data.get("autonomy", {}))["branches"]:
        check(paths, "请先关联有提交记录的 Git 仓库")
    refs = data.get("references", [])
    check(isinstance(refs, list) and len(refs) <= 5, "最多引用 5 段代码")
    refs = [required({"ref": ref}, "ref", 1000) for ref in refs]
    check(not refs or paths, "请先选择引用代码所在的仓库")
    return dict(
        title=required(data, "title", 120),
        brief=required(data, "brief", 6000),
        mode=mode,
        pmProfile=profiles.normalize(data.get("pmProfile", profiles.default(True)), True),
        autonomy=profiles.policy(data.get("autonomy", {}) if mode == "codex" else {}),
        repo=paths[0] if paths else "",
        repos=paths,
        allowCodeSearch=data.get("allowCodeSearch") is True,
        references=refs,
        auto=data.get("auto") is True,
    )


def manual_plan(job):
    return dict(
        summary="已列出两个可调整的示例岗位。没有调用模型。",
        members=[
            dict(id="dev", name="dev", role="开发工程师", scope="负责实现，向测试交付可复现的版本。"),
            dict(id="qa", name="qa", role="测试工程师", scope="独立验证目标和边界，提交验收结果。"),
        ],
        kickoff=prepared_brief(job)[:6000],
    )


class Staffing:
    def __init__(self, projects, propose=pm_cli.propose):
        self.projects = projects
        self.root = projects.home / "intakes"
        self.lock = threading.RLock()
        self.workers = {}
        self.jobs = {}
        self.propose = propose
        for path in self.root.glob("*.json"):
            try:
                job = json.loads(path.read_text(encoding="utf-8"))
                if path.stem != job["id"] or not re.fullmatch("[a-f0-9]{32}", path.stem):
                    continue
                if job["state"] in ("running", "creating"):
                    if (projects.root / job["projectId"] / "project.json").is_file():
                        self.store(job, "created", "团队已建立", "created")
                    else:
                        job["error"] = "上次组队被中断，需求和已收到的回答已保存。"
                        self.store(job, "interrupted", job["error"], "failed")
                if job["state"] == "created" and job.get("replies"):
                    projects.answers[job["projectId"]] = clarifications(job["replies"])
                self.jobs[job["id"]] = job
            except (KeyError, TypeError, ValueError):
                continue

    def store(self, job, phase, message, state=None):
        job["updated"] = timestamp()
        job["rev"] += 1
        if state:
            job["state"] = state
        job["events"].append(dict(at=job["updated"], phase=phase, message=message))
        job["events"] = job["events"][-64:]
        save_json(self.root / (job["id"] + ".json"), job)

    def listing(self):
        with self.lock:
            return [
                {k: job[k] for k in ("title", "id", "state", "updated", "rev")}
                for job in sorted(self.jobs.values(), key=lambda j: -j["updated"])
                if job["state"] != "created" and not job.get("archived")
            ]

    def dispatch(self, data):
        check(data.get("actor") == "human", "仅项目负责人可组队")
        op = data.get("op")
        key = data.get("id")
        check(isinstance(key, str) and re.fullmatch("[a-f0-9]{32}", key), "无效的对话 ID")
        with self.lock:
            job = self.jobs.get(key)
            if op == "start":
                if job:
                    return deepcopy(job)
                info = inputs(data)
                job = dict(
                    id=key,
                    rev=0,
                    projectId="p-" + uuid4().hex[:10],
                    replies=[],
                    events=[],
                    state="new",
                    decide=False,
                    error="",
                    plan=None,
                    question=None,
                    **info,
                )
                self.launch(job)
                return deepcopy(job)
            check(job is not None, "未找到这次组队，请重新发送需求")
            if op == "read" or job["state"] == "created":
                return deepcopy(job)
            if op == "cancel":
                if job["state"] == "running" and job["attempt"] == data.get("attempt"):
                    self.workers[key][0].set()
                    self.store(job, "cancelled", "已停止这次调用，需求和回答已保留", "cancelled")
                return deepcopy(job)
            if job["rev"] != data.get("rev"):
                return deepcopy(job)
            state = job["state"]
            if op == "archive":
                check(state not in ("running", "creating"), "请先停止组队")
                job["archived"] = True
                self.store(job, "archived", "已收起对话")
            elif op == "answer":
                check(state == "question", "当前没有待回答的问题")
                decide = data.get("decide") is True
                answer = "由 PM 根据当前信息决定" if decide else required(data, "answer", 1200)
                reply = {**job["question"], "answer": answer, "mode": job["mode"]}
                if job["mode"] == "codex":
                    reply["pmProfile"] = job.get("pmProfile")
                    if "pmProfile" in data:
                        job["pmProfile"] = profiles.normalize(data["pmProfile"], True)
                job["replies"].append(reply)
                job["decide"] = decide
                self.launch(job)
            elif op == "retry":
                check(state in ("failed", "cancelled", "ready", "question"), "目前无法重试")
                if data.get("mode") == "manual":
                    job.update(mode="manual", auto=False, autonomy=profiles.policy({}))
                elif job["mode"] == "codex" and "pmProfile" in data:
                    job["pmProfile"] = profiles.normalize(data["pmProfile"], True)
                self.launch(job)
            elif op == "accept":
                check(state == "ready", "请先等待组队建议")
                proposal = agents.parse_team(
                    dict(
                        summary=job["plan"]["summary"],
                        members=data.get("members", job["plan"]["members"]),
                        kickoff=data.get("kickoff", job["plan"]["kickoff"]),
                    )
                )
                validate(proposal["members"])
                check(len(proposal["kickoff"]) <= 6000, "启动议题请控制在 6000 字以内")
                edited = data.get("profiles", job["plan"].get("profiles", {}))
                check(isinstance(edited, dict), "成员模型设置有误")
                proposal["profiles"] = {
                    m["id"]: profiles.normalize(edited.get(m["id"], profiles.default()))
                    for m in proposal["members"]
                }
                job["plan"] = proposal
                self.launch(job, create_only=True)
            else:
                raise ValueError("未知组队操作")
            return deepcopy(job)

    def launch(self, job, create_only=False):
        cancel = threading.Event()
        worker = threading.Thread(target=self.run, args=(job["id"], cancel, create_only), daemon=True)
        job.update(started=timestamp(), attempt=uuid4().hex, error="", question=None)
        if not create_only:
            job["plan"] = None
        self.jobs[job["id"]] = job
        self.workers[job["id"]] = (cancel, worker)
        self.store(
            job,
            "received",
            "已收到项目说明" if not job["replies"] else "已收到补充信息",
            "creating" if create_only else "running",
        )
        worker.start()

    def run(self, key, cancel, create_only):
        def live():
            if cancel.is_set() or self.workers.get(key, (None,))[0] is not cancel:
                raise pm_cli.Cancelled()

        def note(phase, message):
            with self.lock:
                live()
                self.store(self.jobs[key], phase, message)

        try:
            with self.lock:
                live()
                job = self.jobs[key]
                request = deepcopy(job)
            repos = inspect_repositories(paths_for(request), note)
            if not create_only:
                context = {}
                if repos:
                    context["仓库"] = share_overview(repos)
                if request["references"]:
                    context["用户选取的代码摘录"] = request["references"]
                    note("references", f"已附上你选定的 {len(request['references'])} 段代码")
                if request["mode"] == "manual":
                    proposal = manual_plan(request)
                else:
                    proposal = self.propose(request, context, note, cancel)
                with self.lock:
                    live()
                    if proposal.get("question"):
                        job["question"] = proposal
                        self.store(job, "ask", "PM 需要你确认一项取舍", "question")
                        return
                    validate(proposal["members"])
                    proposal.setdefault("profiles", {m["id"]: profiles.default() for m in proposal["members"]})
                    job["plan"] = proposal
                    building = job["auto"] and job["mode"] != "manual"
                    self.store(
                        job,
                        "proposal",
                        f"已拟定 {len(proposal['members'])} 个专业岗位",
                        "creating" if building else "ready",
                    )
                    if not building:
                        return
            note("creating", "正在创建身份、工作区和启动议题")
            self.projects.create(
                {**request, **job["plan"], "brief": prepared_brief(request)},
                project_id=request["projectId"],
                inspected=repos,
            )
            with self.lock:
                self.store(job, "created", "团队已建立，启动议题已就绪", "created")
            if request.get("autonomy", {}).get("autopilot") and not cancel.is_set():
                self.projects.begin(request["projectId"], "T-001", 1, "pm", "根据启动目标安排首轮工作", kickoff=True)
        except pm_cli.Cancelled:
            pass
        except Exception as exc:
            with self.lock:
                if (not cancel.is_set() and self.workers.get(key, (None,))[0] is cancel
                        and job.get("state") != "created"):
                    expected = isinstance(exc, (agents.AgentError, ValueError))
                    job["error"] = (
                        str(exc)[:350] if expected else "本地组队服务出错。请检查存储空间和目录权限。"
                    )
                    self.store(job, "error", job["error"], "failed")
        finally:
            with self.lock:
                if self.workers.get(key, (None,))[0] is cancel:
                    del self.workers[key]

    def close(self):
        with self.lock:
            remaining = list(self.workers.values())
            for key, (cancel, _) in self.workers.items():
                if self.jobs[key]["state"] == "running":
                    cancel.set()
        for _, worker in remaining:
            worker.join(timeout=3)
