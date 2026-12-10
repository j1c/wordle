"""
Shared fixtures. Public NYT endpoints (puzzles, WordleBot summaries, the word
table) are hit for real; the two cookie-gated ones (saved games, WordleBot
reader) are faked with the response shapes NYT actually returns.
"""
import csv
from datetime import datetime

import pytest
import requests

from wordle_tracker import tracker, wordlebot

COOKIE = "fake-cookie"
REAL = requests.Session()
_PUZZLES = {}


def _real_puzzle(date):
    if date not in _PUZZLES:
        _PUZZLES[date] = REAL.get(f"https://www.nytimes.com/svc/wordle/v2/{date}.json",
                                  timeout=20).json()
    return _PUZZLES[date]


class FakeResp:
    def __init__(self, status, body):
        self.status_code, self._body = status, body

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code))


class FakeSession:
    """Fakes the cookie-gated endpoints; everything else goes to the real network."""

    def __init__(self, games, bot, state_status=200, bot_status=200):
        self.games, self.bot = games, bot           # games: {date: game_data}
        self.state_status, self.bot_status = state_status, bot_status
        self.calls = []                              # (url, headers)

    def get(self, url, headers=None, params=None, timeout=None):
        self.calls.append((url, dict(headers or {})))
        if url == tracker.STATE_URL:
            assert headers.get("Cookie") == f"NYT-S={COOKIE}"
            by_id = {str(_real_puzzle(d)["id"]): d for d in self.games}
            states = [{"game": "wordleV2", "puzzle_id": pid, "user_id": 1,
                       "game_data": self.games[by_id[pid]]}
                      for pid in params["puzzle_ids"].split(",") if pid in by_id]
            return FakeResp(self.state_status, {"states": states, "user_id": 1})
        if url == tracker.WORDLEBOT_URL:
            assert headers.get("Cookie") == f"NYT-S={COOKIE}"
            return FakeResp(self.bot_status, self.bot)
        return REAL.get(url, headers=headers, params=params, timeout=timeout)


@pytest.fixture(autouse=True)
def no_rate_delay(monkeypatch):
    monkeypatch.setattr(tracker, "RATE_DELAY", 0)


@pytest.fixture(autouse=True)
def today(monkeypatch):
    """
    Pins the tracker's UTC "today" (default 2026-12-09) so the refresh window
    and abandoned-game cutoff don't drift with the real date. today("YYYY-MM-DD")
    moves it.
    """
    def set_today(date):
        monkeypatch.setattr(tracker, "utc_today", lambda: datetime.strptime(date, "%Y-%m-%d"))
    set_today("2026-12-09")
    return set_today


@pytest.fixture(scope="session")
def real_puzzle():
    """date -> NYT's puzzle JSON (id, days_since_launch, solution)."""
    return _real_puzzle


@pytest.fixture
def fake_session():
    return FakeSession


@pytest.fixture
def game():
    """game(*guesses, status="WIN", hard=False) -> a saved-game `game_data` dict."""
    def make(*guesses, status="WIN", hard=False):
        return {"boardState": list(guesses) + [""] * (6 - len(guesses)),
                "currentRowIndex": len(guesses), "status": status, "hardMode": hard}
    return make


@pytest.fixture
def run_fetch(tmp_path, monkeypatch):
    """run_fetch(session, start, end, *extra_args) -> {date: csv row} after `wordle fetch`."""
    out = tmp_path / "wordle_scores.csv"

    def run(session, start, end, *extra):
        monkeypatch.setattr(tracker.requests, "Session", lambda: session)
        tracker.main(["--cookie", COOKIE, "--start", start, "--end", end,
                      "--output", str(out), *extra])
        with open(out, newline="") as f:
            return {r["date"]: r for r in csv.DictReader(f)}

    run.path = out
    return run


@pytest.fixture(scope="session")
def words_table():
    """WordleBot's real word table, fetched once per test run."""
    return wordlebot.WordTable.fetch(REAL)
