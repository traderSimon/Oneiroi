"""Produce local Orca v2 manifests. Never copy a token or edit Orca settings."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys


BASE = Path(__file__).resolve().parent
SERVER = BASE.parent / "team_mcp.py"
DEFAULT_URL = "http://127.0.0.1:19827"


def endpoint(url):
    match = re.fullmatch(r"http://127\.0\.0\.1(?::([0-9]{1,5}))?/?", url)
    if not match or not 1 <= int(match[1] or 80) <= 65535:
        raise ValueError("只支持 http://127.0.0.1 和有效的本机端口。")
    return url.rstrip("/")


def manifest(role, title, url, home=None, *, project="demo"):
    if not re.fullmatch(r"demo|p-[a-f0-9]{10}", project):
        raise ValueError("无效的项目 ID")
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,30}", role):
        raise ValueError("无效的岗位 ID")
    # Role keys may contain underscores, repeated hyphens or trailing punctuation.
    # Reserve a numeric prefix for these ids so no plain role can collide.
    slug = role
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", role):
        slug = "0" + hashlib.sha256(role.encode()).hexdigest()[:20]
    env = {"ONEIROI_URL": endpoint(url)}
    if home:
        env["ONEIROI_HOME"] = str(Path(home).expanduser().resolve())
    return {
        "manifestVersion": 2,
        "execution": "declarative",
        "id": f"oneiroi-{project}-{slug}",
        "name": f"Oneiroi · {project} · {title} ({role})",
        "description": f"为项目 {project} 的 {role} 成员提供任务、知识和会审工具。",
        "version": "1.0.0",
        "license": "MIT",
        "engines": {"orca": ">=1.4.276"},
        "contributes": {
            "mcpServers": [{
                "name": f"oneiroi-{project}-{role}",
                "command": str(Path(sys.executable).absolute()),
                "args": [str(SERVER), "--project", project, "--role", role],
                "env": env,
            }]
        },
    }


def main():
    sys.path.insert(0, str(BASE.parent))
    from roster import ROLES, select_project

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", default=os.environ.get("ONEIROI_PROJECT", "demo"),
                        help="工作台项目 ID。默认读取 ONEIROI_PROJECT，未设置时使用 demo。")
    parser.add_argument("--role", action="append",
                        help="项目内的成员 ID，可多次使用。默认生成该项目所有成员。")
    parser.add_argument("--output", type=Path, help="指定输出目录。默认使用 orca/generated/<项目 ID>。")
    parser.add_argument("--url", default=os.environ.get("ONEIROI_URL", DEFAULT_URL))
    args = parser.parse_args()
    if not SERVER.is_file():
        parser.error("未找到项目根目录下的 team_mcp.py。")
    try:
        url = endpoint(args.url)
        project = select_project(args.project)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    unknown = [member for member in args.role or () if member not in ROLES]
    if unknown:
        parser.error("当前项目没有这些成员：" + "、".join(unknown))
    out = (args.output or BASE / "generated" / args.project).expanduser().resolve()
    names = {m["id"]: m.get("name") for m in project["members"]} if project else {}
    for role in dict.fromkeys(args.role or ROLES):
        title = f"{names[role]} · {ROLES[role]}" if names.get(role) else ROLES[role]
        spec = manifest(role, title, url, os.environ.get("ONEIROI_HOME"), project=args.project)
        folder = out / role
        filename = folder / "orca-plugin.json"
        if folder.is_symlink() or filename.is_symlink():
            parser.error(f"请使用真实目录和普通文件：{filename}")
        folder.mkdir(parents=True, exist_ok=True)
        if filename.exists():
            prior = json.loads(filename.read_text(encoding="utf-8"))
            if prior.get("id") != spec["id"]:
                parser.error(f"已有其他插件，停止覆盖：{filename}")
        filename.write_text(json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(folder)


if __name__ == "__main__":
    main()
