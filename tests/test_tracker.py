import csv

import pytest

from wordle_tracker import share, tracker

# ---------------------------------------------------------------- pure helpers


def test_score_guess_handles_duplicate_letters():
    assert tracker.score_guess("crane", "crane") == "GGGGG"
    assert tracker.score_guess("geese", "those") == "BBBGG"   # extra e's go grey
    assert tracker.score_guess("kebab", "abbey") == "BYGYY"
    assert tracker.score_guess("bobby", "abbey") == "YBGBG"   # only one spare b
    assert tracker.score_guess("SPEED", "abide") == "BBYBY"   # case-insensitive


def test_percentile_band():
    p = {"p5": .5, "p25": .7, "p75": .9, "p95": .97}
    assert tracker.percentile_band(.93, p) == "75-95"
    assert tracker.percentile_band(.40, p) == "0-5"
    assert tracker.percentile_band(.99, p) == "95-100"
    assert tracker.percentile_band(None, p) == ""


@pytest.mark.parametrize("raw, shown", [
    (1, "99"),            # Math.round(99.499999) — a perfect score shows as 99
    (0, "0"),
    (0.5, "50"),
    (0.44733, "45"),      # real NYT values for Wordle 1,999 -> WordleBot showed 45/99
    (0.47264, "47"),      # ...and 47/99
    (None, ""),
    ("—", ""),            # WordleBot's "no score" marker
])
def test_to_score_matches_wordlebot_display(raw, shown):
    assert tracker.to_score(raw) == shown


def test_old_csv_without_source_column(tmp_path):
    path = tmp_path / "old.csv"
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=[c for c in tracker.FIELDNAMES if c != "skill_source"])
        w.writeheader()
        w.writerow({"date": "2026-01-01", "status": "win", "guesses": "crane-quiet",
                    "solution": "quiet", "skill": "77", "luck": "50"})
    row = tracker.load_existing(str(path))["2026-01-01"]
    assert row["skill_source"] == "wordlebot"           # old files only had NYT's numbers
    assert not tracker.needs_computing(row)


# ------------------------------------------------------- end to end (live NYT)

D1, D2, D3, D4, D5 = "2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04", "2026-12-05"


@pytest.fixture
def history(real_puzzle, game):
    s1 = real_puzzle(D1)["solution"]
    games = {
        D1: game("crane", "spilt", "mound", s1),
        D2: game("aaaaa", "bbbbb", "ccccc", "ddddd", "fffff", "ggggg", status="FAIL", hard=True),
        D3: game("crane", "slate", status="IN_PROGRESS"),
        D5: game(status="IN_PROGRESS"),                     # opened, nothing played
    }                                                        # D4: never opened
    n1, n2 = real_puzzle(D1)["days_since_launch"], real_puzzle(D2)["days_since_launch"]
    bot = [
        {"created_at": "2026-12-01T10:00:00Z", "content": {
            "gameNumber": n1, "guesses": f"crane-spilt-mound-{s1}", "mode": "normal",
            "luck": 0.10, "efficiency": 0.50, "luckByRound": [0.1], "efficiencyByRound": [0.5]}},
        {"created_at": "2026-12-01T11:00:00Z", "content": {           # newer entry wins
            "gameNumber": n1, "guesses": f"crane-spilt-mound-{s1}", "mode": "normal",
            "luck": 0.43, "efficiency": 0.93, "luckByRound": [0.06, 0.47, 0.46, 0.75],
            "efficiencyByRound": [0.6, 0.93, 0.86, 1]}},
        {"created_at": "2026-12-02T11:00:00Z", "content": {           # doesn't match the game
            "gameNumber": n2, "guesses": "zzzzz-yyyyy", "mode": "hard",
            "luck": 0.9, "efficiency": 0.9}},
        {"content": {"guesses": ""}},                                 # junk
    ]
    return games, bot


@pytest.mark.network
def test_first_run_then_resume(history, fake_session, run_fetch, real_puzzle, game, today):
    games, bot = history
    today(D5)                                               # D3 is still finishable
    session = fake_session(games, bot)
    rows = run_fetch(session, D1, D5)

    assert set(rows) == {D1, D2, D3}                       # D4 unplayed, D5 empty board
    r1, r2, r3 = rows[D1], rows[D2], rows[D3]

    assert (r1["status"], r1["solved"], r1["tries"], r1["hard_mode"]) == ("win", "True", "4", "False")
    assert r1["pattern"].endswith("-GGGGG") and len(r1["pattern"].split("-")) == 4
    assert (r1["skill"], r1["luck"], r1["skill_source"]) == ("93", "43", "wordlebot")
    assert r1["skill_by_round"] == "60-93-86-99"            # 1.0 shows as 99, like WordleBot
    assert r1["luck_by_round"] == "6-47-46-75"
    assert r1["skill_percentile"].count("-") == 1
    assert 2.5 < float(r1["everyone_avg_tries"]) < 6       # live community stats
    assert 0 < int(r1["everyone_skill"]) <= 99

    assert (r2["status"], r2["solved"], r2["tries"], r2["hard_mode"]) == ("fail", "False", "6", "True")
    assert (r2["skill"], r2["skill_source"]) == ("", "")   # bad bot entry skipped; nonsense
    assert r2["everyone_avg_tries"]                        # guesses can't be computed

    assert (r3["status"], r3["solved"], r3["solution"], r3["tries"]) == ("in_progress", "", "", "2")
    assert r3["everyone_avg_tries"] == ""

    for url, headers in session.calls:                      # cookie never leaves nytimes.com
        if "static01" in url:
            assert "Cookie" not in headers, url

    # Run 2: no bot data, D3 now finished. D1/D2 are settled and must not change.
    games[D3] = game("crane", "slate", real_puzzle(D3)["solution"])
    session2 = fake_session(games, [])
    rows2 = run_fetch(session2, D1, D5)

    assert rows2[D1] == r1 and rows2[D2] == r2
    assert (rows2[D3]["status"], rows2[D3]["tries"], rows2[D3]["skill_source"]) == ("win", "3", "computed")
    assert rows2[D3]["skill"].isdigit()
    assert len(rows2[D3]["luck_by_round"].split("-")) == 3
    fetched = [u.rsplit("/", 1)[-1] for u, _ in session2.calls if "/svc/wordle/v2/" in u]
    assert fetched == [f"{d}.json" for d in (D3, D4, D5)]


@pytest.mark.network
def test_unfinished_game_becomes_fail_once_its_day_is_over(history, fake_session, run_fetch,
                                                           real_puzzle, today):
    games, _ = history
    today(D5)
    assert run_fetch(fake_session(games, []), D1, D5)[D3]["status"] == "in_progress"

    # Two days on, D3 has left the refresh window still unfinished. It's only
    # in the CSV now (this run's window doesn't reach it), answer blank.
    today("2026-12-07")
    session = fake_session(games, [])
    r3 = run_fetch(session, D5, D5)[D3]
    solution = real_puzzle(D3)["solution"]
    assert (r3["status"], r3["solved"], r3["solution"]) == ("fail", "False", solution)
    assert (r3["tries"], r3["guesses"]) == ("2", "crane-slate")   # as played, not 6
    assert r3["everyone_avg_tries"] and r3["skill_source"] == "computed"
    assert len(r3["skill_by_round"].split("-")) == 2
    number = int(real_puzzle(D3)["days_since_launch"])
    assert share.share_text(r3).startswith(f"Wordle {number:,} X/6\n")

    # Settled now: later runs leave it alone, even if their window covers it.
    session = fake_session(games, [])
    assert run_fetch(session, D1, D5)[D3] == r3
    assert not [u for u, _ in session.calls if u.endswith(f"/{D3}.json")]


def test_is_abandoned_cutoff():
    row = {"status": "in_progress", "date": "2026-12-06"}
    assert tracker.is_abandoned(row, "2026-12-07")
    assert not tracker.is_abandoned(row, "2026-12-06")     # still in the refresh window
    assert not tracker.is_abandoned({**row, "status": "win"}, "2026-12-07")


@pytest.mark.network
def test_expired_cookie_exits(history, fake_session, run_fetch):
    games, _ = history
    with pytest.raises(SystemExit):
        run_fetch(fake_session(games, [], state_status=401), D1, D1)


@pytest.mark.network
def test_wordlebot_failure_falls_back_to_computing(history, fake_session, run_fetch):
    games, _ = history
    rows = run_fetch(fake_session(games, {"error": "nope"}), D1, D1)   # not a list
    assert rows[D1]["skill_source"] == "computed"
    rows = run_fetch(fake_session(games, None, bot_status=500), D1, D1)
    assert rows[D1]["status"] == "win"


# ------------------------------- Wordle 1,999 as really played, end to end

DAY = "2026-12-09"
GAME_1999 = "plate threw steed beget quiet".split()


@pytest.fixture
def played_1999(game):
    return {DAY: game(*GAME_1999, hard=True)}


def bot_entry(efficiency):
    return [{"created_at": "2026-12-09T23:00:00Z", "content": {
        "gameNumber": 1999, "guesses": "-".join(GAME_1999), "mode": "hard",
        "efficiency": efficiency, "luck": 0.5,
        "efficiencyByRound": [efficiency], "luckByRound": [0.5]}}]


@pytest.mark.network
def test_computed_then_replaced_by_wordlebot(played_1999, fake_session, run_fetch):
    r = run_fetch(fake_session(played_1999, []), DAY, DAY)[DAY]
    assert (r["skill"], r["luck"], r["skill_source"]) == ("45", "47", "computed")
    assert r["skill_by_round"] == "95-79-73-0-27"
    assert r["luck_by_round"] == "40-40-22-43-91"
    assert r["skill_percentile"].count("-") == 1
    assert share.share_text(r).endswith("WordleBot\nSkill 45/99\nLuck 47/99")

    # NYT's own analysis arrives later -> it wins...
    r = run_fetch(fake_session(played_1999, bot_entry(0.6)), DAY, DAY)[DAY]
    assert (r["skill"], r["skill_source"]) == ("60", "wordlebot")

    # ...and is never replaced by a computed score afterwards.
    r = run_fetch(fake_session(played_1999, []), DAY, DAY)[DAY]
    assert (r["skill"], r["skill_source"]) == ("60", "wordlebot")


@pytest.mark.network
def test_no_compute_flag(played_1999, fake_session, run_fetch):
    r = run_fetch(fake_session(played_1999, []), DAY, DAY, "--no-compute")[DAY]
    assert (r["skill"], r["skill_source"]) == ("", "")
