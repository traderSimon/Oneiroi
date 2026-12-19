"""Model choices belong to one project. Only the operator can delegate or pin them."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
from threading import Lock

from board import check

LEVELS = ("minimal", "low", "medium", "high", "xhigh", "max", "ultra", "persistent")
DEFAULT_POLICY = dict(staffing=False, tuning=False, persistent=False, autopilot=False, talk=False,
                      sources=False, branches=False)
DEFAULT_CATALOG = [dict(id="", name="Codex 默认模型", efforts=["low", "medium", "high"], default="medium")]
_guard = Lock()
_cache = None


def parse_catalog(raw):
    rows = []
    seen = set()
    if not isinstance(raw, dict) or not isinstance(raw.get("models"), list):
        return rows
    for item in raw["models"]:
        if not isinstance(item, dict) or item.get("visibility") != "list" or item.get("supported_in_api") is False:
            continue
        name = item.get("slug")
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,95}", name) or name in seen:
            continue
        levels = item.get("supported_reasoning_levels")
        if not isinstance(levels, list):
            continue
        options = [level for level in LEVELS if any(isinstance(i, dict) and i.get("effort") == level for i in levels)]
        if not options or options == ["persistent"]:
            continue
        default = item.get("default_reasoning_level")
        label = item.get("display_name")
        rows.append(dict(id=name, name=label[:100] if isinstance(label, str) and label else name,
                         efforts=options, default=default if default in options and default != "persistent" else options[0],
                         priority=item["priority"] if type(item.get("priority")) is int else 10_000))
        seen.add(name)
    rows.sort(key=lambda r: r["priority"])
    for row in rows:
        del row["priority"]
    return rows


def local_catalog():
    home = Path(os.environ.get("CODEX_HOME", "~/.codex")).expanduser()
    try:
        return parse_catalog(json.loads((home / "models_cache.json").read_bytes()))
    except (OSError, ValueError, RecursionError):
        return []


def catalog():
    global _cache
    with _guard:
        if _cache is None:
            cached = local_catalog()
            _cache = dict(models=cached or DEFAULT_CATALOG, source="cache" if cached else "default")
        return _cache


def refresh():
    import agents

    global _cache
    binary = agents._executable("codex")
    check(binary, "本机没有 Codex CLI")
    try:
        result = subprocess.run([binary, "debug", "models"], stdin=subprocess.DEVNULL, capture_output=True,
                                env=agents._environment("codex"), cwd=Path.home(), timeout=10)
        models = parse_catalog(json.loads(result.stdout)) if not result.returncode else []
    except (ValueError, OSError, subprocess.SubprocessError, RecursionError):
        models = []
    check(models, "未能刷新模型列表。保留现有选项，请核对 Codex 版本及登录状态。")
    with _guard:
        _cache = dict(models=models, source="cli")
    return _cache


def default(pm=False):
    model = catalog()["models"][0]
    level = "high" if pm and "high" in model["efforts"] else model["default"]
    return dict(model=model["id"], effort=level, managed=not pm)


def normalize(raw, pm=False):
    check(isinstance(raw, dict), "缺少模型和推理强度")
    model, effort = raw.get("model"), raw.get("effort")
    selected = next((item for item in catalog()["models"] if item["id"] == model), None)
    # Older installations could only select the CLI default.
    if model == "":
        selected = DEFAULT_CATALOG[0]
    check(selected, "模型已不可用，请刷新 Codex 模型列表后重新选择")
    check(effort in selected["efforts"], f"{selected['name']} 不支持此推理强度，请重新选择")
    return dict(model=model, effort=effort, managed=not pm and raw.get("managed") is True)


def policy(raw):
    check(isinstance(raw, dict), "缺少 PM 调配权限")
    rules = {key: raw.get(key) is True for key in DEFAULT_POLICY}
    rules["persistent"] = rules["persistent"] and rules["tuning"]
    rules["sources"] = rules["sources"] and rules["autopilot"]
    rules["branches"] = rules["branches"] and rules["autopilot"]
    return rules


def profile(project, role):
    return (project or {}).get("profiles", {}).get(role) or default(role == "pm")


def title(settings):
    return (settings["model"] or "Codex 默认模型") + " · " + settings["effort"]


def timeout(settings, standard):
    level = settings and settings.get("effort")
    if level == "persistent":
        return None
    if level in ("xhigh", "max", "ultra"):
        return 3600
    return 900 if level == "high" else standard


def for_pm(permissions):
    return {m["id"] or "default": [e for e in m["efforts"] if e != "persistent" or permissions.get("persistent")]
            for m in catalog()["models"]}


def assigned(raw, permissions):
    check(permissions.get("tuning"), "负责人已关闭 PM 调整成员模型的权限")
    check(isinstance(raw, dict), "需要说明成员模型")
    check(raw.get("effort") != "persistent" or permissions.get("persistent"), "请先允许 PM 为员工选择持续模式")
    model = raw.get("model")
    check(isinstance(model, str) and model in for_pm(permissions), "PM 选择了目录中不存在的模型")
    if model == "default" and not catalog()["models"][0]["id"]:
        model = ""
    return normalize(dict(model=model, effort=raw.get("effort"), managed=True))


def initial(members, permissions, mode="codex"):
    selected = {}
    for person in members:
        key = person["id"]
        if key == "pm":
            continue
        if permissions.get("tuning") and mode == "codex" and "effort" in person:
            selected[key] = assigned(person, permissions)
        else:
            selected[key] = default()
    return selected
