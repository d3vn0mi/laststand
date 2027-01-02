"""What laststand thinks that a job needs, against what real ones have needed."""
import heapq

import pytest

import laststand
from laststand import Calibration, Task

# 52 jobs of four real runs in four repositories, on 29 and 30 December 2026, in the order in which they have started:
# the kind, the model, the size of the subject and what the job has used in tokens, and its seconds. Nobody knows what
# the four that were cut off at their cap would have needed.
RUNS = {
    "A": """
        bughunt haiku 400 18079 16
        ci haiku 1320 7600 6
        tests haiku 359 15978 19
        tests haiku 277 18290 23
        security haiku 1321 14651 28
        docs haiku 1321 22048 27
        todo haiku 400 4588 5
        todo haiku 359 10218 10
        todo haiku 277 10291 10
        review haiku 1671 17135 33
        commits haiku 4543 25985 40
        deps haiku 4000 5515 9""",
    "B": """
        docs haiku 8824 62275 61
        security opus 8824 29215 63
        bughunt opus 5145 55843 120 cut
        deps opus 4000 17111 36
        review haiku 27146 75429 64
        arch haiku 8823 28449 39
        refactor haiku 5145 34430 40
        commits sonnet 7374 38077 26""",
    "C": """
        ci haiku 13893 7121 10
        deps haiku 4000 16265 29
        tests haiku 651 39276 42
        tests haiku 1011 48046 71 cut
        tests haiku 1608 44525 56 cut
        docs haiku 13898 85835 58
        arch haiku 13897 46505 48
        refactor haiku 3882 39580 47
        tests haiku 4416 48171 35
        review haiku 42602 135700 77
        security sonnet 13897 56462 56
        tests haiku 3882 64623 77
        bughunt haiku 4416 12191 10
        bughunt opus 1608 38994 54
        bughunt opus 3882 40937 61
        commits haiku 21440 74425 77""",
    "D": """
        tests haiku 2675 44711 47
        tests haiku 2850 47235 50
        tests haiku 2425 35848 35
        tests haiku 2007 50577 46
        bughunt haiku 9270 66972 57
        bughunt haiku 15192 85994 35
        deps haiku 8000 20780 26
        arch haiku 120000 78034 46
        review haiku 50000 140431 66
        security haiku 150000 139110 101
        docs haiku 60000 202445 128
        todo haiku 15192 13638 8
        tests haiku 9270 105151 130
        bughunt opus 2675 34493 38 cut
        refactor haiku 15192 52852 28
        refactor haiku 9270 45510 28""",
}


def jobs(run):
    for line in RUNS[run].split("\n")[1:]:
        kind, model, size, tokens, seconds, *cut = line.split()
        yield Task("t", kind, "t", "p", target_tokens=int(size)), model, int(tokens), int(seconds), not cut


def test_no_first_estimate_is_less_than_half_of_what_a_job_has_used():
    """Twice its estimate is the least that a job may use. So its cap is there for those that go wrong."""
    times = [tokens / laststand.base_tokens(task) for run in RUNS for task, _, tokens, *_ in jobs(run)]
    assert len(times) == 52 and max(times) < 2 and sum(x <= 0.5 for x in times) == 3
    assert 0.9 < sum(times) / len(times) < 1.1


@pytest.mark.parametrize("kind", ["arch", "bughunt", "commits", "docs", "review", "security", "tests"])
def test_the_numbers_that_come_from_these_jobs_are_right_on_average(kind):
    """For the other kinds there are too few jobs, or other numbers were no better."""
    times = [tokens / laststand.base_tokens(task) for run in RUNS for task, _, tokens, *_ in jobs(run)
             if task.kind == kind]
    assert 0.8 < sum(times) / len(times) < 1.2


@pytest.mark.parametrize("workers", [1, 2, 4, 8])
@pytest.mark.parametrize("run", RUNS)
def test_nor_is_what_a_run_thinks_after_its_first_jobs(tmp_path, run, workers):
    """A bug hunt that finds nothing is quick, for example. That must not take the next ones their room."""
    calib, now, at_work = Calibration(tmp_path / "none.jsonl"), 0, []
    for n, (task, model, tokens, seconds, ok) in enumerate(jobs(run)):
        if len(at_work) == workers:  # it starts when the first of them ends
            now, _, row = heapq.heappop(at_work)
            calib.rows.append(row)
        thought = laststand.estimate_tokens(task, calib, model)
        assert tokens < 2 * thought, (n, task.kind)
        row = dict(kind=task.kind, model=model, size=task.target_tokens, tokens=tokens, ok=ok, over=tokens > thought)
        heapq.heappush(at_work, (now + seconds, n, row))
