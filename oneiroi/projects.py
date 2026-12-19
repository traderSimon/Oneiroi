"""Project boundaries, durable identities and team-scoped authorizations."""
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import tempfile
from threading import RLock
from uuid import uuid4

import allocation
import profiles
from board import Board, check, required, now
from meeting import Meetings
from roster import ACTIVE, DEFAULTS, valid_id, select_project


PM = dict(id="pm", name="pm", role="PM 兼技术负责人",
          scope="明确目标、验收、分工和优先级，负责技术取舍、依赖与最终交付。只向所有者确认产品意图和授权。")
ARCH = dict(id="arch", name="arch", role="架构师",
            scope="独立检查模块边界、数据流、重复逻辑、兼容、回归与迁移成本。重大变更先审方案再查实际差异，向 PM 提交依据和修正建议。")
LEADS = {"tl", "techlead", "tech-lead", "tech_lead", "technical_lead", "technical-lead"}


def organize(proposal):
    """Normalize new team proposals only. Never silently reassign an established identity."""
    people = proposal.get("members")
    validate(people)
    profiles_by_id = dict(proposal.get("profiles") or {})
    result = []
    architect = None
    for m in people:
        key = m["id"]
        if key == "pm" or key in LEADS or m["role"].lower().strip() in ("技术负责人", "tech lead", "techlead"):
            continue
        if key in ("arch", "architect") or m["role"] in ("架构师", "系统架构师"):
            check(not architect, "只需要一名架构师，请合并重复的架构职责")
            architect = dict(ARCH, scope=m["scope"] if m["scope"].startswith(ARCH["scope"]) else
                              (ARCH["scope"] + " " + m["scope"])[:1600])
            if key in profiles_by_id:
                profiles_by_id["arch"] = profiles_by_id[key]
            continue
        result.append({**m, "name": key})
    if not result:
        result.append(dict(id="dev", name="dev", role="开发工程师", scope="实现需求并提交可复现的测试与交付证据。"))
    result.insert(0, architect or ARCH.copy())
    check(len(result) <= 12, "请保留一名架构师和最多 11 名执行成员")
    return {**proposal, "members": result, "leadership": "pm-arch",
            "profiles": {m["id"]: profiles_by_id.get(m["id"], profiles.default()) for m in result}}

SAMPLES = {
    "arch": ("arch", ARCH["scope"]),
    "dev": ("dev", "负责实现和上下游兼容性，提交可复查的交付物。"),
    "qa": ("qa", "提出可复现反例，明确验收条件与回归范围。"),
}


def clarifications(replies):
    return [dict(question=r["question"], answer=r["answer"],
                 options={str(i): v for i, v in enumerate(r.get("options", []), 1)})
            for r in replies if isinstance(r, dict) and "answer" in r and "question" in r]


def sample_members():
    result = [PM.copy()]
    for key, title in DEFAULTS.items():
        if key != "pm":
            name, scope = SAMPLES.get(key, (key, title))
            result.append(dict(id=key, name=name, role=title, scope=scope))
    return result


def validate(members):
    check(isinstance(members, list) and members, "请至少添加一位专业成员")
    seen = set()
    result = []
    for member in members:
        check(isinstance(member, dict), "缺少成员信息")
        key = required(member, "id", 31)
        check(valid_id(key) and key not in seen, "成员 ID 需为不重复的小写英文标识")
        seen.add(key)
        result.append(dict(id=key, name=required(member,"name",48), role=required(member,"role",64),
                           scope=required(member,"scope",1600)))
    if "pm" not in seen:
        result.insert(0,PM.copy())
    check(2<=len(result)<=64,"每个项目需有 PM 和 1 至 63 名专业成员")
    return result


def inspect_repo(raw):
    check(isinstance(raw, str), "路径有误")
    if not raw.strip():
        return "", ""
    path = Path(raw.strip()).expanduser()
    check(not re.match(r"^(https?://|git@|ssh://)", raw.strip()),
          "这里需要本机仓库路径。请先克隆仓库、选择本机目录，或移除仓库后继续。")
    check(path.is_absolute() and path.is_dir(), "请选择本机已有的 Git 仓库绝对路径")
    path = path.resolve()
    check((path / ".git").exists(), "没有找到 .git。请改选仓库根目录，或移除仓库，仅用项目说明组队。")
    try:
        # No remote URL, file content, hooks or untracked paths are used.
        proc = subprocess.run(["git","--no-optional-locks","-c","core.fsmonitor=false","-C",str(path),
                               "ls-files","-z","--cached"], capture_output=True,check=True,timeout=8)
    except (OSError, subprocess.SubprocessError):
        raise ValueError("无法只读列出该仓库的受跟踪目录") from None
    dirs = set()
    for entry in proc.stdout.decode("utf-8","replace").split("\0"):
        parts = entry.split("/")[:-1][:2]
        if parts and all(re.fullmatch(r"[a-zA-Z0-9_\-一-龥]{1,60}", p) for p in parts):
            if not any(re.search("secret|private|token|cred|password|key", p, re.I) for p in parts):
                dirs.add("/".join(parts))
    return str(path), "、".join(sorted(dirs)[:65]) or "无可列出的受跟踪子目录"


def paths_for(data):
    source = data.get("repos")
    if source is None:
        source = [data["repo"]] if data.get("repo") else []
    check(isinstance(source, list) and len(source) <= 32, "一个项目最多连接 32 个仓库")
    check(all(isinstance(p, str) and p.strip() and len(p) <= 4096 for p in source), "仓库路径有误")
    return list(dict.fromkeys(path.strip() for path in source))


def inspect_repositories(paths, note=None):
    result = []
    names, seen = set(), set()
    for i, raw in enumerate(paths, 1):
        if note:
            note("inspect", f"正在本机核对第 {i} / {len(paths)} 个 Git 工作区")
        try:
            path, dirs = inspect_repo(raw)
        except ValueError as exc:
            raise ValueError(f"第 {i} 个仓库 · {exc}") from None
        if path in seen:
            continue
        seen.add(path)
        root = Path(path).name[:120]
        name = root
        index = 2
        while name.casefold() in names:
            name = f"{root}-{index}"
            index += 1
        names.add(name.casefold())
        result.append(dict(path=path, name=name, directories=dirs))
        if note:
            note("repository", name + " · " + dirs[:150])
    return result


def repo_fields(repositories, allow):
    first = repositories[0] if repositories else {}
    return dict(repo=first.get("path", ""), directories=first.get("directories", ""),
                repositories=repositories, allowCodeSearch=bool(repositories) and allow is True)


def share_overview(repositories):
    size = max(240, 7000 // max(len(repositories), 1))
    return [{"仓库": r["name"], "目录概览": r["directories"][:size]} for r in repositories]


def write(path, data):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    staging = path.with_suffix(".tmp")
    staging.write_text(data, encoding="utf-8")
    staging.replace(path)


def save_json(path, value):
    write(path,json.dumps(value,ensure_ascii=False,indent=2)+"\n")


class Projects:
    def __init__(self, home, demo=False):
        self.home = Path(home)
        self.root = self.home / "projects"
        self.lock = RLock()
        self.services = {}
        self.answers = {}
        path = self.root / "demo" / "project.json"
        if not path.exists():
            project = dict(id="demo", title="支付与履约" if demo else "本地团队", brief="在重复通知下保证履约正确。" if demo else "本机协作空间",
                           repo="", directories="", summary="按支付链路配置产品、架构、开发与测试。", kickoff="",
                           members=sample_members(), created=now(), sample=demo)
            self.persist(project)
        for existing in self.root.glob("*/project.json"):
            project = json.loads(existing.read_text(encoding="utf-8"))
            if project["id"] == "demo" and project["sample"]:
                for member in project["members"]:
                    member["name"] = member["id"]
            legacy = "repositories" not in project
            if legacy:
                repos = [dict(path=project["repo"], name=Path(project["repo"]).name,
                              directories=project.get("directories", ""))] if project.get("repo") else []
                project.update(repo_fields(repos, False))
            needs_settings = "profiles" not in project
            if needs_settings and not project.get("sample"):
                model = profiles.catalog()["models"][0]
                effort = "low" if "low" in model["efforts"] else model["default"]
                project["profiles"] = {m["id"]:dict(model=model["id"], effort=effort, managed=m["id"] != "pm")
                                       for m in project["members"]}
            if legacy or needs_settings or any("agentId" not in m or not (existing.parent / "people" / m["id"] / "mcp.token").exists()
                   for m in project["members"]):
                self.persist(project)
        self.services["demo"] = Meetings(Board(path.parent / "board.sqlite3", demo=demo, recover=True), self)

    def persist(self, p, parent=None):
        base = (parent or self.root) / p["id"]
        p.setdefault("teamVersion", 1)
        p.setdefault("teamLog", [])
        p.setdefault("autonomy", profiles.DEFAULT_POLICY.copy())
        p["profiles"] = {m["id"]: profiles.profile(p, m["id"]) for m in p["members"]}
        for member in p["members"]:
            member["agentId"] = p["id"] + "/" + member["id"]
            folder = base / "people" / member["id"]
            (folder / "workspace").mkdir(parents=True, exist_ok=True, mode=0o700)
            token = folder / "mcp.token"
            if not token.exists():
                with token.open("x", encoding="utf-8") as out:
                    token.chmod(0o600)
                    out.write(secrets.token_urlsafe(32))
            save_json(folder / "identity.json", {**member, "codex":p["profiles"][member["id"]]})
            context = folder / "context.md"
            if not context.exists():
                write(context, f"# {member['name']} 的项目笔记\n\n可在这里记录个人交接事项，不作为团队决策。\n")
        save_json(base / "project.json", p)
        if p["id"] in self.services:
            self.services[p["id"]].settings_changed(p)

    def create(self, data, *, project_id=None, inspected=None):
        repos = inspected if inspected is not None else inspect_repositories(paths_for(data))
        p = dict(id=project_id or "p-"+uuid4().hex[:10], title=required(data,"title",120),
                 brief=required(data,"brief",10000 if project_id else 6000), **repo_fields(repos, data.get("allowCodeSearch")),
                 references=data["references"] if project_id else [], members=validate(data.get("members")),
                 summary=str(data.get("summary",""))[:6000], kickoff=str(data.get("kickoff",""))[:6000],
                 created=now(), sample=False)
        if data.get("leadership") == "pm-arch":
            check(any(m["id"] == "arch" for m in p["members"]), "新团队需要独立架构师")
            p["leadership"] = "pm-arch"
        p["autonomy"] = profiles.policy(data.get("autonomy", {}))
        check(not p["autonomy"]["branches"] or repos, "请先关联有提交记录的 Git 仓库")
        choices = data.get("profiles", {})
        check(isinstance(choices, dict), "成员模型设置有误")
        p["profiles"] = {
            m["id"]: profiles.normalize(choices.get(m["id"], profiles.default()))
            for m in p["members"] if m["id"] != "pm"
        }
        p["profiles"]["pm"] = profiles.normalize(data.get("pmProfile", profiles.default(True)), True)
        with self.lock, tempfile.TemporaryDirectory(dir=self.root) as staging:
            base = Path(staging) / p["id"]
            if project_id and data.get("replies"):
                p["intakeAnswers"] = self.answers[project_id] = clarifications(data["replies"])
            self.persist(p, Path(staging))
            if p["kickoff"]:
                experts=[m for m in p["members"] if m["id"]!="pm"]
                reset = ACTIVE.set(p)
                try:
                    board = Board(base / "board.sqlite3")
                    if p.get("leadership") and p["autonomy"]["autopilot"]:
                        board.act(dict(action="idea", actor="human", title=p["title"], goal=p["brief"]))
                    else:
                        contributors = [m for m in experts if m["id"] != "arch"] or experts
                        board.act(dict(
                            action="open", actor="pm", title=p["title"][:106]+" · 首轮交付",
                            goal=p["brief"], summary=p["kickoff"], reviewers=[m["id"] for m in experts[:3]],
                            tasks=[dict(owner=m["id"],title=m["scope"][:256]) for m in contributors[:12]]))
                finally:
                    ACTIVE.reset(reset)
            base.rename(self.root / p["id"])
            self.load(p["id"])
        return p

    def load(self, pid):
        p = select_project(pid, self.home)
        if pid in self.answers:
            p["intakeAnswers"] = self.answers[pid]
        return p

    def listing(self):
        seen = []
        for path in self.root.glob("*/project.json"):
            p = json.loads(path.read_text(encoding="utf-8"))
            seen.append({k:p[k] for k in ("id","title","created","sample")})
        return sorted(seen,key=lambda p:p["created"],reverse=True)

    def member_context(self, pid, data):
        with self.lock:
            p = self.load(pid)
            member = required(data, "member", 31)
            check(valid_id(member) and member in p["profiles"], "请指定本团队在岗成员")
            path = self.root / pid / "people" / member / "context.md"
            expected = self.root.resolve() / pid / "people" / member / "context.md"
            try:
                check(path.is_file() and path.resolve() == expected, "成员笔记路径无效")
                flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
                with os.fdopen(os.open(path, flags), "rb") as src:
                    info = os.fstat(src.fileno())
                    check(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "请使用普通笔记文件")
                    content = src.read(16385)
            except OSError:
                raise ValueError("无法读取本机个人笔记，请检查文件位置和权限") from None
            return dict(text=content[:16384].decode("utf-8", "replace"), truncated=len(content)>16384)

    def member_briefing(self, pid, data):
        with self.lock:
            p = self.load(pid)
            member = required(data, "member", 31)
            check(valid_id(member) and member in p["profiles"], "该成员不在本项目")
            check(data.get("teamVersion") == p["teamVersion"], "团队设置已更新，请重新打开成员资料")
            notes = p.setdefault("memberBriefings", {})
            version = notes.get(member, {}).get("version", 0)
            check(type(data.get("version")) is int and data["version"] == version,
                  "笔记已更新，请复制本次内容并重新打开")
            body = data.get("body")
            check(isinstance(body, str) and len(body) <= 2400 and "\x00" not in body, "笔记最多 2400 字")
            notes[member] = dict(body=body.strip(), version=version+1, updated=now())
            save_json(self.root / pid / "project.json", p)
            return dict(ok=True, version=version+1)

    def service(self,pid):
        with self.lock:
            self.load(pid)
            if pid not in self.services:
                self.services[pid] = Meetings(Board(self.root / pid / "board.sqlite3", recover=True), self)
            return self.services[pid]

    def board(self,pid):
        return self.service(pid).board

    def begin(self, pid, topic, version, actor, reason, *, kickoff=False, answer="", invited=None, member=False):
        with self.lock:
            service = self.service(pid)
            p = self.load(pid)
            check(p["autonomy"].get("autopilot"), "未授权 PM 自主推进")
            data = dict(actor=actor, id=topic, version=version, mode="codex", job="drive", member=member,
                        reason=reason, answer=answer, invited=invited or [], teamVersion=p["teamVersion"])
            try:
                return service.start(data, delegated=True)
            except (ValueError, RuntimeError) as exc:
                if not kickoff:
                    raise
                with service.board.transaction() as topics:
                    for item in topics:
                        if item["id"] == topic and not item["job"] and item["version"] == version:
                            item["error"] = "已保留议题，自动推进未能启动。" + str(exc)[:160]
                return topic

    def repositories(self, pid, data):
        repos = inspect_repositories(paths_for(data))
        with self.lock:
            project = self.load(pid)
            prior = project.get("repositories", [])
            check(data.get("previous") == [r["path"] for r in prior],
                  "仓库列表已变化，请刷新后重试")
            changed = data["previous"] != [r["path"] for r in repos]
            if changed and any(project["autonomy"].get(k) for k in ("sources", "branches")):
                project["autonomy"]["sources"] = False
                project["autonomy"]["branches"] = False
                allocation.history(project, "仓库范围已变化，已关闭自主检索和 Git 分支开发", actor="human")
                if pid in self.services:
                    self.services[pid].settings_changed(project)
                    self.services[pid].cancel_waiting("仓库范围已变化，已取消排队。请确认后继续。")
            project.update(repo_fields(repos, data.get("allowCodeSearch")))
            save_json(self.root / pid / "project.json", project)
        return project


    def retired(self, p):
        active = {m["id"] for m in p["members"]}
        return {path.name for path in (self.root / p["id"] / "people").iterdir()
                if path.is_dir() and path.name not in active}

    def staff_state(self, pid):
        with self.lock:
            service = self.service(pid)
            p = self.load(pid)
            return allocation.overview(p, service.board.read(), self.retired(p))

    def revise_settings(self, pid, data):
        with self.lock:
            p = self.load(pid)
            check(data.get("teamVersion") == p["teamVersion"], "团队配置已变化，请刷新后重试")
            choices = data.get("profiles", {})
            check(isinstance(choices, dict), "成员模型配置无效")
            changed = []
            for key, value in choices.items():
                check(key in p["profiles"], "该成员不在本项目")
                selected = profiles.normalize(value, key == "pm")
                if selected != p["profiles"][key]:
                    changed.append(key)
                    p["profiles"][key] = selected
            rules = profiles.policy(data.get("autonomy", p["autonomy"]))
            if rules["branches"] and "autonomy" in data:
                check(p.get("repositories"), "请先关联有提交记录的 Git 仓库")
                check(data.get("repositories") == [r["path"] for r in p["repositories"]],
                      "仓库范围已变化，请重新确认 Git 分支开发权限")
            if changed or rules != p["autonomy"]:
                p["autonomy"] = rules
                allocation.history(p, "负责人更新了模型或 PM 调配权限", changed=changed, actor="human")
                self.persist(p)
                if pid in self.services:
                    self.services[pid].cancel_waiting("团队设置已变化，已取消排队。请按新设置继续。")
            return p

    def pm_candidate(self, pid, version, changes, topics, source, job=None):
        p = self.load(pid)
        check(type(version) is int and version == p["teamVersion"], "人员或模型设置已更新，请 PM 重新评估")
        candidate = allocation.candidate(p, changes, topics, self.retired(p), source)
        if candidate["teamVersion"] != version:
            check(all(not t["job"] or t["job"]["key"] == job for t in topics), "其他会议进行中，请稍后调配")
        return p, candidate

    def pm_adjust(self, pid, data):
        with self.lock:
            service = self.service(pid)
            with service.board.transaction() as topics:
                before, after = self.pm_candidate(pid, data.get("teamVersion"), data.get("team"),
                                                   topics, "MCP")
                if after["teamVersion"] != before["teamVersion"]:
                    self.persist(after)
                return dict(version=after["teamVersion"],
                            result=allocation.report(before, after, data["team"]["reason"]))

    def update(self,pid,members,version=None,settings=None):
        with self.lock:
            service = self.service(pid)
            p = self.load(pid)
            if version is not None:
                check(version == p["teamVersion"], "团队已变化，请重新打开成员列表")
            has_pm = isinstance(members, list) and any(isinstance(m, dict) and m.get("id") == "pm" for m in members)
            members = validate(members)
            if not has_pm:
                members[0] = next(m for m in validate(p["members"]) if m["id"] == "pm")
            old = {m["id"]:m for m in validate(p["members"])}
            new = {m["id"]:m for m in members}
            for key in new.keys() - old.keys():
                check(not (self.root / pid / "people" / key).exists(),
                      f"{key} 是已离队成员的身份，请为新人指定新的 ID")
            if p.get("leadership") == "pm-arch":
                check("arch" in new and len(new) >= 3, "保留架构师和至少一个执行岗位")
                check(not new.keys() & LEADS, "PM 已兼任技术负责人，无需再设技术负责人")
                check(new["pm"]["role"] == PM["role"] and new["arch"]["role"] == ARCH["role"],
                      "PM 与架构师是常设岗位，可调整职责或模型")
            changed = {k for k in old if old[k]!=new.get(k)}
            with service.board.transaction() as topics:
                for t in topics:
                    check(not t["job"], "请先等待会议结束")
                    outstanding = {x["owner"] for x in t["tasks"] if not x["done"]}
                    if t["status"] != "decided":
                        outstanding.update(t["reviewers"])
                    check(not outstanding & changed, f"请先在 {t['id']} 修订分工或完成交付，再调整相关成员")
                p["members"] = members
                if settings is not None:
                    check(isinstance(settings, dict) and settings.keys() <= new.keys(), "无效的岗位模型配置")
                    for key, configuration in settings.items():
                        value = profiles.normalize(configuration, key == "pm")
                        if value != p["profiles"].get(key):
                            p["profiles"][key] = value
                            if key in old:
                                changed.add(key)
                allocation.history(p, "负责人调整了成员与职责", new.keys() - old.keys(),
                                   old.keys() - new.keys(), changed & new.keys(), actor="human")
                self.persist(p)
                self.load(pid)
            return p
