"""
WordleBot-style Skill and Luck, computed locally
------------------------------------------------
NYT's WordleBot scores games entirely in the browser; there is no API that
returns a score for an arbitrary game. This module is an independent Python
re-implementation of the method WordleBot's public client uses, so the
tracker can score every past game without anyone opening WordleBot.
Checked against NYT's saved analysis of a real game: every per-guess value
matched to floating-point precision.

The only input from NYT is WordleBot's public word table (`words.txt`, about
4.4 MB, no cookie needed): answer weights, which words the bot considers as
guesses, and precomputed opener statistics. It's downloaded at run time and
never committed.

How it scores, in short (docs/wordlebot-scoring.md has the full walk-through):
  * expected guesses still needed for a set of possible answers comes from a
    fitted curve of their entropy (est_guesses), with a penalty near the end
  * each candidate guess is scored one step ahead: split the possible answers
    by the feedback it would get, then average est_guesses over the groups
  * skill per guess = how much of the gap between "no progress" and the best
    candidate your guess closed; overall Skill = mean of guesses 2+
  * luck per guess = share of possible feedbacks that would have been worse
    than yours (yours counted half); overall Luck = mean of all scored guesses

Caveats: in the browser WordleBot stops searching after about 10 s per guess.
A slow device in normal mode could stop before checking every candidate,
while this searches them all. And words.txt isn't versioned, so very old games
are scored with today's answer weights.
"""

import bisect
import math
from collections import defaultdict

WORDS_URL = "https://static01.nytimes.com/newsgraphics/wordlebot/_big_assets/words.txt"
REQUIRED_COLUMNS = {"word", "level", "prior", "precomputedAverage", "entropyVec", "percentileVec"}
GUESSES = 6

# est_guesses curve fit, per mode: (exponent below 1 bit, exponent above, scale above)
CURVE = {
    False: (2.4331083, 0.7114494, 0.3456398),   # normal
    True:  (2.5172585, 0.6538521, 0.4024986),   # hard
}
LOSS_PENALTY = 2


def js_round(x):
    """JavaScript Math.round: halves go up (Python's round() goes to even)."""
    return math.floor(x + 0.5)


class WordTable:
    """WordleBot's words.txt, parsed."""

    def __init__(self, text):
        lines = text.splitlines()
        if not lines:
            raise ValueError("empty word table")
        head = lines[0].split("\t")
        missing = REQUIRED_COLUMNS - set(head)
        if missing:
            raise ValueError(f"word table is missing columns {sorted(missing)}")
        self.rows = {}
        for line in lines[1:]:
            r = dict(zip(head, line.split("\t")))
            if r.get("word"):
                r["prior"] = float(r["prior"] or 0)
                self.rows[r["word"]] = r
        # Possible answers in table order; order matters for tie-breaks, as in WordleBot.
        self.answers = [w for w, r in self.rows.items() if r["prior"] > 0]
        self.pool = [w for w, r in self.rows.items() if r["level"] == "0"]

    @classmethod
    def fetch(cls, session, timeout=60):
        resp = session.get(WORDS_URL, headers={"User-Agent": "Mozilla/5.0"}, timeout=timeout)
        resp.raise_for_status()
        resp.encoding = "utf-8"
        return cls(resp.text)


def feedback(guess, answer):
    """G = green, y = yellow, . = grey; greens claim letters first."""
    res, left = [".", ".", ".", ".", "."], list(answer)
    for i in range(5):
        if guess[i] == answer[i]:
            res[i], left[i] = "G", None
    for i in range(5):
        if res[i] == "." and guess[i] in left:
            res[i] = "y"
            left[left.index(guess[i])] = None
    return "".join(res)


def hard_mode_ok(word, guess, result):
    """Can `word` still be played in hard mode after `guess` got `result`?"""
    letters, needed = list(word), defaultdict(int)
    for i, c in enumerate(result):
        if c == "G":
            if letters[i] != guess[i]:
                return False
            letters[i] = "-"
        elif c == "y":
            needed[guess[i]] += 1
    return all(letters.count(ch) >= n for ch, n in needed.items())


def entropy(probs):
    total = sum(probs)
    return sum((p / total) * math.log2(total / p) for p in probs if p > 0)


def est_guesses(bits, probs, round_idx, hard, penalty=LOSS_PENALTY):
    """Expected guesses still needed when `probs` are the possible answers' weights."""
    if bits == 0:
        return 1
    last_chance = round_idx == GUESSES - 2
    if len(probs) == 2 or last_chance:
        h = max(probs) / sum(probs)                 # chance the likelier answer is right
        if len(probs) == 2 and round_idx < GUESSES - 2:
            return 2 - h
        return 2 - h + 3 * penalty * (1 - h)
    lo_exp, hi_exp, hi_scale = CURVE[hard]
    f = 1 + 0.5 * bits ** lo_exp if bits <= 1 else 1.5 + hi_scale * (bits - 1) ** hi_exp
    return f + (penalty if round_idx + f >= GUESSES - 1 else 0)


def _lookahead(word, possible, p, round_idx, hard):
    """Score one candidate guess (lower is better) and return its feedback groups."""
    groups = {}
    for answer in possible:                         # insertion order = table order
        groups.setdefault(feedback(word, answer), []).append(answer)
    out = []
    for words in groups.values():
        probs = [p[w] for w in words]
        out.append({"words": words, "prob": sum(probs), "is_guess": words[0] == word,
                    "est": est_guesses(entropy(probs), probs, round_idx, hard)})
    if round_idx == GUESSES - 1:
        return 1 - p.get(word, 0), out
    return sum(g["prob"] * g["est"] for g in out) - p.get(word, 0), out


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def analyse(table, solution, guesses, hard):
    """
    Score a finished game. Returns a dict with per-guess lists `skill_by_round`
    and `luck_by_round` (None where WordleBot shows "—"), overall `skill` and
    `luck` (0-1) and the mode actually scored (`hard`), or None if the game
    can't be scored with this word table.
    """
    solution, guesses = solution.lower(), [g.lower() for g in guesses]
    rows = table.rows
    if (not guesses or rows.get(solution, {}).get("prior", 0) <= 0
            or any(g not in rows for g in guesses)):
        return None

    results = [feedback(g, solution) for g in guesses]
    # NYT's saved hardMode flag can disagree with how the game was played (it
    # reflects the setting, which can change mid-game). Like WordleBot's own
    # mode check, call it normal if any guess ignores the previous clue.
    if hard and not all(hard_mode_ok(guesses[k], guesses[k - 1], results[k - 1])
                        for k in range(1, len(guesses))):
        hard = False
    possible = [table.answers]
    for g, res in zip(guesses, results):
        possible.append([w for w in possible[-1] if feedback(g, w) == res])
    bits = [entropy([rows[w]["prior"] for w in m]) for m in possible]

    pool = list(dict.fromkeys(table.pool + guesses))
    skill, luck = [], []
    for r, g in enumerate(guesses):
        m = possible[r]
        total = sum(rows[w]["prior"] for w in m)
        p = {w: rows[w]["prior"] / total for w in m}
        if r > 0 and hard:
            pool = [w for w in pool if w == g or hard_mode_ok(w, guesses[r - 1], results[r - 1])]

        # ---- skill ("efficiency") ----
        groups = None
        if len(m) == len(table.answers):            # opener: precomputed averages
            col = 1 if hard else 0
            avg = {w: float(rows[w]["precomputedAverage"].split(",")[col]) for w in pool}
            best = min(avg.values())
            skill.append(1 - (avg[g] - best) / max(0.5, 1))
        elif p.get(g, 0) == 1:
            skill.append(1)
        elif r == GUESSES - 1:
            skill.append(p.get(g, 0) / max(p.values()))
        else:
            mine, groups = _lookahead(g, m, p, r, hard)
            best = min([mine] + [_lookahead(w, m, p, r, hard)[0] for w in pool if w != g])
            before = max(est_guesses(bits[r], list(p.values()), r - 1, hard), mine)
            skill.append(1 - (mine - best) / max(0.5, before - best))

        # ---- luck ----
        if len(m) <= 1 or (r > 0 and len(possible[r + 1]) == len(m)):
            luck.append(None)
            continue
        if r == 0:
            if results[0] == "GGGGG":
                luck.append(1)
                continue
            ev = [float(x) for x in rows[g]["entropyVec"].split(",")]
            pct = [float(x) for x in rows[g]["percentileVec"].split(",")]
            b = bisect.bisect_left(ev, js_round(100 * bits[1]) / 100)
        else:
            if groups is None:
                _, groups = _lookahead(g, m, p, r, hard)
            ordered = sorted(groups, key=lambda x: x["est"])          # stable, like JS
            ordered.sort(key=lambda x: not x["is_guess"])             # "you got it" first
            keep_first = 1 if ordered[0]["is_guess"] else 0
            merged = []
            for k, grp in enumerate(ordered):
                if k > keep_first and js_round(1000 * merged[-1]["est"]) == js_round(1000 * grp["est"]):
                    merged[-1] = {**merged[-1], "prob": merged[-1]["prob"] + grp["prob"],
                                  "words": merged[-1]["words"] + grp["words"]}
                else:
                    merged.append(dict(grp))
            pct, cum = [], 0
            for grp in merged:
                cum += grp["prob"]
                pct.append(100 * cum)
            b = next(k for k, grp in enumerate(merged) if solution in grp["words"])
        below = pct[b - 1] if b >= 1 else 0
        above = pct[b] if b < len(pct) else 100
        luck.append(1 - (below + above) / 200)

    return {
        "hard": hard,
        "skill_by_round": skill,
        "luck_by_round": luck,
        "skill": _mean(skill[1:] if len(skill) > 1 else skill),
        "luck": _mean(luck),
    }
