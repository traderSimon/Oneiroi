"""A branch is usable only when its live ref matches the team's own task receipts."""

import re

import branches
from board import check, check_claim, current, same_version
from roster import ROLES


def attempt_branch(project, topic, task, attempt):
    check_claim(project, topic, task, attempt, allow_legacy=True)
    name = branches.branch_name(project, task["owner"], topic["id"], task["id"], attempt["id"])
    check(attempt.get("branch") == name, "执行分支与任务不匹配")
    return name


def commits_of(attempt):
    proof = attempt.get("git")
    commits = proof.get("commits") if isinstance(proof, dict) else None
    return commits if isinstance(commits, list) else None


def delivery_rows(attempts, task_id):
    last = attempts[-1]
    commits = commits_of(last)
    if commits is None:
        return
    for row in commits:
        yield last, row
    # A retry can reuse its own earlier receipt. Parents alone never grant access.
    parents = last["git"].get("parents")
    if not isinstance(parents, list):
        return
    for row in branches.inherited_rows(commits, parents):
        if isinstance(row, dict) and row.get("task") == task_id:
            prior = next((a for a in reversed(attempts[:-1]) if row in (commits_of(a) or [])), None)
            yield prior, row


def verify_delivery(project, topic, task, last, attempt, row):
    check(last.get("state") in ("submitted", "accepted", "external"), "任务尚无有效交付")
    branch = attempt_branch(project, topic, task, last)
    if attempt is not last:
        check(attempt.get("state") in ("revise", "submitted", "accepted", "external"), "无法复用该次执行")
        branch = attempt_branch(project, topic, task, attempt)
    identity = dict(project=project, topic=topic["id"], version=topic["version"], owner=task["owner"],
                    task=task["id"], attempt=attempt["id"], branch=branch)
    check(isinstance(row, dict) and row.get("task") == task["id"] and row.get("branch") == branch
          and all(row.get(k, v) == v for k, v in identity.items()), "分支回执不属于该任务")
    bases = attempt["git"].get("bases")
    if bases is not None:
        check(isinstance(bases, list) and any(
            isinstance(base, dict) and all(base.get(k) == row.get(k) for k in ("repoId", "key", "base"))
            for base in bases), "仓库与执行时的基线不匹配")


def requested_topics(question):
    return set(re.findall(r"(?<![A-Z0-9])T-\d+(?!\d)", question.upper()))


def delivery_versions(space, topics, role, cancel, question=""):
    # Explicit topic numbers can reach older work without copying an entire project's history.
    requested = requested_topics(question)
    if requested:
        topics = [t for t in topics if t["id"] in requested]
    remaining = 12
    repos = {r.id: r for r in space.repos}
    for topic in topics:
        decision = current(topic)
        if (not decision or not same_version(topic, decision)
                or topic.get("project", space.project) != space.project):
            continue
        for position, task in enumerate(topic["tasks"], 1):
            owner = task["owner"]
            if owner not in ROLES or role not in ("pm", "arch", owner) or not same_version(topic, task):
                continue
            attempts = task.get("attempts") or []
            last = attempts[-1] if attempts else {}
            expected = task["done"] and task.get("kind") in ("code", "test")
            if "git" not in last and not last.get("branch") and not expected:
                continue
            info = dict(topic=topic["id"], version=topic["version"], task=task["id"], owner=owner)
            rows = list(delivery_rows(attempts, task["id"])) if attempts else []
            if not rows:
                if not remaining:
                    yield dict(status="未载入", reason="本次对话只核对前 12 份交付，请指定任务编号 T-xxx 追问")
                    return
                remaining -= 1
                reason = "缺少本任务的交付提交回执"
                if task.get("kind") == "test" and last.get("git", {}).get("checks"):
                    reason = "仅复测，未生成独立提交。以复测记录中的版本为准"
                yield dict(info, status="不可核实", reason=reason)
            for attempt, row in rows:
                if not remaining:
                    yield dict(status="未载入", reason="本次对话只核对前 12 份交付，请指定任务编号 T-xxx 追问")
                    return
                remaining -= 1
                check(not cancel or not cancel.is_set(), "已停止准备交付版本")
                if attempt is None:
                    yield dict(info, status="不可核实", reason="缺少本任务的原始交付回执")
                    continue
                repo = None
                try:
                    check(task["id"] == f'v{topic["version"]}-{position}' and
                          task.get("project", space.project) == space.project, "任务编号与当前版本不匹配")
                    verify_delivery(space.project, topic, task, last, attempt, row)
                    repo = repos[row["repoId"]]
                    space.import_ref(repo, row, readonly=True)
                except (KeyError, TypeError, ValueError, OSError):
                    yield dict(info, status="不可核实", key=repo.key if repo else None,
                               reason="回执不匹配、分支已移动或无法读取交付版本")
                    continue
                yield dict(info, **repo.describe(), status="可核实", attempt=attempt["id"], branch=row["branch"],
                           commit=row["commit"], files=row["files"], state=last["state"])


def accepted_tips(project, repositories, topic, cancel):
    """Select exactly one tested descendant per repository. Never manufacture a new merge here."""
    from board import continuation
    from branch_cli import functional_test, passed, qa_gap

    continuation([topic], topic)
    check(topic.get("project", project) == project, "原交付不属于当前团队")
    repos = {r.id: r for r in repositories}
    candidates = {}
    tested = set()

    def candidate(row, *, carried=False):
        check(not cancel.is_set(), "已停止核对迭代起点")
        repo = repos.get(row.get("repoId"))
        check(repo and row.get("key") == repo.key and row.get("repository") == repo.name,
              "原交付关联的仓库已变化，请重新核对")
        repo.validate(row, project)
        if carried:
            branches.git(repo.source, "merge-base", "--is-ancestor", repo.base, row["commit"])
            tested.add((repo.key, row["commit"]))
        else:
            repo.check_receipt(row)
        candidates.setdefault(repo.key, {})[row["commit"]] = dict(
            repo.describe(), branch=row["branch"], commit=row["commit"]
        )

    # Only server-selected roots from the last handoff, never a branch supplied by a client.
    for row in topic.get("basis", []):
        candidate(row, carried=True)
    for position, task in enumerate(topic["tasks"], 1):
        check(same_version(topic, task) and task["id"] == f'v{topic["version"]}-{position}'
              and task.get("project", project) == project, "原交付任务版本已变化")
        attempts = task.get("attempts", [])
        last = attempts[-1] if attempts else {}
        proof = last.get("git")
        if not proof and task.get("kind") not in ("code", "test"):
            continue
        check(proof and last.get("state") == "accepted" and not proof.get("replayGap")
              and not (last.get("file") or {}).get("needsExecution"), "原交付缺少验收或仍需复测")
        attempt_branch(project, topic, task, last)
        checks = proof.get("checks", [])
        check(all(type(c.get("exit")) is int and passed(c) for c in checks), "原交付有未通过的复测")
        # Independent QA often verifies an existing tip without making its own commit.
        # Count a run only if its SHA matches both the checked-out base and a consumed parent.
        if task.get("kind") == "test":
            bases = {r["key"]: r["start"] for r in proof.get("bases", [])}
            bases.update((r["key"], r["commit"]) for r in proof.get("commits", []))
            affected = {r["key"] for r in [*topic.get("basis", []), *proof.get("parents", []),
                                            *proof.get("commits", [])]}
            gap = qa_gap(checks, affected, bases)
            check(not gap, "原交付需补证 · " + gap)
            parents = {(r["key"], r["commit"], r["repoId"]) for r in proof.get("parents", [])}
            verified = {(r["key"], r["start"]) for r in proof.get("bases", [])
                        if (r["key"], r.get("start"), r["repoId"]) in parents}
            tested.update((c["repo"], c["commit"]) for c in checks
                          if functional_test(c) and (c.get("repo"), c.get("commit")) in verified)
        rows = list(delivery_rows(attempts, task["id"]))
        check(rows or task.get("kind") != "code", "原开发任务缺少提交回执")
        for attempt, row in rows:
            check(attempt, "复用分支缺少原始交付记录")
            verify_delivery(project, topic, task, last, attempt, row)
            candidate(row)
            if any(c.get("repo") == row["key"] and c.get("commit") == row["commit"]
                   and functional_test(c) for c in checks):
                tested.add((row["key"], row["commit"]))

    check(candidates, "没有可继续的本地交付分支")
    result = []
    for repo in repositories:
        choices = candidates.get(repo.key)
        if choices:
            tips = branches.git(repo.source, "merge-base", "--independent", *choices).decode().splitlines()
            check(len(tips) == 1 and tips[0] in choices,
                  repo.name + " 还有未集成的并行分支，请先让团队完成合并复测")
            check((repo.key, tips[0]) in tested,
                  repo.name + " 的最终提交缺少对应的本地功能复测，暂不能作为迭代起点")
            result.append(choices[tips[0]])
    return result
