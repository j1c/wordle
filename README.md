# wordle-tracker

Track your NYT Wordle games: tries, guesses, colour patterns, and
WordleBot-style **Skill** and **Luck** for every game. It can also print any
game the way WordleBot shares it:

```
Wordle 1,999 5/6*

⬜⬜⬜🟨🟨
🟨⬜⬜🟩⬜
⬜🟨⬜🟩⬜
⬜⬜⬜🟩🟩
🟩🟩🟩🟩🟩

WordleBot
Skill 45/99
Luck 47/99
```

## Setup

```bash
uv sync
cp .env.example .env    # then paste your NYT-S cookie into it
```

`.env.example` explains how to copy the `NYT-S` cookie from a logged-in
browser. Run commands from the project root, where `data/` and `.env` live.

## Usage

```bash
uv run wordle fetch --start 2023-01-01   # backfill your history (resumable)
uv run wordle fetch                      # refresh the last 14 days
uv run wordle share                      # latest game, WordleBot-style
uv run wordle share 2026-12-09           # a specific day; --all, --dark, --colorblind
```

## What you get: `data/wordle_scores.csv`

One row per game you played:

| columns | |
|---|---|
| `date`, `puzzle_id`, `puzzle_number`, `solution` | the puzzle (the answer is only filled in once you've finished) |
| `status`, `solved`, `tries`, `hard_mode` | `win` / `fail` / `in_progress`. A game still unfinished when it's over 2 days old was abandoned and counts as `fail`; its `tries` is the guesses you made, so under 6 |
| `guesses`, `pattern` | e.g. `plate-threw-…` and `BBBYY-YBBGB-…` (`G` green, `Y` yellow, `B` grey) |
| `skill`, `luck` | overall, on WordleBot's 0–99 scale |
| `skill_by_round`, `luck_by_round` | per guess, e.g. `95-79-73-0-27` (blank where WordleBot shows "—") |
| `skill_percentile` | where your skill fell among everyone that day, e.g. `25-75` (NYT has no percentiles before May 2023) |
| `skill_source` | `wordlebot` or `computed` (below) |
| `everyone_avg_tries`, `everyone_skill`, `everyone_luck` | how everyone did that day in your mode |

## Where Skill and Luck come from

NYT has no API that scores a game; WordleBot does it in your browser. So the
`skill_source` column is one of:

- **`wordlebot`**: NYT's own analysis. It's saved to your account whenever
  you open [WordleBot](https://www.nytimes.com/interactive/2022/upshot/wordle-bot.html)
  (or `…/wordle-bot.html?date=YYYY-MM-DD` for a past game). Always preferred,
  and never overwritten.
- **`computed`**: everything else, scored locally by `src/wordle_tracker/wordlebot.py`,
  an independent re-implementation of WordleBot's method. It downloads
  WordleBot's public word table (~4.4 MB, no cookie) only when there's
  something to score. Checked against NYT's saved analysis of a real game,
  every per-guess value matched exactly.

Computed scores can differ slightly from what WordleBot would show.
WordleBot's word table isn't versioned, so old games are scored with today's
answer weights. In normal mode, a slow device may stop WordleBot's 10-second
search before it finds the best guess. Use `wordle fetch --no-compute` to keep
only NYT's numbers.

In short: each guess is compared against the best guess available, by
expected guesses still needed (**skill**), and against every feedback it could
have got (**luck**). Overall Skill averages guesses 2 onward (your opener
doesn't count); overall Luck averages all guesses.
[docs/wordlebot-scoring.md](docs/wordlebot-scoring.md) has the full
walk-through.

## Automatic updates (GitHub Actions)

`.github/workflows/wordle.yml` runs `wordle fetch` every 4 hours and commits
the CSV to the **`data` branch**. That branch has no shared history with
`main` and holds only the data, so code changes and data updates never touch
each other. The workflow creates the branch on its first run if it's missing.

To enable it, add your cookie as a repository secret named `NYT_S_COOKIE`
(Settings → Secrets and variables → Actions). To backfill your history from
GitHub, run the workflow manually (Actions → Wordle → Run workflow) with a
`start` date such as `2023-01-01`. When the cookie expires, the job fails
once a day so GitHub emails you.

### Using the data

The data branch is public, so a website or notebook can read the latest
scores directly:

```
https://raw.githubusercontent.com/j1c/wordle/data/wordle_scores.csv
```

To copy the latest version into your local `data/` folder:

```bash
git fetch origin data
git show origin/data:wordle_scores.csv > data/wordle_scores.csv
```

On `main`, `data/wordle_scores.csv` is gitignored: local runs write there
without it being committed alongside the code.

## Tests

```bash
uv run pytest                    # includes tests that reach NYT's public endpoints
uv run pytest -m "not network"   # offline only
```

## Credits and disclaimer

The fetching approach is adapted from
[daanvdweijden/nyt-games-tracker](https://github.com/daanvdweijden/nyt-games-tracker)
(MIT). This project uses undocumented NYT endpoints, the same ones the NYT
Games web app and WordleBot call. It's not affiliated with or endorsed by
The New York Times, and the endpoints can change without notice. Please keep
the built-in rate limiting.
