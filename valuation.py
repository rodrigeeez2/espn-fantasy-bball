"""
Player value methods for MR-Stats.

Every method returns, for each player, a z-score per league category and one overall value.
Higher is always better (turnovers are flipped). Percentages use "impact":
(player's % - pool %) x player's attempts, so volume matters.

Methods
- MR-Stats (current): the original app method. Pool = rostered players + free agents playing 8+ min,
  overall value = SUM of category z-scores.
- Basketball Monster-style: classic z-scores against your league's rostered-size pool
  (teams x roster spots, picked iteratively), overall value = AVERAGE of category z-scores.
- DURANT-style H2H: Josh Lloyd's published approach as best we can reproduce it. Each category is
  reshaped with a Yeo-Johnson transform (tames long tails like blocks), then standardised, weighted
  with his H2H weights, turnovers excluded, and optionally "Minus 1" (drop the player's weakest category).
  Lloyd doesn't publish every setting, so this is an approximation, not his exact numbers.
- G-score (H2H): Zach Rosenof's variant of z-scores that adds week-to-week randomness to the spread,
  which down-weights volatile categories (steals especially). Weekly variance is estimated, since ESPN
  doesn't give game-by-game spreads.
"""
import math

import numpy as np
from scipy import stats as sps

from fantasy import PCT_PARTS

METHODS = ["MR-Stats (current)", "Basketball Monster-style", "DURANT-style H2H", "G-score (H2H)"]

METHOD_HELP = {
    "MR-Stats (current)": "Your original MR-Stats values: z-scores against all rostered players + active free agents, added up.",
    "Basketball Monster-style": "Classic z-scores against the players a league your size would roster, averaged across "
                                "categories. Numbers land on a similar scale to Basketball Monster's Value column.",
    "DURANT-style H2H": "Josh Lloyd's DURANT H2H idea: reshape each category so one extreme stat can't dominate, weight "
                        "categories for H2H (PTS 1.0, REB 0.94, AST 0.75, others 0.6), ignore turnovers, and optionally "
                        "drop each player's weakest category. An approximation of his published method.",
    "G-score (H2H)": "Z-scores that account for week-to-week randomness (Rosenof). Volatile categories like steals count "
                     "less, steady ones like points and FT% count more. Built for head-to-head.",
}

DURANT_H2H_WEIGHTS = {"PTS": 1.0, "REB": 0.94, "AST": 0.75, "FG%": 0.6, "FT%": 0.6, "3PM": 0.6, "BLK": 0.6,
                      "STL": 0.6, "TO": 0.0}
# game-to-game variance multipliers (variance ~ k x mean) used for G-score's weekly noise estimate
GAME_NOISE = {"PTS": 2.5, "REB": 1.4, "AST": 1.4, "3PM": 1.3, "STL": 1.1, "BLK": 1.2, "TO": 1.2,
              "OREB": 1.3, "DREB": 1.3}
GAMES_PER_WEEK = 3.5


def _players(ctx, extra):
    seen, out = set(), []
    for p in [p for t in ctx.teams for p in t.roster] + list(extra):
        if id(p) not in seen:
            seen.add(id(p))
            out.append(p)
    return out


def _base_pool(ctx, players):
    pool = [p for p in players if ctx.avg(p) and ctx.avg(p).get("MIN", 0) >= 8]
    return pool or [p for p in players if ctx.avg(p)]


def _raw(ctx, players, cats, lg_pct):
    """Matrix of per-game raw values (rows = players, cols = cats); percentages as impact."""
    m = np.zeros((len(players), len(cats)))
    for i, p in enumerate(players):
        a = ctx.avg(p) or {}
        for j, c in enumerate(cats):
            if c in PCT_PARTS:
                mk, at = PCT_PARTS[c]
                m[i, j] = a.get(mk, 0) - lg_pct[c] * a.get(at, 0)
            else:
                m[i, j] = a.get(c, 0)
    return m


def _lg_pct(ctx, pool, cats):
    out = {}
    for c in cats:
        if c in PCT_PARTS:
            mk, at = PCT_PARTS[c]
            tm = sum((ctx.avg(p) or {}).get(mk, 0) for p in pool)
            ta = sum((ctx.avg(p) or {}).get(at, 0) for p in pool)
            out[c] = tm / ta if ta else 0.0
    return out


def _sign(ctx, cats):
    return np.array([-1.0 if c in ctx.reverse else 1.0 for c in cats])


def _zscores(ctx, players, pool, cats, extra_var=None):
    """z = (x - mean_pool) / sd (sd optionally widened by extra variance). Returns matrix for players."""
    lg = _lg_pct(ctx, pool, cats)
    xp = _raw(ctx, pool, cats, lg)
    mean, sd = xp.mean(axis=0), xp.std(axis=0)
    if extra_var is not None:
        sd = np.sqrt(sd ** 2 + extra_var(pool, lg))
    sd[sd == 0] = 1.0
    x = _raw(ctx, players, cats, lg)
    return (x - mean) / sd * _sign(ctx, cats)


def _league_pool_size(ctx):
    active = getattr(ctx, "roster_limits", (13, 1, ""))[0] or 13
    return max(len(ctx.teams) * active, 24)


def _iterative(ctx, players, cats, extra_var=None, rounds=3):
    """Classic approach: z-scores against the top-N players, where N = what a league your size rosters."""
    base = _base_pool(ctx, players)
    n = min(len(base), _league_pool_size(ctx))
    pool = base
    for _ in range(rounds):
        z = _zscores(ctx, base, pool, cats, extra_var)
        order = np.argsort(-z.mean(axis=1))
        pool = [base[i] for i in order[:n]]
    return _zscores(ctx, players, pool, cats, extra_var)


def _gscore_extra_var(ctx, cats):
    def extra(pool, lg):
        out = np.zeros(len(cats))
        kappa = 2 * 13 / (2 * 13 - 1)
        for j, c in enumerate(cats):
            v = []
            for p in pool:
                a = ctx.avg(p) or {}
                if c in PCT_PARTS:
                    mk, at = PCT_PARTS[c]
                    att = a.get(at, 0)
                    r = a.get(mk, 0) / att if att else 0
                    v.append(att * r * (1 - r))  # binomial variance of makes per game
                else:
                    v.append(GAME_NOISE.get(c, 1.3) * max(a.get(c, 0), 0))
            out[j] = kappa * (sum(v) / len(v)) / GAMES_PER_WEEK  # per-game scale, averaged over a week
        return out
    return extra


def _durant(ctx, players, cats, minus_one=True):
    base = _base_pool(ctx, players)
    lg = _lg_pct(ctx, base, cats)
    xp = _raw(ctx, base, cats, lg)
    xa = _raw(ctx, players, cats, lg)
    sign = _sign(ctx, cats)
    z = np.zeros((len(players), len(cats)))
    for j, c in enumerate(cats):
        col_pool, col_all = xp[:, j] * sign[j], xa[:, j] * sign[j]
        try:
            if np.ptp(col_pool) == 0:
                raise ValueError
            tp, lam = sps.yeojohnson(col_pool)
            ta = sps.yeojohnson(col_all, lmbda=lam)
        except Exception:
            tp, ta = col_pool, col_all
        mu, sd = tp.mean(), tp.std() or 1.0
        z[:, j] = (ta - mu) / sd
    w = np.array([DURANT_H2H_WEIGHTS.get(c, 0.6) for c in cats])
    return z, w, minus_one


def compute(ctx, method, extra_players=(), minus_one=True):
    """Returns ({id(player): {cat: z}}, {id(player): overall value})."""
    cats = list(ctx.cats)
    players = _players(ctx, extra_players)
    if not players:
        return {}, {}
    z_out, v_out = {}, {}
    if method == "DURANT-style H2H":
        z, w, m1 = _durant(ctx, players, cats, minus_one)
        for i, p in enumerate(players):
            if not ctx.avg(p):
                z_out[id(p)], v_out[id(p)] = {c: 0.0 for c in cats}, 0.0
                continue
            keep = w > 0
            if m1 and keep.sum() > 1:
                contrib = np.where(keep, z[i] * w, np.inf)
                keep = keep.copy()
                keep[int(np.argmin(contrib))] = False
            v_out[id(p)] = float((z[i] * w)[keep].sum() / w[keep].sum()) if keep.any() else 0.0
            z_out[id(p)] = {c: float(z[i, j] * w[j]) for j, c in enumerate(cats)}
        return z_out, v_out
    if method == "G-score (H2H)":
        z = _iterative(ctx, players, cats, extra_var=_gscore_extra_var(ctx, cats))
    else:  # Basketball Monster-style
        z = _iterative(ctx, players, cats)
    for i, p in enumerate(players):
        if not ctx.avg(p):
            z_out[id(p)], v_out[id(p)] = {c: 0.0 for c in cats}, 0.0
            continue
        z_out[id(p)] = {c: float(z[i, j]) for j, c in enumerate(cats)}
        v_out[id(p)] = float(z[i].mean())
    return z_out, v_out


def category_weights_note(method):
    if method == "DURANT-style H2H":
        return ", ".join(f"{c} {w:g}" for c, w in DURANT_H2H_WEIGHTS.items())
    return "all categories weighted equally"


def sanity(values):
    xs = [v for v in values.values() if not math.isnan(v)]
    return (min(xs), max(xs)) if xs else (0, 0)
