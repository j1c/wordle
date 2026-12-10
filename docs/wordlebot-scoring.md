# How WordleBot scores Skill and Luck

Notes from reading WordleBot's JavaScript (the SvelteKit bundle served from
`static01.nytimes.com/newsgraphics/wordlebot/…/BPtzAIwb.js`) and checking the
reading against a real game. Everything below was confirmed by recomputing
Wordle 1,999 from scratch and matching NYT's saved values to the last
floating-point digit.

## Where it runs

There is **no server-side scoring**. The WordleBot page:

1. fetches your saved game (`/svc/games/state/wordleV2/latests`) or, with
   `?date=YYYY-MM-DD`, a past one (`/svc/games/state/wordleV2/latest?puzzle_id=…`);
2. downloads a 4.4 MB word table, `_big_assets/words.txt`;
3. runs the solver below in the browser;
4. POSTs the result to `/svc/int/run/cubby/public-api/v1/submission-ingestion/save`
   (sampling rate from `int.nyt.com/data/wordlebot/config.json`, currently 100%),
   which is what the `…/wordlebot/reader` endpoint returns later.

## The data: `words.txt`

14,855 rows, tab-separated. The columns that matter:

| column | used for |
|---|---|
| `prior` | weight of the word being the answer. **3,209 words have `prior > 0`**: the possible answers. Probabilities are `prior` normalised over whatever answers are still possible. |
| `level` | `0` marks the 4,583 words WordleBot considers as guesses ("candidate pool"). Your own guesses are always added. |
| `precomputedAverage` | `normal,hard`: average guesses to solve when opening with this word. Used only for guess 1. |
| `entropyVec`, `percentileVec` | for guess 1 only: the distribution of "bits of uncertainty left" across every possible answer, as sorted values and their percentiles. |

## Building blocks

**Uncertainty (entropy).** For a set of still-possible answers with normalised
probabilities *p*, uncertainty is `H = Σ p·log2(1/p)` bits.

**Estimated guesses still needed, `y2(H, answers, round)`.** WordleBot doesn't
search to the end of the game. It estimates "guesses still needed" from a
fitted curve:

- `H = 0` (one answer left): **1**
- two answers left, or this is guess 5: `2 − h`, where *h* is the larger
  answer's share. On guess 5 it adds a loss penalty, `+ 6·(1 − h)`.
- otherwise: `f = 1 + 0.5·H^s` if `H ≤ 1`, else `f = 1.5 + l·(H − 1)^i`,
  plus a **penalty of 2** if `round + f ≥ 5` (you'd risk running out of
  guesses).

  | | s | i | l |
  |---|---|---|---|
  | normal | 2.4331083 | 0.7114494 | 0.3456398 |
  | hard | 2.5172585 | 0.6538521 | 0.4024986 |

**Scoring a candidate guess (one step ahead).** Group the possible answers by
the feedback the candidate would get against each one. For every group,
estimate guesses with `y2`. The candidate's **score** is the
probability-weighted average of those estimates, minus the chance that the
candidate is itself the answer. Lower is better. On guess 6 the score is simply
`1 − P(candidate is the answer)`.

**Hard mode** removes candidates that break hard-mode rules (greens kept in
place, yellows reused) before each guess.

## Skill (WordleBot calls it "efficiency")

For each guess, compare your score with the best candidate's score:

```
skill = 1 − (yours − best) / max(0.5, baseline − best)
```

- `baseline` is `y2` on the position *before* the guess, i.e. what you'd
  expect with no new information (raised to your score if you did worse).
  So **0 means "no better than standing still"** and 1 means "as good as the
  best guess".
- Guess 1 uses the `precomputedAverage` column: `best` is the best opener and
  `baseline = best + 1`, so skill is just `1 − (your opener's average − best average)`.
- If only one answer was possible and you guessed it: 1. On guess 6:
  `P(your guess) / P(most likely answer)`.

**Overall Skill = the mean of guesses 2 onward.** Your opener is shown, but it
doesn't count.

## Luck

Luck asks: *given the guess you made, how favourable was the feedback you got,
compared with every feedback you could have got?*

- **Guess 2 onward:** take your guess's feedback groups, sort them from best
  to worst by estimated guesses still needed. The "you guessed it" group comes
  first, and groups with equal estimates (to 0.001) are merged. Find which group the
  real answer was in, and the cumulative probability before and after it.
  ```
  luck = 1 − (cum_before + cum_after) / 2
  ```
  This is the share of outcomes that would have been *worse* than yours,
  counting your own group as half.
- **Guess 1:** the same idea using the precomputed vectors. Find your
  remaining uncertainty (rounded to 0.01 bits) in `entropyVec` and take the
  percentiles on either side.
- No luck is scored (shown as "—") when only one answer was possible, or when
  the guess eliminated nothing.

**Overall Luck = the mean of every scored guess, including guess 1.**

**Display:** each score is shown as `Math.round(99.499999 × value)`, so the
maximum is **99/99**.

## Check: Wordle 1,999 (hard mode, answer QUIET)

| # | guess | answers left | skill (recomputed = NYT) | luck (recomputed = NYT) |
|---|---|---|---|---|
| 1 | plate | 3,209 | 0.9555 | 0.4000 |
| 2 | threw | 133 | 0.7891 | 0.3983 |
| 3 | steed | 25 | 0.7294 | 0.2208 |
| 4 | beget | 7 | **0.0000** | 0.4281 |
| 5 | quiet | 6 | 0.2708 | 0.9160 |
| | **overall** | | mean(2–5) = 0.44733 → **45/99** | mean(1–5) = 0.47264 → **47/99** |

The largest difference from NYT's stored numbers is 2×10⁻¹⁶ (rounding noise).

Guess 4 scored 0: with 7 answers left, `beget` was expected to need at least
as many further guesses as not guessing at all. The win on guess 5 (`quiet`
was one of six candidates, about 17% likely) is why that guess's luck is 0.92.

## Caveats

- **Time budget.** In the browser the solver evaluates candidates for at most
  ~10 s per guess, best-ranked first. A slow device in normal mode could stop
  before checking every candidate. Then its "best" may differ slightly from a
  full search like `src/wordle_tracker/wordlebot.py`. Hard mode shrinks the pool enough that
  this doesn't happen.
- **The word table can change.** `words.txt` has no version in its URL. If NYT
  changes the weights, re-scoring an old game today may differ slightly from
  the score it got on the day.
- `src/wordle_tracker/wordlebot.py` is an independent Python
  re-implementation written from reading the code, not NYT's code. It
  downloads `words.txt` at run time and never stores it.
