# Wordle data

`wordle_scores.csv` has one row per NYT Wordle played, with tries, guesses,
colour patterns and WordleBot-style skill and luck. The
[wordle-tracker](https://github.com/j1c/wordle) GitHub Action on `main` keeps
it up to date every 4 hours; this branch holds only data.

Read the latest version from anywhere, including a website:

    https://raw.githubusercontent.com/j1c/wordle/data/wordle_scores.csv

The columns are described in the README on the `main` branch.
