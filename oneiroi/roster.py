"""Resolve project-specific identities, including when meetings run concurrently."""
from collections.abc import Mapping
from contextvars import ContextVar
import json
import os
from pathlib import Path
import re

HOME = Path(os.environ.get("ONEIROI_HOME", "~/.local/share/oneiroi")).expanduser()
DEFAULTS = {"pm": "PM 兼技术负责人", "arch": "架构师", "dev": "开发工程师", "qa": "测试工程师"}
ACTIVE = ContextVar("oneiroi_project", default=None)


def identity(author):
    project = ACTIVE.get()
    if not project:
        return {}
    member = next((m for m in project["members"] if m["id"] == author), None)
    if not member and author != "human":
        return {}
    number = project.get("id", "") + "/" + author
    return dict(id=author, agentId=member.get("agentId", number) if member else number,
                role=member["role"] if member else "项目所有者", version=project.get("teamVersion", 1))


def valid_id(key):
    return (isinstance(key, str) and re.fullmatch('[a-z][a-z0-9_-]{0,30}', key)
            and key not in ('all', 'human', 'system', 'constructor'))


def read_roles(path):
    extra = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
    if not isinstance(extra, dict) or len(extra) > 60:
        raise ValueError("roles.json 需要是最多 60 个附加岗位的对象")
    for key, title in extra.items():
        if not valid_id(key) or key in DEFAULTS:
            raise ValueError(f"无效或重复的岗位 ID {key}")
        if not isinstance(title, str) or not 1 <= len(title.strip()) <= 32:
            raise ValueError(f"无效的岗位名 {key}")
    return extra


DEFAULTS.update(read_roles(HOME / 'roles.json'))


def select_project(project_id, home=HOME):
    if not isinstance(project_id, str) or not re.fullmatch(r'demo|p-[a-f0-9]{10}', project_id):
        raise ValueError("项目 ID 不正确")
    path = Path(home) / "projects" / project_id / "project.json"
    if path.is_file():
        active = json.loads(path.read_text(encoding="utf-8"))
    elif project_id == "demo":
        active = None
    else:
        raise ValueError("项目尚未创建")
    ACTIVE.set(active)
    return active


class Roster(Mapping):
    @staticmethod
    def current():
        project = ACTIVE.get()
        return {m["id"]:m["role"] for m in project["members"]} if project else DEFAULTS

    def __getitem__(self, key):
        return self.current()[key]

    def __iter__(self):
        return iter(self.current())

    def __len__(self):
        return len(self.current())


ROLES = Roster()
