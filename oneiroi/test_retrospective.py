import copy
import json
import unittest

from retrospective import summarize


def task(number, owner, *attempts):
    return dict(id=f"v2-{number}", version=2, owner=owner, attempts=list(attempts))


def run(start, end, **fields):
    return dict(started=f"2026-12-20T00:00:{start:06.3f}Z",
                returned=f"2026-12-20T00:00:{end:06.3f}Z", **fields)


class RetrospectiveTests(unittest.TestCase):
    def test_overlapping_tasks_keep_one_owner_active_until_last_return(self):
        topic = dict(version=2, tasks=[
            task(1, "dev", run(0, 10)),
            task(2, "dev", run(5, 15)),
            task(3, "qa", run(8, 12)),
        ])
        self.assertEqual(summarize(topic), dict(owners=["dev", "qa"], attempts=3,
                                                revisions=0, peak=2, parallelSeconds=4, calls=0))

    def test_offsets_cross_midnight_and_touching_boundaries_do_not_overlap(self):
        topic = dict(version=2, tasks=[
            task(1, "qa", dict(started="2026-12-19T18:59:58-05:00",
                               returned="2026-12-19T19:00:04-05:00")),
            task(2, "dev", run(0, 8)),
            task(3, "arch", dict(started="2026-12-20T08:00:04+08:00",
                                 returned="2026-12-20T08:00:10+08:00")),
        ])
        self.assertEqual(summarize(topic), dict(owners=["qa", "dev", "arch"], attempts=3,
                                                revisions=0, peak=2, parallelSeconds=8, calls=0))

    def test_three_owners_and_fractional_windows_count_union_before_rounding(self):
        topic = dict(version=2, tasks=[
            task(1, "dev", run(0, 10)),
            task(2, "qa", run(0.3, 1), run(9.3, 10)),
            task(3, "arch", run(0.3, 1)),
        ])
        result = summarize(topic)
        self.assertEqual((result["peak"], result["parallelSeconds"]), (3, 1))

    def test_waiting_gaps_and_open_attempts_never_extend_execution(self):
        topic = dict(version=2, progress=dict(started="2026-12-20T00:00:00Z", used=5), tasks=[
            task(1, "qa", run(2, 9)),
            task(2, "dev", run(0, 2, state="revise"), run(9, 11, state="accepted")),
            task(3, "arch", dict(state="working", started="2026-12-20T00:00:00Z")),
        ])
        self.assertEqual(summarize(topic), dict(owners=["qa", "dev", "arch"], attempts=4,
                                                revisions=1, peak=1, parallelSeconds=0, calls=5))

    def test_bad_times_only_exclude_the_interval(self):
        for bad in (dict(state="revise"), dict(returned="2026-12-20T00:00:05Z"),
                    run(5, 5), run(6, 1), dict(run(0, 5), started=None),
                    dict(run(0, 5), returned="invalid"), dict(run(0, 5), returned=42),
                    dict(run(0, 5), started="2026-12-20T00:00:00"),
                    dict(run(0, 5), returned="2026-12-20T00:00:05+00:60"),
                    dict(run(0, 5), started="2026-02-30T00:00:00Z"),
                    dict(run(0, 5), started="0001-01-01T00:00:00+01:00")):
            with self.subTest(bad=bad):
                topic = dict(version=2, tasks=[task(1, "dev", dict(bad, state="revise"))])
                self.assertEqual(summarize(topic), dict(owners=["dev"], attempts=1, revisions=1,
                                                        peak=0, parallelSeconds=0, calls=0))

    def test_only_current_matching_attempts_contribute(self):
        valid = run(0, 10, id="a", project="p1", topic="T-001", task="v2-3",
                    owner="qa", version=2, state="accepted")
        conflicts = [dict(valid, state="revise", **change) for change in (
            dict(version=1), dict(version=2.0), dict(owner="dev"), dict(owner=None),
            dict(project="p2"), dict(topic="T-002"), dict(task="v2-1"))]
        topic = dict(id="T-001", project="p1", version=2, tasks=[
            dict(task(1, "dev", run(0, 10)), version=1),
            task(2, "arch", run(0, 10, owner="qa")),
            task(3, "qa", *conflicts, valid),
            task(4, "pm"),
            dict(task(5, "dev", run(0, 10)), topic="T-002"),
        ], archive=[dict(version=1, tasks=[task(1, "pm", run(0, 10, state="revise"))])])
        self.assertEqual(summarize(topic), dict(owners=["qa"], attempts=1, revisions=0,
                                                peak=1, parallelSeconds=0, calls=0))

    def test_nested_legacy_attempts_and_only_explicit_revisions(self):
        topic = dict(id="T-001", version=2, previousCalls=4, tasks=[
            task(1, "qa", dict(state="blocked"), dict(state="external", detail="revise")),
            task(2, "dev", dict(state="revise"), dict(state="superseded")),
            task(3, "qa", run(0, 10, project="p1", topic="T-001", task="v2-3")),
        ])
        self.assertEqual(summarize(topic), dict(owners=["qa", "dev"], attempts=5,
                                                revisions=1, peak=1, parallelSeconds=0, calls=4))

    def test_private_fields_excluded_and_input_unchanged(self):
        topic = dict(version=2, previousCalls=7, progress=dict(used=3, answers=["PRIVATE"]),
                     staffing=dict(used=100), inbox=dict(used=200), messages=[dict(body="PRIVATE")],
                     tasks=[task(1, "dev", run(0, 2, file=dict(path="/private/path", content="PRIVATE"))),
                            task(2, "/private/path", run(0, 2))])
        before = copy.deepcopy(topic)
        result = summarize(topic)
        self.assertEqual(json.loads(json.dumps(result)), dict(owners=["dev"], attempts=1,
                         revisions=0, peak=1, parallelSeconds=0, calls=10))
        self.assertEqual(topic, before)

    def test_empty_topic_and_missing_counters(self):
        for topic in ({}, dict(version=2, tasks=[], progress=None),
                      dict(version=2, progress=dict(used=True), previousCalls="PRIVATE")):
            with self.subTest(topic=topic):
                self.assertEqual(summarize(topic), dict(owners=[], attempts=0, revisions=0,
                                                        peak=0, parallelSeconds=0, calls=0))

    def test_calls_prefer_progress_history_and_fall_back_only_when_missing(self):
        for topic, expected in (
            (dict(progress=dict(used=6, previousCalls=12)), 18),
            (dict(progress=dict(used=3, previousCalls=1)), 4),
            (dict(progress=dict(used=6, previousCalls=12), previousCalls=5), 18),
            (dict(progress=dict(used=6, previousCalls=0), previousCalls=5), 6),
            (dict(progress=dict(used=6), previousCalls=5), 11),
            (dict(progress=None, previousCalls=5), 5),
        ):
            with self.subTest(topic=topic):
                before = copy.deepcopy(topic)
                self.assertEqual(summarize(topic)["calls"], expected)
                self.assertEqual(topic, before)

    def test_invalid_nested_history_counts_as_zero_even_with_legacy_history(self):
        for invalid in (None, True, -1, 1.5, "12"):
            with self.subTest(invalid=invalid):
                topic = dict(progress=dict(used=6, previousCalls=invalid), previousCalls=5)
                self.assertEqual(summarize(topic)["calls"], 6)
