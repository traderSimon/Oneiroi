"""One atomic write per action. No database lock is held during a model call."""
from __future__ import annotations

import datetime
import json
from pathlib import Path
import sqlite3
import uuid
from contextlib import closing, contextmanager

from roster import ACTIVE, ROLES


def now():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def required(obj, key, limit=6000):
    value = obj.get(key)
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f"请填写 {key}，最多 {limit} 字")
    return value.strip()


def check(ok, message):
    if not ok:
        raise ValueError(message)


def find(topics, key):
    for topic in topics:
        if topic["id"] == key:
            return topic
    raise ValueError("议题不存在")


def role(name, extras=()):
    check(isinstance(name, str) and (name in ROLES or name in extras), "未知成员")
    return name


def task_mode(task, position):
    values = {}
    if "requirements" in task:
        values["requirements"] = required(task, "requirements", 4000)
    if "kind" in task:
        check(task["kind"] in ("code", "test", "report"), "任务类型须为 code、test 或 report")
        values["kind"] = task["kind"]
    if "after" in task:
        deps = task["after"]
        check(isinstance(deps, list) and all(type(n) is int and 1 <= n < position for n in deps),
              "任务依赖只能引用前面任务的序号，从 1 开始")
        values["after"] = list(dict.fromkeys(deps))
    return values


def proposal(data, version):
    reviewers = data.get("reviewers")
    check(isinstance(reviewers, list) and reviewers, "至少邀请一名受影响的专业成员")
    for member in reviewers:
        check(role(member) != "pm", "PM 不参与自己提案的表决")
    check(len(reviewers) == len(set(reviewers)), "评审成员重复")
    tasks = data.get("tasks")
    check(isinstance(tasks, list) and 1 <= len(tasks) <= 12, "请提供 1 至 12 项交付物")
    items = []
    for i, t in enumerate(tasks, 1):
        check(isinstance(t, dict), "无效的任务")
        items.append(dict(id=f"v{version}-{i}", title=required(t, "title", 256),
                          owner=role(t.get("owner")), version=version, done=False, evidence="",
                          **task_mode(t, i)))
    return dict(reviewers=reviewers, tasks=items, version=version, reviews={}, status="review",
                minutes=None, summary=required(data, "summary") if "summary" in data else data["goal"])


def message(t, author, body, to="all", kind="message"):
    t["updated"] = now()
    t["messages"].append(dict(author=author, to=to, body=body, at=t["updated"],
                              version=t["version"], kind=kind))
    project = ACTIVE.get()
    if project and (author in ROLES or author == "human"):
        from roster import identity
        t["messages"][-1]["sender"] = identity(author)


def current(t):
    if t["status"] == "decided" and t["decisions"]:
        return t["decisions"][-1]


def same_version(t, row):
    return type(row.get("version")) is int and row["version"] == t["version"]


def active_task(project, t, data):
    check(data.get("project", project) == project, "回执不属于当前项目")
    decision = current(t)
    check(decision and same_version(t, decision), "仅可操作当前生效决策的任务")
    task = next((x for x in t["tasks"] if x["id"] == data.get("task")), None)
    check(task and same_version(t, task), "任务不属于当前版本")
    check(not task["done"], "任务已完成")
    waiting = [t["tasks"][n - 1]["id"] for n in task.get("after", []) if not t["tasks"][n - 1]["done"]]
    check(not waiting, "请等待前置任务交付 · " + "、".join(waiting))
    return task


def latest_attempt(task, data):
    if task.get("attempts"):
        last = task["attempts"][-1]
        check(isinstance(last.get("id"), str) and last["id"] and last["id"] == data.get("attempt"),
              "当前执行编号已变化，请先读取接手记录")
        return last


def check_claim(project, t, task, record, *, allow_legacy=False):
    check(record.get("owner") == task["owner"] and same_version(t, record), "接手记录与当前负责人或版本不符")
    if allow_legacy and {"project", "topic", "task", "claimedAt", "executionStartedAt"}.isdisjoint(record):
        return
    check(project is not None and record.get("project") == project and
          record.get("topic") == t["id"] and record.get("task") == task["id"],
          "接手记录缺少或不符合当前项目、议题或任务信息，请核对后重新接手")


def verification_record(project, topic, task, attempt, report):
    """Bind an operator-supplied check to its exact work. Never execute commands from a report."""
    check(attempt and attempt.get("state") == "external", "该任务当前无需补充外部复测")
    commits = [r["commit"] for r in (attempt.get("git") or {}).get("commits", [])]
    check(commits and isinstance(report, dict) and report.get("format") == "oneiroi-verification-v1",
          "请选择本任务对应的 Oneiroi 复测回执 JSON")
    check(project and report.get("project") == project and report.get("topic") == topic["id"]
          and same_version(topic, report) and report.get("owner") == task["owner"]
          and report.get("task") == task["id"] and report.get("attempt") == attempt["id"]
          and report.get("commits") == commits, "回执与当前项目、任务版本、负责人、执行编号或提交不匹配")
    check(type(report.get("exit")) is int and report["exit"] == 0, "复测未通过，请先检查失败项")
    command, summary = required(report, "command", 800), required(report, "summary", 1600)
    check(command.isprintable() and "\x00" not in summary, "复测说明含无效字符")
    return dict(command=command, summary=summary, commits=commits, exit=0)


def can_publish(t):
    verdicts = [t["reviews"].get(r, {}).get("verdict") for r in t["reviewers"]]
    routing = t.get("routing") or {}
    if routing.get("risk") == "architecture" and t["reviews"].get("arch", {}).get("verdict") != "agree":
        return False
    direct = routing.get("risk") == "local" and routing.get("version") == t["version"] and not t["reviewers"]
    return (t["status"] == "review" and not t.get("progress", {}).get("question") and (direct or "agree" in verdicts) and
            all(v in ("agree", "unaffected") for v in verdicts))


def pause(topics, first, author, reason):
    """Only explicit decision dependencies propagate. Never infer code impact."""
    queue = [(first, reason)]
    while queue:
        t, why = queue.pop(0)
        if t["status"] == "paused":
            continue
        t["status"] = "paused"
        t["job"] = None
        t["error"] = ""
        t["pauseReason"] = why
        message(t, author, "暂停并复核 · " + why, kind="pause")
        for dep in topics:
            if t["id"] in dep["depends"]:
                queue.append((dep, f"依赖的决策「{t['title']}」已暂停。{why}"[:6000]))


def continuation(topics, source):
    check(isinstance(source, dict), "请从已交付任务选择迭代起点")
    parent = find(topics, required(source, "id", 32))
    check(same_version(parent, source) and current(parent) and same_version(parent, current(parent))
          and not parent.get("sample") and not parent["job"] and parent["tasks"]
          and all(task["done"] for task in parent["tasks"]),
          "原任务的版本、决策或交付已变化，请重新核对")
    return parent


def apply(topics, data, *, project=None):
    check(isinstance(data, dict), "请求格式有误")
    op = required(data, "action", 32)
    actor = role(data.get("actor"), ("human",))
    if op in ("open", "idea"):
        check(actor in ("pm", "human"), "只有 PM 或用户能新建议题")
        check(op != "idea" or actor == "human", "新想法由负责人提交")
        goal = required(data, "goal", 10000)
        deps = data.get("depends", [])
        check(isinstance(deps, list), "决策引用应为列表")
        for key in deps:
            check(current(find(topics, key)), "只能依赖生效的决策")
        plan = (dict(reviewers=[], tasks=[], version=1, reviews={}, status="review", minutes=None, summary=goal)
                if op == "idea" else proposal(data, 1))
        t = dict(id="T-" + str(len(topics) + 1).zfill(3), title=required(data, "title", 120),
                 goal=goal, owner="pm", decisions=[], messages=[], drafts=[], archive=[],
                 job=None, error="", depends=list(dict.fromkeys(deps)), pauseReason="",
                 **plan)
        if data.get("continueFrom") is not None:
            check(op == "idea" and actor == "human", "迭代由所有者从已验收工作发起")
            parent = continuation(topics, data["continueFrom"])
            t["continueFrom"] = dict(id=parent["id"], version=parent["version"])
            if parent["id"] not in t["depends"]:
                t["depends"].append(parent["id"])
        topics.insert(0, t)
        note = ("已保存目标，等待 PM 分工" if op == "idea" else
                "创建了议题，邀请 " + "、".join(ROLES[x] for x in t["reviewers"]) + " 参与评审")
        message(t, actor, note, kind="event")
        return t
    t = find(topics, data.get("id"))
    check(same_version(t, data), "版本已更新，请重读方案后再操作")
    v = t["version"]
    if op == "walkthrough":
        from demo import walkthrough
        check(actor == "human", "仅供用户体验")
        walkthrough(topics, t)
    elif op == "message":
        message(t, actor, required(data, "body"), role(data.get("to"), ("all", "human")))
    elif op == "draft":
        t["drafts"].append(dict(author=actor, body=required(data, "body"), at=now(),
                                source=required(data, "source", 512), version=v))
        message(t, actor, "提交了一份知识草稿", kind="event")
    elif op == "pause":
        check(t["status"] != "paused", "已暂停")
        pause(topics, t, actor, required(data, "reason"))
    elif op == "complete":
        task = active_task(project, t, data)
        check(actor in (task["owner"], "human"), "须由任务负责人或用户提交交付物")
        last = latest_attempt(task, data)
        if "report" in data:
            check(actor == "human", "复测回执须由项目负责人核对")
            proof = verification_record(project, t, task, last, data["report"])
            task["externalCheck"] = dict(proof, confirmedAt=now(), confirmedBy=actor)
        if last:
            check(actor == "human" or last["state"] in ("claimed", "accepted"), "须先用 task_claim 接手本任务")
            if last["state"] == "claimed":
                check_claim(project, t, task, last, allow_legacy=True)
                last.update(state="accepted", returned=now(), detail="执行端已提交交付证据")
        else:
            check(not data.get("attempt"), "此回执不属于当前执行")
        task.update(done=True, evidence=required(data, "evidence"), at=now(), deliveredBy=actor)
        message(t, actor, f"已交付「{task['title']}」\n{task['evidence']}", kind="complete")
        t["drafts"].append(dict(author=actor, body=task["evidence"], source=task["title"], version=v, at=now()))
    elif op == "revise":
        check(actor in ("human", "pm"), "由 PM 或用户发起新一轮评审")
        check(not t["job"], "请等待当前会议结束或先暂停")
        for key in t["depends"]:
            check(current(find(topics, key)), "请先复核并发布上游决策 " + key)
        new = proposal({**data, "summary": required(data, "summary")}, v + 1)
        if current(t):
            pause(topics, t, actor, "方案已修订")
        t["archive"].append({k: t[k] for k in ("summary", "reviewers", "tasks", "version", "reviews", "minutes", "pauseReason")})
        t.update(**new, error="", pauseReason="")
        t.pop("progress", None)
        t.pop("routing", None)
        message(t, actor, f"已发起 v{v+1} 复核。旧版评审和任务证据保留在历史中。", kind="event")
    elif op in ("review", "record_review"):
        seat = actor
        if op == "record_review":
            check(actor == "human" and not t.get("routing"), "PM 自主推进的方案须由受邀成员自行评审")
            seat = role(data.get("reviewer"))
            check(seat not in t["reviews"] or t["reviews"][seat].get("recordedBy") == "human",
                  "不能代写或覆盖员工已经提交的意见")
        check(t["status"] == "review" and seat in t["reviewers"], "仅受邀成员可评审当前提案")
        vote = data.get("verdict")
        check(vote in ("agree", "change", "unaffected"), "无效评审结论")
        reason = required(data, "reason")
        if actor == "human":
            reason = f"所有者代录 · {seat}\n{reason}"
        t["reviews"][seat] = dict(verdict=vote, reason=reason, at=now(), version=v, recordedBy=actor)
        t["minutes"] = None
        message(t, actor, reason, kind=vote)
    elif op == "publish":
        check(actor in ("pm", "human"), "由 PM 或用户发布")
        check(not t["job"], "本轮评审仍在进行")
        check(can_publish(t), "须收齐评审、无修改请求且至少一人同意")
        for key in t["depends"]:
            check(current(find(topics, key)), "上游决策待复核")
        d = {k: required(data, k) for k in ("conclusion", "impact", "revisit")}
        t["decisions"].append(dict(**d, author=actor, version=v, at=now(), route=t.get("routing", {}).get("risk", "review"),
                                   sources={key:find(topics,key)["version"] for key in t["depends"]}))
        t["status"] = "decided"
        message(t, actor, "决策生效，已写入团队知识库。\n影响范围 · " + d["impact"], kind="publish")
    else:
        raise ValueError("不支持的操作")
    return t


class Board:
    def __init__(self, path: Path, demo=False, *, recover=False):
        self.path = path
        self.project = path.parent.name
        with self.transaction() as topics:
            if demo and not topics:
                from demo import seed
                seed(topics)
            # Opening a second handle for inspection must never interrupt a live job.
            if not recover:
                return
            for t in topics:
                if t["job"]:
                    notice = ("上次排队时应用退出，未启动模型。可继续推进。"
                              if t["job"].get("queued") else "上次运行中断，可继续推进。")
                    t.update(job=None, error=notice)
                    if t.get("progress"):
                        t["progress"].update(phase="stopped", active={})

    @contextmanager
    def transaction(self):
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS board(k INTEGER PRIMARY KEY, content TEXT NOT NULL)")
            row = db.execute("SELECT content FROM board WHERE k = 1").fetchone()
            topics = json.loads(row[0]) if row else []
            yield topics
            db.execute("INSERT OR REPLACE INTO board VALUES (1, ?)", (json.dumps(topics, ensure_ascii=False),))

    def read(self, *, metadata_only=False, preview_reports=False):
        with closing(sqlite3.connect(self.path, timeout=10)) as db:
            topics = json.loads(db.execute("SELECT content FROM board WHERE k=1").fetchone()[0])
        for t in topics:
            t["canPublish"] = can_publish(t) and not t["job"]
            if metadata_only:
                for version in [t, *t["archive"]]:
                    for task in version["tasks"]:
                        for item in task.get("attempts", []):
                            if item.get("file"):
                                text = item["file"].pop("content", "")
                                if (preview_reports and version is t and task.get("kind") == "report"
                                        and task["done"] and item is task["attempts"][-1]
                                        and item["state"] == "accepted" and current(t)
                                        and item["file"].get("format") in ("md", "txt")
                                        and 0 < len(text) <= 720):
                                    git = item.get("git") or {}
                                    if git and not git.get("commits") and not git.get("checks"):
                                        text = text.removesuffix("\n\n## 本机 Git 回执\n\n已保存说明")
                                    item["file"]["preview"] = text
        return topics

    def act(self, data):
        with self.transaction() as topics:
            if isinstance(data, dict) and data.get("action") in ("review", "record_review", "complete"):
                check(not find(topics, data.get("id"))["job"], "正在自动评审，请等待本轮结束")
            return apply(topics, data, project=self.project)["id"]

    def _member_task(self, topics, data):
        t = find(topics, data.get("id"))
        check(same_version(t, data), "请先读取当前议题版本")
        check(not t["job"], "正在自动评审，请等待本轮结束")
        task = active_task(self.project, t, data)
        check(task["owner"] == data.get("actor"), "只可操作本人的任务")
        return t, task

    def claim(self, data):
        with self.transaction() as topics:
            t, task = self._member_task(topics, data)
            attempts = task.setdefault("attempts", [])
            check(data.get("previous", "") == (attempts[-1]["id"] if attempts else ""),
                  "本任务已有新回执，请先核对最新执行编号")
            if attempts and attempts[-1]["state"] == "claimed":
                attempts[-1].update(state="superseded", detail="已由新一次接手替代")
            claimed = now()
            record = dict(id=uuid.uuid4().hex, state="claimed", owner=task["owner"], version=t["version"],
                          project=self.project, topic=t["id"], task=task["id"], claimedAt=claimed,
                          started=claimed, profile="外部执行端 · " + required(data, "executor", 100),
                          detail="已确认接手，尚未收到开工回执")
            attempts.append(record)
            message(t, task["owner"], f"确认接手「{task['title']}」 · {record['profile']}", kind="claim")
            return dict(id=t["id"], task=task["id"], attempt=record["id"], version=t["version"])

    def start_task(self, data):
        with self.transaction() as topics:
            t, task = self._member_task(topics, data)
            last = latest_attempt(task, data)
            check(last and last.get("state") == "claimed", "须先用 task_claim 接手本任务")
            check_claim(self.project, t, task, last)
            if not last.get("executionStartedAt"):
                message(t, task["owner"], f"执行端已回报开工「{task['title']}」 · {last['id']}", kind="task_start")
                last.update(executionStartedAt=t["updated"], detail="执行端已回报开工，等待提交交付证据")
            return dict(id=t["id"], task=task["id"], version=t["version"], attempt=last["id"],
                        executionStartedAt=last["executionStartedAt"])

    def start(self, data):
        with self.transaction() as topics:
            t = find(topics, data.get("id"))
            check(same_version(t, data), "请刷新后重试")
            check((t["status"] == "review" or data.get("job") == "team" or
                   data.get("job") == "drive" and t["status"] == "decided") and not t["job"], "请先结束当前会议或解除暂停")
            key = uuid.uuid4().hex
            if data.get("job") == "drive":
                from coordination import begin
                if data.get("member"):
                    count = sum(request["at"][:10] == now()[:10] for topic in topics
                                for request in topic.get("requests", []))
                    check(count < 3, "本团队今日已由外部成员召集三次，仍可发送普通消息")
                begin(t, data, key)
            t.update(job=dict(key=key, stage="正在准备会议", mode=data["mode"],
                              kind=data.get("job"), pm=data.get("pmLabel", ""), started=now()), error="")
            if data.get("queued") and data.get("job") == "drive":
                t["job"].update(queued=True, stage="排队中，空出名额后自动开始")
                t["progress"].update(phase="queued")
            return key
