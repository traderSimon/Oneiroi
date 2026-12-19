"""Event-driven project work. Every paid call is reserved before leaving the board transaction."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager, nullcontext
from contextvars import copy_context
import json
from uuid import uuid4

import agents
import allocation
import branch_cli
import branches
import deliverables
import inbox
import profiles
from board import apply, can_publish, check, current, message, now, required, task_mode
from meeting import context
from roster import ACTIVE, ROLES

MAX_CALLS = 24
MAX_PLANS = 3


def participants(raw, actor, minimum=0):
    check(isinstance(raw, list) and minimum <= len(raw) <= 3, "请选择至多三名相关成员")
    check(all(isinstance(k, str) and k in ROLES and k != actor for k in raw), "请选择其他在岗成员")
    check(len(raw) == len(set(raw)), "不能重复邀请同一成员")
    return raw


def begin(t, data, key):
    actor = data["actor"]
    agenda = required(data, "reason", 1600)
    invited = participants(data["invited"], actor)
    prior = t.get("progress", {})
    answer = data.get("answer")
    answers = list(prior.get("answers", []))
    if data["member"]:
        check(actor in ROLES and (actor == "pm" or actor in t["reviewers"] or
              any(x["owner"] == actor for x in t["tasks"])), "仅 PM、评审人或任务负责人可召集")
        check(not prior.get("question") and not answer and prior.get("phase") != "stopped",
              "当前议题需要负责人确认")
        check(not any(i["version"] == t["version"] for i in t.get("requests", [])),
              "该版本已经由成员召集过，不能重复启动")
        check(t["status"] != "decided" or invited, "已生效的议题请指定需要协商的同事")
        t.setdefault("requests", []).append(dict(at=now(), version=t["version"], actor=actor))
    if answer:
        check(actor == "human" and prior.get("question"), "没有待回答的事项")
        answer = required(data, "answer", 1600)
        answers.append(dict(question=prior["question"], answer=answer,
                            options={str(i): x for i, x in enumerate(prior.get("options", []), 1)}))
        message(t, "human", answer, "pm")
    else:
        check(not prior.get("question"), "请先回复 PM 的问题")
    t["progress"] = dict(key=key, caller=actor, reason=agenda, invited=invited, phase="planning",
                         used=0, limit=MAX_CALLS, answers=answers[-6:], question="", options=[], active={},
                         summary="", plans=0, started=now())
    message(t, actor, agenda + (" · 邀请 " + "、".join(invited) if invited else ""),
            kind="queued" if data.get("queued") else "convene")


def team_note(t, author, body, kind, to="all"):
    message(t, author, body, to=to, kind=kind)
    if author in ROLES:
        t["messages"][-1]["profile"] = profiles.title(profiles.profile(ACTIVE.get(), author))


def user_count(t):
    return sum(m["author"] == "human" and m["kind"] == "message" for m in t["messages"])


class Coordination:
    def __init__(self, meetings, data, key, cancel):
        self.room = meetings
        self.registry = meetings.registry
        self.data = data
        self.key = key
        self.cancel = cancel
        self.pid = ACTIVE.get()["id"]
        self.version = data["teamVersion"]
        self.mail = meetings.inbox
        self.root = self.room.board.path.parent
        self.snapshot_space = None

    @contextmanager
    def active(self):
        with self.registry.lock:
            project = self.registry.load(self.pid)
            with self.room.active(self.data, self.key) as (topics, topic):
                check(not self.cancel.is_set() and project["autonomy"].get("autopilot"), "授权已撤回或运行已停止")
                check(project["teamVersion"] == self.version, "团队设置已变化，已保留当前进度，请按新设置继续")
                yield topics, topic

    def call(self, role, label, fn, *args, assignment=None):
        token = uuid4().hex
        with self.active() as (_, t):
            p = t["progress"]
            check(p["used"] < p["limit"], "达到本轮调用上限，已保存现有结果。可继续推进。")
            check(role in ROLES, "成员已离队")
            p["used"] += 1
            p["active"][token] = dict(role=role, stage=label, at=now(),
                                      profile=profiles.profile(ACTIVE.get(), role))
            t["job"]["stage"] = label
        def milestone(event, detail):
            if event not in ("waiting", "turn", "response", "reconnect", "shell", "edit"):
                return
            with self.active() as (_, topic):
                entry = topic["progress"]["active"][token]
                at = now()
                entry.update(signal=event, signalAt=at)
                targets = [entry]
                if assignment:
                    task = next(x for x in topic["tasks"] if x["id"] == assignment[0])
                    record = task["attempts"][-1]
                    check(current(topic) and not task["done"] and record["id"] == assignment[1]
                          and record["state"] == "working" and record["owner"] == role,
                          "任务已被替代")
                    if event in ("turn", "shell", "edit"):
                        record.setdefault("executed", at)
                    targets.append(record)
                if event in ("shell", "edit") and detail == "done":
                    entry["signal"] = event + "Done"
                    counter = "operations" if event == "shell" else "edits"
                    for target in targets:
                        target[counter] = target.get(counter, 0) + 1
                if event == "reconnect":
                    entry["reconnects"] = entry.get("reconnects", 0) + 1
        signal = agents.MILESTONE.set(milestone)
        try:
            return fn(*args)
        finally:
            agents.MILESTONE.reset(signal)
            with self.active() as (_, t):
                people = t["progress"]["active"]
                people.pop(token, None)
                if people:
                    t["job"]["stage"] = next(iter(people.values()))["stage"]

    def snapshot(self, phase, stage, *, peers=False):
        with self.active() as (topics, t):
            t["progress"]["phase"] = phase
            t["job"]["stage"] = stage
            data = json.loads(context(topics, t, peers))
            data["议题目标"] = t["goal"]
            data["发起人"] = t["progress"]["caller"]
            data["本次要求"] = t["progress"]["reason"]
            data["已回答"] = t["progress"]["answers"]
            data["负责人补充"] = [m["body"] for m in t["messages"]
                                     if m["author"] == "human" and m["kind"] == "message"][-5:]
            data["当前版本"] = t["version"]
            data["当前生效决策"] = current(t)
            data["其他团队内决策"] = [
                dict(id=q["id"], title=q["title"], conclusion=current(q)["conclusion"][:700])
                for q in topics if q is not t and current(q)
            ][:8]
            return t, data

    def parallel(self, items, fn):
        if not items:
            return
        with ThreadPoolExecutor(max_workers=min(len(items), 3)) as pool:
            tasks = [pool.submit(copy_context().run, fn, x) for x in items]
            errors = []
            for done in as_completed(tasks):
                try:
                    done.result()
                except Exception as exc:
                    errors.append(exc)
            if errors:
                raise errors[0]

    def confer(self, caller, targets, agenda, *, during_work=False):
        seats = participants(targets, caller, 1)
        _, brief = self.snapshot("working" if during_work else "consulting", f"{caller} 召集短会")
        with self.active() as (_, t):
            team_note(t, caller, "邀请 " + "、".join(seats) + " · " + agenda, "consult")
        def respond(seat):
            material = {**brief, "我的近期消息": self.mail.recent(seat)}
            result = self.call(seat, f"{seat} 回应 {caller}", inbox.reply_to, seat, caller,
                               agenda, json.dumps(material, ensure_ascii=False))
            answer = required(result, "answer", 4000)
            with self.active() as (_, t):
                team_note(t, seat, answer, "reply", caller)
            return dict(author=seat, answer=answer)
        with ThreadPoolExecutor(max_workers=len(seats)) as group:
            pending = [group.submit(copy_context().run, respond, seat) for seat in seats]
            return [future.result() for future in pending]

    def review(self):
        t, prompt = self.snapshot("review", "相关成员独立评审")
        def vote(role):
            material = dict(prompt, 我的近期消息=self.mail.recent(role))
            item = self.call(role, f"{role} 正在评审", deliverables.review, role, t["goal"],
                             json.dumps(material, ensure_ascii=False))
            with self.active() as (topics, topic):
                check(t["version"] == topic["version"], "议题版本已经变化")
                apply(topics, dict(action="review", actor=role, id=t["id"], version=t["version"],
                                   verdict=item.get("verdict"), reason=item.get("reason")))
                label = profiles.title(profiles.profile(ACTIVE.get(), role))
                topic["reviews"][role]["profile"] = label
                topic["messages"][-1]["profile"] = label
        self.parallel([r for r in t["reviewers"] if r not in t["reviews"]], vote)

    def question(self, topic, response):
        text = required(response, "question", 1200)
        options = response.get("options", [])
        check(isinstance(options, list) and all(isinstance(x, str) for x in options), "PM 提问格式有误")
        topic["progress"].update(phase="question", question=text,
                                 options=[x[:320] for x in options[:4] if x.strip()])
        team_note(topic, "pm", text, "question", "human")
        topic["job"] = None

    def plan(self, topics, topic, result, info):
        p = topic["progress"]
        check(p["plans"] < MAX_PLANS, "已进行三次方案拟定，仍有分歧")
        parsed = agents.parse_plan({**result, "topic": result.get("topic") or topic["title"]}, bool(info))
        check(all(x["owner"] != "pm" for x in parsed["tasks"]), "PM 请将交付任务分给专业成员")
        changes = parsed.get("team")
        if changes and not any(allocation.parts(changes)):
            changes = None
        needed = [key for key, vote in topic["reviews"].items() if vote["verdict"] == "change"]
        reviewers = list(dict.fromkeys(needed + parsed["reviewers"]))
        check(len(reviewers) <= 6, "受影响的评审人太多，请分开处理")
        if changes:
            before, after = self.registry.pm_candidate(self.pid, self.version, changes, topics,
                                                       topic["id"], job=self.key)
            ACTIVE.set(after)
        running, topic["job"] = topic["job"], None
        apply(topics, dict(action="revise", id=topic["id"], actor="pm", version=topic["version"],
                           summary=parsed["summary"], tasks=parsed["tasks"], reviewers=reviewers))
        topic.update(job=running, progress=p)
        p["plans"] += 1
        if changes and after["teamVersion"] != self.version:
            self.registry.persist(after)
            self.version = after["teamVersion"]
            team_note(topic, "pm", allocation.report(before, after, changes["reason"]), "allocation")
        team_note(topic, "pm", parsed["summary"], "plan")
        team_note(topic, "pm", "请 " + "、".join(reviewers) + " 核对本版方案和验收条件。", "convene")

    def decide(self):
        while True:
            t, ctx = self.snapshot("planning", "PM 核对目标与未决事项", peers=True)
            if t["status"] == "decided":
                return True
            ready = can_publish(t)
            initial = not t["reviews"] and t["progress"]["plans"] == 0
            if not initial and any(r not in t["reviews"] for r in t["reviewers"]):
                self.review()
                continue
            if not ready and t["progress"]["plans"] >= MAX_PLANS:
                reasons = [f"{k} · {r['reason'][:150]}" for k, r in t["reviews"].items() if r["verdict"] == "change"]
                with self.active() as (_, topic):
                    self.question(topic, dict(question="三次修订后仍未达成共识，请给出需要优先满足的约束。\n" +
                                             ("\n".join(reasons) or "相关成员均认为不涉及本领域。")))
                return False
            with self.active() as (topics, _):
                project = ACTIVE.get()
                permissions = project["autonomy"]
                info = (allocation.overview(project, topics, self.registry.retired(project))
                        if permissions.get("staffing") or permissions.get("tuning") else None)
            ctx["最近的同事消息"] = self.mail.recent("pm")
            ctx["会议反馈"] = [dict(author=m["author"], body=m["body"]) for m in t["messages"]
                                  if m["kind"] in ("consult", "reply")][-10:]
            ctx["本轮已拟定方案次数"] = t["progress"]["plans"]
            stage = "PM 核对共识和发布条件" if ready else "PM 正在回应异议并修订" if t["reviews"] else "PM 安排分工和评审"
            result = self.call("pm", stage, deliverables.lead, t["goal"], json.dumps(ctx, ensure_ascii=False),
                               info, ready)
            with self.active() as (topics, topic):
                if user_count(topic) != user_count(t):
                    continue
                action = result.get("action")
                if action == "ask":
                    self.question(topic, result)
                    return False
                if action == "publish":
                    check(ready and can_publish(topic), "评审尚未通过，不能跳过异议")
                    fields = {k: required(result, k) for k in ("conclusion", "impact", "revisit")}
                    running, topic["job"] = topic["job"], None
                    topic["minutes"] = fields
                    apply(topics, dict(action="publish", actor="pm", id=t["id"], version=t["version"], **fields))
                    topic["job"] = running
                    topic["progress"]["phase"] = "working"
                    return True
                check(action == "plan", "PM 没有返回明确的方案、决定或问题")
                self.plan(topics, topic, result, info)

    def contact(self, role, result, material):
        body = required(result, "body", 2400)
        seats = participants(result.get("to"), role, 1)
        if result["action"] == "meet":
            check(len(seats) > 1, "短会至少要有两名同事，单人可直接提问")
            return self.confer(role, seats, body, during_work=True)
        check(len(seats) == 1, "日常消息请指定一位同事")
        recipient = seats[0]
        with self.active() as (_, t):
            meta = dict(topic=t["id"], version=t["version"])
            check(ACTIVE.get()["autonomy"].get("talk"), "团队未开启自主答复")
            profile = profiles.title(profiles.profile(ACTIVE.get(), recipient))
        if result["action"] == "share":
            self.mail.post(role, recipient, body, **meta)
            return "已写入收件箱，尚未确认阅读"
        key = self.mail.post(role, recipient, body, "question", profile=profile, **meta)
        try:
            ctx = {**material, "近期消息": self.mail.recent(recipient)}
            response = self.call(recipient, f"{recipient} 正在答复 {role}", inbox.reply_to,
                                 recipient, role, body, json.dumps(ctx, ensure_ascii=False))
            reply = required(response, "answer", 4000)
            self.mail.answer(key, recipient, reply, profile)
            return dict(author=recipient, answer=reply)
        except Exception:
            self.mail.finish(key, "本次答复已中断")
            raise

    def prepare(self, task_id, feedback):
        t, material = self.snapshot("working", "正在分派交付任务")
        x = next(i for i in t["tasks"] if i["id"] == task_id)
        role = x["owner"]
        project = ACTIVE.get()
        config = profiles.profile(project, role)
        attempt = uuid4().hex
        with self.active() as (_, topic):
            task = next(i for i in topic["tasks"] if i["id"] == task_id)
            check(current(topic) and not task["done"], "任务已失效")
            task.setdefault("attempts", []).append(
                dict(id=attempt, owner=role, version=topic["version"], started=now(),
                     profile=profiles.title(config), state="working"))
            team_note(topic, "pm", "已分派「" + task["title"] + "」", "assigned", role)
        workspace = nullcontext()
        if self.snapshot_space:
            name = branches.branch_name(self.pid, role, t["id"], x["id"], attempt)
            workspace = branches.checkout(self.snapshot_space.repos, self.pid, self.cancel, branch=name,
                                          role=role, parents=branches.predecessors(t, x), template=self.snapshot_space)
            self.stage(task_id, attempt, f"{role} · 准备独立分支", branch=name)
        with workspace as space:
            self.execute(t, x, material, feedback, attempt, space)

    def stage(self, task_id, attempt, label, **values):
        with self.active() as (_, topic):
            record = next(i for i in topic["tasks"] if i["id"] == task_id)["attempts"][-1]
            check(record["id"] == attempt and record["state"] == "working", "任务已被替代")
            topic["job"]["stage"] = label
            record.update(stage=label, **values)

    def git_delivery(self, space, t, task, attempt, result):
        def stage(label, **values):
            self.stage(task["id"], attempt, label, **values)
        stage(f"{space.role} · 核对变更并创建本地提交")
        commits = space.stage(result.get("files", []), t["id"], task)
        checks = branch_cli.verify(space, result.get("checks", []), self.cancel, stage)
        proof = branch_cli.receipt(task, result, commits, checks, space.inherited)
        stage(f"{space.role} · 保存分支与复测结果",
              git=dict(commits=[], checks=checks, parents=space.inherited, bases=space.describe()))
        space.export(commits, self.cancel)
        for row in commits:
            with self.active() as (_, topic):
                item = next(i for i in topic["tasks"] if i["id"] == task["id"])
                record = item["attempts"][-1]
                check(current(topic) and not item["done"] and record["id"] == attempt and
                      item["owner"] == space.role and record["state"] == "working", "任务已被替代")
                space.publish(row)
                record["git"]["commits"].append(row)
                team_note(topic, space.role,
                          f'{row["repository"]} · {row["branch"]} · {row["commit"][:10]}', "commit")
        return proof

    def execute(self, t, x, material, feedback, attempt, space):
        role, task_id = x["owner"], x["id"]
        project = ACTIVE.get()
        ops = ["deliver", "blocked"]
        if project["autonomy"].get("talk"):
            ops.extend(["ask", "share"])
        if len(ROLES) >= 3:
            ops.append("meet")
        if not space and project.get("repositories") and project["autonomy"].get("sources"):
            ops.append("search")
        brief = {k: x[k] for k in ("id", "owner", "title", "version")}
        local = dict(material, 核验反馈=feedback, 补充材料=[])
        if space:
            brief.update(kind=x.get("kind", "按实际任务判断"), branch=space.branch)
            local["已载入的提交"] = space.inherited
            self.stage(task_id, attempt, f"{role} · 正在处理分支任务", processing=now())
        if x.get("attempts"):
            previous = next((a["file"]["content"] for a in reversed(x["attempts"]) if a.get("file")), "")
            local["上次成果"] = previous[:16000]
            if space and len(previous) > 16000:
                (space.meta / "previous.txt").write_text(previous, encoding="utf-8")
                local["上次成果全文"] = "可只读查阅 ../metadata/previous.txt，不能执行旧稿"
        read_file = False
        for step in range(3):
            with self.active() as (_, topic):
                available = [f for f in deliverables.summaries(topic) if f["owner"] != role]
            local["同事已提交的文件"] = available
            if available and not read_file and "read" not in ops:
                ops.append("read")
            allowed = list(ops) if step < 2 else ["deliver", "blocked"]
            local["允许的操作"] = allowed
            local["最近同事消息"] = self.mail.recent(role)
            label = f"{role} · 在独立分支上工作" if space else f"{role} 正在产出成果"
            result = self.call(role, label, deliverables.produce, role, brief, local,
                               assignment=(task_id, attempt))
            choice = result.get("action")
            check(choice in allowed, "本轮不支持该操作，请按授权范围完成任务")
            if choice in ("deliver", "blocked"):
                break
            ops.remove(choice)
            if choice == "read":
                entry = next((f for f in available if f["task"] == result.get("task")), None)
                check(entry, "同事尚未提交这份文件")
                with self.active() as (_, topic):
                    reply = deliverables.read(topic, dict(entry, version=t["version"]))
                    team_note(topic, role, f"查阅 {entry['owner']} 提交的 {entry['task']} 文件。", "read")
                read_file = True
            elif choice == "search":
                import code_search
                query = required(result, "query", 120)
                rows = code_search.across(project["repositories"], {"query": query})
                reply = dict(query=query, matches=rows["matches"][:8],
                             truncated=rows["truncated"] or len(rows["matches"]) > 8)
                with self.active() as (_, topic):
                    team_note(topic, role, f"只读检索「{query}」，引用 {len(reply['matches'])} 处匹配。", "search")
            else:
                token = branches.CURRENT.set(self.snapshot_space)
                try:
                    reply = self.contact(role, result, material)
                finally:
                    branches.CURRENT.reset(token)
            local["补充材料"].append(dict(request=result, answer=reply))
        if space and choice == "deliver":
            result = self.git_delivery(space, t, x, attempt, result)
        with self.active() as (_, topic):
            task = next(i for i in topic["tasks"] if i["id"] == task_id)
            record = task["attempts"][-1]
            check(current(topic) and record["id"] == attempt and record["owner"] == task["owner"] and
                  record["version"] == topic["version"] and not task["done"], "执行回执与当前任务不符")
            record["returned"] = now()
            if choice == "blocked":
                record.update(state="blocked", detail=required(result, "reason", 1200))
                team_note(topic, role, record["detail"], "blocked", "pm")
                return
            record["file"] = deliverables.store(self.root, role, attempt, result)
            if space:
                record["file"]["verification"] = result["verification"]
            elif x.get("kind") in ("code", "test"):
                record["file"].update(needsExecution=True, verification="分支开发已关闭，尚未验证代码")
            record.update(state="submitted", detail="已写入个人工作区，待 PM 核验")
            team_note(topic, role, record["file"]["summary"], "submitted")
        self.mail.post(role, "all", f"「{brief['title']}」已有可核对的文件。{record['file']['summary']}",
                       topic=t["id"], version=t["version"])

    def produce(self, items):
        groups = {}
        for task, feedback in items:
            groups.setdefault(task["owner"], []).append((task["id"], feedback))
        def work(group):
            for task_id, feedback in group:
                try:
                    self.prepare(task_id, feedback)
                except (agents.AgentError, ValueError, OSError) as exc:
                    with self.active() as (_, t):
                        task = next(x for x in t["tasks"] if x["id"] == task_id)
                        note = "未能保存工作文件，请检查工作区权限" if isinstance(exc, OSError) else str(exc)[:240]
                        if task.get("attempts") and task["attempts"][-1]["state"] == "working":
                            task["attempts"][-1].update(state="blocked", detail=note)
                        team_note(t, task["owner"], note, "blocked", "pm")
        self.parallel(list(groups.values()), work)

    def verify(self, allow_retry):
        t, ctx = self.snapshot("checking", "PM 核验交付物")
        inputs = []
        for task in t["tasks"]:
            if task["done"] or not task.get("attempts"):
                continue
            item = task["attempts"][-1]
            if item["state"] != "submitted":
                continue
            evidence = item["file"]
            proof = item.get("git")
            if proof and self.snapshot_space:
                for row in proof["commits"] + proof["parents"]:
                    repo = next((r for r in self.snapshot_space.repos if r.id == row["repoId"]), None)
                    check(repo, "提交来自已移除的仓库，请先复核")
                    self.snapshot_space.import_ref(repo, row)
            inputs.append(dict(id=task["id"], attempt=item["id"], title=task["title"], owner=task["owner"],
                               git=proof,
                               summary=evidence["summary"], verification=evidence["verification"],
                               needsExecution=evidence["needsExecution"], content=evidence["content"][:8000],
                               truncated=len(evidence["content"]) > 8000))
        if not inputs:
            return []
        ctx.update(待核验=inputs, 允许退回一次=allow_retry, 我的近期消息=self.mail.recent("pm"))
        result = self.call("pm", "PM 正在核验成果和缺口", deliverables.assess, json.dumps(ctx, ensure_ascii=False))
        rows = result.get("results")
        check(isinstance(rows, list) and len(rows) == len(inputs) and all(isinstance(r, dict) for r in rows),
              "PM 未完整核验每项成果")
        by_id = {required(r, "id", 96): r for r in rows}
        check(set(by_id) == {x["id"] for x in inputs}, "核验清单与本轮任务不一致")
        retry = []
        overridden = []
        with self.active() as (topics, topic):
            check(current(topic), "决策已暂停")
            for original in inputs:
                task = next(x for x in topic["tasks"] if x["id"] == original["id"])
                attempt = task["attempts"][-1]
                check(original["attempt"] == attempt["id"] and attempt["state"] == "submitted" and
                      not task["done"], "工作回执已更新，请重新核验")
                row = by_id[task["id"]]
                verdict = row.get("decision")
                check(verdict in ("retry", "external", "accept"), "核验结果不合法")
                detail = required(row, "reason", 1000)
                artifact = attempt["file"]
                if "未通过" in artifact["verification"]:
                    verdict, detail = "retry", artifact["verification"]
                if verdict == "retry" and allow_retry:
                    attempt.update(state="revise", detail=detail)
                    team_note(topic, "pm", detail, "return", task["owner"])
                    retry.append((task, detail))
                elif (verdict == "accept" and not original["truncated"] and not artifact["needsExecution"]
                      and (not original["git"] or self.snapshot_space)
                      and artifact["format"] in ("md", "txt", "json", "csv")):
                    attempt.update(state="accepted", detail=detail)
                    evidence = artifact["summary"] + "\n文件 · " + artifact["path"] + "\nPM 核验 · " + detail
                    if original["git"]:
                        evidence += "\n" + artifact["verification"]
                        for row in original["git"]["commits"]:
                            evidence += f'\n{row["repository"]} · {row["branch"]} · {row["commit"][:12]}'
                        evidence = evidence[:6000]
                    apply(topics, dict(action="complete", actor=task["owner"], id=t["id"],
                                       version=t["version"], task=task["id"], attempt=attempt["id"],
                                       evidence=evidence))
                else:
                    if verdict == "accept":
                        detail = (artifact["verification"] + " · 需补足执行证据或核对完整简报"
                                  if original["git"] else "需另行核实实际执行或完整文件。模型仅提交了材料。")
                        overridden.append(task["id"])
                    attempt.update(state="external", detail=detail)
                    team_note(topic, "pm", "待外部验证 · " + detail, "blocked", task["owner"])
            summary = required(result, "summary", 2000)
            if overridden:
                summary = "核验未通过 · " + "、".join(overridden) + " 仍需补足证据，具体见任务分工。"
            topic["progress"]["summary"] = summary
            team_note(topic, "pm", summary, "check")
        return retry

    def batch(self, items):
        self.produce(items)
        retry = self.verify(True)
        if retry:
            self.produce(retry)
            self.verify(False)

    def work(self):
        if self.snapshot_space:
            self.resume_plan()
        scheduled = set()
        while True:
            t, _ = self.snapshot("working", "分派任务")
            items = []
            for x in t["tasks"]:
                if x["done"] or x["id"] in scheduled:
                    continue
                if not all(t["tasks"][n - 1]["done"] for n in x.get("after", [])):
                    continue
                last = (x.get("attempts") or [{}])[-1]
                if last.get("state") in (None, "working", "blocked", "revise") or (
                        self.snapshot_space and last.get("state") == "external"):
                    items.append((x, last.get("detail", "")[:1000]))
                elif last.get("state") == "submitted":
                    scheduled.add(x["id"])
            if not items and not any(not x["done"] and x.get("attempts") and
                                     x["attempts"][-1]["state"] == "submitted" for x in t["tasks"]):
                break
            scheduled.update(x["id"] for x, _ in items)
            self.batch(items)
        with self.active() as (_, topic):
            pending = [x for x in topic["tasks"] if not x["done"]]
            ready = [x for x in pending if all(topic["tasks"][n - 1]["done"] for n in x.get("after", []))]
            phase = "done" if not pending else (
                "external" if ready and all(x.get("attempts") and x["attempts"][-1]["state"] == "external" for x in ready)
                else "blocked")
            topic["progress"]["phase"] = phase
            topic["job"] = None

    def resume_plan(self):
        t, context_data = self.snapshot("working", "核对分支任务与依赖")
        targets = [x["id"] for x in t["tasks"] if not x["done"] and "kind" not in x and
                   (x.get("attempts") or [{}])[-1].get("state") not in ("claimed", "submitted")]
        if not targets:
            return
        context_data["需要补全"] = targets
        context_data["已有回执"] = list(deliverables.summaries(t))
        reply = self.call("pm", "PM 安排原任务的分支和复测顺序", deliverables.resume_plan,
                          t["goal"], json.dumps(context_data, ensure_ascii=False))
        rows = reply.get("tasks")
        check(isinstance(rows, list) and len(rows) == len(targets) and all(isinstance(r, dict) for r in rows),
              "PM 未完整指定原任务的分支和复测顺序，原有交付不变")
        by_task = {required(row, "id", 96): row for row in rows}
        check(set(by_task) == set(targets), "PM 返回的执行清单与待补全任务不一致")
        with self.active() as (_, topic):
            for i, task in enumerate(topic["tasks"], 1):
                if task["id"] in by_task:
                    spec = by_task[task["id"]]
                    check("kind" in spec, "PM 没有说明原任务的执行方式")
                    task.update(task_mode(spec, i))
            team_note(topic, "pm", "已保留原分工，补充分支任务和复测顺序。", "plan")

    def run(self):
        project = ACTIVE.get()
        if not project["autonomy"].get("branches"):
            return self.advance()
        with self.active() as (_, t):
            t["job"]["stage"] = "读取关联仓库的本地提交"
        repos = branches.repositories(project)
        with branches.checkout(repos, self.pid, self.cancel) as space:
            self.snapshot_space = space
            with self.active() as (_, t):
                t["progress"]["repositories"] = [dict(row, current=r.current)
                                                  for row, r in zip(space.describe(), repos, strict=True)]
            self.advance()

    def advance(self):
        seats = self.data["invited"]
        if seats:
            self.confer(self.data["actor"], seats, self.data["reason"])
            with self.active() as (_, t):
                if current(t):
                    t["progress"].update(phase="discussed", summary="短会已结束，保留原决策和各方答复。")
                    t["job"] = None
                    return
        if self.decide():
            self.work()
