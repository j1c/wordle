"""
Print Wordles from data/wordle_scores.csv the way WordleBot shares them:

    Wordle 1,999 5/6*

    ⬜⬜⬜🟨🟨
    🟨⬜⬜🟩⬜
    ⬜🟨⬜🟩⬜
    ⬜⬜⬜🟩🟩
    🟩🟩🟩🟩🟩

    WordleBot
    Skill 45/99
    Luck 47/99

Layout, tiles and the 0-99 scores follow WordleBot's own Share button
(* = hard mode, X/6 = not solved). Games without a WordleBot analysis get
the plain Wordle block. Reads the CSV only — no cookie or network needed.

Usage:
    wordle share                  # latest finished game
    wordle share 2026-12-09       # a specific date
    wordle share --all            # every finished game
    wordle share --dark           # ⬛ greys (dark theme)
    wordle share --colorblind     # 🟧/🟦 high-contrast tiles
"""

import argparse
import csv
import os
import sys

DEFAULT_CSV = os.path.join("data", "wordle_scores.csv")   # relative to where you run it

# WordleBot's tile sets; its colour-blind set always uses the dark grey.
TILES = {
    "light":      {"G": "🟩", "Y": "🟨", "B": "⬜"},
    "dark":       {"G": "🟩", "Y": "🟨", "B": "⬛"},
    "colorblind": {"G": "🟧", "Y": "🟦", "B": "⬛"},
}


def shareable(row):
    return row.get("status") in ("win", "fail") and bool(row.get("pattern"))


def share_text(row, theme="light"):
    """One wordle_scores.csv row -> WordleBot-style share text."""
    tiles = TILES[theme]
    number = f"{int(row['puzzle_number']):,}" if row.get("puzzle_number") else "?"
    score = "X" if row.get("status") == "fail" else (row.get("tries") or "?")
    hard = "*" if row.get("hard_mode") == "True" else ""
    grid = "\n".join("".join(tiles[c] for c in line)
                     for line in row.get("pattern", "").split("-") if line)

    text = f"Wordle {number} {score}/6{hard}\n\n{grid}"
    if row.get("skill") or row.get("luck"):
        text += ("\n\nWordleBot"
                 f"\nSkill {row.get('skill') or '—'}/99"
                 f"\nLuck {row.get('luck') or '—'}/99")
    return text


def main(argv=None):
    parser = argparse.ArgumentParser(prog="wordle share", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("date", nargs="?", help="YYYY-MM-DD (default: latest finished game)")
    parser.add_argument("--all", action="store_true", help="print every finished game")
    theme = parser.add_mutually_exclusive_group()
    theme.add_argument("--dark", action="store_const", const="dark", dest="theme")
    theme.add_argument("--colorblind", action="store_const", const="colorblind", dest="theme")
    parser.add_argument("--input", default=DEFAULT_CSV)
    args = parser.parse_args(argv)

    try:
        sys.stdout.reconfigure(encoding="utf-8")  # emoji on Windows consoles
    except AttributeError:
        pass

    try:
        with open(args.input, newline="", encoding="utf-8") as f:
            rows = sorted((r for r in csv.DictReader(f) if shareable(r)),
                          key=lambda r: r["date"])
    except FileNotFoundError:
        sys.exit(f"No {args.input} yet — run `wordle fetch` first.")

    if args.date:
        rows = [r for r in rows if r["date"] == args.date]
        if not rows:
            sys.exit(f"No finished Wordle with guesses saved for {args.date}.")
    elif not args.all:
        rows = rows[-1:]
    if not rows:
        sys.exit("No finished Wordles in the CSV yet.")

    print("\n\n".join(share_text(r, args.theme or "light") for r in rows))
