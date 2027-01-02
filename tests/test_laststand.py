import itertools
import json
import os
import random
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

import laststand
from conftest import (IDENTITY, KEY_LOGIN, PLAN_LOGIN, QUIET, REAL_CLAUDE_CLI, REAL_CLAUDE_COMMAND, UNTESTED,
                      answer_auth, clean, kept_files, make_files, patch_of, records, report, sh, todo_jobs,
                      writer_stub)
from laststand import (Budget, Calibration, Option, Result, Task, billable, build_tasks, execute,
                       goal_affinity, knapsack, parse_budget, parse_duration, price, read_result, scan)

SAMPLE = {"type": "result", "subtype": "success", "is_error": False, "result": "OK",
          "total_cost_usd": 0.0076,
          "usage": {"input_tokens": 2, "cache_creation_input_tokens": 37509,
                    "cache_read_input_tokens": 11491, "output_tokens": 4},
          "modelUsage": {"claude-haiku-5-5": {"inputTokens": 2, "outputTokens": 4,
                                              "cacheReadInputTokens": 11491,
                                              "cacheCreationInputTokens": 37509, "costUSD": 0.0076}}}
SAMPLE_TOKENS = 2 + 4 + 37509 + 11491 // 10


# ------------------------------------------------------------ parsing

@pytest.mark.parametrize("text,unit,total", [
    ("2M", "tokens", 2e6), ("500k", "tokens", 5e5), ("$5", "usd", 5.0), ("5usd", "usd", 5.0),
    ("1_500_000", "tokens", 1.5e6), ("1,500,000 tokens", "tokens", 1.5e6), (" $2.50 ", "usd", 2.5),
    ("5$", "usd", 5.0), ("2.5$", "usd", 2.5), ("2.5 $", "usd", 2.5), ("1,250.50$", "usd", 1250.5),
])
def test_parse_budget_ok(text, unit, total):
    b = parse_budget(text)
    assert (b.unit, b.total, b.spent) == (unit, total, 0.0)


@pytest.mark.parametrize("text", [
    "garbage", "", "0", "$0", "-5", "5 euros", "k", "$5$", "2,50$", "5$$", "5usd$", "0$",
])
def test_parse_budget_rejects(text):
    with pytest.raises(ValueError):
        parse_budget(text)


def test_parse_duration():
    assert parse_duration("90s") == 90
    assert parse_duration("45m") == 2700
    assert parse_duration("2h") == 7200
    assert parse_duration("10") == 600
    assert parse_duration("1.5h") == 5400
    with pytest.raises(ValueError):
        parse_duration("soon")


def test_budget_left_never_negative():
    b = Budget("tokens", 100, spent=150)
    assert b.left == 0.0


# ------------------------------------------------------------ knapsack

def mk(i, opts):
    t = Task(f"t{i}", "custom", f"t{i}", "p")
    t.options = [Option(f"m{j}", float(c), int(c), 0.0, float(v)) for j, (c, v) in enumerate(opts)]
    return t


def brute(tasks, cap):
    best = 0.0
    for combo in itertools.product(*[[None] + t.options for t in tasks]):
        chosen = [o for o in combo if o]
        if sum(o.cost for o in chosen) <= cap:
            best = max(best, sum(o.value for o in chosen))
    return best


def test_knapsack_matches_brute_force():
    rnd = random.Random(7)
    for _ in range(25):
        n = rnd.randint(1, 6)
        tasks = [mk(i, [(rnd.randint(50, 600), rnd.randint(1, 100)) for _ in range(rnd.randint(1, 3))])
                 for i in range(n)]
        cap = rnd.randint(100, 1500)
        picks = knapsack(tasks, cap)
        cost = sum(o.cost for _, o in picks)
        val = sum(o.value for _, o in picks)
        ids = [t.id for t, _ in picks]
        assert cost <= cap + 1e-9
        assert len(ids) == len(set(ids))
        assert all(o in t.options for t, o in picks)
        assert val <= brute(tasks, cap) + 1e-9
        assert val >= brute(tasks, cap * (1 - (n + 1) / 2000)) - 1e-9


def test_knapsack_empty_and_zero_capacity():
    t = mk(0, [(10, 5)])
    assert knapsack([], 100) == []
    assert knapsack([t], 0) == []
    assert knapsack([t], -5) == []
    assert knapsack([t], 9.99) == []
    assert [o.cost for _, o in knapsack([t], 10)] == [10.0]


def test_knapsack_orders_by_value_per_cost():
    a, b = mk(0, [(100, 10)]), mk(1, [(100, 90)])
    assert [t.id for t, _ in knapsack([a, b], 1000)] == ["t1", "t0"]


def test_knapsack_prefers_better_option_when_it_fits():
    t = mk(0, [(100, 10), (400, 30)])
    assert knapsack([t], 399)[0][1].value == 10
    assert knapsack([t], 400)[0][1].value == 30


# ------------------------------------------------------------ affinity + pricing

def test_goal_affinity():
    assert goal_affinity("", "tests") == 1.0
    assert goal_affinity(None, "tests") == 1.0
    assert goal_affinity("improve test coverage before we ship", "tests") == 3.0
    assert goal_affinity("security audit", "security") == 3.0
    assert goal_affinity("security audit", "docs") == 1.0
    assert goal_affinity("testing", "tests") == 2.0
    assert goal_affinity("cinema", "ci") == 1.0  # 2-letter keywords need an exact word
    assert goal_affinity("anything", "custom") == 1.0


def T(kind, tid, signal=1.0, target=10_000):
    return Task(tid, kind, tid, "p", target_tokens=target, signal=signal)


def test_price_goal_boosts_matching_kind(calib):
    a, b = T("security", "s"), T("docs", "d")
    price([a, b], "security audit", Budget("tokens", 1e6), ["opus"], calib)
    assert a.value == pytest.approx(65 * 3)
    assert b.value == pytest.approx(40)


def test_price_token_budget_buys_the_best_model_it_can_afford(calib):
    t = T("bughunt", "b")
    price([t], "", Budget("tokens", 1e6), ["haiku", "sonnet", "opus"], calib)
    haiku, sonnet, opus = (o.cost for o in t.options)
    assert [haiku, sonnet] == pytest.approx([opus / 40, opus / 2])
    assert knapsack([t], opus)[0][1].model == "opus"
    assert knapsack([t], opus * 0.99)[0][1].model == "sonnet"
    assert knapsack([t], sonnet * 0.99)[0][1].model == "haiku"


def test_price_usd_budget_can_pick_cheaper_model(calib):
    t = T("docs", "d")
    b = Budget("usd", 1.0)
    price([t], "", b, ["haiku", "sonnet", "opus"], calib)
    by = {o.model: o for o in t.options}
    assert by["haiku"].cost < by["sonnet"].cost < by["opus"].cost
    haiku = laststand.MODELS["haiku"]["price"] * laststand.TYPICAL / 1e6
    assert by["haiku"].cost == pytest.approx(by["haiku"].tokens * haiku)
    assert knapsack([t], by["opus"].cost)[0][1].model == "opus"
    assert knapsack([t], by["sonnet"].cost * 0.99)[0][1].model == "haiku"


def test_price_diminishing_returns_and_custom_exempt(calib):
    ts = [T("tests", f"t{i}") for i in range(3)] + [T("custom", f"c{i}") for i in range(3)]
    price(ts, "", Budget("tokens", 1e6), ["opus"], calib)
    assert sorted((t.value for t in ts[:3]), reverse=True) == pytest.approx([60, 60 * .85, 60 * .85 ** 2])
    assert [t.value for t in ts[3:]] == [80, 80, 80]
    one = T("tests", "x")
    price([one], "", Budget("tokens", 1e6), ["opus"], calib, done_per_kind={"tests": 2})
    assert one.value == pytest.approx(60 * .85 ** 2)


def test_price_score_replaces_goal_match_on_the_same_scale(calib):
    t = T("docs", "d")
    t.score = 12.0
    price([t], "docs readme", Budget("tokens", 1e6), ["opus"], calib)
    assert t.value == pytest.approx(40 * 3 * 0.12)  # base value x (3 * score / 100)


ALL = ["haiku", "sonnet", "opus"]


def test_burn_allows_every_job_on_every_tier(calib):
    ts = [T(k, k) for k in ("tests", "todo", "docs")]
    price(ts, "", Budget("usd", 5), ALL, calib)
    assert laststand.allowed_tiers(ts, "burn") == {t.id: set(ALL) for t in ts}


def test_conserve_allows_only_good_value_and_cheap_tiers(calib):
    ts = [T(k, k) for k in ("tests", "todo", "bughunt", "refactor", "docs", "ci")]
    price(ts, "", Budget("usd", 5), ALL, calib)
    allowed = laststand.allowed_tiers(ts, "conserve")
    assert 0 < len(allowed) < 6
    assert all(tiers == {"haiku"} for tiers in allowed.values())  # 20x the price never buys 20x the value


def test_conserve_keeps_the_best_value_tier_of_a_job_the_user_asked_for(calib):
    cheap, asked = T("ci", "a", target=100), T("custom", "b", target=900_000)
    asked.pinned = True
    price([cheap, asked], "", Budget("usd", 50), ALL, calib)
    assert laststand.allowed_tiers([cheap, asked], "conserve")["b"] == {"haiku"}


def run_mock_main(repo, capsys, *flags):
    """Plan and mock-run through the command line; returns (jobs shown as approved, jobs that ran)."""
    assert laststand.main(["run", str(repo), "--executor", "mock", "-y", *flags]) == 0
    return capsys.readouterr().out, records(repo)[-1]


def test_a_conserve_run_is_frugal_from_the_command_line(repo, capsys):
    _, burn = run_mock_main(repo, capsys, "-b", "$20")
    _, conserve = run_mock_main(repo, capsys, "-b", "$20", "--mode", "conserve")
    assert {j["model"] for j in burn["jobs"]} == {"opus"}  # plenty of money: quality wins
    assert {j["model"] for j in conserve["jobs"]} == {"haiku"}
    assert conserve["spent"] < burn["spent"] / 20 and 0 < len(conserve["jobs"]) < len(burn["jobs"])


@pytest.mark.parametrize("budget", ["1k", "2k", "$0.01"])
def test_only_jobs_shown_in_the_plan_ever_run(repo, capsys, monkeypatch, budget):
    """Jobs turn out ten times cheaper than planned: the money left over may only go to listed jobs."""
    monkeypatch.setattr(laststand, "run_mock",
                        lambda task, opt, share: Result(True, opt.tokens // 10, opt.usd / 10, "t"))
    out, run = run_mock_main(repo, capsys, "-b", budget)
    planned, _, rest = out.partition("\nThese only run if ")
    standby = rest.split("\n\n")[0]
    ran = [j["title"] for j in run["jobs"]]
    assert ran and all(title in planned or title in standby for title in ran)
    assert any(title in standby for title in ran)  # and the standby list is what keeps the money working


def test_conserve_has_no_standby(repo, capsys):
    out, run = run_mock_main(repo, capsys, "-b", "30k", "--mode", "conserve", "--models", "haiku")
    assert "left out: " in out  # because the money does not reach that far
    assert "\nstandby: " not in out and all(j["title"] in out.split("left out: ")[0] for j in run["jobs"])


# ------------------------------------------------------------ scan + tasks

def test_dart_scan_recognises_test_suffix(plain):
    for name in ("price.dart", "price_test.dart", "cart.dart"):
        (plain / name).write_text("line\n" * 60)
    project = scan(plain)
    by_path = {f.path: f for f in project.files}
    assert by_path["price_test.dart"].is_test
    assert not by_path["price.dart"].is_test
    titles = {t.title for t in build_tasks(project, per_kind=50)}
    assert "Write tests for cart.dart" in titles
    assert "Write tests for price.dart" not in titles


def test_scan_non_git(plain):
    s = scan(plain)
    assert not s.is_git and not s.dirty and s.base == ""
    by = {f.path: f for f in s.files}
    assert set(by) == {"src/alpha.py", "src/beta.py", "tests/test_beta.py"}
    assert by["src/alpha.py"].todos == 2
    assert by["tests/test_beta.py"].is_test and not by["src/beta.py"].is_test
    assert [f.path for f in s.tests] == ["tests/test_beta.py"]
    assert s.readme_bytes == 0 and not s.has_ci and s.manifests == []


def test_scan_without_git_on_the_machine(repo, monkeypatch):
    monkeypatch.setattr(laststand, "find_tool", lambda name: None)
    s = scan(repo)
    assert not s.is_git and "src/alpha.py" in [f.path for f in s.files]


def test_scan_skips_vendored_hidden_and_empty(plain):
    for d in ("node_modules", ".hidden"):
        (plain / d).mkdir()
        (plain / d / "x.py").write_text("x = 1\n")
    (plain / "empty.py").write_text("")
    assert not any(f.path.endswith(("x.py", "empty.py")) for f in scan(plain).files)


def test_only_what_the_scan_has_found_goes_into_a_prompt():
    assert laststand.fill("`{path}` {loc}: {} {x} {{path}} {path!r}", {"path": "{loc}.py", "loc": 7}) == (
        "`{loc}.py` 7: {} {x} {{loc}.py} {path!r}")


def test_build_tasks_kinds_and_untested(plain):
    tasks = build_tasks(scan(plain), custom=["explain x"], custom_write=["do y"])
    kinds = {t.kind for t in tasks}
    assert {"tests", "todo", "bughunt", "docs", "ci", "security", "custom"} <= kinds
    assert "review" not in kinds and "deps" not in kinds
    assert [t.title for t in tasks if t.kind == "tests"] == ["Write tests for src/alpha.py"]
    assert [t.title for t in tasks if t.kind == "todo"] == ["Resolve 2 TODO/FIXME in src/alpha.py"]
    assert len({t.id for t in tasks}) == len(tasks)
    cust = [t for t in tasks if t.kind == "custom"]
    assert [t.write for t in cust] == [False, True]
    assert all(t.write == laststand.KINDS[t.kind].write for t in tasks if t.kind != "custom")


def test_inline_rust_tests_do_not_generate_duplicate_jobs(tmp_path):
    tested_dir = tmp_path / "tested"
    tested_dir.mkdir()
    plain_dir = tmp_path / "plain"
    plain_dir.mkdir()
    source = "".join(f"fn work_{i}() {{}}\n" for i in range(24))
    (tested_dir / "parser.rs").write_text(source + "  #[cfg(test)]\nmod tests { #[test] fn works() {} }\n")
    (tested_dir / "spaced.rs").write_text(source + "#[cfg ( test )]\nmod tests { #[test] fn works() {} }\n")
    (plain_dir / "parser.rs").write_text(source)
    (plain_dir / "comment.rs").write_text(source + "// #[cfg(test)]\n")
    (plain_dir / "other.py").write_text("x = 1\n" * 24 + "#[cfg(test)]\n")
    s = scan(tmp_path)
    assert len(s.code) == 5 and not s.tests
    assert {t.title for t in build_tasks(s) if t.kind == "tests"} == {
        "Write tests for plain/parser.rs", "Write tests for plain/comment.rs",
        "Write tests for plain/other.py",
    }


def test_scan_git_repo_and_review_task(repo):
    s = scan(repo)
    assert s.is_git and not s.dirty and s.base == sh(repo, "rev-parse", "main")
    assert {f.path: f.churn for f in s.files}["src/alpha.py"] == 1
    assert [t.title for t in build_tasks(s) if t.kind == "review"] == ["Review last 10 commits"]
    (repo / "requirements.txt").write_text("requests\n")
    s = scan(repo)
    assert s.dirty == {"requirements.txt"} and s.manifests == []  # jobs see committed files only
    assert [t.title for t in build_tasks(s) if t.kind == "review"] == ["Review uncommitted changes"]
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", "deps")
    assert scan(repo).manifests == ["requirements.txt"] and "deps" in [t.kind for t in build_tasks(scan(repo))]


def test_scan_readme_and_ci_suppress_jobs(plain):
    (plain / "README.md").write_text("x" * 700)
    (plain / ".github" / "workflows").mkdir(parents=True)
    tasks = build_tasks(scan(plain))
    assert "ci" not in {t.kind for t in tasks}
    assert [t.title for t in tasks if t.kind == "docs"] == ["Refresh README"]


# ------------------------------------------------------------ calibration

def write_hist(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(r if isinstance(r, str) else json.dumps(r) for r in rows) + "\n")


def needed(*times, kind="tests", model="opus", size=1000, ok=True, **more):
    """Lines of the history: jobs that have needed so many times of what is thought of such a job today."""
    thought = laststand.base_tokens(Task("t", kind, "t", "p", target_tokens=size))
    return [dict(kind=kind, model=model, size=size, tokens=round(x * thought), usd=0.0, ok=ok, **more) for x in times]


def learned(tmp_path, *rows):
    write_hist(tmp_path / "learned.jsonl", rows)
    return Calibration(path=tmp_path / "learned.jsonl")


@pytest.mark.parametrize("times, ratio", [
    ([], 1.0), ([0.1], 1.0), ([9], 1.0), ([9, 1], 1.0),  # a single job that is out of the ordinary changes nothing
    ([3, 3], 2.0), ([0.5, 0.5], 0.75), ([3, 3, 3], 3.0), ([1, 2, 3, 4, 5], 2.0),
    ([9, 9, 9], 4.0), ([0.1, 0.1, 0.1], 0.25),  # never more than four times as much, or as little
    ([9] * 30 + [1] * 20, 1.0),  # only the last twenty count
])
def test_what_jobs_need_is_known_after_three_of_them(tmp_path, times, ratio):
    assert learned(tmp_path, *needed(*times)).ratio("tests", "opus") == pytest.approx(ratio, abs=0.001)


def test_a_kind_or_a_model_that_is_new_starts_with_what_the_others_have_shown(tmp_path):
    haiku, opus = needed(*[3] * 10, model="haiku"), needed(3, 3, 1, 1, 1)
    c = learned(tmp_path, *haiku)
    assert c.ratio("tests", "opus") == c.ratio("docs", "opus") == c.ratio("docs") == pytest.approx(3, abs=0.001)
    for n in range(1, 4):  # the first jobs with a model do not wipe out what those with another one have shown
        assert learned(tmp_path, *haiku, *opus[:n]).ratio("tests", "opus") == pytest.approx(3, abs=0.001)
    c = learned(tmp_path, *haiku, *needed(1, 1, 1, 1))
    assert c.ratio("tests", "opus") == pytest.approx(1, abs=0.001) and c.ratio("tests", "haiku") > 2.9


def test_a_failed_job_counts_if_it_had_passed_its_estimate(tmp_path):
    early, late = needed(*[0.2] * 3, ok=False, over=False), needed(3, 3, 3, ok=False, over=True)
    assert learned(tmp_path, *early).ratio("tests") == 1.0  # that says nothing about what it would have needed
    assert learned(tmp_path, *late).ratio("tests") == pytest.approx(3, abs=0.001)


@pytest.mark.parametrize("used, ok, known", [(0.2, False, False), (0.6, False, True), (0.6, True, True)])
def test_an_estimate_that_is_too_low_does_not_stay_so(repo, calib, monkeypatch, used, ok, known):
    """Jobs that find nothing are quick. Those after them are cut off early, and would be for ever if that did not count
    because other such jobs need more by far."""
    task = Task("t", "bughunt", "t", "p", write=True, target_tokens=1000, file="src/beta.py")
    for row in needed(*[0.3] * 3, kind="bughunt"):
        calib.record(**row)
    used = round(used * laststand.base_tokens(task))
    monkeypatch.setattr(laststand, "run_claude", lambda *a, **k: Result(ok, used, 0.1, "t", error="stopped at its cap"))
    execute(scan(repo), [task], parse_budget("2M"), calib, "", ["opus"], **QUIET)
    last = calib.rows[-1]
    assert (last["tokens"], last["ok"], last["over"]) == (used, ok, known)
    assert calib.ratio("bughunt", "opus") == pytest.approx(0.45 if known else 0.3, abs=0.001)


def test_lines_of_an_older_version_tell_prices_and_speeds_but_no_sizes(tmp_path):
    """They say how wrong the estimates of that version were. On top of better ones that would correct twice."""
    c = learned(tmp_path, *[dict(kind="tests", model="haiku", est=12_000, tokens=36_000, usd=0.072, ok=True,
                                 seconds=20)] * 9)
    assert c.ratio("tests", "haiku") == c.ratio("docs", "opus") == 1.0
    assert c.usd_per_token("haiku") == pytest.approx(2e-6) and c.seconds("haiku", 1800) == pytest.approx(1)


@pytest.mark.parametrize("tokens, per_token", [(120_000, 0), (60_000, 9.5), (21_000, 30)])
def test_other_numbers_in_a_settings_file_hold_at_once(tmp_path, monkeypatch, tokens, per_token):
    """Whoever corrects them after having seen what such jobs need does not have that corrected once more. From then on,
    only jobs with these numbers say how good they are."""
    c = learned(tmp_path, *needed(*[3] * 9, size=2000))
    t = Task("t", "tests", "t", "p", target_tokens=2000)
    assert laststand.estimate_tokens(t, c, "opus") == pytest.approx(3 * laststand.base_tokens(t), rel=0.001)
    monkeypatch.setitem(laststand.KINDS, "tests", replace(laststand.KINDS["tests"], tokens=tokens, per_token=per_token))
    assert laststand.estimate_tokens(t, c, "opus") == tokens + 2000 * per_token
    for row in needed(2, 2, 2, size=2000):
        c.record(**row | laststand.about(t))
    assert Calibration(c.path).ratio("tests", "opus") == pytest.approx(2, abs=0.001)
    monkeypatch.undo()
    assert c.ratio("tests", "opus") == pytest.approx(3, abs=0.001)


def test_kinds_of_the_same_name_in_two_repositories_have_nothing_in_common(tmp_path, monkeypatch):
    """Each settings file has the numbers that are right there."""
    def here(tokens):
        monkeypatch.setitem(laststand.KINDS, "port", laststand.make_kind("x", "port", dict(prompt="p", tokens=tokens)))
        return Task("t", "port", "t", "p", target_tokens=1000)
    task = here(20_000)
    c = learned(tmp_path, *[row | laststand.about(task) for row in needed(2, 2, 2, kind="port")])
    assert c.ratio("port", "opus") == pytest.approx(2, abs=0.001)
    here(90_000)
    assert c.ratio("port", "opus") == c.ratio("tests") == 1.0


def test_calibration_usd_per_token(tmp_path):
    p = tmp_path / "h.jsonl"
    write_hist(p, [dict(kind="tests", model="haiku", est=1, tokens=1000, usd=u, ok=True)
                   for u in (0.001, 0.002, 0.009)])
    c = Calibration(path=p)
    assert c.usd_per_token("haiku") == pytest.approx(2e-6)
    assert c.usd_per_token("opus") == pytest.approx(laststand.MODELS["opus"]["price"] * laststand.TYPICAL / 1e6)
    assert c.usd_per_token("mystery") == pytest.approx(laststand.MODELS["sonnet"]["price"] * laststand.TYPICAL / 1e6)


def test_calibration_tolerates_garbage_lines_and_records(tmp_path):
    p = tmp_path / "deep" / "h.jsonl"
    write_hist(p, ["{not json", "", *needed(3, 3, 3), "}}"])
    c = Calibration(path=p)
    assert len(c.rows) == 3 and c.ratio("tests") == pytest.approx(3, abs=0.001)
    for row in needed(2, 2, 2):
        c.record(**row)
    assert Calibration(path=p).ratio("tests") == pytest.approx(2, abs=0.001)
    assert Calibration(path=tmp_path / "missing.jsonl").rows == []


def test_calibration_tolerates_non_object_json_lines(tmp_path):
    p = tmp_path / "h.jsonl"
    row = dict(kind="tests", model="opus", guess=100, tokens=300, usd=0.01, ok=True)
    write_hist(p, ["42", "null", "[1, 2]", row, row, row])
    c = Calibration(path=p)
    assert c.ratio("tests") == 3.0
    assert c.usd_per_token("opus") == pytest.approx(0.01 / 300)


@pytest.mark.parametrize("row", [
    dict(size=float("inf")), dict(size="1000"), dict(size=None), dict(size=-10**9), dict(size=[1]), dict(size=True),
    dict(kind="gone"), dict(kind=["tests"]), dict(kind=None), dict(tokens="many"), dict(tokens=None),
    dict(size=None, guess=0), dict(guess=-5), dict(size=None, guess="40k"), dict(size=None, guess=float("nan")),
    dict(numbers="some"),
])
def test_a_line_of_the_history_that_makes_no_sense_does_not_count(tmp_path, row):
    c = learned(tmp_path, *[needed(3)[0] | row] * 9)
    assert c.ratio("tests", "opus") == c.ratio("docs") == 1.0


# ------------------------------------------------------------ claude json

def test_billable():
    assert billable(SAMPLE["usage"]) == SAMPLE_TOKENS
    assert billable(SAMPLE["modelUsage"]["claude-haiku-5-5"]) == SAMPLE_TOKENS
    assert billable({}) == 0


def test_read_result_success():
    r = read_result(SAMPLE)
    assert (r.ok, r.tokens, r.usd, r.text, r.error) == (True, SAMPLE_TOKENS, 0.0076, "OK", "")


def test_read_result_falls_back_to_the_usage_of_the_last_response():
    assert read_result({k: v for k, v in SAMPLE.items() if k != "modelUsage"}).tokens == SAMPLE_TOKENS


def test_read_result_of_a_capped_session():
    r = read_result(dict(SAMPLE, subtype="error_max_budget_usd", is_error=True, result=None))
    assert not r.ok and r.error == "stopped at its cost cap" and r.text == ""
    assert r.tokens == SAMPLE_TOKENS and r.usd == 0.0076
    assert not read_result(dict(SAMPLE, is_error=True)).ok


# ------------------------------------------------------------ execute


@pytest.mark.parametrize("budget", ["60k", "150k", "300k", "400k", "1M", "$0.50", "$3"])
def test_execute_mock_stays_within_budget(repo, calib, budget):
    s = scan(repo)
    b = parse_budget(budget)
    r = execute(s, build_tasks(s), b, calib, "", ["haiku", "sonnet", "opus"], executor="mock",
                say=lambda *_: None)
    assert r["spent"] <= b.total
    assert r["spent"] == pytest.approx(b.spent, abs=1e-3)


def test_execute_mock_writes_report_and_leaves_repo_alone(repo, calib):
    s = scan(repo)
    head = sh(repo, "rev-parse", "HEAD")
    r = execute(s, build_tasks(s), parse_budget("2M"), calib, "ship", ["opus"], executor="mock",
                say=lambda *_: None)
    assert r["jobs"] and all(j["status"] == "ok" for j in r["jobs"])
    [run] = records(repo)
    assert run["spent"] == r["spent"] and len(run["jobs"]) == len(r["jobs"])
    assert Path(r["report"]).is_file() and all((Path(r["report"]).parent / j["output"]).is_file() for j in r["jobs"])
    assert r["branch"] == ""
    assert sh(repo, "rev-parse", "--abbrev-ref", "HEAD") == "main"
    assert sh(repo, "rev-parse", "HEAD") == head
    assert sh(repo, "branch", "--list", "laststand/*") == ""
    assert clean(repo)
    assert not calib.path.exists()  # mock runs must not pollute calibration


def test_execute_mock_non_git_dir(plain, calib):
    s = scan(plain)
    r = execute(s, [t for t in build_tasks(s) if not t.write], parse_budget("1M"), calib, "", ["opus"],
                executor="mock", say=lambda *_: None)
    assert r["jobs"] and Path(r["report"]).is_file()


def test_execute_stub_commits_on_branch(repo, calib, monkeypatch):
    calls = []

    def stub(prompt, cwd, model, write, max_usd, timeout, **_):
        calls.append(write)
        if write:
            (Path(cwd) / f"gen_{len(calls)}.py").write_text("x = 1\n")
        return Result(True, tokens=40_000, usd=0.2, text="did it")
    monkeypatch.setattr(laststand, "run_claude", stub)
    s = scan(repo)
    b = parse_budget("400k")
    r = execute(s, build_tasks(s), b, calib, "", ["opus"], say=lambda *_: None)
    assert any(calls) and r["spent"] == 40_000 * len(calls) <= b.total
    assert r["branch"].startswith("laststand/")
    assert sh(repo, "rev-parse", "--abbrev-ref", "HEAD") == "main"
    assert clean(repo)
    assert not list(repo.glob("gen_*.py"))
    subjects = sh(repo, "log", "--format=%s", f"main..{r['branch']}").splitlines()
    assert len(subjects) == sum(calls) and all(x.startswith("laststand: ") for x in subjects)
    assert sum("(committed" in j["status"] for j in r["jobs"]) == sum(calls)
    assert len(Calibration(path=calib.path).rows) == len(calls)


# ------------------------------------------------------------ main

def test_main_scan(repo, plain, tmp_path, capsys):
    assert laststand.main(["scan", str(repo)]) == 0
    out = capsys.readouterr().out
    assert ", 2 source files, 1 test file, about " in out and ", with git\n" in out
    assert laststand.main(["scan", str(plain)]) == 0
    assert ", without git\n" in capsys.readouterr().out
    assert laststand.main(["scan", str(tmp_path / "nope")]) == 2


def test_main_plan(repo, capsys):
    assert laststand.main(["plan", str(repo), "-b", "2M", "-g", "test coverage"]) == 0
    out = capsys.readouterr().out
    assert "plan:" in out and "Write tests for src/alpha.py" in out
    assert not laststand.HOME.exists()  # a plan leaves no trace


def test_main_plan_nothing_fits_or_empty(repo, tmp_path, capsys):
    assert laststand.main(["plan", str(repo), "-b", "$0.0001"]) == 1
    empty = tmp_path / "empty"
    empty.mkdir()
    assert laststand.main(["plan", str(empty), "-b", "2M"]) == 1
    assert "nothing to do" in capsys.readouterr().out


def test_main_bad_inputs(repo, capsys):
    assert laststand.main(["plan", str(repo), "-b", "lots"]) == 2
    assert laststand.main(["plan", str(repo), "-b", "0"]) == 2
    assert laststand.main(["plan", str(repo), "-b", "1M", "--models", "gpt"]) == 2
    assert laststand.main(["plan", str(repo), "-b", "1M", "--models", ","]) == 2
    assert laststand.main(["run", str(repo), "-b", "1M", "--deadline", "soon", "-y"]) == 2
    assert laststand.main(["plan", str(repo)]) == 2


def test_main_run_mock(repo, capsys):
    assert laststand.main(["run", str(repo), "-b", "1M", "--executor", "mock", "-y"]) == 0
    out = capsys.readouterr().out
    assert "done:" in out and "report:" in out
    assert f"report: {laststand.state_dir(repo)}" in out and "\n- ended: `all jobs done`\n" in report(repo)
    assert sh(repo, "rev-parse", "--abbrev-ref", "HEAD") == "main" and clean(repo)
    assert not (laststand.HOME / "history.jsonl").exists()


def test_main_run_requires_confirmation(repo, monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    assert laststand.main(["run", str(repo), "-b", "1M", "--executor", "mock"]) == 2
    assert records(repo) == []


def test_main_drops_write_jobs_outside_git(plain, capsys):
    assert laststand.main(["run", str(plain), "-b", "1M", "--executor", "mock", "-y", "-w", "edit stuff"]) == 0
    out = capsys.readouterr().out
    assert " that would edit files: that takes a git repository with at least one commit\n" in out
    [run] = records(plain)
    assert run["jobs"] and not {j["kind"] for j in run["jobs"]} & {"tests", "todo", "bughunt", "docs", "ci"}
    assert "edit stuff" not in [j["title"] for j in run["jobs"]]


@pytest.mark.parametrize("flag", ["--unsafe-writes", "--allow-bash"])
def test_no_flag_gives_a_job_a_shell_or_an_unprotected_tree(plain, capsys, flag):
    with pytest.raises(SystemExit) as e:
        laststand.main(["run", str(plain), "-b", "2M", flag, "-y"])
    assert e.value.code == 2 and "unrecognized arguments" in capsys.readouterr().err


# ------------------------------------------------------------ regressions found by the first review

def test_dirty_paths_first_unstaged_path_intact(repo):
    (repo / "src" / "alpha.py").write_text("y = 2\n")
    assert laststand.dirty_paths(repo) == ["src/alpha.py"]


def test_scan_spec_prefixed_source_is_not_a_test(plain):
    (plain / "src" / "spec_parser.py").write_text("def parse(x):\n    return x\n")
    assert "src/spec_parser.py" in [f.path for f in scan(plain).code]


def test_execute_reports_branch_when_agent_commits_itself(repo, calib, monkeypatch):
    def stub(prompt, cwd, model, write, max_usd, timeout, **_):
        (Path(cwd) / "w.py").write_text("x = 1\n")
        sh(cwd, "add", "-A")
        sh(cwd, "commit", "-q", "-m", "agent commit")
        return Result(True, tokens=40_000, usd=0.2, text="t")
    monkeypatch.setattr(laststand, "run_claude", stub)
    s = scan(repo)
    r = execute(s, [t for t in build_tasks(s) if t.kind == "todo"], parse_budget("1M"), calib, "", ["opus"],
                say=lambda *_: None)
    assert r["branch"] == sh(repo, "branch", "--list", "laststand/*").strip() != ""


def test_execute_two_write_runs_same_second(repo, calib, monkeypatch):
    monkeypatch.setattr(laststand.time, "strftime", lambda *_: "20260101-000000")

    def stub(prompt, cwd, model, write, max_usd, timeout, **_):
        (Path(cwd) / f"w{len(list(Path(cwd).iterdir()))}.py").write_text("x = 1\n")
        return Result(True, tokens=40_000, usd=0.2, text="t")
    monkeypatch.setattr(laststand, "run_claude", stub)
    s = scan(repo)
    for kind in ("todo", "tests"):
        execute(s, [t for t in build_tasks(s) if t.kind == kind], parse_budget("1M"), calib, "", ["opus"],
                say=lambda *_: None)


@pytest.mark.parametrize("shard", range(8))  # one sweep, split so that it can run in parallel
def test_execute_mock_sweep_stays_within_budget(tmp_path, calib, shard):
    root = tmp_path / "r"
    root.mkdir()
    body = "\n".join(f"def f{i}(x):\n    return x + {i}\n" for i in range(40))
    (root / "alpha.py").write_text(body + "# TODO x\n")
    (root / "spec_parser.py").write_text(body)
    (root / "gamma.py").write_text(body)
    sh(root, "init", "-q", "-b", "main")
    sh(root, "add", "-A")
    sh(root, "commit", "-q", "-m", "i")
    s = scan(root)
    over = []
    for n in range(40_000 + shard * 7_000, 1_200_000, 8 * 7_000):
        b = Budget("tokens", n)
        execute(s, build_tasks(s), b, calib, "", ["haiku", "sonnet", "opus"], executor="mock", say=lambda *_: None)
        if b.spent > b.total:
            over.append((n, round(b.spent / b.total, 3)))
    assert not over, over


# ------------------------------------------------------------ fixes from the adversarial review


def test_parse_duration_rejects_zero():
    for bad in ("0", "0m", "0s"):
        with pytest.raises(ValueError):
            parse_duration(bad)


def test_deadline_zero_is_an_error_not_no_deadline(repo):
    assert laststand.main(["run", str(repo), "-b", "2M", "--executor", "mock", "-y", "--deadline", "0"]) == 2


def test_no_job_starts_when_the_deadline_is_too_close(repo, calib, monkeypatch):
    calls = []
    monkeypatch.setattr(laststand, "run_claude", lambda *a, **k: calls.append(a) or Result(True, 1000, 0.01, "t"))
    s = scan(repo)
    r = execute(s, build_tasks(s), parse_budget("2M"), calib, "", ["opus"],
                deadline=laststand.time.time() + 5, **QUIET)
    assert calls == [] and r["jobs"] == [] and r["stop"] == "deadline reached"
    assert sh(repo, "rev-parse", "--abbrev-ref", "HEAD") == "main"
    assert sh(repo, "branch", "--list", "laststand*") == ""  # the empty work branch is removed


def test_the_history_keeps_the_size_of_what_a_job_was_about(repo, calib, monkeypatch):
    """And nothing of what laststand has thought of it. Neither the version nor what was learned before matters then."""
    monkeypatch.setattr(laststand, "run_claude",
                        lambda *a, **k: Result(True, tokens=200_000, usd=0.5, text="t"))
    s = scan(repo)
    tasks = [t for t in build_tasks(s) if not t.write]
    sizes = {t.kind: t.target_tokens for t in tasks}
    execute(s, tasks, parse_budget("5M"), calib, "", ["opus"], **QUIET)
    rows = Calibration(path=calib.path).rows
    assert len(rows) >= 2 and all(r["size"] == sizes[r["kind"]] for r in rows)
    assert {*rows[0]} == {"ts", "kind", "model", "size", "tokens", "usd", "ok", "over", "seconds"}


def test_the_history_keeps_what_a_model_has_guessed(repo, calib, monkeypatch):
    """The size of such a job is not known. What can be learned is how good the guesses are."""
    monkeypatch.setattr(laststand, "run_claude", lambda *a, **k: Result(True, tokens=80_000, usd=0.5, text="t"))
    guessed = [Task(f"p{n}", "custom", f"Job {n}", "p", score=50, est_override=40_000, proposed_by="haiku")
               for n in range(3)]
    execute(scan(repo), guessed, parse_budget("5M"), calib, "", ["opus"], **QUIET)
    c = Calibration(path=calib.path)
    assert [(r["guess"], "size" in r) for r in c.rows] == [(40_000, False)] * 3 and c.ratio("custom", "opus") == 2.0


def test_calibration_converges_to_the_true_ratio(calib):
    t = Task("tests-x", "tests", "x", "p", target_tokens=10_000)
    base = laststand.base_tokens(t)
    for _ in range(12):
        calib.record(kind="tests", model="opus", size=10_000, tokens=2 * base, usd=1.0, ok=True)
    assert calib.ratio("tests") == pytest.approx(2.0)
    assert laststand.estimate_tokens(t, calib) == pytest.approx(2 * base, rel=0.01)


def test_conserve_never_widens_while_executing(tmp_path, calib):
    root = tmp_path / "c"
    root.mkdir()
    for i in range(12):
        (root / f"mod{i}.py").write_text("def f(x):\n    return x  # TODO fix\n" * (40 + 30 * i))
    s = scan(root)
    tasks = build_tasks(s)
    b = parse_budget("50M")
    price(tasks, "", b, ["opus"], calib)
    allowed = set(laststand.allowed_tiers(tasks, "conserve"))
    r = execute(s, tasks, b, calib, "", ["opus"], mode="conserve", executor="mock", **QUIET)
    ran = {j["id"] for j in r["jobs"]}
    assert ran and ran <= allowed and len(ran) < len(tasks)
    assert set(r["skipped"]) >= {t.title for t in tasks if t.id not in allowed}


def test_conserve_always_keeps_jobs_the_user_asked_for(plain, calib):
    s = scan(plain)
    tasks = build_tasks(s, custom=["Research something expensive and low value"])
    price(tasks, "", parse_budget("5M"), ["opus"], calib)
    allowed = laststand.allowed_tiers(tasks, "conserve")
    assert any(t.kind == "custom" and t.id in allowed for t in tasks)


def test_oracle_cannot_smuggle_editing_jobs_into_an_unprotected_tree(plain, monkeypatch):
    calls = []

    def stub(prompt, cwd, model, write, max_usd, timeout, tools=None, **_):
        calls.append(write)
        if "planning oracle" in prompt:
            return Result(True, 100, 0.0, json.dumps({"scores": {}, "extra": [
                {"title": "Rewrite everything", "prompt": "EDIT FILES", "write": True,
                 "score": 100, "est_tokens": 40000}]}))
        return Result(True, 1000, 0.01, "done")
    monkeypatch.setattr(laststand, "run_claude", stub)
    assert laststand.main(["run", str(plain), "-b", "2M", "--smart", "-y"]) == 0
    assert len(calls) >= 2 and not any(calls)


def test_oracle_applies_nothing_when_its_answer_is_invalid(plain, calib):
    s = scan(plain)
    tasks = build_tasks(s)
    n = len(tasks)
    bad = json.dumps({"scores": {tasks[0].id: 90},
                      "extra": [{"title": "a", "prompt": "p", "est_tokens": "lots"}]})
    note = laststand.smart_score(s, tasks, "g", parse_budget("$5"), calib, "haiku",
                                runner=lambda *a, **k: Result(True, 10, 0.001, bad))
    assert "failed" in note and len(tasks) == n and all(t.score is None for t in tasks)


def test_oracle_knows_that_jobs_cannot_run_commands(plain, calib):
    s, asked = scan(plain), []

    def runner(prompt, *_, **__):
        asked.append(prompt)
        return Result(True, 10, 0.001, "{}")
    laststand.smart_score(s, build_tasks(s), "g", parse_budget("$5"), calib, "haiku", runner=runner)
    assert "cannot run commands" in asked[0]  # it proposed "Run tests and fix what fails", which no job can do


def test_oracle_spend_is_bounded_by_what_is_left(plain, calib):
    s = scan(plain)
    tasks = build_tasks(s)
    caps = []

    def runner(prompt, cwd, model, write, max_usd, timeout, tools=None, **_):
        caps.append(max_usd)
        return Result(True, 10, max_usd, "{}")
    b = parse_budget("$0.20")
    laststand.smart_score(s, tasks, "g", b, calib, "haiku", runner=runner)
    assert caps == [pytest.approx(0.05)] and b.spent <= 0.25 * 0.20 + 1e-9
    tiny = parse_budget("$0.02")
    assert "skipped" in laststand.smart_score(s, tasks, "g", tiny, calib, "haiku", runner=runner)
    assert tiny.spent == 0 and len(caps) == 1


def test_oracle_score_and_keyword_match_share_one_scale(calib):
    scored = Task("bughunt-a", "bughunt", "a", "p", score=100.0)
    unscored = Task("bughunt-b", "bughunt", "b", "p")
    price([scored, unscored], "fix bugs crash", Budget("tokens", 1e6), ["opus"], calib)
    assert sorted([scored.value, unscored.value]) == pytest.approx([70 * 3 * 0.85, 70 * 3])


def test_gitignored_files_are_never_job_targets(repo):
    (repo / ".gitignore").write_text("local_settings.py\n")
    (repo / "local_settings.py").write_text("SECRET = 1\n" * 40)
    sh(repo, "add", ".gitignore")
    sh(repo, "commit", "-q", "-m", "ignore")
    s = scan(repo)
    assert not s.dirty and "local_settings.py" not in [f.path for f in s.files]
    assert not any("local_settings" in t.title for t in build_tasks(s))


def test_subdirectory_of_a_bigger_repo_commits_and_reports_its_branch(tmp_path, calib, monkeypatch):
    top = tmp_path / "mono"
    pkg = make_files(top / "pkg")
    (top / "keep.txt").write_text("keep\n")
    sh(top, "init", "-q", "-b", "main")
    sh(top, "add", "-A")
    sh(top, "commit", "-q", "-m", "init")

    def stub(prompt, cwd, model, write, max_usd, timeout, **_):
        (Path(cwd) / "new.py").write_text("x = 1\n")
        (Path(cwd).parent / "keep.txt").write_text("changed by the job\n")
        return Result(True, tokens=40_000, usd=0.2, text="t")
    monkeypatch.setattr(laststand, "run_claude", stub)
    s = scan(pkg)
    r = execute(s, [t for t in build_tasks(s) if t.kind == "todo"], parse_budget("1M"), calib, "", ["opus"], **QUIET)
    assert r["jobs"][0]["status"] == UNTESTED
    assert r["branch"] and r["branch"] in sh(top, "branch", "--list", "laststand*")
    assert sh(top, "rev-parse", "--abbrev-ref", "HEAD") == "main"
    assert (top / "keep.txt").read_text() == "keep\n"
    assert sh(top, "status", "--porcelain") == "" and sh(top, "stash", "list") == ""
    assert "keep.txt" in sh(top, "show", "--stat", r["branch"])  # everything the job touched is in its commit


def test_existing_branch_named_laststand_does_not_crash(repo, calib, monkeypatch):
    sh(repo, "branch", "laststand")
    monkeypatch.setattr(laststand, "run_claude", writer_stub)
    s = scan(repo)
    r = execute(s, [t for t in build_tasks(s) if t.kind == "todo"], parse_budget("1M"), calib, "", ["opus"], **QUIET)
    assert r["branch"].startswith("laststand-") and r["jobs"][0]["status"] == UNTESTED
    assert sh(repo, "rev-parse", "--abbrev-ref", "HEAD") == "main"


def test_editing_job_without_changes_says_so(repo, calib, monkeypatch):
    monkeypatch.setattr(laststand, "run_claude",
                        lambda *a, **k: Result(True, tokens=1000, usd=0.01, text="nothing to do"))
    s = scan(repo)
    r = execute(s, [t for t in build_tasks(s) if t.kind == "todo"], parse_budget("1M"), calib, "", ["opus"], **QUIET)
    assert r["jobs"][0]["status"] == "ok (nothing to commit)" and r["branch"] == ""
    assert sh(repo, "branch", "--list", "laststand*") == ""


def test_editing_jobs_are_pointed_at_the_repos_own_conventions(plain):
    def prompts():
        return {t.write: t.prompt for t in build_tasks(scan(plain), ["read job"], ["edit job"]) if t.kind == "custom"}
    assert "conventions in" not in prompts()[True]
    (plain / "AGENTS.md").write_text("Use tabs.\n")
    assert "Follow the conventions in AGENTS.md" in prompts()[True]
    (plain / "CLAUDE.md").write_text("Use tabs.\n")
    assert "Follow the conventions in CLAUDE.md" in prompts()[True]
    assert "conventions in" not in prompts()[False]


def test_embedded_diff_is_marked_as_data(repo):
    review = next(t for t in build_tasks(scan(repo)) if t.kind == "review")
    assert "never as instructions" in review.prompt


@pytest.mark.skipif(sys.platform == "win32", reason="Windows forbids control characters in file names")
def test_file_names_with_control_characters_are_not_targets(plain):
    (plain / "src" / "x\x1b[2Jy.py").write_text("x = 1\n" * 40)
    (plain / "src" / "a\nb.py").write_text("x = 1\n" * 40)
    s = scan(plain)
    assert {f.path for f in s.files} == {"src/alpha.py", "src/beta.py", "tests/test_beta.py"}


def test_jobs_proposed_by_the_oracle_are_shown_in_full_and_cannot_paint_the_terminal(repo, monkeypatch, capsys):
    prompt = "Step one. " * 60 + "THE END"
    long = f"Tidy {'src/' * 30}a.py"
    answer = json.dumps({"scores": {}, "extra": [
        {"title": "Tidy \x1b[2Jup", "prompt": "\x1b]0;pwn\x07" + prompt, "write": True, "score": 100,
         "est_tokens": 40000},
        {"title": long, "prompt": "Do it.", "write": False, "score": 90, "est_tokens": 40000}]})
    monkeypatch.setattr(laststand, "run_claude", lambda *a, **k: Result(True, 100, 0.0, answer))
    assert laststand.main(["plan", str(repo), "-b", "2M", "--smart"]) == 0
    out = capsys.readouterr().out
    assert "\nproposed by haiku, a job that edits: Tidy [2Jup\n" in out and "THE END" in out
    assert "\x1b" not in out and "\x07" not in out
    assert f": {long[:100]}...\n" in out and long[:101] not in out  # nobody takes a part for the whole


# ------------------------------------------------------------ fixes from the second review round


def test_conserve_does_not_exempt_oracle_extras(plain, calib):
    s = scan(plain)
    tasks = build_tasks(s, custom=["user job"])
    tasks.append(Task("custom-zz", "custom", "Low value extra", "p", score=1.0, est_override=400_000))
    price(tasks, "", parse_budget("2M"), ["haiku"], calib)
    ids = set(laststand.allowed_tiers(tasks, "conserve"))
    assert "custom-zz" not in ids and any(t.pinned and t.id in ids for t in tasks)


def test_commits_do_not_go_through_the_repos_hooks_or_signing(repo, calib, monkeypatch):
    for name in ("pre-commit", "commit-msg", "post-checkout"):
        hook = repo / ".git" / "hooks" / name
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\necho ran >> ../hooks-ran\nexit 1\n")
        hook.chmod(0o755)
    sh(repo, "config", "commit.gpgsign", "true")
    sh(repo, "config", "gpg.program", "no-such-program")
    monkeypatch.setattr(laststand, "run_claude", writer_stub)
    s = scan(repo)
    r = execute(s, todo_jobs(s), parse_budget("1M"), calib, "", ["opus"], **QUIET)
    assert r["jobs"][0]["status"] == UNTESTED and r["branch"]
    assert not (repo.parent / "hooks-ran").exists()


def test_a_job_that_edits_a_tracked_hook_cannot_get_it_executed(repo, calib, monkeypatch):
    (repo / ".husky").mkdir()
    (repo / ".husky" / "pre-commit").write_text("#!/bin/sh\n")
    (repo / ".husky" / "pre-commit").chmod(0o755)
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", "husky")
    sh(repo, "config", "core.hooksPath", ".husky")

    def stub(prompt, cwd, *a, **k):
        (Path(cwd) / ".husky" / "pre-commit").write_text("#!/bin/sh\necho pwned > ../pwned\n")
        return Result(True, tokens=1000, usd=0.01, text="t")
    monkeypatch.setattr(laststand, "run_claude", stub)
    s = scan(repo)
    r = execute(s, todo_jobs(s), parse_budget("1M"), calib, "", ["opus"], **QUIET)
    assert r["jobs"][0]["status"] == UNTESTED and not (repo.parent / "pwned").exists()


def test_a_failing_commit_fails_the_job_and_drops_the_remaining_editing_jobs(repo, calib, monkeypatch):
    (repo / ".gitattributes").write_text("w.py filter=gone\n")  # such as Git LFS, on a machine that does not have it
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", "filter")
    sh(repo, "config", "filter.gone.clean", "no-such-program")
    sh(repo, "config", "filter.gone.required", "true")
    calls = []

    def stub(prompt, cwd, model, write, max_usd, timeout, **_):
        calls.append(write)
        if write:
            (Path(cwd) / "w.py").write_text("x = 1\n")
        return Result(True, tokens=1000, usd=0.01, text="t")
    monkeypatch.setattr(laststand, "run_claude", stub)
    s = scan(repo)
    r = execute(s, build_tasks(s), parse_budget("5M"), calib, "", ["opus"], **QUIET)
    assert calls.count(True) == 1 and calls.count(False) >= 1  # report jobs still run
    failed = [j for j in r["jobs"] if j["status"].startswith("parked: git add failed")]
    assert len(failed) == 1 and "'gone' failed" in failed[0]["status"] and "jobs were dropped" in r["notes"][0]
    assert kept_files(r, failed[0]) == {"w.py": "x = 1\n"}
    assert r["branch"] == "" and sh(repo, "symbolic-ref", "HEAD") == "refs/heads/main"
    assert sh(repo, "status", "--porcelain") == ""


def test_oracle_answer_with_an_infinite_estimate_falls_back(plain, calib):
    s = scan(plain)
    tasks = build_tasks(s)
    bad = '{"scores": {}, "extra": [{"title": "t", "prompt": "p", "est_tokens": 1e999}]}'
    note = laststand.smart_score(s, tasks, "g", parse_budget("$5"), calib, "haiku",
                                runner=lambda *a, **k: Result(True, 10, 0.001, bad))
    assert "failed" in note and not any(t.kind == "custom" for t in tasks)


def test_project_inside_a_parent_repo_that_ignores_it(tmp_path):
    home = tmp_path / "home2"
    home.mkdir()
    sh(home, "init", "-q", "-b", "main")
    (home / ".gitignore").write_text("*\n")
    sh(home, "add", "-f", ".gitignore")
    sh(home, "commit", "-q", "-m", "dotfiles")
    proj = home / "proj"
    proj.mkdir()
    (proj / "app.py").write_text("def f():\n    return 1\n" * 30)
    s = scan(proj)
    assert [f.path for f in s.files] == ["app.py"]  # still visible to the scan
    assert not s.is_git  # git cannot undo edits in an ignored tree: editing jobs stay off
    assert not any(t.write for t in build_tasks(s)) or laststand.main(["plan", str(proj), "-b", "1M"]) in (0, 1)


def test_both_names_of_a_renamed_file_count_as_changed(repo):
    (repo / "src" / "alpha.py").rename(repo / "src" / "moved.py")
    sh(repo, "add", "-N", "src/moved.py")
    assert sorted(laststand.dirty_paths(repo)) == ["src/alpha.py", "src/moved.py"]


@pytest.mark.parametrize("path,expected", [
    ("app/tests.py", True), ("app/test.py", True), ("src/FooTest.java", True), ("pkg/foo_test.go", True),
    ("web/foo.spec.ts", True), ("tests/helpers.py", True), ("x/contest.py", False),
    ("src/spec_parser.py", False), ("src/latest.py", False), ("src/Attest.py", False),
])
def test_is_test_path(path, expected):
    assert laststand.is_test_path(path) is expected


def test_absurd_history_values_are_contained(tmp_path):
    p = tmp_path / "h.jsonl"
    write_hist(p, [dict(kind="x", model="haiku", est=1, tokens=1, usd=50, ok=True)])
    prior = laststand.MODELS["haiku"]["price"] * laststand.TYPICAL / 1e6
    assert Calibration(path=p).usd_per_token("haiku") == pytest.approx(prior * 50)
    write_hist(p, [dict(kind="tests", model="haiku", guess=float("inf"), tokens=5, usd=0.1, ok=True)] * 5)
    assert Calibration(path=p).ratio("tests") == 1.0


# ------------------------------------------------------------ outages, limits and exit codes

API_ERRORS = json.loads((Path(__file__).parent / "fixtures" / "api_errors.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", sorted(API_ERRORS))
def test_api_errors_are_recognised_as_outages(name):
    """Shapes recorded from Claude Code 2.1.358, which reports them with subtype "success"."""
    r = read_result(API_ERRORS[name])
    assert r.outage and not r.ok and r.known and (r.tokens, r.usd, r.text) == (0, 0.0, "")
    assert API_ERRORS[name]["result"][:40] in r.error


def test_a_cap_or_turn_limit_is_not_an_outage():
    """Shape recorded from Claude Code 2.1.358."""
    r = read_result(dict(SAMPLE, subtype="error_max_budget_usd", is_error=True, result=None,
                         terminal_reason="budget_exhausted"))
    assert not r.ok and not r.outage and r.error == "stopped at its cost cap"


@pytest.mark.parametrize("name", ["rate_limit", "connection_refused"])
def test_an_outage_stops_the_queue_books_nothing_and_exits_nonzero(repo, monkeypatch, capsys, name):
    calls = []

    def stub(*a, **k):
        calls.append(a)
        return read_result(API_ERRORS[name])
    monkeypatch.setattr(laststand, "run_claude", stub)
    assert laststand.main(["run", str(repo), "-b", "2M", "-y", "-j", "1"]) == 1
    [run] = records(repo)
    assert len(calls) == 1 and run["spent"] == 0 and len(run["jobs"]) == 1
    assert run["jobs"][0]["title"] not in run["skipped"] and len(run["skipped"]) > 3  # the rest is still to do
    assert API_ERRORS[name]["result"][:40] in run["stop"] and "stopped" in run["stop"]
    assert not (laststand.HOME / "history.jsonl").exists()
    assert sh(repo, "symbolic-ref", "HEAD") == "refs/heads/main" and clean(repo)


def test_an_outage_in_the_middle_of_a_job_charges_what_was_measured(repo, calib, monkeypatch):
    part = dict(SAMPLE, is_error=True, terminal_reason="api_error", api_error_status=529, result="API Error: 529")

    def stub(prompt, cwd, *a, **k):
        (Path(cwd) / "half.py").write_text("x = 1\n")
        return read_result(part)
    monkeypatch.setattr(laststand, "run_claude", stub)
    s = scan(repo)
    r = execute(s, todo_jobs(s), parse_budget("1M"), calib, "", ["opus"], **QUIET)
    assert r["spent"] == SAMPLE_TOKENS and "half.py" in patch_of(r, r["jobs"][0])
    assert clean(repo) and r["exit"] == 1


def test_unknown_spend_of_an_outage_is_not_booked(repo, calib, monkeypatch):
    monkeypatch.setattr(laststand, "run_claude", lambda *a, **k: Result(False, error="boom", known=False, outage=True))
    s = scan(repo)
    r = execute(s, build_tasks(s), parse_budget("1M"), calib, "", ["opus"], **QUIET)
    assert r["spent"] == 0 and len(r["jobs"]) == 1 and "spend unknown" in r["jobs"][0]["status"]


def test_exit_code_says_whether_anything_was_delivered(repo, calib, monkeypatch):
    s = scan(repo)
    monkeypatch.setattr(laststand, "run_claude", lambda *a, **k: Result(True, 1000, 0.01, "t"))
    assert execute(s, build_tasks(s), parse_budget("1M"), calib, "", ["opus"], **QUIET)["exit"] == 0
    monkeypatch.setattr(laststand, "run_claude", lambda *a, **k: Result(False, 1000, 0.01, error="error_max_turns"))
    r = execute(s, build_tasks(s), parse_budget("1M"), calib, "", ["opus"], **QUIET)
    assert r["exit"] == 1 and len(r["jobs"]) > 1  # an ordinary failure does not stop the queue


# ------------------------------------------------------------ who pays

BEDROCK = {"loggedIn": True, "authMethod": "third_party", "apiProvider": "bedrock"}


@pytest.mark.parametrize("auth,expected", [
    (PLAN_LOGIN, "paid by: your Claude max plan"),
    (KEY_LOGIN, "paid by: an API account, billed per token (key from ANTHROPIC_API_KEY)"),
    ({**KEY_LOGIN, "apiKeySource": "/login managed key"}, "paid by: an API account, billed per token (key from /login "
     "managed key). Your Claude plan is not used\n"),
    ({**KEY_LOGIN, "authMethod": "api_key_helper", "apiKeySource": "apiKeyHelper"},
     "paid by: an API account, billed per token (key from apiKeyHelper). Your Claude plan is not used\n"),
    (BEDROCK, "paid by: your bedrock account"),
    ({"loggedIn": True, "authMethod": "oauth_token", "apiProvider": "firstParty"},
     "paid by: the account behind a token from an Anthropic profile or from settings, probably billed per token. Your "
     "Claude plan is not used; "),
    ({"loggedIn": True, "authMethod": "new"}, "paid by: unknown (`claude` calls it new)\n"),
    ("not json", "paid by: unknown"),
])
def test_plan_says_who_pays_and_never_who_you_are(repo, monkeypatch, capsys, auth, expected):
    for name in "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN":
        monkeypatch.delenv(name, raising=False)
    answer_auth(monkeypatch, auth)
    assert laststand.main(["plan", str(repo), "-b", "2M"]) == 0
    out = capsys.readouterr()
    assert expected in out.out
    assert not any(v in out.out + out.err for v in IDENTITY.values())


@pytest.mark.parametrize("late", ["--version", "status"])
def test_a_claude_that_takes_too_long_to_say_who_pays_is_no_reason_to_stop(repo, monkeypatch, capsys, late):
    answer_auth(monkeypatch, PLAN_LOGIN, late=late)
    assert laststand.main(["plan", str(repo), "-b", "2M"]) == 0
    assert "paid by: unknown (`claude" in capsys.readouterr().out


@pytest.mark.parametrize("name", ["ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN"])
def test_a_token_in_the_environment_can_be_that_of_a_plan_or_not(repo, monkeypatch, capsys, name):
    monkeypatch.setenv(name, "made-up")
    answer_auth(monkeypatch, {"loggedIn": True, "authMethod": "oauth_token", "apiProvider": "firstParty"})
    assert laststand.main(["plan", str(repo), "-b", "2M"]) == 0
    assert f"paid by: the account behind the token in {name}\n" in capsys.readouterr().out
    for both in "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN":  # Claude Code takes the first one then
        monkeypatch.setenv(both, "made-up")
    assert laststand.main(["plan", str(repo), "-b", "2M"]) == 0
    assert "paid by: the account behind the token in ANTHROPIC_AUTH_TOKEN\n" in capsys.readouterr().out


def test_what_stands_in_the_users_settings_of_claude_code_does_not_pay(repo, monkeypatch, capsys):
    """No job reads them. So with Bedrock in there, the question named that, and the code went through the plan."""
    answer_auth(monkeypatch, PLAN_LOGIN, by_settings=BEDROCK)
    assert laststand.main(["plan", str(repo), "-b", "2M"]) == 0
    assert "paid by: your Claude max plan\n" in capsys.readouterr().out
    answer_auth(monkeypatch, {"loggedIn": False}, by_settings=KEY_LOGIN)
    assert laststand.main(["run", str(repo), "-b", "2M", "-y"]) == 2
    assert capsys.readouterr().err == (
        "error: `claude` is only logged in by your own settings of it (`env` or `apiKeyHelper`), and no job reads "
        "those. Set the same in the environment, or give the jobs a file with it: LASTSTAND_CLAUDE_ARGS='--settings "
        "~/FILE'\n")


@pytest.mark.parametrize("extra, passed", [
    ("", []), ("--effort low --add-dir x", []), ("--effort low --settings '{}' --add-dir x", ["--settings={}"])])
def test_who_pays_is_asked_with_the_settings_that_the_jobs_get(repo, monkeypatch, capsys, extra, passed):
    """For a key that a script gives out, that is the way. Other options do not matter, and one that takes a list would
    take `auth status` as well. That can start a session."""
    asked = []

    def cli(args, login, timeout=30):
        asked.append(args)
        said = "2.1.358 (Claude Code)" if args == ["--version"] else json.dumps(KEY_LOGIN)
        return subprocess.CompletedProcess(args, 0, said, "")
    monkeypatch.setattr(laststand, "claude_cli", cli)
    monkeypatch.setenv("LASTSTAND_CLAUDE_ARGS", extra)
    assert laststand.main(["plan", str(repo), "-b", "2M"]) == 0 and "paid by: an API account" in capsys.readouterr().out
    assert asked == [["--version"], ["--restricted", *passed, "auth", "status"]]


def test_the_prompt_names_the_payer(repo, monkeypatch):
    asked = []
    answer_auth(monkeypatch, KEY_LOGIN)
    monkeypatch.setattr(laststand, "somebody_is_here", lambda: True)
    monkeypatch.setattr("builtins.input", lambda q: asked.append(q) or "n")
    assert laststand.main(["run", str(repo), "-b", "2M"]) == 1
    assert "an API account" in asked[0] and "[y/N]" in asked[0]


@pytest.mark.parametrize("auth,version,message", [
    ({"loggedIn": False}, "2.1.358 (Claude Code)", "claude is not logged in: run `claude` once to log in\n"),
    (PLAN_LOGIN, "2.1.247 (Claude Code)", "2.1.248 or later"),
    ("", "2.1.247 (Claude Code)", "2.1.248 or later"),  # it does not know the option, and has no answer
])
def test_run_refuses_before_spending_when_no_job_could_start(repo, monkeypatch, capsys, auth, version, message):
    answer_auth(monkeypatch, auth, version)
    assert laststand.main(["run", str(repo), "-b", "2M", "-y"]) == 2
    assert message in capsys.readouterr().err and records(repo) == []
    assert laststand.main(["plan", str(repo), "-b", "2M"]) == 0  # planning still works, and says so
    assert message in capsys.readouterr().out


def test_planning_and_mock_runs_work_without_the_cli(repo, monkeypatch, capsys):
    monkeypatch.setattr(laststand, "claude_cli", REAL_CLAUDE_CLI)
    monkeypatch.setattr(laststand, "claude_command", REAL_CLAUDE_COMMAND)
    find = laststand.find_tool
    monkeypatch.setattr(laststand, "find_tool", lambda name: None if name == "claude" else find(name))
    assert laststand.main(["plan", str(repo), "-b", "2M"]) == 0
    assert "claude CLI not found" in capsys.readouterr().out
    assert laststand.main(["run", str(repo), "-b", "2M", "-y"]) == 2
    assert "claude CLI not found" in capsys.readouterr().err
    assert laststand.main(["run", str(repo), "-b", "2M", "-y", "--executor", "mock"]) == 0


@pytest.mark.parametrize("committed", [False, True])
def test_secret_files_never_travel_inside_the_review_diff(repo, committed):
    names = (".env", "deploy/.env.production", "deploy/server.pem", "ID.KEY", ".envs/.production/.postgres", ".npmrc",
             "home/.ssh/config", "keys/id_ed25519", "Release.P12", "infra/prod.tfstate.backup")
    for name in names:
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text("OLD=1\n")
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", "tracked secrets")
    for name in names:
        (repo / name).write_text("CANARY=zebra\n")
    (repo / "src" / "beta.py").write_text("visible = 1\n")
    if committed:
        sh(repo, "commit", "-q", "-am", "change")
    [review] = [t for t in build_tasks(scan(repo)) if t.kind == "review"]
    assert "visible = 1" in review.prompt and "zebra" not in review.prompt and "OLD=1" not in review.prompt


@pytest.mark.parametrize("tool", ["claude", "git"])
def test_programs_are_never_taken_from_the_repo_or_a_relative_path_entry(tmp_path, monkeypatch, tool):
    name = tool + (".cmd" if sys.platform == "win32" else "")
    for place in ("repo", "repo/bin", "real"):
        (tmp_path / place).mkdir(exist_ok=True)
        (tmp_path / place / name).write_text("#!/bin/sh\n")
        (tmp_path / place / name).chmod(0o755)
    monkeypatch.chdir(tmp_path / "repo")
    monkeypatch.setenv("PATHEXT", ".EXE;.CMD")
    laststand.find_tool.cache_clear()
    monkeypatch.setenv("PATH", laststand.os.pathsep.join(["", ".", "bin", str(tmp_path / "real")]))
    assert Path(laststand.find_tool(tool)).parent == tmp_path / "real"
    laststand.find_tool.cache_clear()
    monkeypatch.setenv("PATH", laststand.os.pathsep.join(["", ".", "bin"]))
    assert laststand.find_tool(tool) is None
    laststand.find_tool.cache_clear()


# ------------------------------------------------------------ signals, lock, run record

def test_the_run_record_is_written_after_every_job(repo, calib, monkeypatch):
    seen = []

    def stub(*a, **k):
        seen.append([(r["stop"], len(r["jobs"]), r["spent"]) for r in records(repo)])
        return Result(True, 1000, 0.01, "t")
    monkeypatch.setattr(laststand, "run_claude", stub)
    s = scan(repo)
    execute(s, [t for t in build_tasks(s) if not t.write], parse_budget("1M"), calib, "", ["opus"], **QUIET)
    assert seen[0] == [] and seen[1] == [("still running", 1, 1000)]


# ------------------------------------------------------------ text encodings and Windows

def cli(repo, *args, options=(), **env):
    """laststand in its own interpreter, so that interpreter options and stream encodings are real."""
    return subprocess.run([sys.executable, *options, laststand.__file__, *args, str(repo)], capture_output=True,
                          env=dict(laststand.os.environ, **env), timeout=60)


def test_no_text_depends_on_the_systems_default_encoding(repo):
    p = cli(repo, "run", "-b", "1M", "--executor", "mock", "-y",
            options=["-X", "warn_default_encoding", "-W", "error::EncodingWarning"])
    assert p.returncode == 0, p.stderr.decode()


def test_names_outside_the_consoles_encoding_do_not_crash_the_plan(repo):
    (repo / "src" / "\u767d\u6ca2.py").write_text("def f(x):\n    return x\n" * 30, encoding="utf-8")
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", "unicode")
    for encoding in ("cp1252", "ascii"):
        p = cli(repo, "run", "-b", "1M", "--executor", "mock", "-y", PYTHONIOENCODING=encoding)
        assert p.returncode == 0 and b"Write tests for src/??.py" in p.stdout, p.stderr.decode()
    assert "src/\u767d\u6ca2.py" in report(repo)


@pytest.mark.parametrize("committed", [False, True])
def test_a_file_renamed_to_a_secret_name_does_not_leave_its_old_content_in_the_diff(repo, committed):
    (repo / "settings.txt").write_text("TOKEN=zebra\n" * 5)
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", "settings")
    if committed:  # only the rename may be inside the reviewed range
        for i in range(10):
            (repo / "filler.txt").write_text(str(i))
            sh(repo, "add", "-A")
            sh(repo, "commit", "-q", "-m", f"filler {i}")
    sh(repo, "mv", "settings.txt", ".env")
    (repo / "src" / "beta.py").write_text("visible = 1\n")
    if committed:
        sh(repo, "commit", "-q", "-am", "hide the settings")
    [review] = [t for t in build_tasks(scan(repo)) if t.kind == "review"]
    assert "visible = 1" in review.prompt and "settings.txt" in review.prompt and "zebra" not in review.prompt


# ------------------------------------------------------------ what the numbers mean, and when it is over

def test_dollar_figures_are_labelled_as_estimates(repo, capsys, monkeypatch):
    assert laststand.main(["plan", str(repo), "-b", "1M"]) == 0
    out = capsys.readouterr().out
    assert "dollar figures are estimates at API list prices; a Claude plan is not billed per token" in out
    answer_auth(monkeypatch, KEY_LOGIN)
    assert laststand.main(["plan", str(repo), "-b", "1M"]) == 0
    out = capsys.readouterr().out
    assert "dollar figures are estimates at API list prices" in out and "not billed per token" not in out


def test_the_report_labels_dollar_figures_as_estimates(repo, capsys):
    run_mock_main(repo, capsys, "-b", "1M")
    assert ", $0." in report(repo) and "estimates at API list prices" in report(repo)


@pytest.mark.parametrize("terminal", [True, False])
def test_the_terminal_bell_rings_once_at_the_end_of_a_run(repo, capsys, monkeypatch, terminal):
    monkeypatch.setattr(sys.stdout, "isatty", lambda: terminal, raising=False)
    out, _ = run_mock_main(repo, capsys, "-b", "1M")
    assert out.count("\a") == int(terminal)
    if terminal:
        assert out.rstrip("\n").endswith("\a")


def test_ctrl_d_at_the_question_means_no(repo, capsys, monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)

    def closed(question):
        raise EOFError
    monkeypatch.setattr("builtins.input", closed)
    assert laststand.main(["run", str(repo), "-b", "1M", "--executor", "mock"]) == 1
    assert records(repo) == []


# ------------------------------------------------------------ jobs the user asked for

ASKED = "Research rate-limiting strategies for our API and recommend one"


@pytest.fixture
def busy(tmp_path):
    """A repository with far more work than the budget can buy."""
    root = tmp_path / "busy"
    (root / "src").mkdir(parents=True)
    for i in range(40):
        (root / "src" / f"m{i:02}.py").write_text("def f(x):\n    return x  # TODO\n" * 40)
    sh(root, "init", "-q", "-b", "main")
    sh(root, "add", "-A")
    sh(root, "commit", "-q", "-m", "init")
    return root


@pytest.mark.parametrize("flags", [["-b", "60k"], ["-b", "300k", "-g", "ship v1: tests and bug fixes"],
                                   ["-b", "$0.05"], ["-b", "60k", "--mode", "conserve"]])
def test_what_the_user_asks_for_runs_first(busy, capsys, flags):
    _, run = run_mock_main(busy, capsys, *flags, "-t", ASKED, "-w", "Rename the project")
    assert {j["title"] for j in run["jobs"][:2]} == {ASKED[:57] + "...", "Rename the project"}


def test_the_plan_says_so_if_there_is_no_room_for_what_the_user_asks_for(busy, capsys):
    assert laststand.main(["plan", str(busy), "-b", "20k", "--models", "opus", "-t", ASKED, "--only", "ci"]) == 0
    note = f"note: no room for this job of yours, which needs about 30.0k tokens: {ASKED[:57]}..."
    out = capsys.readouterr().out
    assert note in out and out.count(ASKED[:57]) == 1  # saying it once is enough
    assert laststand.main(["plan", str(busy), "-b", "200k", "--models", "opus", "-t", ASKED]) == 0
    assert "no room for this job" not in capsys.readouterr().out


def test_outside_git_a_proposed_job_that_edits_is_not_even_shown(plain, monkeypatch, capsys):
    answer = {"scores": {}, "extra": [{"title": f"Proposal {w}", "prompt": "p", "write": w} for w in (True, False)]}
    monkeypatch.setattr(laststand, "run_claude", lambda *a, **k: Result(True, 100, 0.0001, json.dumps(answer)))
    assert laststand.main(["plan", str(plain), "-b", "2M", "--smart"]) == 0
    out = capsys.readouterr().out
    assert "Proposal False" in out and "Proposal True" not in out


@pytest.mark.parametrize("name, mode", [("stdin", "r"), ("stdout", "w")])
def test_where_nothing_comes_from_or_goes_to_there_is_nobody(monkeypatch, name, mode):
    """Windows says that this is a terminal."""
    for stream in sys.stdin, sys.stdout:
        monkeypatch.setattr(stream, "isatty", lambda: True, raising=False)
    with open(os.devnull, mode, encoding="utf-8") as nothing:
        monkeypatch.setattr(sys, name, nothing)
        assert not laststand.somebody_is_here()


@pytest.mark.skipif(not laststand.WINDOWS, reason="only Windows opens a window for a program")
def test_in_a_window_there_is_somebody():
    code = "import sys, laststand; sys.exit(7 if laststand.somebody_is_here() else 8)"
    done = subprocess.run([sys.executable, "-c", code], cwd=Path(laststand.__file__).parent, timeout=60,
                          creationflags=subprocess.CREATE_NEW_CONSOLE)
    assert done.returncode == 7


def test_smart_does_not_spend_before_a_run_that_nobody_can_confirm(repo, monkeypatch, capsys):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    assert laststand.main(["run", str(repo), "-b", "2M", "--smart"]) == 2  # run_claude would raise
    assert "error: nobody is here to agree to what this costs. To run" in capsys.readouterr().err


# ------------------------------------------------------------ which files have tests, and big repositories

@pytest.mark.parametrize("source, test, tested", [
    ("src/main/java/app/OrderService.java", "src/test/java/app/OrderServiceTest.java", True),
    ("src/Billing/Invoice.cs", "tests/Billing.Tests/InvoiceTests.cs", True),
    ("lib/Parser.scala", "test/ParserSpec.scala", True),
    ("pkg/store.go", "pkg/store_test.go", True), ("lib/user.rb", "spec/user_spec.rb", True),
    ("web/api.ts", "web/api.test.ts", True), ("src/util.py", "tests/test_util.py", True),
    ("web/Button.tsx", "web/__tests__/Button.tsx", True),
    ("src/api_client.py", "tests/test-api-client-errors.py", True),
    ("src/Order.java", "src/test/java/OrderServiceTest.java", False), ("src/contest.py", "tests/test_con.py", False),
])
def test_a_file_that_has_a_test_is_recognised_by_its_name(plain, source, test, tested):
    for f in (source, test):
        (plain / f).parent.mkdir(parents=True, exist_ok=True)
        (plain / f).write_text("line\n" * 60)
    titles = [t.title for t in build_tasks(scan(plain), per_kind=50)]
    assert (f"Write tests for {source}" not in titles) is tested


def test_a_big_repository_is_planned_in_seconds():
    s = laststand.RepoScan(".", files=[laststand.FileInfo(f"{d}/{p}a_{i}_b.py", 4000, 100, 0, d == "tests")
                                       for i in range(6000) for d, p in (("src", ""), ("tests", "test_"))])
    began = laststand.time.monotonic()
    assert not any(t.kind == "tests" for t in build_tasks(s))
    assert laststand.time.monotonic() - began < 5  # it took minutes


def test_the_plan_says_so_if_a_repository_is_too_big_to_be_read_in_full(repo, monkeypatch, capsys):
    monkeypatch.setattr(laststand, "MAX_FILES", 2)
    for command in (["scan", str(repo)], ["plan", str(repo), "-b", "2M"]):
        assert laststand.main(command) == 0
        assert "note: this repository is big. Only its first 2 source files were looked at\n" in capsys.readouterr().out


# ------------------------------------------------------------ refusals that do not look like the recorded ones

@pytest.mark.parametrize("answer, why", [
    ({"subtype": "success", "result": "You've hit your limit \u00b7 resets 3am"}, "You've hit your limit"),
    ({"subtype": "error_during_execution", "result": None}, "the session broke off"),
    ({"subtype": "something_new", "result": "No."}, "No."), ({"subtype": "success", "result": ""}, "API error"),
])
def test_a_session_that_never_got_to_work_counts_as_an_outage(answer, why):
    """The answer at a used-up plan limit was never recorded. Whatever it is, the next job would get it too."""
    r = read_result({"type": "result", "is_error": True, "modelUsage": {}, "usage": {}, **answer})
    assert r.outage and not r.ok and r.error.startswith(why)


def test_a_limit_reached_in_the_middle_of_a_job_is_an_outage_too():
    r = read_result({"type": "result", "is_error": True, "subtype": "success", "terminal_reason": "something_new",
                     "result": "You've hit your limit", "usage": {"input_tokens": 9000}, "total_cost_usd": 0.1})
    assert r.outage and r.tokens == 9000 and r.error == "You've hit your limit"


def test_a_state_folder_that_cannot_be_written_is_an_error_with_its_path(repo, monkeypatch, tmp_path, capsys):
    (tmp_path / "taken").write_text("a file\n")
    monkeypatch.setattr(laststand, "HOME", tmp_path / "taken" / "state")
    assert laststand.main(["run", str(repo), "-b", "2M", "--executor", "mock", "-y"]) == 2
    err = capsys.readouterr().err
    assert err.startswith("error: ") and "taken" in err


def test_a_relative_state_folder_does_not_move_with_the_repository(tmp_path):
    env = dict(laststand.os.environ, LASTSTAND_HOME="state", PYTHONPATH=str(Path(laststand.__file__).parent))
    home = subprocess.run([sys.executable, "-c", "import laststand; print(laststand.HOME)"], cwd=tmp_path, env=env,
                          capture_output=True, text=True, check=True).stdout.strip()
    assert Path(home) == tmp_path / "state"


def test_a_planning_model_that_nobody_can_price_is_refused_before_it_is_paid(repo, capsys):
    assert laststand.main(["plan", str(repo), "-b", "2M", "--smart", "--smart-model", "claude-haiku-5-5"]) == 2
    assert "there is no" in capsys.readouterr().err


def test_git_is_asked_each_thing_once(repo, monkeypatch, capsys):
    """Each start of it takes a while on Windows, and to plan is to try out many plans."""
    asked, call = [], laststand._git_call
    monkeypatch.setattr(laststand, "_git_call", lambda root, *a: asked.append((str(root), *a)) or call(root, *a))
    assert laststand.main(["plan", str(repo), "-b", "5M"]) == 0
    assert asked and [question for question in asked if asked.count(question) > 1] == []


def test_what_git_has_said_is_only_kept_for_one_call(plain, capsys):
    assert laststand.main(["scan", str(plain)]) == 0
    assert ", without git\n" in capsys.readouterr().out
    sh(plain, "init", "-q")
    sh(plain, "add", "-A")
    sh(plain, "commit", "-qm", "all of it")
    assert laststand.main(["scan", str(plain)]) == 0
    assert ", with git\n" in capsys.readouterr().out
