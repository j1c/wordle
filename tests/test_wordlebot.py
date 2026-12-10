import pytest

from wordle_tracker import wordlebot

GAME_1999 = "plate threw steed beget quiet".split()
# NYT's own saved WordleBot analysis of that game.
NYT_1999 = {
    "skill_by_round": [0.9555000000000002, 0.7891387762939536, 0.72940889254413, 0,
                       0.27078787832833784],
    "luck_by_round": [0.4, 0.3982675138127886, 0.22081245402699667, 0.42809555468023874,
                      0.9160182294190494],
    "skill": 0.44733,
    "luck": 0.47264,
}


@pytest.mark.network
def test_matches_nyt_exactly(words_table):
    a = wordlebot.analyse(words_table, "quiet", GAME_1999, hard=True)
    for key in ("skill_by_round", "luck_by_round"):
        assert a[key] == pytest.approx(NYT_1999[key], abs=1e-12)
    assert a["skill"] == pytest.approx(NYT_1999["skill"], abs=1e-5)
    assert a["luck"] == pytest.approx(NYT_1999["luck"], abs=1e-5)
    assert a["hard"] is True


@pytest.mark.network
@pytest.mark.parametrize("solution, guesses", [
    ("quiet", ["zzzzz", "quiet"]),   # guess not in the word table
    ("zzzzz", ["plate"]),            # answer not in the word table
    ("quiet", []),
])
def test_unscorable(words_table, solution, guesses):
    assert wordlebot.analyse(words_table, solution, guesses, hard=False) is None


@pytest.mark.network
def test_mislabelled_hard_mode_is_scored_as_normal(words_table):
    # A real game saved as hard mode, but FIGHT ignores SLATE's yellow L and E.
    a = wordlebot.analyse(words_table, "relic", "slate fight leery relie relic".split(), hard=True)
    assert a["hard"] is False
    assert len(a["skill_by_round"]) == 5


@pytest.mark.network
def test_first_guess_win(words_table):
    a = wordlebot.analyse(words_table, "quiet", ["quiet"], hard=False)
    assert a["luck_by_round"] == [1]
    assert a["skill"] == a["skill_by_round"][0]       # the only guess counts


def test_bad_table_is_rejected():
    with pytest.raises(ValueError):
        wordlebot.WordTable("word\tlevel\nraise\t0\n")
