"""Read-only project knowledge from board decisions and delivery receipts."""
from datetime import datetime, timezone
import re


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _rows(value):
    return value if isinstance(value, list) else []


def _fields(value):
    return value if isinstance(value, dict) else {}


def _time(value):
    try:
        stamp = datetime.fromisoformat(_text(value).replace("Z", "+00:00"))
    except ValueError:
        return datetime.min.replace(tzinfo=timezone.utc)
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def _unique(values):
    result = []
    for value in values:
        item = value[:256]
        if item and item not in result:
            result.append(item)
            if len(result) == 12:
                break
    return result


def _matches(row, identity):
    return (isinstance(row, dict) and type(row.get("version", 0)) is int
            and all(row.get(key, expected) == expected for key, expected in identity.items()))


def _attempt(row, identity):
    return (_matches(row, identity) and _text(row.get("id"))
            and row.get("owner") == identity["owner"] and row.get("version") == identity["version"])


def _passed(check):
    return (isinstance(check, dict) and type(check.get("exit")) is int and check["exit"] == 0
            and not check.get("invalid") and not check.get("empty"))


def _external(task, identity, commits):
    # board.complete keeps the external state and stores the confirmed proof on the task.
    proof = task.get("externalCheck")
    if (_passed(proof) and _matches(proof, identity) and proof.get("confirmedBy") == "human"
            and task.get("deliveredBy", "human") == "human" and commits and proof.get("commits") == commits):
        return _text(proof.get("summary"))
    return ""


def _path(name):
    return (isinstance(name, str) and name.isprintable() and "\\" not in name and ":" not in name
            and not {"", ".", "..", ".git"}.intersection(name.split("/")))


def _flow(last, files, summary, external, source):
    architecture = _fields(last.get("architecture"))
    flow = _text(architecture.get("flow"))
    convention = _text(architecture.get("convention"))
    lines = []
    if flow:
        lines.append(flow[:900] if convention else flow)
    if convention:
        lines.append("约定 · " + convention[:280])
    if not flow:
        if files:
            lines.append("变更文件 · " + "、".join(_unique(files))[:400])
        if summary:
            lines.append("交付摘要 · " + summary[:400])
        if external:
            lines.append("外部复测通过 · " + external)
        else:
            checks = _rows(_fields(last.get("git")).get("checks"))
            from branch_cli import functional_test
            runs = [c for c in checks if _matches(c, source) and functional_test(c)]
            if runs:
                lines.append(f"复测命令通过 {sum(map(_passed, runs))} / {len(runs)} 条")
    return "\n".join(lines) or "仅有验收编号，未核实具体文件"


def _delivery(task, identity):
    attempts = _rows(task.get("attempts"))
    if not attempts or task.get("done") is not True or not _text(task.get("evidence")):
        return
    last = attempts[-1]
    if not _attempt(last, identity) or last.get("state") not in ("accepted", "external"):
        return

    source = dict(identity, attempt=last["id"])
    git = _fields(last.get("git"))
    artifact = _fields(last.get("file"))
    if last["state"] == "accepted":
        if (last.get("claimedAt") or git.get("replayGap") or artifact.get("needsExecution")
                or task.get("kind") == "test" and not git.get("checks")):
            return

    summary = _text(artifact.get("summary"))
    if task.get("kind") == "report":
        # Submission broadcasts only the summary. Review and retry details stay out of lessons.
        if last["state"] == "accepted" and summary and _matches(artifact, source):
            yield "report", summary, [task["id"], last["id"]]
        return

    rows = _rows(git.get("commits"))
    sources = [(row, source) for row in rows]
    if last["state"] == "accepted":
        # A retry may only add missing checks. Preserve the matching original receipt's provenance.
        from handoff import delivery_rows
        for origin, row in delivery_rows(attempts, identity["task"]):
            if (origin and origin is not last and _attempt(origin, identity) and origin.get("branch")
                    and row.get("branch") == origin["branch"]):
                sources.append((row, dict(identity, attempt=origin["id"])))
    commits, files = [], []
    for row, receipt in sources:
        if not _matches(row, receipt):
            continue
        sha = row.get("commit")
        if not isinstance(sha, str) or not re.fullmatch(r"(?:[a-f0-9]{40}|[a-f0-9]{64})", sha):
            continue
        commits.append(sha)
        files.extend(name for name in _rows(row.get("files")) if _path(name))
    if task.get("kind") == "code" and not commits:
        return

    external = ""
    if last["state"] == "external":
        external = _external(task, source, commits)
        if not external or len(rows) != len(commits):
            return

    evidence = [task["id"], last["id"], *commits, *files]
    yield "flow", _flow(last, files, summary, external, source), evidence

    for prior in reversed(attempts[:-1]):
        if (not _attempt(prior, identity) or not (
                prior.get("state") == "revise" or (
                    prior.get("state") == "external" and _fields(prior.get("file")).get("needsExecution")
                    and _fields(prior.get("git")).get("checks")))
                or prior["id"] == last["id"] or not _text(prior.get("detail"))):
            continue
        label = "验证缺口" if prior.get("state") == "external" else "退回原因"
        reason = _text(prior["detail"])[:580]
        result = external or _text(last.get("detail")) or summary or "已通过验收"
        yield "lesson", f"{label} · {reason}\n验收结果 · {result}", [prior["id"], *evidence]
        break


def records(project, topics):
    """Return a newest-first snapshot without reading workspaces or mutating the board."""
    if project.get("id") == "demo" or project.get("sample") or project.get("walkthrough"):
        return []
    entries = []

    def add(at, kind, title, body, topic, version, owner, evidence):
        item = dict(kind=kind, title=title[:120], body=body[:1200], topic=topic,
                    version=version, owner=owner, evidence=_unique(evidence))
        entries.append((_time(at), item))

    brief = _text(project.get("brief"))
    if brief:
        add(project.get("created"), "goal", _text(project.get("title")) or "项目目标",
            brief, "", 0, "pm", ["project.brief"])

    for topic in topics:
        if (not isinstance(topic, dict) or topic.get("sample") or topic.get("walkthrough")
                or topic.get("status") != "decided" or topic.get("project", project.get("id")) != project.get("id")):
            continue
        key, version = _text(topic.get("id")), topic.get("version")
        decisions = _rows(topic.get("decisions"))
        if not key or type(version) is not int or version < 1 or not decisions:
            continue
        decision = _fields(decisions[-1])
        identity = dict(project=project.get("id"), topic=key, version=version)
        if not _matches(decision, identity) or decision.get("version") != version:
            continue
        conclusion = _text(decision.get("conclusion"))
        if conclusion:
            parts = [conclusion]
            for field, label in (("impact", "影响范围"), ("revisit", "重审条件")):
                if value := _text(decision.get(field)):
                    parts.append(label + " · " + value)
            add(decision.get("at"), "plan", _text(topic.get("title")) or key, "\n".join(parts),
                key, version, _text(topic.get("owner")) or "pm", [key, f"decisions v{version}"])

        for task in _rows(topic.get("tasks")):
            if not _matches(task, identity) or task.get("version") != version:
                continue
            task_id, owner = _text(task.get("id")), _text(task.get("owner"))
            if not task_id or not owner:
                continue
            source = dict(identity, task=task_id, owner=owner)
            for kind, body, evidence in _delivery(task, source):
                add(task.get("at"), kind, _text(task.get("title")) or task_id,
                    body, key, version, owner, evidence)

    entries.sort(key=lambda entry: entry[0], reverse=True)
    return [item for _, item in entries]


def brief(project, topics, query, *, focus=(), exclude=None):
    """Bound prompt size. Explicit dependencies win, then file and topic mentions, then recency."""

    terms = set(re.findall(r"[a-z][\w./-]{2,60}|[\u4e00-\u9fff]{2,8}", query.casefold()))
    terms = set(sorted(terms, key=lambda term: (-len(term),term))[:32])

    def priority(row):
        corpus = " ".join([row["title"], row["topic"], row["body"], *row["evidence"]]).casefold()
        return (row["topic"] in focus, row["topic"].casefold() in terms,
                sum(term in corpus for term in terms), row["kind"] == "lesson")
    items = [row for row in records(project, topics) if row["kind"] != "goal" and row["topic"] != exclude]
    preferred = sorted(items, key=priority, reverse=True)
    return [
        dict(kind=row["kind"], topic=row["topic"], version=row["version"], owner=row["owner"],
             title=row["title"][:80], body=row["body"][:360], evidence=[s[:90] for s in row["evidence"][:3]])
        for row in preferred[:5]
    ]
