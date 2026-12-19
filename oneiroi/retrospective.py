"""Collaboration statistics for a single board topic."""
from collections import Counter
from datetime import datetime, timedelta, timezone
import re


def _rows(value):
    if isinstance(value, list):
        for row in value:
            if isinstance(row, dict) and row:
                yield row


def _matches(row, identity):
    return (type(row.get("version", 0)) is int
            and all(row.get(key, expected) == expected for key, expected in identity.items()))


def _attempts(topic):
    version = topic.get("version")
    if type(version) is not int or version < 1:
        return
    identity = dict(version=version, topic=topic.get("id"))
    if "project" in topic:
        identity["project"] = topic["project"]

    for task in _rows(topic.get("tasks")):
        if task.get("version") != version or not _matches(task, identity):
            continue
        owner = task.get("owner")
        # roster.valid_id lives in a module that reads local configuration on import.
        if (not isinstance(owner, str) or not re.fullmatch("[a-z][a-z0-9_-]{0,30}", owner)
                or owner in ("all", "human", "system", "constructor")):
            continue
        source = dict(identity, owner=owner, task=task.get("id"))
        if "project" in task:
            source["project"] = task["project"]
        for attempt in _rows(task.get("attempts")):
            if _matches(attempt, source):
                yield owner, attempt


def _utc(value):
    if not isinstance(value, str) or not re.fullmatch(
            r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d(?::\d\d(?:[.,]\d+)?)?(?:Z|[+-]\d\d:?[0-5]\d)", value):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None


def _concurrency(events):
    active = Counter()
    peak = 0
    parallel = timedelta()
    previous = None
    # At equal times, -1 precedes +1 to keep intervals half-open.
    for at, delta, owner in sorted(events):
        if len(active) >= 2:
            parallel += at - previous
        active[owner] += delta
        if not active[owner]:
            del active[owner]
        peak = max(peak, len(active))
        previous = at
    return peak, parallel // timedelta(seconds=1)


def _count(value):
    return value if type(value) is int and value >= 0 else 0


def summarize(topic):
    """Count current attempts even when their execution interval is incomplete."""
    owners = {}
    attempts = revisions = 0
    events = []
    for owner, attempt in _attempts(topic):
        owners[owner] = None
        attempts += 1
        if attempt.get("state") == "revise":
            revisions += 1
        start = _utc(attempt.get("started"))
        end = _utc(attempt.get("returned"))
        if start is not None and end is not None and start < end:
            events.extend(((start, 1, owner), (end, -1, owner)))

    peak, seconds = _concurrency(events)
    progress = topic.get("progress")
    if not isinstance(progress, dict):
        progress = {}
    previous = progress.get("previousCalls", topic.get("previousCalls"))
    calls = _count(progress.get("used")) + _count(previous)
    return dict(owners=list(owners), attempts=attempts, revisions=revisions, peak=peak,
                parallelSeconds=seconds, calls=calls)
