"""Literal, local search in Git-tracked source files. The caller selects any shared excerpts."""

import os
from pathlib import Path
import re
import stat
import subprocess
import time

from board import check, required
from projects import inspect_repo


SOURCES = set(
    "c cc cpp cs css dart ex exs go h hpp html java jl js jsx kt lua m md mjs mm php py r rb rs scala scss sh sql svelte swift ts tsx vue zig".split()
)
OMIT = re.compile(
    r"(^\.|secret|password|token|private[_-]?key|credential|\.min\.|node_modules|vendor|dist$)", re.I
)
RISK = re.compile(
    r"(?i)(private key|password\s*[:=]|secret\s*[:=]|token\s*[:=]|api[_-]?key\s*[:=]|sk-[a-z0-9_-]{20,})"
)
MAX_SIZE = 512 * 1024


def source_file(root, rel):
    parts = rel.split("/")
    if (
        not parts
        or any(not p or OMIT.search(p) or "\\" in p or ":" in p or not p.isprintable() for p in parts)
        or rel.rsplit(".", 1)[-1].lower() not in SOURCES
    ):
        return None
    path = root.joinpath(*parts)
    try:
        if path.resolve(strict=True) != path or path.is_symlink():
            return None
        info = path.stat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_SIZE or info.st_nlink > 1:
            return None
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
        with os.fdopen(fd, "rb") as source:
            if not os.path.samestat(info, os.fstat(fd)):
                return None
            body = source.read(MAX_SIZE + 1)
        if len(body) <= MAX_SIZE and b"\0" not in body:
            return body.decode("utf-8")
    except (OSError, UnicodeError, RuntimeError):
        return None


def search(data, limit=None):
    if limit is not None and time.monotonic() >= limit:
        return dict(matches=[], scanned=0, truncated=True)
    raw, _ = inspect_repo(data.get("repo", ""))
    check(raw, "请先选择 Git 仓库")
    query = required(data, "query", 120).casefold()
    try:
        proc = subprocess.run(
            [
                "git",
                "--no-optional-locks",
                "-c",
                "core.fsmonitor=false",
                "-C",
                raw,
                "ls-files",
                "-z",
                "--cached",
                "--stage",
            ],
            capture_output=True,
            check=True,
            timeout=8,
        )
    except (OSError, subprocess.SubprocessError):
        raise ValueError("无法读取仓库文件清单") from None
    root = Path(raw)
    results, scanned, size, truncated = [], 0, 0, False
    deadline = min(time.monotonic() + 5, limit or float("inf"))
    for entry in proc.stdout.decode("utf-8", "replace").split("\0"):
        if len(results) >= 30 or size >= 32_000_000 or scanned >= 5000 or time.monotonic() > deadline:
            truncated = True
            break
        mode, _, rel = entry.partition("\t")
        if not mode.startswith(("100644 ", "100755 ")) or not mode.endswith(" 0"):
            continue
        body = source_file(root, rel)
        if body is None:
            continue
        scanned += 1
        size += len(body.encode())
        lines = body.splitlines()
        in_path = query in rel.casefold()
        previous = -4
        for i, line in enumerate(lines):
            if (not (in_path and i == 0) and query not in line.casefold()) or i - previous < 3:
                continue
            start = max(0, i - 1)
            snippet = "\n".join(f"{n + 1}  {lines[n][:190]}" for n in range(start, min(i + 3, len(lines))))
            if RISK.search(snippet) or len(rel) > 190:
                continue
            results.append(dict(path=rel, line=i + 1, text=snippet))
            previous = i
            if len(results) >= 30:
                truncated = True
                break
    return dict(matches=results, scanned=scanned, truncated=truncated)


def across(repositories, data):
    from concurrent.futures import ThreadPoolExecutor
    from itertools import zip_longest

    query = required(data, "query", 120)
    selected = data.get("repository")
    group = [r for r in repositories if selected is None or selected == r["name"]]
    check(group, "没有可检索的仓库")
    deadline = time.monotonic() + 7

    def find(r):
        try:
            result = search({"repo": r["path"], "query": query}, deadline)
            return dict(result, name=r["name"], error="")
        except ValueError:
            return dict(matches=[], name=r["name"], scanned=0, truncated=True, error="仓库无法读取")

    with ThreadPoolExecutor(max_workers=min(4, len(group))) as pool:
        results = list(pool.map(find, group))
    rows = [[dict(m, repository=r["name"]) for m in r["matches"]] for r in results]
    matches = [m for batch in zip_longest(*rows) for m in batch if m]
    return dict(
        scanned=sum(r["scanned"] for r in results),
        truncated=len(matches) > 40 or any(r["truncated"] for r in results),
        repositories=[dict(name=r["name"], scanned=r["scanned"], error=r["error"]) for r in results],
        matches=matches[:40],
    )
