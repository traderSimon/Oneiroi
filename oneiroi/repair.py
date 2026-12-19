"""Bounded corrections for new review findings and failing integration checks."""

import re

from board import check, current, same_version
from branch_cli import functional_test, matches_versions, passed
from handoff import attempt_branch, delivery_rows, verify_delivery


def objections(task):
    """Keep related review evidence together even after a restart or long conversation."""
    return [a["architecture"]["reason"][:600] for a in task.get("attempts", [])
            if (a.get("architecture") or {}).get("decision") == "retry" and a["architecture"].get("reason")][-4:]


def new_finding(task):
    """Allow one more bounded correction after a new, tested commit gets a distinct objection."""
    attempts = task.get("attempts", [])
    if task.get("kind") != "code" or len(attempts) < 2:
        return False
    previous, current_attempt = attempts[-2:]
    if previous.get("state") != "revise" or current_attempt.get("state") != "submitted":
        return False
    reasons = []
    changes = []
    for attempt in (previous, current_attempt):
        opinion = attempt.get("architecture") or {}
        if opinion.get("decision") != "retry":
            return False
        reason = re.sub(r"[0-9a-f]{7,64}|\s+", "", opinion.get("reason", ""), flags=re.I)
        if not reason:
            return False
        reasons.append(reason)
        proof = attempt.get("git") or {}
        changes.append({(r["key"], r["commit"]) for r in proof.get("commits", []) if not r.get("integration")})
    runs = proof.get("checks", [])
    return bool(changes[0] and changes[1] - changes[0] and reasons[0] != reasons[1]
                and not proof.get("replayGap") and not current_attempt.get("file", {}).get("needsExecution")
                and all(passed(r) for r in runs) and any(functional_test(r) for r in runs))


def failures(test):
    """A missing runner, a missing command and an actual failing check are different outcomes."""
    if test.get("kind") != "test" or test.get("done") or not test.get("attempts"):
        return []
    last = test["attempts"][-1]
    proof = last.get("git") or {}
    tips = {r["key"]: r["start"] for r in proof.get("bases", [])}
    tips.update({r["key"]: r["commit"] for r in proof.get("commits", [])})
    return [c for c in proof.get("checks", []) if type(c.get("exit")) is int and c["exit"] > 0
            and functional_test(c) and not c.get("invalid") and not c.get("empty")
            and matches_versions(c, tips)]


def candidates(topic, test):
    """Only direct, consumed, approved code. Never silently invalidate other completed work."""
    if test.get("repair") or not current(topic) or not same_version(topic, test):
        return {}
    red = failures(test)
    if not red:
        return {}
    parents = test["attempts"][-1]["git"].get("parents", [])
    affected = {key for run in red for key in (run["repo"], *run.get("withRepos", {}))}
    available = {}
    for n in test.get("after", []):
        task = topic["tasks"][n - 1]
        if (task.get("kind") != "code" or task.get("repair") or not task["done"]
                or not same_version(topic, task) or task["owner"] == test["owner"]):
            continue
        last = (task.get("attempts") or [{}])[-1]
        commits = (last.get("git") or {}).get("commits", [])
        if (last.get("state") != "accepted" or not commits or not all(c in parents for c in commits)
                or not any(c["key"] in affected for c in commits)):
            continue
        if any(other is not test and n in other.get("after", []) and (other["done"] or other.get("attempts"))
               for other in topic["tasks"]):
            continue
        available[task["id"]] = task
    return available


def reopen(project, topic, test, target_id, reason):
    target = candidates(topic, test).get(target_id)
    check(target and test["attempts"][-1]["state"] == "submitted", "返工目标已变化，不能重开该任务")
    failed = test["attempts"][-1]
    original = target["attempts"][-1]
    attempt_branch(project, topic, test, failed)
    attempt_branch(project, topic, target, original)
    for task in (test, target):
        for attempt, row in delivery_rows(task["attempts"], task["id"]):
            check(attempt, "找不到对应的原始提交，停止返工")
            verify_delivery(project, topic, task, task["attempts"][-1], attempt, row)
    link = dict(source=target_id, original=original["id"], test=test["id"], failure=failed["id"])
    original.update(state="revise", priorAcceptance=original.get("detail", ""),
                    priorEvidence=target.get("evidence", ""), detail="联合验证发现实现缺陷 · " + reason)
    target.update(done=False, evidence="", repair=link)
    for key in ("at", "deliveredBy"):
        target.pop(key, None)
    failed.update(state="revise", detail="保留失败用例，等待 " + target["owner"] + " 修复 · " + reason)
    test["repair"] = link
    return target


def reproduction(topic, task):
    """Rebuild the exact evidence from this board, not a model-supplied branch or command."""
    link = task.get("repair")
    if not link:
        return None
    test = next(t for t in topic["tasks"] if t["id"] == link["test"])
    index = next(i for i, a in enumerate(test["attempts"]) if a["id"] == link["failure"])
    prior = test["attempts"][:index + 1]
    proof = prior[-1]["git"]
    # A later QA commit can change another file in the same repo. The first regression
    # stays protected as well. Synthetic merges don't claim authorship of the source.
    protected = sorted({row["key"] + "/" + name for a in prior
                        for row in (a.get("git") or {}).get("commits", [])
                        if row.get("task") == test["id"] and not row.get("integration")
                        for name in row.get("files", [])})
    runs = []
    for c in proof["checks"]:
        if not c.get("argv") or c.get("invalid") or c.get("empty"):
            continue
        command = dict(repo=c["repo"], path=c.get("path", "."), argv=c["argv"])
        if c.get("withRepos"):
            command["withRepos"] = list(c["withRepos"])
        if command not in runs:
            runs.append(command)
    return dict(test=test["id"], files=protected, checks=runs, summary=prior[-1]["file"]["summary"])


def parents(topic, task):
    import branches
    rows = branches.predecessors(topic, task)
    link = task.get("repair")
    if link and task["id"] == link["source"]:
        test = next(x for x in topic["tasks"] if x["id"] == link["test"])
        check(test["attempts"][-1]["id"] == link["failure"], "联合测试版本已变化")
        for row in branches.predecessors(topic, dict(attempts=test["attempts"])):
            if row not in rows:
                rows.append(row)
    return rows


def preserve(case, files, checks):
    if not case:
        return checks
    check(isinstance(files, list) and all(isinstance(f, str) for f in files), "修复文件清单无效")
    locked = {name.casefold() for name in case["files"]}
    check(not any(name.casefold() in locked for name in files), "必须保留原联合测试，不能改写发现缺陷的用例")
    check(isinstance(checks, list), "请提供复测清单")
    runs = list(case["checks"])
    for command in checks:
        normalized = {"path": ".", **command} if isinstance(command, dict) else command
        if normalized not in runs:
            runs.append(normalized)
    check(len(runs) <= 6, "保留原联合复测后最多可登记六条命令，请合并同类测试")
    return runs
