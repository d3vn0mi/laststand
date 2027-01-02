"""What somebody has to review after a run: at most so many commits, and a last job that has read them first."""
import random
import re
import subprocess
import sys
import time

import pytest

import laststand
from conftest import QUIET, only_checkout, records, report, sh, until, write
from laststand import Result, Task, best_plan, build_tasks, execute, expect, parse_budget, price, scan
from test_parallel import Team, edits, reports, statuses

REVIEW = "Review the commits of this run"


def review(n=2):
    return Task("commits-run", "commits", REVIEW, "", 1000 * n, signal=0.4 + n / 10)


def run(root, calib, tasks, workers=1, budget="2M", **options):
    s = scan(root)
    s.test = options.pop("test", "")
    return execute(s, tasks, parse_budget(budget), calib, "", ["opus"], workers=workers, **{**QUIET, **options})


def makes_a_file(folder, prompt, live):
    if prompt.startswith("edit"):
        write(folder, f"src/new{prompt[-1]}.py", f"made_by = {prompt[-1]}\n")


def commits(root, r):
    return sh(root, "log", "--reverse", "--format=%s", f"HEAD..{r['branch']}").splitlines() if r["branch"] else []


# ------------------------------------------------------------ at most so many

@pytest.mark.parametrize("workers", [1, 4])
def test_a_run_makes_at_most_so_many_commits(repo, calib, monkeypatch, workers):
    team = Team(monkeypatch, work=makes_a_file, pause=0.05)
    r = run(repo, calib, edits(*"abcdef") + reports(1), workers, max_commits=2)
    assert sorted(commits(repo, r)) == ["laststand: edit 1", "laststand: edit 2"]  # the most valuable ones
    assert r["stop"] == "a run makes at most 2 commits, unless --max-commits says otherwise" and r["exit"] == 0
    assert r["skipped"] == [f"edit {n}" for n in range(3, 7)] and statuses(r)["read 1"] == "ok"
    assert max(sum(p.startswith("edit") for p in group) for group in team.together) <= 2


def test_only_jobs_that_make_a_commit_count(repo, calib, monkeypatch):
    def job(folder, prompt, live):
        if prompt != "edit 1":
            return makes_a_file(folder, prompt, live)
    Team(monkeypatch, work=job)
    r = run(repo, calib, edits(*"abcd"), max_commits=2)
    assert commits(repo, r) == ["laststand: edit 2", "laststand: edit 3"]


def test_work_that_fails_the_tests_does_not_count(repo, calib, monkeypatch):
    write(repo, "check.py", "import pathlib\nfor f in pathlib.Path('src').glob('*.py'):\n"
                            "    compile(f.read_text(), str(f), 'exec')\n")
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", "check")

    def job(folder, prompt, live):
        write(folder, f"src/new{prompt[-1]}.py", "def (\n" if prompt == "edit 1" else "x = 1\n")
    Team(monkeypatch, work=job)
    r = run(repo, calib, edits(*"abc"), max_commits=1, test=f'"{sys.executable}" check.py')
    assert commits(repo, r) == ["laststand: edit 2"]


def test_jobs_of_the_user_are_never_cut_but_they_count(repo, calib, monkeypatch):
    Team(monkeypatch, work=makes_a_file)
    tasks = edits(*"abcd")
    for t in tasks[1:]:
        t.pinned = True
    r = run(repo, calib, tasks, max_commits=2)
    assert commits(repo, r) == [f"laststand: edit {n}" for n in (2, 3, 4)] and r["skipped"] == ["edit 1"]


def test_with_no_commits_at_all_there_are_only_reports(repo, calib, monkeypatch):
    Team(monkeypatch, work=makes_a_file)
    r = run(repo, calib, edits("a") + reports(2), max_commits=0)
    assert not r["branch"] and [j["title"] for j in r["jobs"]] == ["read 1", "read 2"]


# ------------------------------------------------------------ the last job

def prompts(monkeypatch, work=makes_a_file, **team):
    """What each session has been told, and in which folder."""
    told = []

    def job(folder, prompt, live):
        told.append((prompt, folder))
        return work(folder, prompt, live)
    return Team(monkeypatch, work=job, **team), told


@pytest.mark.parametrize("workers", [1, 3])
def test_the_last_job_reads_all_commits_of_the_run(repo, calib, monkeypatch, workers):
    seen = []

    def job(folder, prompt, live):
        makes_a_file(folder, prompt, live)
        if "made_by" in prompt:
            seen.extend(sorted(f.name for f in (folder / "src").glob("new*")))
    team, told = prompts(monkeypatch, job, pause=0.05)
    r = run(repo, calib, [review(), *edits(*"abc")], workers)
    prompt = told[-1][0]
    assert len(told) == 4 and team.together[-1] == {prompt} and seen == ["new1.py", "new2.py", "new3.py"]
    for n in (1, 2, 3):
        [entry] = [j for j in r["jobs"] if j["title"] == f"edit {n}"]
        assert sh(repo, "log", "-1", "--format=%s", entry["commit"]) == f"laststand: edit {n}"
        assert f"+made_by = {n}" in prompt
        assert f"{entry['commit'][:10]} edit {n}: ok (committed, not tested)" in prompt
    assert "Unattended agents have made them" in prompt and prompt.endswith("prefer lists to tables.")
    assert only_checkout(repo)


def test_the_last_job_is_told_what_is_not_finished(repo, calib, monkeypatch):
    write(repo, "check.py", "import pathlib\nfor f in pathlib.Path('src').glob('*.py'):\n"
                            "    compile(f.read_text(), str(f), 'exec')\n")
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", "check")

    def job(folder, prompt, live):
        makes_a_file(folder, prompt, live)
        return Result(False, 5000, 0.02, error="stopped at its cost cap") if prompt == "edit 1" else None
    _, told = prompts(monkeypatch, job)
    r = run(repo, calib, [review(), *edits("a", "b")], test=f'"{sys.executable}" check.py')
    half, whole, _ = r["jobs"]
    asked, _, listed = told[-1][0].partition("\n\n1. ")
    assert listed.startswith(f"{half['commit'][:10]} edit 1: ok (committed, tests pass, but it is unfinished: stopped "
                             f"at its cost cap)\n2. {whole['commit'][:10]} edit 2: ok (committed, tests pass)\n")
    assert "whether what an unfinished one has changed makes sense without the rest" in asked


def test_it_says_nothing_about_who_has_made_them(repo, calib, monkeypatch):
    _, told = prompts(monkeypatch)
    r = run(repo, calib, [review(), *edits("a")])
    mail = sh(repo, "log", "-1", "--format=%ae", r["branch"])
    assert mail and mail not in told[-1][0] and "Author" not in told[-1][0]


def test_secrets_stay_out_of_it(repo, calib, monkeypatch):
    _, told = prompts(monkeypatch, lambda folder, prompt, live: write(folder, ".env.example", "KEY=hunter2\n"))
    run(repo, calib, [review(), *edits("a")])
    prompt = told[-1][0]
    assert "edit 1" in prompt and "hunter2" not in prompt
    assert "these files may hold secrets" in prompt and "\n.env.example\n" in prompt.partition("```\n")[2]


def test_the_job_is_told_what_it_does_not_see(repo, calib, monkeypatch):
    def job(folder, prompt, live):
        makes_a_file(folder, prompt, live)
        if prompt in ("edit 2", "edit 3"):
            write(folder, f"conf{prompt[-1]}/SERVER.PEM", "hunter2\n")
    _, told = prompts(monkeypatch, job)
    r = run(repo, calib, [review(), *edits(*"abc")])
    _, second, third = (j["commit"][:10] for j in r["jobs"][:3])
    prompt = told[-1][0]
    assert f"\n\ncommit {second}\n\nconf2/SERVER.PEM\ncommit {third}\n\nconf3/SERVER.PEM\n" in prompt
    assert "hunter2" not in prompt and prompt.count("SERVER.PEM") == 2
    assert prompt.index("+made_by = 1") < prompt.index("+made_by = 2") < prompt.index("+made_by = 3")  # as in the list


def test_a_setting_of_the_user_cannot_hide_the_diff(repo, calib, monkeypatch):
    """Without that file git shows no diff at all, but says nothing on its standard output either."""
    sh(repo, "config", "diff.orderFile", "nowhere")
    _, told = prompts(monkeypatch)
    run(repo, calib, [review(), *edits("a")])
    assert "+made_by = 1" in told[-1][0] and "may hold secrets" not in told[-1][0]


def test_what_was_in_a_file_that_is_gone_is_not_shown(repo, calib, monkeypatch):
    """It could be a password that somebody has put into the wrong file."""
    write(repo, "src/old.py", "KEY = 'hunter2'\n")
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", "old")
    _, told = prompts(monkeypatch, lambda folder, prompt, live: (folder / "src/old.py").unlink(missing_ok=True))
    run(repo, calib, [review(), *edits("a")])
    assert "src/old.py" in told[-1][0] and "hunter2" not in told[-1][0]


def test_a_very_long_diff_is_cut_off_and_the_job_is_told(repo, calib, monkeypatch):
    monkeypatch.setattr(laststand, "DIFF_LIMIT", 500)
    _, told = prompts(monkeypatch, lambda folder, prompt, live: write(folder, "src/long.py", "x = 1\n" * 1000))
    run(repo, calib, [review(), *edits("a")])
    assert told[-1][0].count("+x = 1") < 100 and "The rest is missing" in told[-1][0]


def test_its_price_is_that_of_the_real_commits(repo, calib, monkeypatch):
    prompts(monkeypatch, lambda folder, prompt, live: write(folder, "src/long.py", "x = 1\n" * 10_000))
    r = run(repo, calib, [review(1), *edits("a")])
    assert [j["est_tokens"] for j in r["jobs"] if j["title"] == REVIEW][0] > 12_000 + 2.2 * 10_000 * 7 / 4


@pytest.mark.parametrize("work", [None, lambda *_: Result(False, 5000, 0.02, error="broke off")])
def test_without_a_commit_there_is_nothing_to_review(repo, calib, monkeypatch, work):
    Team(monkeypatch, work=work)
    r = run(repo, calib, [review(), *edits("a", "b")])
    assert [j["title"] for j in r["jobs"]] == ["edit 1", "edit 2"]
    assert r["skipped"] == [] and r["stop"] == "all jobs done"


def test_as_long_as_there_is_nothing_to_review_the_money_is_for_editing(repo, calib, monkeypatch):
    """The first job changes nothing. Then there is enough for the next one, or for a review that is worth more."""
    prompts(monkeypatch, lambda folder, prompt, live: prompt != "edit 1" and makes_a_file(folder, prompt, live))
    tasks = [review(30), *edits("a", "b")]
    total = 1.1 * cost(calib, tasks[0]) + 20_000  # what the first job takes
    assert tasks[0].value > max(cost(calib, t) and t.value for t in tasks[1:])
    r = run(repo, calib, tasks, budget=str(int(total / (1 - laststand.MODES["burn"]["reserve"]))))
    assert commits(repo, r) == ["laststand: edit 2"]
    assert [j["title"] for j in r["jobs"]] == ["edit 1", "edit 2", REVIEW]  # which is as small now as the only commit


def test_a_plan_has_no_review_without_something_to_review(calib):
    def plan(capacity, made, pinned=False):
        tasks = [review(50), *edits("a"), *reports(1)]
        tasks[1].pinned = pinned
        price(tasks, "", parse_budget("2M"), ["opus"], calib)
        return [t.title for t, _ in best_plan(tasks, capacity, {t.id: {"opus"} for t in tasks}, 15, made)]
    big, small = cost(calib, review(50)), cost(calib, *edits("a"))
    assert plan(big, 1) == [REVIEW] and plan(big, 0) == ["edit 1", "read 1"]
    assert plan(1.01 * (big + small), 0) == ["edit 1", REVIEW] and plan(small - 1, 0) == []
    assert plan(1.01 * (big + small), 0, pinned=True) == ["edit 1", REVIEW]  # this one counts as well


def test_a_review_is_as_big_as_what_there_is_to_review():
    one, two = review(30), review(30)
    two.prompt = "It has been written, so its size is known."
    expect([one, two, *edits("a")], 2)
    assert (one.target_tokens, one.signal) == (2000, 0.6) and (two.target_tokens, two.signal) == (30_000, 3.4)


def cost(calib, *tasks):
    price(list(tasks), "", parse_budget("2M"), ["opus"], calib)
    return sum(t.options[0].cost for t in tasks)


def takes_all_it_can(folder, prompt, live):
    """Nobody knows what it has spent, so its cap is booked."""
    makes_a_file(folder, prompt, live)
    return Result(True, known=False) if prompt.startswith("edit") else Result(True, 1000, 0.01, "done")


def test_other_jobs_leave_the_money_for_it(repo, calib, monkeypatch):
    prompts(monkeypatch, takes_all_it_can)
    total = cost(calib, review(), *edits("a")) * 1.2
    r = run(repo, calib, [review(), *edits("a")], budget=str(int(total / (1 - laststand.MODES["burn"]["reserve"]))))
    assert [j["title"] for j in r["jobs"]] == ["edit 1", REVIEW] and r["spent"] <= r["budget"]


def test_once_editing_is_over_it_goes_first(repo, calib, monkeypatch):
    """The other reports are worth less, and it could run into the deadline."""
    Team(monkeypatch, work=makes_a_file)
    r = run(repo, calib, [review(), *edits("a"), *reports(3)])
    titles = [j["title"] for j in r["jobs"]]
    assert titles.index(REVIEW) == titles.index("edit 1") + 1 < 4


def seconds(calib, task):
    cost(calib, task)
    return task.options[0].seconds


@pytest.mark.parametrize("spare, done", [(10, ["edit 1", REVIEW]), (-10, [])])
def test_other_jobs_leave_the_time_for_it(repo, calib, monkeypatch, spare, done):
    """Commits that nobody has time to look at are not worth more than a report."""
    prompts(monkeypatch)
    late = time.time() + seconds(calib, edits("a")[0]) + 1.5 * seconds(calib, review(1)) + spare
    r = run(repo, calib, [review(1), *edits("a"), *reports(1)], deadline=late)
    titles = [j["title"] for j in r["jobs"]]
    assert [title for title in titles if title != "read 1"] == done and "read 1" in titles
    assert r["stop"] == ("all jobs done" if done else "deadline reached")


def test_it_needs_no_more_time_than_it_takes(repo, calib, monkeypatch):
    """The others leave it more than that, because nobody knows yet how much there will be to review."""
    prompts(monkeypatch, lambda folder, prompt, live: write(folder, "src/long.py", "x = 1\n" * 10_000))
    most = 12_000 + 2.2 * (10_000 * 7 / 4 + 1000)  # tokens
    r = run(repo, calib, [review(1), *edits("a")], deadline=time.time() + calib.seconds("opus", 1.2 * most))
    assert [j["title"] for j in r["jobs"]] == ["edit 1", REVIEW]


@pytest.mark.parametrize("workers, order", [(1, ["edit 1", REVIEW, "read 1"]), (2, ["edit 1", "read 1", REVIEW])])
def test_a_report_does_not_take_the_time_of_the_review(repo, calib, monkeypatch, workers, order):
    """While the tests run, there is a place for it. But it would only end when it is too late for the review, unless
    that has a place of its own. Then it can start at once, beside the job that edits."""
    prompts(monkeypatch, size=workers)
    write(repo, "check.py", "import time\ntime.sleep(0.5)\n"
                            "for f in __import__('pathlib').Path('src').glob('*.py'):\n"
                            "    compile(f.read_text(), str(f), 'exec')\n")
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", "check")
    [edit], [report] = edits("a"), reports(1)
    report.est_override = 40_000
    late = time.time() + max(seconds(calib, report), seconds(calib, edit) + 1.5 * seconds(calib, review(1))) + 20
    r = run(repo, calib, [review(1), edit, report], workers, deadline=late, test=f'"{sys.executable}" check.py')
    assert [j["title"] for j in r["jobs"]] == order and r["exit"] == 0


@pytest.mark.parametrize("workers", [1, 2])
def test_until_it_starts_it_is_expected_to_be_about_all_commits(repo, calib, monkeypatch, workers):
    """Those that are made, those that are being made, and those that the plan still has."""
    prompts(monkeypatch)
    seen = []
    monkeypatch.setattr(laststand, "expect", lambda tasks, commits: seen.append(commits) or expect(tasks, commits))
    r = run(repo, calib, [review(9), *edits(*"abc"), *reports(1)], workers)
    assert len(r["jobs"]) == 5 and len(seen) > 3 and set(seen) == {3}


def test_the_run_says_why_some_jobs_were_not_done_before_the_review(repo, calib, monkeypatch):
    """Later there would be time and money for the small one, but that is not why it has not started."""
    prompts(monkeypatch, lambda folder, prompt, live: Result(True, 1, 0.0, "fine") if "made_by" in prompt
            else makes_a_file(folder, prompt, live))
    a, b = edits("a", "b")
    b.est_override = 60_000
    cost(calib, a, b, review())
    late = time.time() + a.options[0].seconds + 1.5 * seconds(calib, review()) + 10
    r = run(repo, calib, [review(), a, b], deadline=late)
    assert [j["title"] for j in r["jobs"]] == ["edit 1", REVIEW]
    assert r["skipped"] == ["edit 2"] and r["stop"] == "deadline reached"


def test_nothing_is_changed_once_the_review_has_begun(repo, calib, monkeypatch):
    """After the first job there is money for the second one or for the review, which turns out to cost nothing."""
    prompts(monkeypatch, lambda folder, prompt, live: Result(True, 1, 0.0, "fine") if "made_by" in prompt
            else takes_all_it_can(folder, prompt, live))
    a, b = edits("a", "b")
    b.est_override, b.signal = 60_000, 0.1
    total = 4 * cost(calib, a) + cost(calib, b) + 0.5 * cost(calib, review())
    r = run(repo, calib, [review(), a, b], budget=str(int(total / (1 - laststand.MODES["burn"]["reserve"]))))
    assert [j["title"] for j in r["jobs"]] == ["edit 1", REVIEW] and r["skipped"] == ["edit 2"]


def test_reports_can_run_beside_it(repo, calib, monkeypatch):
    team, told = prompts(monkeypatch, size=2, start=2)
    r = run(repo, calib, [review(), *edits("a"), *reports(1)], 2)
    assert len(r["jobs"]) == 3 and set(statuses(r).values()) == {"ok", "ok (committed, not tested)"}


def test_the_last_lines_lead_to_it(fake_claude, repo, capsys):
    fake_claude("replay")
    assert laststand.main(["run", str(repo), "-b", "2M", "-y"]) == 0
    [r] = records(repo)
    [entry] = [j for j in r["jobs"] if j["title"] == REVIEW]
    assert f"\nreview of these commits: {laststand.state_dir(repo) / entry['output']}\n" in capsys.readouterr().out


@pytest.mark.parametrize("text", ["1. keep", ""])
def test_half_a_review_is_no_place_to_start(repo, calib, monkeypatch, text):
    """It says nothing about the commits that it has not come to."""
    prompts(monkeypatch, lambda folder, prompt, live: Result(False, 9000, 0.1, text, error="stopped at its cap")
            if "made_by" in prompt else makes_a_file(folder, prompt, live))
    r = run(repo, calib, [review(), *edits("a")])
    assert r["jobs"][-1]["status"] == "failed: stopped at its cap" and laststand.final_review(r) == {}
    assert "What the review says" not in report(repo) and bool(r["jobs"][-1]["output"]) == bool(text)
    if text:
        said = (laststand.state_dir(repo) / r["jobs"][-1]["output"]).read_text("utf-8")
        cut = "(This may not be all of it. The session has failed: stopped at its cap.)"
        assert said == f"{REVIEW}\n\n{cut}\n\n{text}\n"


def test_a_mock_run_has_it_too(repo, calib):
    r = run(repo, calib, [review(), *edits("a", "b")], executor="mock")
    assert [j["title"] for j in r["jobs"]][-1] == REVIEW


def test_a_mock_run_keeps_to_the_limit(repo, calib):
    r = run(repo, calib, [review(), *edits(*"abcdef")], 2, executor="mock", max_commits=2)
    assert [j["title"] for j in r["jobs"] if j["verdict"] == "unverified"] == ["edit 1", "edit 2"]


@pytest.mark.parametrize("seed", range(40))
def test_whatever_the_jobs_and_the_budget_are(repo, calib, seed):
    """The review comes after all editing, if there was any. And what is left at the end was too dear."""
    dice = random.Random(seed)
    tasks = [review(dice.randint(1, 15))]
    for i in range(dice.randint(1, 25)):
        write_, pinned = dice.random() < 0.6, dice.random() < 0.1
        tasks.append(Task(f"job-{i}", dice.choice(["bughunt", "tests", "todo"] if write_ else ["security", "deps"]),
                          f"{'edit' if write_ else 'read'} {i}", f"{i}", dice.randint(100, 40_000), write=write_,
                          pinned=pinned, file=f"{i}.py" if write_ else "", signal=dice.uniform(0.6, 1.6)))
    most, workers = dice.randint(0, 8), dice.randint(1, 4)
    r = run(repo, calib, tasks, workers, budget=str(dice.randint(20_000, 1_000_000)), executor="mock", max_commits=most)
    done = [j for j in r["jobs"] if j["verdict"] in ("unverified", "report")]
    made = [j["title"] for j in done if j["title"].startswith("edit")]
    wanted = sum(t.pinned and t.write for t in tasks)
    titles = [j["title"] for j in r["jobs"]]
    assert len(made) <= max(most, wanted)
    assert r["spent"] <= r["budget"] * (1 - laststand.MODES["burn"]["reserve"]) * (1 + 1e-9)
    assert REVIEW not in titles or made and not any(t.startswith("edit") for t in titles[titles.index(REVIEW):])
    assert made or REVIEW not in r["skipped"]
    if made and REVIEW not in titles:  # a review of them has not been left out as long as there was money for it
        left = r["budget"] * (1 - laststand.MODES["burn"]["reserve"]) - r["spent"]
        assert left < cost(calib, review(len(made)))


# ------------------------------------------------------------ in the plan

@pytest.fixture
def busy(tmp_path):
    root = tmp_path / "busy"
    for i in range(9):
        write(root, f"src/m{i}.py", f"# TODO: {i}\n" + "x = 1\n" * 60)
    sh(root, "init", "-q", "-b", "main")
    sh(root, "add", "-A")
    sh(root, "commit", "-q", "-m", "init")
    return root


def plan(capsys, *argv):
    assert laststand.main(["plan", *map(str, argv)]) == 0
    said = capsys.readouterr().out
    return said, re.findall(r"^\d+\. .*$", said, re.M), "\n".join(re.findall("^standby: .*$", said, re.M))


def edits_in(rows):
    return [row for row in rows if any(name in row for name in ("Write", "Resolve", "Bug hunt", "Add CI"))]


def test_the_plan_keeps_to_it_and_shows_the_rest_as_standby(busy, capsys):
    said, rows, standby = plan(capsys, busy, "-b", "5M")
    assert len(edits_in(rows)) == 15 and edits_in(standby.splitlines())
    assert "a run makes at most 15 commits, because somebody has to review them. --max-commits changes that" in said
    said, rows, standby = plan(capsys, busy, "-b", "5M", "--max-commits", "100")
    assert len(edits_in(rows)) > 15 and "a run makes at most" not in said


def test_the_review_comes_last_in_the_plan(busy, capsys):
    _, rows, _ = plan(capsys, busy, "-b", "5M")
    assert REVIEW in rows[-1]
    _, rows, _ = plan(capsys, busy, "-b", "5M", "--max-commits", "0")
    assert not edits_in(rows) and not any(REVIEW in row for row in rows)


def test_money_that_the_limit_sets_free_buys_better_models(busy, capsys):
    """Fewer jobs share the same budget."""
    def models(commits):
        rows = edits_in(plan(capsys, busy, "-b", "200k", "--max-commits", commits)[1])
        return [model for row in rows for model in laststand.MODELS if f" ({model}, " in row]
    assert models("3") == ["opus"] * 3 and "haiku" in models("100")


def test_a_small_budget_goes_to_a_job_and_not_to_a_review_of_nothing(tmp_path, capsys):
    root = tmp_path / "big"
    for i in range(6):
        write(root, f"src/m{i}.py", "value = value + 1  # line\n" * 3200)
    write(root, "README.md", "words " * 200)
    write(root, ".github/workflows/ci.yml", "on: push\n")
    sh(root, "init", "-q", "-b", "main")
    sh(root, "add", "-A")
    sh(root, "commit", "-q", "-m", "init")
    _, rows, standby = plan(capsys, root, "-b", "120k", "--models", "haiku")
    assert len(rows) == 1 and "Bug hunt" in rows[0] and REVIEW in standby
    _, rows, _ = plan(capsys, root, "-b", "260k", "--models", "haiku")
    assert [("Bug hunt" in row, REVIEW in row) for row in rows] == [(True, False), (True, False), (False, True)]
    assert "23.4k" in rows[-1]  # for these two commits, and not for the 15 that it could be


def test_it_is_on_standby_if_only_a_job_on_standby_makes_a_commit(tmp_path, capsys):
    """Otherwise nobody has agreed to it, and that commit would get none."""
    root = tmp_path / "big"
    write(root, "src/m.py", "value = value + 1  # line\n" * 3200)
    write(root, ".github/workflows/ci.yml", "on: push\n")
    sh(root, "init", "-q", "-b", "main")
    sh(root, "add", "-A")
    sh(root, "commit", "-q", "-m", "init")
    _, rows, standby = plan(capsys, root, "-b", "80k", "--models", "haiku", "--task", "one")
    assert [" one (" in row for row in rows] == [True, False] and not edits_in(rows)
    assert "Write README" in standby and REVIEW in standby.splitlines()[-1]


def test_jobs_of_the_user_count_in_the_plan(busy, capsys):
    _, rows, _ = plan(capsys, busy, "-b", "5M", "--max-commits", "4", "-w", "one", "-w", "two")
    assert len(edits_in(rows)) == 2 and sum(" one (" in row or " two (" in row for row in rows) == 2


def test_the_limit_on_the_command_line_is_that_of_the_run(busy, capsys):
    assert laststand.main(["run", str(busy), "-b", "5M", "-y", "--executor", "mock", "--max-commits", "2"]) == 0
    [r] = records(busy)
    assert sum(j["verdict"] == "unverified" for j in r["jobs"]) == 2


def test_without_any_commits_there_is_nothing_to_agree_to(repo, monkeypatch, capsys):
    """Nothing would run the tests."""
    monkeypatch.setattr(laststand, "find_tests", lambda s: ("npm test", "going by", "package.json: test: jest"))
    monkeypatch.setattr(laststand, "execute", lambda s, *a, **k: pytest.fail(f"started with {s.test!r}"))
    assert laststand.main(["run", str(repo), "-b", "2M", "-y"]) == 2
    assert laststand.main(["run", str(repo), "-b", "2M", "-y", "--max-commits", "0", "-w", "one"]) == 2
    with pytest.raises(pytest.fail.Exception, match="started with ''"):
        laststand.main(["run", str(repo), "-b", "2M", "-y", "--max-commits", "0"])


def test_outside_of_git_there_are_no_commits(tmp_path, capsys):
    write(tmp_path / "plain", "a.py", "x = 1\n" * 60)
    assert not any(t.kind == "commits" for t in build_tasks(scan(tmp_path / "plain")))


@pytest.mark.parametrize("value", ["-1", "x", "1.5"])
def test_the_number_has_to_make_sense(repo, capsys, value):
    assert laststand.main(["plan", str(repo), "-b", "2M", "--max-commits", value]) == 2
    assert "--max-commits" in capsys.readouterr().err


def test_the_review_does_not_start_before_the_tests_are_done(repo, calib, monkeypatch, tmp_path):
    go, told = tmp_path / "go", []
    write(repo, "check.py", f"import pathlib, time\nif pathlib.Path('src/new2.py').exists():\n"
                            f"    while not pathlib.Path({str(go)!r}).exists():\n        time.sleep(0.01)\n"
                            "for f in pathlib.Path('src').glob('*.py'):\n    compile(f.read_text(), str(f), 'exec')\n")
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", "check")

    def job(folder, prompt, live):
        told.append(prompt)
        if prompt == "read 1":  # meanwhile the tests of the second job are waiting
            assert until(lambda: len(told) > 2)
            time.sleep(0.5)
            assert not any("made_by" in p for p in told)
            go.touch()
        makes_a_file(folder, prompt, live)
    Team(monkeypatch, work=job)
    r = run(repo, calib, [review(), *edits("a", "b"), *reports(1)], 2, test=f'"{sys.executable}" check.py')
    assert "+made_by = 2" in told[-1] and "edit 2: ok (committed, tests pass)" in told[-1] and len(r["jobs"]) == 4


def test_git_is_asked_for_the_commits_without_any_of_the_users_viewers(repo, calib, monkeypatch, tmp_path):
    """A repository can name a program for its files. Nothing of it may start."""
    mark = tmp_path / "started"
    write(repo, ".gitattributes", "*.py diff=evil\n")
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", "rules")
    subprocess.run(["git", "-C", str(repo), "config", "diff.evil.textconv", f"touch {mark}; cat"], check=True)
    _, told = prompts(monkeypatch)
    run(repo, calib, [review(), *edits("a")])
    assert "+made_by = 1" in told[-1][0] and not mark.exists()
