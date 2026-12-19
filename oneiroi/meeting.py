"""Bounded independent review, then peer rebuttal, then PM minutes."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from contextvars import copy_context
from threading import BoundedSemaphore, Thread
import json

import agents
from board import apply, check, current, find, message, now, required
from roster import ACTIVE


class Stopped(Exception):
    pass


def context(topics, t, peers=False):
    decisions = [{"id": key, "decision": current(find(topics, key))} for key in t["depends"]]
    messages = [{k: m[k] for k in ("author", "to", "body")}
                for m in t["messages"] if m["kind"] == "message" and m["version"] == t["version"]]
    info = {"提议": t["summary"], "任务": t["tasks"], "讨论": messages[-10:], "依赖决策": decisions}
    project = ACTIVE.get()
    if project:
        info.update(项目=project["title"], 背景=project["brief"], 职责=project["members"])
        if project.get("repositories"):
            from projects import share_overview
            info["项目仓库"] = share_overview(project["repositories"])
        if project.get("references"):
            info["组队时由用户选取的代码快照（可能已变更）"] = project["references"]
    if peers:
        info.update(各领域意见=t["reviews"], 要求="回应他人的依据，保留尚未解决的异议，勿默认达成共识。")
    return json.dumps(info, ensure_ascii=False)


class Meetings:
    def __init__(self, board):
        self.board = board
        self.capacity = BoundedSemaphore(2)

    def start(self, data):
        mode = data.get("mode")
        check(mode in agents.MODES and agents.available()[mode], "本机没有对应 CLI")
        check(data.get("actor") == "human", "请在工作台手动启动模型")
        check(data.get("job") in ("plan", "review", "minutes"), "无效的会议方式")
        check(self.capacity.acquire(blocking=False), "已有两场会议运行中，请稍后再试")
        key = None
        try:
            key = self.board.start(data)
            Thread(target=copy_context().run, args=(self.run, data, key), daemon=True).start()
        except Exception:
            self.capacity.release()
            if key:
                with self.active(data, key) as (_, t):
                    t.update(job=None, error="无法启动工作线程")
            raise
        return data["id"]

    @contextmanager
    def active(self, data, key):
        with self.board.transaction() as topics:
            t = find(topics, data["id"])
            if not t["job"] or t["job"]["key"] != key:
                raise Stopped
            yield topics, t

    def run(self, data, key):
        mode, job = data["mode"], data["job"]
        try:
            with self.active(data, key) as (topics, t):
                if job == "plan":
                    check(not t["reviews"], "已有评审，请先修订方案")
                    t["job"]["stage"] = "PM 正在拟定方案并分工"
                    ctx = context(topics, t)
            if job == "plan":
                plan = agents.plan(mode, t["goal"], ctx)
                reviewers = [r for r in plan["reviewers"] if r != "pm"]
                check(1 <= len(reviewers) <= 3, "PM 未选出 1 至 3 名专业评审，可手动修改提案后再开会")
                with self.active(data, key) as (topics, t):
                    # Supersede the intake version so that stale bot writes cannot affect the plan.
                    running, t["job"] = t["job"], None
                    apply(topics, dict(action="revise", actor="pm", id=t["id"], version=t["version"],
                                       summary=plan["summary"], tasks=plan["tasks"], reviewers=reviewers))
                    t["job"] = running
                    message(t, "pm", plan["summary"], kind="plan")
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
                        def vote(person):
                            with self.active(data, key):
                                pass
                            return agents.review(mode, person, t["goal"], ctx)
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
                        if failures:
                            raise failures[0]
            with self.active(data, key) as (topics, t):
                check(t["reviews"], "请先收集至少一条评审意见")
                t["job"]["stage"] = "PM 正在整理纪要"
                ctx = context(topics, t, peers=True)
            minutes = agents.summarize(mode, t["goal"], ctx)
            with self.active(data, key) as (topics, t):
                for field in ("impact", "revisit", "conclusion"):
                    required(minutes, field)
                t.update(minutes=minutes, job=None)
                t["drafts"].append(dict(body=minutes["conclusion"], source=f"{mode} 会议纪要",
                                        author="pm", version=t["version"], at=now()))
                message(t, "pm", minutes["conclusion"], kind="minutes")
        except Stopped:
            pass
        except Exception as exc:
            try:
                with self.active(data, key) as (_, t):
                    error = str(exc) if isinstance(exc, (agents.AgentError, ValueError)) else "会议中断，请检查本机 CLI。"
                    t.update(job=None, error=error)
            except Stopped:
                pass
        finally:
            self.capacity.release()
