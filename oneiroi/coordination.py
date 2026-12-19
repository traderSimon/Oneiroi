"""Event-driven project work. Every paid call is reserved before leaving the board transaction."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager, nullcontext
from contextvars import copy_context
import json
import re
from uuid import uuid4

import agents
import allocation
import branch_cli
import branches
import deliverables
import inbox
import profiles
import repair
from board import apply, can_publish, check, continuation, current, message, now, required, same_version, task_mode
from meeting import context
from roster import ACTIVE, ROLES

MAX_CALLS = 24
MAX_PLANS = 3
STRUCTURAL = re.compile(r"架构|迁移|跨仓|跨模块|权限|鉴权|公共接口|数据库|数据模型|协议变更|schema|migration|breaking change", re.I)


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
                         previousCalls=prior.get("previousCalls", t.get("previousCalls", 0)) + prior.get("used", 0),
                         partialHistory=bool(prior.get("partialHistory") or
                                             prior and "previousCalls" not in prior and "previousCalls" not in t),
                         round=prior.get("round", 1 if prior else 0) + 1,
                         summary="", plans=0, started=now())
    message(t, actor, agenda + (" · 邀请 " + "、".join(invited) if invited else ""),
            kind="queued" if data.get("queued") else "convene" if invited else "dispatch")


def team_note(t, author, body, kind, to="all"):
    message(t, author, body, to=to, kind=kind)
    if author in ROLES:
        t["messages"][-1]["profile"] = profiles.title(profiles.profile(ACTIVE.get(), author))


def user_count(t):
    return sum(m["author"] == "human" and m["kind"] == "message" for m in t["messages"])


def selected_repository(project, snapshot, selection):
    check(project["autonomy"].get("branches") and snapshot and snapshot.project == project["id"],
          "选仓需要本团队已授权的 Git 分支快照")
    key = selection.get("repoKey")
    matches = [repo for repo in snapshot.repos if repo.key == key]
    check(len(matches) == 1, "repoKey 必须是本轮快照中唯一的仓库编号")
    repo = matches[0]
    check(selection.get("repoId", repo.id) == repo.id, "所选仓库身份已变化，请重新核对方案")
    return repo


# Treat only explicit statements of unchanged scope as neutral. Keep every other
# clause (including conflicting instructions from a later message) for review.
_BOUNDARY = r"(?:(?:现有|原有)?(?:对外|公共)?接口|权限|(?:第三方|外部|新)?依赖)"
_BOUNDARIES = rf"{_BOUNDARY}(?:[、和与及或]{_BOUNDARY}){{0,4}}"
_UNCHANGED = re.compile(
    rf"(?:不(?:新增|增加|引入|改动?|修改|改变|变更|涉及)|无新增){_BOUNDARIES}|无(?:第三方|外部)?依赖"
    rf"|{_BOUNDARIES}(?:均|都)?(?:保持)?不变"
)


def unchanged_scope(text):
    return _UNCHANGED.sub(" ", text)


def local_scope(topic, decision, text, key):
    progress = topic.get("progress", {})
    details = " ".join([text, decision["conclusion"], decision["impact"], progress.get("reason", ""),
                        *(m["body"] for m in topic["messages"] if m["author"] == "human" and m["kind"] == "message"),
                        *(row["answer"] for row in progress.get("answers", []))])
    references = set(re.findall(r"(?<![a-z0-9_])r[0-9]+(?![a-z0-9_])", details.lower()))
    if references - {key}:
        return False
    details = unchanged_scope(details)
    return not STRUCTURAL.search(details) and not re.search(
        r"接口|安全边界|依赖|不可逆|(?:不可|不能|无法|不支持)(?:安全|直接)?(?:回退|回滚|撤销|撤回|还原)"
        r"|architecture|permission|cross[- ]repo|irreversible|\b(?:api|interface|dependenc(?:y|ies))\b",
        details, re.I | re.ASCII)


def routing(project, topic, plan, parsed, changes, snapshot=None):
    """Only a PM-issued plan can authorize a local action or a conditional decision."""
    scope = {}
    if "repoKey" in plan or "repoId" in plan:
        check(project.get("leadership") == "pm-arch", "当前团队不支持 PM 选仓")
        repo = selected_repository(project, snapshot, plan)
        scope = dict(repoKey=repo.key, repoId=repo.id)
    if project.get("leadership") != "pm-arch":
        return {}
    tasks = parsed["tasks"]
    check(all(x["owner"] != "arch" for x in tasks), "架构师只做独立检查，请指派执行成员")
    decision = {}
    if all(isinstance(plan.get(k), str) and plan[k].strip() for k in ("impact", "revisit")):
        decision = dict(conclusion=parsed["summary"], impact=required(plan, "impact"), revisit=required(plan, "revisit"))
    local = (decision and not changes and plan.get("risk") == "local" and len(tasks) == 1 and
             not topic["depends"] and not topic["reviews"] and not topic["decisions"] and not topic.get("pauseReason")
             and not topic["reviewers"] and not topic["archive"])
    text = " ".join([topic["goal"], *(x["title"] + " " + x.get("requirements", "") for x in tasks)])
    broad = plan.get("risk") == "architecture" or STRUCTURAL.search(unchanged_scope(text) if scope else text)
    repo_work = any(task.get("kind") != "report" for task in tasks)
    if scope or (repo_work and len(project["repositories"]) > 1):
        direct = (scope and local and tasks[0].get("kind") == "code" and not tasks[0].get("after")
                  and local_scope(topic, decision, text, scope["repoKey"]))
        broad = broad or not direct
    return dict(version=topic["version"] + 1, risk="architecture" if broad else "local" if local else "shared",
                decision=decision, userCount=user_count(topic), **scope)


def assessments(result, expected, who):
    rows = result.get("results")
    check(isinstance(rows, list) and len(rows) == len(expected) and all(isinstance(r, dict) for r in rows),
          f"{who} 未完整核验每项成果")
    by_id = {required(r, "id", 96): r for r in rows}
    check(set(by_id) == {x["id"] for x in expected}, f"{who} 核验清单与本轮任务不一致")
    return by_id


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
        self.requeued = set()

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
            dispatch = None
            if current(t):
                dispatch = dict(project=self.pid, topic=t["id"], version=t["version"],
                                owners={x["id"]: x["owner"] for x in t["tasks"]
                                        if same_version(t, x) and not x["done"]},
                                branchDevelopment=bool(self.snapshot_space))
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
        assignment_context = agents.DISPATCH.set(dispatch)
        try:
            return fn(*args)
        finally:
            agents.DISPATCH.reset(assignment_context)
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
            data["议题编号"] = t["id"]
            data["议题目标"] = t["goal"]
            data["发起人"] = t["progress"]["caller"]
            data["本次要求"] = t["progress"]["reason"]
            data["已回答"] = t["progress"]["answers"]
            data["负责人补充"] = [m["body"] for m in t["messages"]
                                     if m["author"] == "human" and m["kind"] == "message"][-5:]
            data["当前版本"] = t["version"]
            data["当前生效决策"] = current(t)
            if "repoKey" in t.get("routing", {}):
                data["本版执行仓库"] = t["routing"]["repoKey"]
            if t.get("continueFrom"):
                data["迭代起点"] = dict(原任务=t["continueFrom"], 已载入提交=t.get("basis", []))
            data["本团队的其他决策"] = [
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
        kind = response.get("category", "intent")
        check(kind in ("intent", "permission"), "只有产品意图与权限问题可以请求所有者确认")
        topic["progress"].update(phase="question", question=text, questionKind=kind,
                                 options=[x[:320] for x in options[:4] if x.strip()])
        team_note(topic, "pm", text, "question", "human")
        topic["job"] = None

    def plan(self, topics, topic, result, info):
        p = topic["progress"]
        check(p["plans"] < MAX_PLANS, "已进行三次方案拟定，仍有分歧")
        parsed = agents.parse_plan({**result, "topic": result.get("topic") or topic["title"]}, bool(info), autonomous=True)
        check(all(x["owner"] != "pm" for x in parsed["tasks"]), "PM 请将交付任务分给专业成员")
        changes = parsed.get("team")
        if changes and not any(allocation.parts(changes)):
            changes = None
        policy = routing(ACTIVE.get(), topic, result, parsed, changes, self.snapshot_space)
        needed = [key for key, vote in topic["reviews"].items() if vote["verdict"] == "change"]
        if policy.get("risk") == "architecture":
            needed.insert(0, "arch")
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
        if policy:
            topic["routing"] = policy
        if policy.get("risk") == "local":
            topic["reviewers"] = []
        p["plans"] += 1
        if changes and after["teamVersion"] != self.version:
            self.registry.persist(after)
            self.version = after["teamVersion"]
            team_note(topic, "pm", allocation.report(before, after, changes["reason"]), "allocation")
        team_note(topic, "pm", parsed["summary"], "plan")
        if topic["reviewers"]:
            team_note(topic, "pm", "请 " + "、".join(reviewers) + " 异步核对本版方案和验收条件。", "review_request")
        else:
            team_note(topic, "pm", "范围局部且可回退，直接执行，交付后核验。", "dispatch")

    @staticmethod
    def publish(topics, topic, fields):
        running, topic["job"] = topic["job"], None
        topic["minutes"] = fields
        apply(topics, dict(action="publish", actor="pm", id=topic["id"], version=topic["version"], **fields))
        topic["job"] = running
        topic["progress"]["phase"] = "working"

    def decide(self):
        while True:
            t, ctx = self.snapshot("planning", "PM 核对目标与未决事项", peers=True)
            if t["status"] == "decided":
                return True
            ready = can_publish(t)
            route = t.get("routing") or {}
            if ready and route.get("decision") and route["userCount"] == user_count(t):
                with self.active() as (topics, topic):
                    if user_count(topic) != user_count(t):
                        continue
                    self.publish(topics, topic, route["decision"])
                    return True
            initial = not t["reviews"] and t["progress"]["plans"] == 0
            if not initial and any(r not in t["reviews"] for r in t["reviewers"]):
                self.review()
                continue
            if not ready and t["progress"]["plans"] >= MAX_PLANS:
                reasons = [f"{k} · {r['reason'][:150]}" for k, r in t["reviews"].items() if r["verdict"] == "change"]
                with self.active() as (_, topic):
                    detail = "PM 已停止重复拟定方案。需要团队补充依据后再评审。\n" + (
                        "\n".join(reasons) or "相关成员均认为不涉及本领域。")
                    topic["progress"].update(phase="blocked", summary=detail, question="", options=[])
                    team_note(topic, "pm", detail, "blocked")
                    topic["job"] = None
                return False
            with self.active() as (topics, _):
                project = ACTIVE.get()
                permissions = project["autonomy"]
                info = (allocation.overview(project, topics, self.registry.retired(project))
                        if permissions.get("staffing") or permissions.get("tuning") else None)
            ctx["最近的同事消息"] = self.mail.recent("pm")
            ctx["会议反馈"] = [dict(author=m["author"], sender=m.get("sender"), body=m["body"]) for m in t["messages"]
                                  if m["kind"] in ("consult", "reply")][-10:]
            ctx["本轮已拟定方案次数"] = t["progress"]["plans"]
            ctx["剩余方案次数"] = MAX_PLANS - t["progress"]["plans"]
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
                    self.publish(topics, topic, fields)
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

    def execution_repos(self, topic):
        route = topic.get("routing", {})
        if "repoKey" in route or "repoId" in route:
            check(same_version(topic, route) and route.get("repoId"), "本版选仓记录不完整或已过期")
            return [selected_repository(ACTIVE.get(), self.snapshot_space, route)]
        repos = self.snapshot_space.repos if self.snapshot_space else []
        if route.get("risk") == "local" and len(repos) > 1:
            check(all(task.get("kind") == "report" for task in topic["tasks"]), "多仓直接派工须重新明确仓库")
        return repos

    def prepare(self, task_id, feedback):
        t, material = self.snapshot("working", "正在分派交付任务")
        repos = self.execution_repos(t)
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
                     project=self.pid, topic=topic["id"], task=task_id,
                     profile=profiles.title(config), state="working"))
            team_note(topic, "pm", "已分派「" + task["title"] + "」", "assigned", role)
        workspace = nullcontext()
        report = x.get("kind") == "report"
        if self.snapshot_space:
            parents = repair.parents(t, x)
            if report:
                # Scoped or dependent reports need a private read-only view.
                if parents or "repoKey" in t.get("routing", {}):
                    workspace = branches.checkout(repos, self.pid, self.cancel,
                                                  parents=parents, template=self.snapshot_space)
            else:
                name = branches.branch_name(self.pid, role, t["id"], x["id"], attempt)
                workspace = branches.checkout(repos, self.pid, self.cancel, branch=name,
                                              role=role, parents=parents, template=self.snapshot_space)
                self.stage(task_id, attempt, f"{role} · 准备独立分支", branch=name)
        with workspace as space:
            self.execute(t, x, material, feedback, attempt, None if report else space)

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
        runs = repair.preserve(repair.reproduction(t, task), result.get("files", []), result.get("checks", []))
        commits = space.stage(result.get("files", []), t["id"], task)
        checks = branch_cli.verify(space, runs, self.cancel, stage)
        proof = branch_cli.receipt(task, result, commits, checks, space.inherited,
                                   baseline=t.get("basis", []), checkouts=space.starts)
        stage(f"{space.role} · 保存分支与复测结果",
              git=dict(commits=[], checks=checks, parents=space.inherited, bases=space.describe(),
                       replayGap=proof.get("replayGap", "")))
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
        if not self.snapshot_space and project.get("repositories") and project["autonomy"].get("sources"):
            ops.append("search")
        brief = {k: x[k] for k in ("id", "owner", "title", "version", "requirements", "kind") if k in x}
        local = dict(material, 核验反馈=feedback, 补充材料=[])
        last = (x.get("attempts") or [{}])[-1]
        if last.get("state") == "blocked":
            local["上次阻塞（须根据本版分工重新核实）"] = local.pop("核验反馈")
        if prior := repair.objections(x):
            local["历次架构退回依据"] = prior
            local["复核要求"] = "逐项核对反例。同类问题再次出现时，优先用可验证的正向规则限定接受范围，补齐正反例。说明新规则解决了哪些共同问题。"
        if x.get("kind") == "report" and branches.CURRENT.get():
            local["已载入的提交"] = branches.CURRENT.get().inherited
        if space:
            brief.update(kind=x.get("kind", "按实际任务判断"), branch=space.branch)
            local["已载入的提交"] = space.inherited
            if x.get("repair"):
                local["保留的失败用例"] = repair.reproduction(t, x)
                local["修复要求"] = ("只能修复实现，禁止修改或删除此前 QA 的失败用例。"
                                   "应用会自动重跑列出的命令。修复后交回原 QA。"
                                   if x["kind"] == "code" else
                                   "开发已提交修复。请独立核对原失败用例和本次改动，不改实现或原测试，保留复测命令。")
            if x.get("kind") == "test":
                local["须分别复测的仓库"] = sorted({row["key"] for row in [*space.inherited, *t.get("basis", [])]})
                local["前序任务已验证的命令"] = [
                    {k: run[k] for k in ("repo", "path", "argv") if k in run}
                    for n in x.get("after", [])
                    for run in (t["tasks"][n-1].get("attempts") or [{}])[-1].get("git", {}).get("checks", [])
                    if run.get("exit") == 0
                ]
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
                token = branches.CURRENT.set(None if "repoKey" in t.get("routing", {}) else self.snapshot_space)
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

    def verify(self, allow_retry, *, followup=False):
        t, ctx = self.snapshot("checking", "PM 核验交付物")
        inputs = []
        repos = self.execution_repos(t)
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
                    repo = next((r for r in repos if r.id == row["repoId"]), None)
                    check(repo and ("repoKey" not in t.get("routing", {}) or row.get("key") == repo.key),
                          "提交不属于本版执行仓库，请先复核")
                    self.snapshot_space.import_ref(repo, row)
            inputs.append(dict(id=task["id"], attempt=item["id"], title=task["title"], owner=task["owner"], kind=task.get("kind"),
                               git=proof, priorObjections=repair.objections(task), repairCandidates=list(repair.candidates(t, task)),
                               regression=repair.reproduction(t, task),
                               summary=evidence["summary"], verification=evidence["verification"],
                               needsExecution=evidence["needsExecution"], content=evidence["content"][:8000],
                               truncated=len(evidence["content"]) > 8000))
        if not inputs:
            return []
        ctx.update(待核验=inputs, 允许退回一次=allow_retry)
        structural = t.get("routing", {}).get("risk") == "architecture"
        changes = [x for x in inputs if x["git"] and x["owner"] != "arch"
                   and any(not row.get("integration") for row in x["git"]["commits"])]
        consultation = {}
        if structural and self.snapshot_space and changes:
            arch_ctx = dict(ctx, 待核验=changes, 设计评审=t["reviews"].get("arch"))
            answer = self.call("arch", "架构师正在检查提交差异", deliverables.architecture,
                               json.dumps(arch_ctx, ensure_ascii=False))
            consultation = assessments(answer, changes, "架构师")
            with self.active() as (_, topic):
                for task_id, row in consultation.items():
                    check(row.get("decision") in ("accept", "retry"), "架构复核结果不合法")
                    text = required(row, "reason", 1200)
                    task = next(x for x in topic["tasks"] if x["id"] == task_id)
                    task["attempts"][-1]["architecture"] = dict(decision=row["decision"], reason=text, at=now())
                    for field in ("flow", "convention"):
                        if isinstance(row.get(field), str) and row[field].strip():
                            task["attempts"][-1]["architecture"][field] = row[field].strip()[:240]
                    team_note(topic, "arch", task_id + " · " + text, "architecture", "pm")
        ctx.update(我的近期消息=self.mail.recent("pm"), 架构复核=consultation, 可追补一次架构修订=followup)
        result = self.call("pm", "PM 正在核验成果和缺口", deliverables.assess, json.dumps(ctx, ensure_ascii=False))
        by_id = assessments(result, inputs, "PM")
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
                opinion = consultation.get(task["id"], {})
                if opinion.get("decision") == "retry":
                    verdict, detail = "retry", "架构复核 · " + opinion["reason"] + "\nPM · " + detail
                fix = row.get("fixTask")
                if (self.snapshot_space and isinstance(fix, str)
                        and fix in repair.candidates(topic, task) and verdict == "retry"):
                    target = repair.reopen(self.pid, topic, task, fix, detail)
                    self.requeued.update((task["id"], target["id"]))
                    overridden.extend((target["id"], task["id"]))
                    team_note(topic, "pm", f'{task["id"]} 复测失败，已退回 {target["id"]}。'
                              f'保留原用例，修复后由 {task["owner"]} 独立复测。\n{detail}', "repair", target["owner"])
                    continue
                proof = original["git"] or {}
                gap = proof.get("replayGap")
                route = topic.get("routing", {})
                direct = route.get("risk") == "local" and task.get("kind") == "code" and self.snapshot_space is not None
                if direct and not any((not route.get("repoKey") or run.get("repo") == route["repoKey"])
                                      and branch_cli.functional_test(run) and branch_cli.passed(run)
                                      for run in proof.get("checks", [])):
                    gap = gap or "所选仓库缺少通过的实际测试"
                if gap and (task.get("kind") == "test" or direct):
                    verdict, detail = "retry", "本机复测缺口 · " + gap + "。PM 核验 · " + detail
                    if opinion.get("decision") == "retry":
                        detail += " 架构复核 · " + opinion["reason"]
                if "未通过" in artifact["verification"]:
                    verdict, detail = "retry", artifact["verification"] + "\n" + detail
                budget = topic["progress"]["limit"] - topic["progress"]["used"]
                extra = (followup and verdict == "retry" and row["decision"] == "retry"
                         and opinion.get("decision") == "retry" and budget >= len(retry) + 3
                         and repair.new_finding(task))
                if verdict == "retry" and (allow_retry or extra):
                    if extra:
                        detail = "复核发现新的问题，交还原开发再修订一次。\n" + detail
                    attempt.update(state="revise", detail=detail)
                    overridden.append(task["id"])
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
                    if verdict == "retry":
                        overridden.append(task["id"])
                    if verdict == "accept":
                        detail = (artifact["verification"] + " · 需补足执行证据或核对完整简报"
                                  if original["git"] else "需另行核实实际执行或完整文件。模型仅提交了材料。")
                        overridden.append(task["id"])
                    attempt.update(state="external", detail=detail)
                    team_note(topic, "pm", "待外部验证 · " + detail, "blocked", task["owner"])
            summary = required(result, "summary", 2000)
            if overridden:
                summary = "核验未通过 · " + "、".join(overridden) + " 仍需补足证据，具体见任务分工。"
            if self.requeued:
                summary = "联合验证发现实现缺陷，已退回开发。保留失败用例，修复后由原测试成员复测。"
            topic["progress"]["summary"] = summary
            team_note(topic, "pm", summary, "check")
        return retry

    def batch(self, items):
        self.produce(items)
        retry = self.verify(True)
        if retry:
            self.produce(retry)
            correction = self.verify(False, followup=True)
            if correction:
                self.produce(correction)
                self.verify(False)

    def work(self):
        if self.snapshot_space:
            self.resume_plan()
            # A previous run may have stopped after a red check, before it could identify the producer.
            with self.active() as (_, topic):
                for task in topic["tasks"]:
                    last = (task.get("attempts") or [{}])[-1]
                    if (last.get("state") == "external" and not last.get("diagnosed")
                            and repair.candidates(topic, task)):
                        last.update(state="submitted", diagnosed=True)
                        team_note(topic, "pm", "正在核对上次失败的联合测试和对应实现。", "check")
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
            scheduled.difference_update(self.requeued)
            self.requeued.clear()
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
        enabled = project["autonomy"].get("branches")
        with self.active() as (topics, t):
            source = t.get("continueFrom")
            check(not source or enabled, "继续迭代需要当前团队的 Git 分支开发权限")
            parent = continuation(topics, source) if source else None
            if enabled:
                t["job"]["stage"] = "核对上次交付的分支和复测结果" if source else "读取关联仓库的本地提交"
        if not enabled:
            return self.advance()
        repos = branches.repositories(project)
        basis = []
        if parent:
            from handoff import accepted_tips
            basis = accepted_tips(self.pid, repos, parent, self.cancel)
        with branches.checkout(repos, self.pid, self.cancel, parents=basis) as space:
            self.snapshot_space = space
            with self.active() as (topics, t):
                if source:
                    continuation(topics, source)
                    check(t.get("basis", basis) == basis, "原交付起点已变动，请核对后重新发起")
                    t["basis"] = basis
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
