"""
NYT Wordle tracker
------------------
One row per Wordle you played, in data/wordle_scores.csv.

Where each column comes from:
  * your saved game  — /svc/games/state/wordleV2/latests
      status, tries, hard mode, your guesses, and the colour pattern of each
      guess (scored locally against the day's solution)
  * skill and luck (0-99, exactly as WordleBot shows them), overall and per
    guess, plus the skill percentile band you landed in that day, from one
    of two places (the skill_source column says which):
      - "wordlebot": NYT's own analysis, saved whenever you open WordleBot
        (/svc/int/run/cubby/public-api/v1/responses/wordlebot/reader)
      - "computed":  scored locally by wordle_tracker.wordlebot, WordleBot's method
        re-implemented, for every other finished game
    NYT's analysis always wins: it replaces a computed score if one arrives
    later, and is never itself overwritten.
  * WordleBot's daily summary — static01.nyt.com (public, no cookie)
      how everyone did that day in your mode: average tries, skill, luck

A game still unfinished once it's older than the refresh window (so its day
is over in every time zone) was abandoned, and is recorded as a fail.

Resumable: settled rows (finished, with community stats, older than the
refresh window) are never re-fetched. Recent rows are refreshed every run so
late finishes and the day's still-growing community averages get picked up.

Usage (from the project root, where data/ and .env live):
    wordle fetch                        # rolling 14-day window
    wordle fetch --start 2025-01-01     # backfill
    wordle share                        # print the latest game, WordleBot-style
"""

import argparse
import csv
import math
import os
import sys
import time
from collections import Counter
from datetime import datetime, timedelta, timezone

import requests
from dotenv import find_dotenv, load_dotenv

from . import wordlebot
from .share import share_text, shareable

DEFAULT_OUTPUT = os.path.join("data", "wordle_scores.csv")   # relative to where you run it

SVC           = "https://www.nytimes.com/svc"
STATE_URL     = f"{SVC}/games/state/wordleV2/latests"
WORDLEBOT_URL = f"{SVC}/int/run/cubby/public-api/v1/responses/wordlebot/reader"
SUMMARY_URL   = ("https://static01.nyt.com/newsgraphics/2022/wordlebot/"
                 "{solution}-{date}/summary.json")
STATE_BATCH   = 25    # puzzle_ids per game-state request (API rejects ~40+)
RATE_DELAY    = 0.2   # seconds between requests
REFRESH_DAYS  = 2     # rows this recent are always re-fetched

FINISHED = ("win", "fail", "finished")

FIELDNAMES = [
    "date", "puzzle_id", "puzzle_number", "solution",
    "status", "solved", "tries", "hard_mode",
    "guesses", "pattern",
    "skill", "luck", "skill_by_round", "luck_by_round", "skill_percentile", "skill_source",
    "everyone_avg_tries", "everyone_skill", "everyone_luck",
]
# skill_source: "wordlebot" = NYT's own saved analysis (always preferred),
#               "computed"  = scored locally by wordlebot.py, "" = not scored.
# skill/luck/*_by_round/skill_percentile are only obtainable on the day itself.
# Refreshes merge in just the saved-game columns, so once filled they stay.


# --------------------------------------------------------------------------- #
# HTTP
# --------------------------------------------------------------------------- #

def get(session, url, cookie=None, params=None):
    """GET with retries. The cookie is only sent when given, so static01 never sees it."""
    headers = {"Accept": "application/json", "User-Agent": "Mozilla/5.0"}
    if cookie:
        headers["Cookie"] = f"NYT-S={cookie}"
    for attempt in range(3):
        try:
            return session.get(url, headers=headers, params=params, timeout=30)
        except requests.RequestException:
            if attempt == 2:
                raise
            time.sleep(1.0 * (attempt + 1))


def die_if_unauthorized(resp):
    if resp.status_code == 401:
        print("\nError: NYT-S cookie invalid or expired.")
        sys.exit(1)


def fetch_puzzle(session, cookie, date):
    """{id, days_since_launch, solution, ...} for a date, or None if there's no puzzle."""
    resp = get(session, f"{SVC}/wordle/v2/{date}.json", cookie)
    die_if_unauthorized(resp)
    if resp.status_code in (403, 404):
        return None
    try:
        resp.raise_for_status()
        data = resp.json()
    except (requests.RequestException, ValueError):
        return None
    return data if data.get("id") and data.get("solution") else None


def fetch_states(session, cookie, puzzle_ids):
    """{puzzle_id (str): game_data} for every puzzle you've opened."""
    states = {}
    for i in range(0, len(puzzle_ids), STATE_BATCH):
        chunk = puzzle_ids[i:i + STATE_BATCH]
        resp = get(session, STATE_URL, cookie, params={"puzzle_ids": ",".join(chunk)})
        die_if_unauthorized(resp)
        resp.raise_for_status()
        for st in resp.json().get("states", []) or []:
            states[str(st.get("puzzle_id"))] = st.get("game_data") or {}
        time.sleep(RATE_DELAY)
    return states


def fetch_summary(session, solution, date):
    """WordleBot's public summary of how everyone did, or None."""
    resp = get(session, SUMMARY_URL.format(solution=solution.lower(), date=date))
    if resp.status_code != 200:
        return None
    try:
        return resp.json()
    except ValueError:
        return None


def fetch_wordlebot(session, cookie):
    """
    {gameNumber: analysis} from WordleBot, latest entry per game.

    Each time you open WordleBot it adds an entry; usually only today's game
    is returned. An empty list just means you haven't opened it today, which
    is normal, so only a malformed or failed response gets a warning.
    """
    resp = get(session, WORDLEBOT_URL, cookie)
    try:
        resp.raise_for_status()
        entries = resp.json()
    except (requests.RequestException, ValueError):
        print(f"\n::warning::WordleBot request failed (HTTP {resp.status_code}); "
              "skill/luck not captured this run.")
        return {}
    if not isinstance(entries, list):
        print("\n::warning::WordleBot response wasn't a list; NYT may have changed it.")
        return {}

    latest = {}
    for entry in entries:
        content = entry.get("content") if isinstance(entry, dict) else None
        if not isinstance(content, dict) or not content.get("guesses"):
            continue
        try:
            number = int(content["gameNumber"])
        except (KeyError, TypeError, ValueError):
            continue
        created = entry.get("created_at") or ""
        if number not in latest or created >= latest[number][0]:
            latest[number] = (created, content)
    return {n: c for n, (_, c) in latest.items()}


# --------------------------------------------------------------------------- #
# Scoring / parsing
# --------------------------------------------------------------------------- #

def score_guess(guess, solution):
    """
    Wordle colouring as G (green) / Y (yellow) / B (grey), with NYT's
    duplicate-letter rule: greens claim letters first, then yellows are
    handed out left to right only while unclaimed copies remain.
    """
    guess, solution = guess.lower(), solution.lower()
    marks = ["B"] * len(guess)
    unclaimed = Counter()
    for i, (g, s) in enumerate(zip(guess, solution)):
        if g == s:
            marks[i] = "G"
        else:
            unclaimed[s] += 1
    for i, g in enumerate(guess):
        if marks[i] == "B" and unclaimed[g] > 0:
            marks[i] = "Y"
            unclaimed[g] -= 1
    return "".join(marks)


def parse_game(game_data, solution):
    """Map one saved game onto CSV columns, or None if nothing was played."""
    status = (game_data.get("status") or "").upper()
    board = [w.lower() for w in (game_data.get("boardState") or []) if w]

    if status == "WIN":
        state = "win"
    elif status == "FAIL":
        state = "fail"
    elif board:
        state = "in_progress"
    elif game_data.get("puzzleComplete"):
        # Rare rounds-based save format: completion only, no guesses kept.
        state = "finished"
    else:
        return None  # opened but no guesses yet

    done = state in FINISHED
    return {
        # Only reveal the answer in the CSV once the game is over.
        "solution":  solution.lower() if done else "",
        "status":    state,
        "solved":    {"win": "True", "fail": "False"}.get(state, ""),
        "tries":     str(len(board)) if board else "",
        "hard_mode": str(bool(game_data.get("hardMode"))),
        "guesses":   "-".join(board),
        "pattern":   "-".join(score_guess(w, solution) for w in board),
    }


def to_score(x):
    """
    WordleBot's 0-1 floats -> the 0-99 ints its page shows. WordleBot uses
    Math.round(99.499999 * x), so a perfect 1.0 is 99, never 100. floor(+0.5)
    mirrors JS rounding (Python's round() sends .5 to the even neighbour).
    """
    try:
        return str(math.floor(99.499999 * float(x) + 0.5))
    except (TypeError, ValueError):     # None, or WordleBot's "—" for unscored guesses
        return ""


def percentile_band(efficiency, percentiles):
    """
    "low-high" percentiles a raw skill score falls between. NYT only publishes
    some percentiles (p5, p10, ... p95), hence a band; 0 / 100 mean below the
    lowest / above the highest published one.
    """
    if efficiency is None or not percentiles:
        return ""
    points = sorted((int(k[1:]), v) for k, v in percentiles.items()
                    if k[1:].isdigit() and v is not None)
    if not points:
        return ""
    low = max((p for p, v in points if efficiency >= v), default=0)
    high = min((p for p, v in points if efficiency < v), default=100)
    return f"{low}-{high}"


def is_abandoned(row, refresh_from):
    """Never finished: still in progress after its date left the refresh window."""
    return row.get("status") == "in_progress" and row["date"] < refresh_from


def mark_failed(row, solution):
    """Record an abandoned game as a fail. Guesses, pattern and tries stay as played."""
    row.update(status="fail", solved="False", solution=solution.lower())


def mode_of(row):
    return "hard" if row.get("hard_mode") == "True" else "normal"


def apply_summary(row, summary):
    mode = mode_of(row)
    avg = (summary.get("average") or {}).get(mode)
    row["everyone_avg_tries"] = "" if avg is None else f"{avg:.2f}"
    row["everyone_skill"] = to_score((summary.get("efficiency") or {}).get(mode))
    row["everyone_luck"] = to_score((summary.get("luck") or {}).get(mode))


def add_summary(session, row, solution, summaries):
    """Fill in how everyone did that day; keep the summary for percentiles later."""
    summary = fetch_summary(session, solution, row["date"])
    time.sleep(RATE_DELAY)
    if summary:
        summaries[row["date"]] = summary
        apply_summary(row, summary)


def apply_wordlebot(row, bot, summary):
    """Merge one WordleBot analysis into a row. Returns False if it doesn't match."""
    bot_guesses = "-".join(g.lower() for g in bot["guesses"].split("-") if g)
    if row.get("guesses") and bot_guesses != row["guesses"]:
        print(f"\n  WordleBot guesses for {row['date']} ({bot_guesses}) don't match "
              f"your saved game ({row['guesses']}); skipping.")
        return False
    if bot.get("mode") in ("normal", "hard"):
        row["hard_mode"] = str(bot["mode"] == "hard")
    row["skill"] = to_score(bot.get("efficiency"))
    row["luck"] = to_score(bot.get("luck"))
    row["skill_by_round"] = "-".join(to_score(x) for x in bot.get("efficiencyByRound") or [])
    row["luck_by_round"] = "-".join(to_score(x) for x in bot.get("luckByRound") or [])
    row["skill_source"] = "wordlebot"
    if summary:
        row["skill_percentile"] = percentile_band(
            bot.get("efficiency"), (summary.get("percentiles") or {}).get(mode_of(row)))
    return True


def needs_computing(row):
    return (row.get("status") in ("win", "fail") and row.get("guesses")
            and row.get("solution") and not row.get("skill_source"))


def apply_computed(row, analysis, summary):
    """Fill skill/luck from a local wordlebot.analyse() result."""
    row["skill"] = to_score(analysis["skill"])
    row["luck"] = to_score(analysis["luck"])
    row["skill_by_round"] = "-".join(to_score(x) for x in analysis["skill_by_round"])
    row["luck_by_round"] = "-".join(to_score(x) for x in analysis["luck_by_round"])
    row["skill_source"] = "computed"
    if summary:
        row["skill_percentile"] = percentile_band(
            analysis["skill"], (summary.get("percentiles") or {}).get(mode_of(row)))


# --------------------------------------------------------------------------- #
# CSV
# --------------------------------------------------------------------------- #

def load_existing(path):
    try:
        with open(path, newline="") as f:
            rows = {r["date"]: {k: r.get(k) or "" for k in FIELDNAMES}
                    for r in csv.DictReader(f)}
    except FileNotFoundError:
        return {}
    for row in rows.values():
        # Files from before skill_source existed only ever had WordleBot's numbers.
        if row["skill"] and not row["skill_source"]:
            row["skill_source"] = "wordlebot"
    return rows


def write_rows(path, rows):
    tmp = path + ".tmp"  # write-then-rename so an interrupted run can't truncate history
    with open(tmp, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
        writer.writeheader()
        for date in sorted(rows):
            writer.writerow(rows[date])
    os.replace(tmp, path)


def is_settled(row, refresh_from):
    return (row.get("status") in FINISHED
            and row.get("everyone_avg_tries")
            and row["date"] < refresh_from)


def print_summary(rows, path):
    played = [r for r in rows.values() if r["status"] in ("win", "fail")]
    print(f"\n\nDone — {len(rows)} Wordles in {path}.")
    if not played:
        return
    wins = [r for r in played if r["status"] == "win"]
    dist = Counter(r["tries"] for r in wins)
    print(f"  played {len(played)}, won {len(wins)} "
          f"({100 * len(wins) / len(played):.0f}%)")
    if wins:
        avg = sum(int(r["tries"]) for r in wins) / len(wins)
        print(f"  average tries (wins) : {avg:.2f}")
        print("  distribution         : " +
              "  ".join(f"{n}:{dist.get(str(n), 0)}" for n in range(1, 7)) +
              f"  X:{len(played) - len(wins)}")
    scored = [r for r in played if r["skill"]]
    if scored:
        sources = Counter(r["skill_source"] for r in scored)
        lucky = [int(r["luck"]) for r in scored if r["luck"]]
        print(f"  skill/luck ({len(scored)} games: {sources.get('wordlebot', 0)} from "
              f"WordleBot, {sources.get('computed', 0)} computed): "
              f"avg skill {sum(int(r['skill']) for r in scored) / len(scored):.0f}, "
              f"avg luck {sum(lucky) / len(lucky) if lucky else 0:.0f}")


# --------------------------------------------------------------------------- #

def utc_today():
    return datetime.now(timezone.utc).replace(tzinfo=None, hour=0, minute=0, second=0, microsecond=0)


def main(argv=None):
    load_dotenv(find_dotenv(usecwd=True))          # NYT_S_COOKIE from ./.env, if present
    parser = argparse.ArgumentParser(prog="wordle fetch", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--cookie", default=os.getenv("NYT_S_COOKIE"))
    parser.add_argument("--start", default=None,
                        help="Earliest date (YYYY-MM-DD); default 14 days ago")
    # Default runs one day ahead of the runner's (UTC) clock so players in
    # time zones already on "tomorrow" get today's WordleBot captured too.
    parser.add_argument("--end", default=(utc_today() + timedelta(days=1)).strftime("%Y-%m-%d"))
    parser.add_argument("--output", default=DEFAULT_OUTPUT)
    parser.add_argument("--no-compute", action="store_true",
                        help="only keep skill/luck from NYT's own WordleBot analyses")
    args = parser.parse_args(argv)

    if not args.cookie:
        print("Error: no NYT-S cookie (set NYT_S_COOKIE in .env or pass --cookie).")
        sys.exit(1)

    try:
        start = datetime.strptime(
            args.start or (utc_today() - timedelta(days=14)).strftime("%Y-%m-%d"),
            "%Y-%m-%d")
        end = datetime.strptime(args.end, "%Y-%m-%d")
    except ValueError:
        print("Error: dates must be in YYYY-MM-DD format.")
        sys.exit(1)

    rows = load_existing(args.output)
    refresh_from = (utc_today() - timedelta(days=REFRESH_DAYS)).strftime("%Y-%m-%d")
    session = requests.Session()

    # 1. Puzzle metadata (id, number, solution) for every date we need to check.
    puzzles = {}
    d = start
    while d <= end:
        date = d.strftime("%Y-%m-%d")
        d += timedelta(days=1)
        if date in rows and is_settled(rows[date], refresh_from):
            continue
        sys.stdout.write(f"\r  puzzle {date}")
        sys.stdout.flush()
        p = fetch_puzzle(session, args.cookie, date)
        time.sleep(RATE_DELAY)
        if p:
            puzzles[date] = p
    print(f"\r  {len(puzzles)} puzzles to check{' ' * 20}")

    # 2. Your saved games, batched.
    by_id = {str(p["id"]): date for date, p in puzzles.items()}
    states = fetch_states(session, args.cookie, list(by_id)) if by_id else {}

    # 3. Build/refresh rows; pull everyone's stats for finished games.
    summaries = {}
    for pid, game_data in states.items():
        date = by_id.get(pid)
        if date is None:
            continue
        p = puzzles[date]
        parsed = parse_game(game_data, p["solution"])
        if parsed is None:
            continue
        row = rows.get(date) or {k: "" for k in FIELDNAMES}
        row.update(parsed, date=date, puzzle_id=pid,
                   puzzle_number=str(p.get("days_since_launch") or ""))
        if parsed["status"] in FINISHED:
            add_summary(session, row, p["solution"], summaries)
        rows[date] = row

    # 3b. Games left unfinished after their day ended count as fails. Old rows
    #     only live in the CSV (answer blank), so look the answer up again.
    abandoned = []
    for row in rows.values():
        if not is_abandoned(row, refresh_from):
            continue
        p = puzzles.get(row["date"])
        if p is None:
            p = fetch_puzzle(session, args.cookie, row["date"])
            time.sleep(RATE_DELAY)
            if p is None:
                continue                    # try again next run
        mark_failed(row, p["solution"])
        add_summary(session, row, p["solution"], summaries)
        abandoned.append(row["date"])
    if abandoned:
        print(f"  {len(abandoned)} unfinished games counted as fails: "
              f"{', '.join(sorted(abandoned)[:10])}{' ...' if len(abandoned) > 10 else ''}")

    # 4. WordleBot skill/luck, for games you've opened WordleBot on (see docstring).
    by_number = {r["puzzle_number"]: r for r in rows.values() if r["puzzle_number"]}
    captured = []
    for number, bot in fetch_wordlebot(session, args.cookie).items():
        row = by_number.get(str(number))
        if row is None:
            print(f"\n  WordleBot has game #{number} but no saved game matches it yet.")
            continue
        summary = summaries.get(row["date"])
        if summary is None and row.get("solution"):
            summary = fetch_summary(session, row["solution"], row["date"])
        if apply_wordlebot(row, bot, summary):
            captured.append(row["date"])
    if captured:
        print(f"  WordleBot skill/luck captured for {', '.join(captured)}")
        for date in captured:
            if shareable(rows[date]):
                print("\n" + share_text(rows[date]))

    # 5. Score every other finished game locally (wordlebot.py), WordleBot's way.
    todo = [] if args.no_compute else sorted(
        (r for r in rows.values() if needs_computing(r)), key=lambda r: r["date"])
    if todo:
        try:
            table = wordlebot.WordTable.fetch(session)
        except (requests.RequestException, ValueError) as e:
            print(f"\n::warning::Couldn't load WordleBot's word table ({e}); "
                  "skill/luck not computed this run.")
            table = None
        unscorable = []
        for i, row in enumerate(todo if table else [], 1):
            sys.stdout.write(f"\r  computing skill/luck {i}/{len(todo)}  {row['date']}")
            sys.stdout.flush()
            analysis = wordlebot.analyse(table, row["solution"], row["guesses"].split("-"),
                                         row["hard_mode"] == "True")
            if analysis is None:
                unscorable.append(row["date"])
                continue
            summary = summaries.get(row["date"])
            if summary is None:
                summary = fetch_summary(session, row["solution"], row["date"])
                time.sleep(RATE_DELAY)
            apply_computed(row, analysis, summary)
            if row["date"] >= refresh_from and shareable(row):
                print("\n\n" + share_text(row))
        if table:
            print(f"\r  computed skill/luck for {len(todo) - len(unscorable)} games{' ' * 20}")
        if unscorable:
            print(f"  couldn't score {len(unscorable)} (answer or guess missing from "
                  f"WordleBot's word list): {', '.join(unscorable[:10])}")

    os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)
    write_rows(args.output, rows)
    print_summary(rows, args.output)
