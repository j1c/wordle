import csv

import pytest

import wordle_tracker
from wordle_tracker import share, tracker

# A real share from WordleBot (Wordle 1,999, hard mode).
WORDLEBOT_SHARE = """Wordle 1,999 5/6*

⬜⬜⬜🟨🟨
🟨⬜⬜🟩⬜
⬜🟨⬜🟩⬜
⬜⬜⬜🟩🟩
🟩🟩🟩🟩🟩

WordleBot
Skill 45/99
Luck 47/99"""

ROW = {"date": "2026-12-09", "puzzle_number": "1999", "status": "win", "tries": "5",
       "hard_mode": "True", "pattern": "BBBYY-YBBGB-BYBGB-BBBGG-GGGGG",
       "skill": "45", "luck": "47"}


def test_matches_wordlebot_share_exactly():
    assert share.share_text(ROW) == WORDLEBOT_SHARE


def test_fail_in_normal_mode_without_scores():
    row = {**ROW, "status": "fail", "tries": "6", "hard_mode": "False", "puzzle_number": "999",
           "pattern": "-".join(["BBBBB"] * 6), "skill": "", "luck": ""}
    assert share.share_text(row) == "Wordle 999 X/6\n\n" + "\n".join(["⬜" * 5] * 6)


def test_themes():
    assert "⬛⬛⬛🟨🟨" in share.share_text(ROW, "dark")
    assert "⬛⬛⬛🟦🟦" in share.share_text(ROW, "colorblind")
    assert share.share_text(ROW, "colorblind").endswith(
        "🟧🟧🟧🟧🟧\n\nWordleBot\nSkill 45/99\nLuck 47/99")


@pytest.fixture
def scores_csv(tmp_path):
    path = tmp_path / "w.csv"
    rows = [ROW,
            {**ROW, "date": "2026-12-08", "puzzle_number": "1998"},
            {"date": "2026-12-10", "status": "in_progress", "pattern": "BBBBB"}]
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=tracker.FIELDNAMES)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in tracker.FIELDNAMES})
    return str(path)


def test_cli_through_wordle_command(scores_csv, capsys):
    wordle_tracker.main(["share", "--input", scores_csv])                 # latest *finished* game
    assert capsys.readouterr().out.strip() == WORDLEBOT_SHARE

    wordle_tracker.main(["share", "2026-12-08", "--input", scores_csv])
    assert capsys.readouterr().out.startswith("Wordle 1,998 5/6*")

    wordle_tracker.main(["share", "--all", "--input", scores_csv])
    assert capsys.readouterr().out.count("WordleBot") == 2

    with pytest.raises(SystemExit) as exc:                         # in progress -> nothing to share
        wordle_tracker.main(["share", "2026-12-10", "--input", scores_csv])
    assert exc.value.code != 0


def test_unknown_command():
    with pytest.raises(SystemExit):
        wordle_tracker.main(["nope"])
