"""Bounded independent review, then peer rebuttal, then PM minutes."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager, nullcontext, ExitStack
from contextvars import copy_context
from threading import Thread, Event, RLock
import json

import agents
import knowledge
import branches
import allocation
import profiles
from board import apply, check, current, find, message, now, required
from roster import ACTIVE
from inbox import Inbox


class Stopped(Exception):
    pass


def context(topics, t, peers=False):
    decisions = [{"id": key, "decision": current(find(topics, key))} for key in t["depends"]]
    messages = [{k: m[k] for k in ("author", "to", "body", "sender") if k in m}
                for m in t["messages"] if m["kind"] == "message" and m["version"] == t["version"]]
    tasks = [{k: v for k, v in item.items() if k != "attempts"} for item in t["tasks"]]
    info = {"提议": t["summary"], "任务": tasks, "讨论": messages[-10:], "依赖决策": decisions}
    project = ACTIVE.get()
    if project:
        info.update(项目=project["title"], 职责=project["members"])
        info["建队背景（首项分工限启动议题）" if project.get("kickoff") and t["id"] != "T-001" else "背景"] = project["brief"]
        info["项目知识（以当前提交复核）"] = knowledge.brief(
            project, topics, t["goal"], focus=t["depends"], exclude=t["id"])
        if project.get("kickoff") and not t["decisions"] and t["id"] == "T-001":
            info["启动建议（需对照实物核实）"] = project["kickoff"]
        if project.get("intakeAnswers"):
            info["组队确认（数字对应选项编号）"] = project["intakeAnswers"]
        if project.get("repositories"):
            from projects import share_overview
            info["项目仓库"] = share_overview(project["repositories"])
        if project.get("references"):
            info["组队时由用户选取的代码快照（可能已变更）"] = project["references"]
    if peers:
        info.update(各领域意见=t["reviews"], 要求="回应他人的依据，保留尚未解决的异议，勿默认达成共识。")
    return json.dumps(info, ensure_ascii=False)


class Meetings:
    def __init__(self, board, registry=None):
        self.board = board
        self.registry = registry
        self.inbox = Inbox(board, registry) if registry else None
        self.capacity = 2
        self.waiting = {}
        self.closing = False
        self.jobs = {}
        self.autonomous = set()
        self.branch_jobs = set()
        self.lock = registry.lock if registry else RLock()

    def start(self, data, *, delegated=False):
        mode = data.get("mode")
        check(mode in agents.MODES and agents.available()[mode], "本机没有对应 CLI")
        if delegated:
            check(self.registry and data.get("job") == "drive" and mode == "codex" and
                  ACTIVE.get()["autonomy"].get("autopilot"), "未授权 PM 自主推进")
        else:
            check(data.get("actor") == "human", "请在工作台手动启动模型")
            check(data.get("job") in ("team", "plan", "review", "minutes"), "无效的会议方式")
        data = dict(data)
        project = ACTIVE.get() if self.registry else None
        if data.get("job") == "team":
            check(project and mode == "codex" and
                  (project["autonomy"]["staffing"] or project["autonomy"]["tuning"]), "请先启用 PM 调配权限")
            data["request"] = required(data, "request", 2400)
        if project and mode == "codex":
            check(data.get("teamVersion", project["teamVersion"]) == project["teamVersion"],
                  "模型或人员刚刚变化，请重新打开会议")
            data["pmLabel"] = profiles.title(profiles.normalize(profiles.profile(project, "pm"), True))
        else:
            data.pop("pmLabel", None)
        with self.lock:
            check(not self.closing, "工作台正在退出")
            full = len(self.jobs) >= self.capacity
            check(delegated or not full, "已有两项在运行，单次会议请稍后再试")
            key = self.board.start(dict(data, queued=full))
            if full:
                self.waiting[key] = (data, copy_context())
            else:
                self.launch(data, key, copy_context())
        return data["id"]

    def launch(self, data, key, ctx):
        try:
            cancel = Event()
            worker = Thread(target=ctx.run, args=(self.run, data, key, cancel), daemon=True)
            self.jobs[key] = (cancel, worker)
            if data["job"] == "drive":
                self.autonomous.add(key)
            if (data["mode"] == "codex" and ctx.get(ACTIVE) and
                    ctx.get(ACTIVE).get("autonomy", {}).get("branches")):
                self.branch_jobs.add(key)
            worker.start()
        except Exception:
            self.jobs.pop(key, None)
            self.autonomous.discard(key)
            self.branch_jobs.discard(key)
            with self.active(data, key) as (_, t):
                t.update(job=None, error="无法启动工作线程")
                if t.get("progress"):
                    t["progress"]["phase"] = "stopped"
            raise

    def schedule(self):
        with self.lock:
            return dict(limit=self.capacity, running=len(self.jobs),
                        waiting=[spec["id"] for spec, _ in self.waiting.values()])

    def dispatch(self):
        """Called under the project lock. Waiting items have no thread and reserve no model calls."""
        while not self.closing and self.waiting and len(self.jobs) < self.capacity:
            key = next(iter(self.waiting))
            data, ctx = self.waiting.pop(key)
            try:
                with self.active(data, key) as (_, topic):
                    job = topic["job"]
                    check(job.get("queued") and topic["version"] == data["version"], "排队期间版本发生变化")
                    job.update(queued=False, queuedAt=job["started"], started=now(), stage="已轮到本议题，正在准备")
                    topic["progress"].update(phase="planning", started=job["started"])
                self.launch(data, key, ctx)
            except Stopped:
                continue
            except (RuntimeError, ValueError) as exc:
                try:
                    with self.active(data, key) as (_, topic):
                        topic.update(job=None, error=str(exc)[:200])
                        topic["progress"]["phase"] = "stopped"
                except Stopped:
                    pass

    def cancel_waiting(self, reason):
        with self.lock:
            if not self.waiting:
                return
            with self.board.transaction() as topics:
                for topic in topics:
                    if topic["job"] and topic["job"]["key"] in self.waiting:
                        topic.update(job=None, error=reason)
                        topic["progress"]["phase"] = "stopped"
            self.waiting.clear()

    @contextmanager
    def active(self, data, key):
        with self.board.transaction() as topics:
            t = find(topics, data["id"])
            if not t["job"] or t["job"]["key"] != key:
                raise Stopped
            yield topics, t

    def stop(self, data):
        check(data.get("actor") == "human", "仅负责人可停止会议")
        with self.lock, self.board.transaction() as topics:
            topic = find(topics, data.get("id"))
            check(topic["job"] and data.get("key") == topic["job"]["key"], "这次运行已经结束")
            item = self.jobs.get(data["key"])
            if item:
                item[0].set()
            waiting = self.waiting.pop(data["key"], None)
            notice = "已取消排队，本轮未调用模型。" if waiting else "本次运行已停止，已完成的记录予以保留。"
            topic.update(job=None, error=notice)
            if topic.get("progress"):
                topic["progress"].update(phase="stopped", active={})
            return topic["id"]

    def settings_changed(self, p):
        self.inbox.prune(p)
        with self.lock:
            revoked = set()
            if not p["autonomy"].get("autopilot"):
                revoked.update(self.autonomous)
            if not p["autonomy"].get("branches"):
                revoked.update(self.branch_jobs)
            for key in revoked:
                self.jobs[key][0].set()

    def prune(self):
        with self.lock:
            active = {t["job"]["key"] for t in self.board.read() if t["job"]}
            for key in self.waiting.keys() - active:
                self.waiting.pop(key)
            for key, (cancel, _) in self.jobs.items():
                if key not in active:
                    cancel.set()

    def close(self):
        with self.lock:
            self.closing = True
            self.cancel_waiting("退出时已取消排队，尚未调用模型。请确认后继续。")
            workers = list(self.jobs.values())
            for cancel, _ in workers:
                cancel.set()
        if self.inbox:
            self.inbox.close()
        for _, worker in workers:
            worker.join(timeout=2)

    def with_mail(self, mode, role, ctx):
        if not self.inbox or mode != "codex":
            return ctx
        return json.dumps(dict(json.loads(ctx), 本人近期消息=self.inbox.recent(role)), ensure_ascii=False)

    def lead(self, data, key):
        mode = data["mode"]
        only_team = data["job"] == "team"
        project = ACTIVE.get() if self.registry else None
        with self.active(data, key) as (topics, t):
            check(only_team or not t["reviews"], "已有评审，请先修订方案")
            t["job"]["stage"] = "PM 正在评估岗位与模型配置" if only_team else "PM 正在拟定方案并分工"
            ctx = context(topics, t)
            info = None
            if project and mode == "codex" and any(project["autonomy"].get(k) for k in ("staffing", "tuning")):
                info = allocation.overview(project, topics, self.registry.retired(project))
        ctx = self.with_mail(mode, "pm", ctx)
        if only_team:
            directive = "本轮人员调配目标：" + data["request"] + "\n议题背景：" + t["goal"]
            changes = agents.rebalance(mode, directive, ctx, info)
        else:
            plan = agents.plan(mode, t["goal"], ctx, info) if info else agents.plan(mode, t["goal"], ctx)
            reviewers = [r for r in plan["reviewers"] if r != "pm"]
            check(1 <= len(reviewers) <= 3, "PM 未选出 1 至 3 名专业评审，可手动修改提案后再开会")
            changes = plan.get("team") if info else None
        guard = self.registry.lock if self.registry else nullcontext()
        with guard, self.active(data, key) as (topics, t):
            changed = False
            if changes:
                before, after = self.registry.pm_candidate(project["id"], info["version"], changes,
                                                            topics, t["id"], job=key)
                changed = before["teamVersion"] != after["teamVersion"]
                ACTIVE.set(after)
                note = allocation.report(before, after, changes["reason"])
            if only_team:
                check(changes, "PM 未给出调配结论")
                message(t, "human", data["request"], to="pm")
                t["job"] = None
            else:
                running, t["job"] = t["job"], None
                apply(topics, dict(action="revise", actor="pm", id=t["id"], version=t["version"],
                                   summary=plan["summary"], tasks=plan["tasks"], reviewers=reviewers))
                t["job"] = running
                message(t, "pm", plan["summary"], kind="plan")
            if changed or only_team:
                message(t, "pm", note, kind="allocation")
            if data.get("pmLabel"):
                for item in reversed(t["messages"]):
                    if item["kind"] not in ("plan", "allocation"):
                        break
                    item["profile"] = data["pmLabel"]
            if changed:
                self.registry.persist(after)

    def run(self, data, key, cancel):
        mode, job = data["mode"], data["job"]
        reset = agents.CANCEL.set(cancel)
        temporary = ExitStack()
        try:
            if job == "drive":
                from coordination import Coordination
                Coordination(self, data, key, cancel).run()
                return
            project = ACTIVE.get()
            if mode == "codex" and project and project["autonomy"].get("branches"):
                temporary.enter_context(branches.checkout(branches.repositories(project), project["id"], cancel))
            if job in ("plan", "team"):
                self.lead(data, key)
                if job == "team":
                    return
            if job != "minutes":
                for round_no in (1, 2):
                    with self.active(data, key) as (topics, t):
                        reviewers = t["reviewers"]
                        if round_no == 1:
                            reviewers = [r for r in reviewers if r not in t["reviews"]]
                        elif (len(reviewers) < 2 or not any(
                                v["verdict"] == "change" for v in t["reviews"].values())):
                            break
                        if not reviewers:
                            continue
                        ctx = context(topics, t, peers=round_no == 2)
                        t["job"]["stage"] = "第一轮 · 独立评审" if round_no == 1 else "第二轮 · 交叉回应异议"
                    with ThreadPoolExecutor(max_workers=3) as pool:
                        def vote(person, prompt=ctx, goal=t["goal"]):
                            with self.active(data, key):
                                pass
                            return agents.review(mode, person, goal, self.with_mail(mode, person, prompt))
                        pending = {pool.submit(copy_context().run, vote, r):r for r in reviewers}
                        failures = []
                        for future in as_completed(pending):
                            try:
                                result = future.result()
                            except Stopped:
                                raise
                            except Exception as exc:
                                failures.append(exc)
                                continue
                            with self.active(data, key) as (topics, t):
                                apply(topics, dict(action="review", actor=pending[future],
                                                   id=t["id"], version=t["version"], **result))
                                if mode == "codex" and self.registry:
                                    r = pending[future]
                                    label = profiles.title(profiles.profile(ACTIVE.get(), r))
                                    t["reviews"][r]["profile"] = label
                                    t["messages"][-1]["profile"] = label
                        if failures:
                            raise failures[0]
            with self.active(data, key) as (topics, t):
                check(t["reviews"], "请先收集至少一条评审意见")
                t["job"]["stage"] = "PM 正在整理纪要"
                ctx = context(topics, t, peers=True)
            minutes = agents.summarize(mode, t["goal"], self.with_mail(mode, "pm", ctx))
            with self.active(data, key) as (topics, t):
                for field in ("impact", "revisit", "conclusion"):
                    required(minutes, field)
                t.update(minutes=minutes, job=None)
                t["drafts"].append(dict(body=minutes["conclusion"], source=f"{mode} 会议纪要",
                                        author="pm", version=t["version"], at=now()))
                message(t, "pm", minutes["conclusion"], kind="minutes")
                if data.get("pmLabel"):
                    t["messages"][-1]["profile"] = data["pmLabel"]
        except Stopped:
            pass
        except Exception as exc:
            try:
                with self.active(data, key) as (_, t):
                    error = str(exc) if isinstance(exc, (agents.AgentError, ValueError)) else "会议中断，请检查本机 CLI。"
                    t.update(job=None, error=error)
                    if job == "drive" and t.get("progress"):
                        t["progress"]["phase"] = "stopped"
            except Stopped:
                pass
        finally:
            agents.CANCEL.reset(reset)
            with self.lock:
                self.jobs.pop(key, None)
                self.autonomous.discard(key)
                self.branch_jobs.discard(key)
                self.dispatch()
            temporary.close()
