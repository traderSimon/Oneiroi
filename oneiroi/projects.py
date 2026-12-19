"""Project boundaries and durable identities. No changes to the attached repository."""
import json
from pathlib import Path
import re
import subprocess
from threading import RLock
from uuid import uuid4

from board import Board, check, required, now
from meeting import Meetings
from roster import DEFAULTS, valid_id, select_project


PM = dict(id="pm", name="知微", role="产品负责人", scope="澄清目标，按交付物组队，跟踪分歧和依赖，整理纪要。")
SAMPLES = {
    "arch": ("林序", "评估架构边界，比较局部修复与结构调整的代价。"),
    "dev": ("周宁", "负责实现和上下游兼容性，提交可复查的交付物。"),
    "qa": ("许澄", "提出可复现反例，明确验收条件与回归范围。"),
}


def sample_members():
    result = [PM]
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
        result.insert(0,PM)
    check(2<=len(result)<=64,"每个项目需有 PM 和 1 至 63 名专业成员")
    return result


def inspect_repo(raw):
    check(isinstance(raw, str), "路径有误")
    if not raw.strip():
        return "", ""
    path = Path(raw.strip()).expanduser()
    check(path.is_absolute() and path.is_dir(), "请选择本机已有的 Git 仓库绝对路径")
    path = path.resolve()
    check((path / ".git").exists(), "请填写本地 Git 仓库或工作树的根目录")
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
        path = self.root / "demo" / "project.json"
        if not path.exists():
            project = dict(id="demo", title="支付与履约" if demo else "本地团队", brief="在重复通知下保证履约正确。" if demo else "本机协作空间",
                           repo="", directories="", summary="按支付链路配置产品、架构、开发与测试。", kickoff="",
                           members=sample_members(), created=now(), sample=demo)
            self.persist(project)
        self.services["demo"] = Meetings(Board(path.parent / "board.sqlite3", demo=demo))

    def persist(self, p):
        base = self.root / p["id"]
        for member in p["members"]:
            folder = base / "people" / member["id"]
            (folder / "workspace").mkdir(parents=True, exist_ok=True, mode=0o700)
            save_json(folder / "identity.json", member)
            context = folder / "context.md"
            if not context.exists():
                write(context, f"# {member['name']} 的项目笔记\n\n可在这里记录个人交接事项，不作为团队决策。\n")
        save_json(base / "project.json", p)

    def create(self, data):
        repo, dirs = inspect_repo(data.get("repo",""))
        p = dict(id="p-"+uuid4().hex[:10], title=required(data,"title",120), brief=required(data,"brief"),
                 repo=repo, directories=dirs, members=validate(data.get("members")),
                 summary=str(data.get("summary",""))[:6000], kickoff=str(data.get("kickoff",""))[:6000],
                 created=now(), sample=False)
        with self.lock:
            self.persist(p)
            if p["kickoff"]:
                experts=[m for m in p["members"] if m["id"]!="pm"]
                self.board(p["id"]).act(dict(action="open", actor="pm", title=p["title"]+" · 启动会" if len(p["title"])<100 else "项目启动会",
                    goal=p["brief"], summary=p["kickoff"], reviewers=[m["id"] for m in experts[:3]],
                    tasks=[dict(owner=m["id"],title=m["scope"][:256]) for m in experts[:12]]))
        return p

    def load(self, pid):
        return select_project(pid, self.home)

    def listing(self):
        seen = []
        for path in self.root.glob("*/project.json"):
            p = json.loads(path.read_text(encoding="utf-8"))
            seen.append({k:p[k] for k in ("id","title","created","sample")})
        return sorted(seen,key=lambda p:p["created"],reverse=True)

    def service(self,pid):
        with self.lock:
            self.load(pid)
            if pid not in self.services:
                self.services[pid] = Meetings(Board(self.root / pid / "board.sqlite3"))
            return self.services[pid]

    def board(self,pid):
        return self.service(pid).board

    def update(self,pid,members):
        with self.lock:
            service = self.service(pid)
            p = self.load(pid)
            members = validate(members)
            old = {m["id"]:m for m in p["members"]}
            new = {m["id"]:m for m in members}
            changed = {k for k in old if old[k]!=new.get(k)}
            with service.board.transaction() as topics:
                for t in topics:
                    check(not t["job"], "请先等待会议结束")
                    outstanding = {x["owner"] for x in t["tasks"] if not x["done"]}
                    if t["status"] != "decided":
                        outstanding.update(t["reviewers"])
                    check(not outstanding & changed, f"请先在 {t['id']} 修订分工或完成交付，再调整相关成员")
                p["members"] = members
                self.persist(p)
                self.load(pid)
            return p
