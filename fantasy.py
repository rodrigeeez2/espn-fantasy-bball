#!/usr/bin/env python3
"""
MR-Stats - fantasy basketball reports for an ESPN H2H categories league.

Usage (inside the project folder, with the venv active):
    python fantasy.py            # everything
    python fantasy.py fa         # free-agent finder
    python fantasy.py matchup    # this week's matchup preview
    python fantasy.py week       # the week ahead + next opponent
    python fantasy.py teams      # strengths & weaknesses for every team

Assumptions: matchups run Monday-Sunday, and daily lineups are capped at your
number of starting slots (positions are ignored). Values use each player's
last-15-day averages when available, otherwise season averages.
"""
import os
import sys
import math
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

from dotenv import load_dotenv
from espn_api.basketball import League
from espn_api.basketball.constant import STATS_MAP, PRO_TEAM_MAP

# ---- your league -------------------------------------------------------------
LEAGUE_ID = 232940
YEAR = 2027
MY_TEAM_ID = 3
# ------------------------------------------------------------------------------

DEFAULT_CATS = ["FG%", "FT%", "3PM", "REB", "AST", "STL", "BLK", "TO", "PTS"]
PCT_PARTS = {"FG%": ("FGM", "FGA"), "FT%": ("FTM", "FTA"), "3PT%": ("3PM", "3PA")}
OUT = {"OUT", "SUSPENSION", "INJURY_RESERVE"}
STATUS_SHORT = {"DAY_TO_DAY": "DTD", "OUT": "OUT", "SUSPENSION": "SUS",
                "INJURY_RESERVE": "IR", "QUESTIONABLE": "Q", "PROBABLE": "P"}


# ============================== setup =========================================

def connect():
    env = Path(__file__).parent / ".env"
    load_dotenv(env)
    if not os.getenv("ESPN_S2") or not os.getenv("ESPN_SWID"):
        sys.exit("No cookies found. Run `python main.py` first to set them up.")
    print("Loading league from ESPN...")
    return League(league_id=LEAGUE_ID, year=YEAR,
                  espn_s2=os.getenv("ESPN_S2"), swid=os.getenv("ESPN_SWID"))


def league_categories(league):
    items = getattr(league.settings, "_raw_scoring_settings", {}).get("scoringItems", [])
    cats, reverse = [], set()
    for it in items:
        name = STATS_MAP.get(str(it.get("statId")))
        if not name or name in cats:
            continue
        cats.append(name)
        if it.get("isReverseItem"):
            reverse.add(name)
    if not cats:
        cats, reverse = list(DEFAULT_CATS), {"TO"}
    return cats, reverse


def status(p):
    return (getattr(p, "injuryStatus", None) or "ACTIVE").upper()


def short_status(p):
    return STATUS_SHORT.get(status(p), "")


def is_out(p):
    return status(p) in OUT or getattr(p, "lineupSlot", "") == "IR"


def name_of(team):
    name = getattr(team, "team_name", None)
    return name if name is not None else "?"


def cut(s, n):
    s = str(s)
    return s if len(s) <= n else s[: n - 1] + "."


def header(title):
    print("\n" + "=" * 78)
    print(" " + title)
    print("=" * 78)


# ============================== stats =========================================

class Ctx:
    """Everything the reports share: categories, player averages, z-scores, schedule."""

    def __init__(self, league):
        self.league = league
        self.cats, self.reverse = league_categories(league)
        self.now = datetime.now()
        self.sched = self._build_schedule()
        self.teams = league.teams
        self.me = next(t for t in self.teams if t.team_id == MY_TEAM_ID)
        self.slots = self._starting_slots()
        self.fas = []
        self.avg_cache = {}
        self.z = {}
        self.value = {}

    # --- schedule ---
    def _build_schedule(self):
        sched = {}
        for team_id, periods in (getattr(self.league, "pro_schedule", {}) or {}).items():
            abbrev = PRO_TEAM_MAP.get(int(team_id))
            games = []
            for glist in periods.values():
                for g in glist:
                    home = g["homeProTeamId"] == int(team_id)
                    opp = g["awayProTeamId"] if home else g["homeProTeamId"]
                    when = datetime.fromtimestamp(g["date"] / 1000)
                    games.append((when, ("" if home else "@") + PRO_TEAM_MAP.get(opp, "?")))
            sched[abbrev] = sorted(set(games))
        return sched

    def games(self, p, start, end):
        return [g for g in self.sched.get(p.proTeam, []) if start <= g[0] <= end]

    def _starting_slots(self):
        n = sum(1 for p in self.me.roster if getattr(p, "lineupSlot", "") not in ("BE", "IR", ""))
        return n if n >= 5 else 10

    # --- per-game averages ---
    def avg(self, p):
        key = getattr(p, "playerId", id(p))
        if key in self.avg_cache:
            return self.avg_cache[key]
        result = {}
        for split, min_gp in ((f"{YEAR}_last_15", 3), (f"{YEAR}_total", 1), (f"{YEAR}_projected", 0)):
            s = p.stats.get(split) or {}
            a, tot = s.get("avg"), s.get("total") or {}
            if a and (tot.get("GP", min_gp) >= min_gp):
                result = a
                break
        self.avg_cache[key] = result
        return result

    def components(self):
        need = set()
        for c in self.cats:
            need.update(PCT_PARTS.get(c, (c,)))
        return need

    # --- z-scores across every rostered player + free agents ---
    def compute_values(self, extra_players=()):
        pool = [p for t in self.teams for p in t.roster] + list(extra_players)
        pool = [p for p in pool if self.avg(p) and self.avg(p).get("MIN", 0) >= 8] or \
               [p for p in pool if self.avg(p)]
        if not pool:
            return
        stats = {}
        for c in self.cats:
            if c in PCT_PARTS:
                m, a = PCT_PARTS[c]
                tm = sum(self.avg(p).get(m, 0) for p in pool)
                ta = sum(self.avg(p).get(a, 0) for p in pool)
                lg = tm / ta if ta else 0
                stats[c] = ("pct", lg, [self.avg(p).get(m, 0) - lg * self.avg(p).get(a, 0) for p in pool])
            else:
                stats[c] = ("cnt", 0, [self.avg(p).get(c, 0) for p in pool])
        dist = {}
        for c, (_, lg, vals) in stats.items():
            mean = sum(vals) / len(vals)
            sd = math.sqrt(sum((v - mean) ** 2 for v in vals) / len(vals)) or 1
            dist[c] = (lg, mean, sd)
        self.dist = dist
        everyone = {id(p): p for p in list(pool) + list(extra_players)
                    + [p for t in self.teams for p in t.roster]}
        for p in everyone.values():
            self.z[id(p)] = self.player_z(p)
            self.value[id(p)] = sum(self.z[id(p)].values())

    def player_z(self, p):
        a = self.avg(p)
        if not a:
            return {c: 0.0 for c in self.cats}
        out = {}
        for c in self.cats:
            lg, mean, sd = self.dist[c]
            if c in PCT_PARTS:
                m, att = PCT_PARTS[c]
                raw = a.get(m, 0) - lg * a.get(att, 0)
            else:
                raw = a.get(c, 0)
            z = (raw - mean) / sd
            out[c] = -z if c in self.reverse else z
        return out

    def val(self, p):
        return self.value.get(id(p), 0.0)

    # --- team production ---
    def team_per_game(self, team):
        """Per-game category line for a team's best healthy players (starting slots)."""
        healthy = sorted([p for p in team.roster if not is_out(p) and self.avg(p)],
                         key=self.val, reverse=True)[: self.slots]
        return self._sum(healthy)

    def _sum(self, players, totals=None):
        totals = totals if totals is not None else defaultdict(float)
        for p in players:
            a = self.avg(p)
            for s in self.components():
                totals[s] += a.get(s, 0)
        return totals

    def project(self, team, start, end):
        """Lineup-capped projection between two datetimes. Returns (totals, games_used, games_possible)."""
        totals, used, possible = defaultdict(float), 0, 0
        day = start.date()
        while day <= end.date():
            playing = []
            for p in team.roster:
                if is_out(p) or not self.avg(p):
                    continue
                if any(g[0].date() == day for g in self.games(p, start, end)):
                    playing.append(p)
            possible += len(playing)
            starters = sorted(playing, key=self.val, reverse=True)[: self.slots]
            used += len(starters)
            self._sum(starters, totals)
            day += timedelta(days=1)
        return totals, used, possible

    def cat_value(self, totals, c):
        if c in PCT_PARTS:
            m, a = PCT_PARTS[c]
            return totals[m] / totals[a] if totals[a] else 0.0
        return totals[c]

    def better(self, c, x, y):
        """1 if x wins category c, -1 if y wins, 0 if tied."""
        if abs(x - y) < 1e-9:
            return 0
        if c in self.reverse:
            return 1 if x < y else -1
        return 1 if x > y else -1


def fmt(c, v):
    if c in PCT_PARTS:
        return f"{v:.3f}"[1:] if 0 <= v < 1 else f"{v:.3f}"
    return f"{v:.1f}" if abs(v) < 100 else f"{v:.0f}"


def matchup_window(now):
    start = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=6, hours=23, minutes=59, seconds=59)
    return start, end


def opponent(team, period):
    """Opponent for a 1-based matchup period, or None."""
    if not (1 <= period <= len(team.schedule)):
        return None
    m = team.schedule[period - 1]
    home, away = m.home_team, m.away_team
    opp = away if getattr(home, "team_id", home) == team.team_id else home
    return opp if hasattr(opp, "roster") else None


# ============================== reports =======================================

def compute_ranks(ctx):
    lines = {t.team_id: ctx.team_per_game(t) for t in ctx.teams}
    ranks = {t.team_id: {} for t in ctx.teams}
    for c in ctx.cats:
        ordered = sorted(ctx.teams, key=lambda t: ctx.cat_value(lines[t.team_id], c),
                         reverse=c not in ctx.reverse)
        for i, t in enumerate(ordered, 1):
            ranks[t.team_id][c] = i
    return ranks


def report_teams(ctx, ranks):
    header("STRENGTHS & WEAKNESSES - every team (rank 1 = best in league)")

    print(f"\n{'Team':<20}{'W-L-T':>7} " + "".join(f"{c:>5}" for c in ctx.cats) + "  Avg")
    by_avg = sorted(ctx.teams, key=lambda t: sum(ranks[t.team_id].values()) / len(ctx.cats))
    for t in by_avg:
        r = ranks[t.team_id]
        rec = f"{t.wins}-{t.losses}-{t.ties}"
        star = "*" if t.team_id == MY_TEAM_ID else " "
        print(f"{star}{cut(name_of(t), 19):<19}{rec:>7} " + "".join(f"{r[c]:>5}" for c in ctx.cats)
              + f"{sum(r.values()) / len(ctx.cats):>5.1f}")
    print("  (* = you. Sorted by average category rank, based on current healthy rosters.)")

    print()
    for t in by_avg:
        r = ranks[t.team_id]
        best = sorted(ctx.cats, key=lambda c: r[c])[:3]
        worst = sorted(ctx.cats, key=lambda c: -r[c])[:3]
        punt = [c for c in ctx.cats if r[c] >= len(ctx.teams) - 1]
        print(f"{'>> ' if t.team_id == MY_TEAM_ID else '   '}{name_of(t)}")
        print(f"     Strong: " + ", ".join(f"{c} (#{r[c]})" for c in best))
        print(f"     Weak:   " + ", ".join(f"{c} (#{r[c]})" for c in worst)
              + (f"   <- looks like a punt: {', '.join(punt)}" if len(punt) >= 2 else ""))
        hurt = [p.name for p in t.roster if is_out(p)]
        if hurt:
            print(f"     Out:    {', '.join(hurt)}")


def report_free_agents(ctx, ranks):
    header("FREE-AGENT FINDER")
    now = ctx.now
    week_end = now + timedelta(days=7)
    my_ranks = ranks[MY_TEAM_ID]
    weak = sorted(ctx.cats, key=lambda c: -my_ranks[c])[:3]
    fas = [p for p in ctx.fas if not is_out(p) and ctx.avg(p)]

    def helps(p):
        z = ctx.z.get(id(p), {})
        return ", ".join(c for c in sorted(z, key=z.get, reverse=True)[:3] if z[c] > 0.3)

    def row(p, extra=""):
        g = len(ctx.games(p, now, week_end))
        st = short_status(p)
        print(f"  {cut(p.name, 22):<22} {p.position:<3} {p.proTeam:<4} {st:<4}"
              f"{ctx.val(p):>6.2f} {g:>4}   {helps(p)}{extra}")

    cols = f"  {'Player':<22} {'Pos':<3} {'Tm':<4} {'St':<4}{'Value':>6} {'Gms':>4}   Helps in"
    print("\nBest available overall (Value = total z-score per game; Gms = next 7 days)")
    print(cols)
    for p in sorted(fas, key=ctx.val, reverse=True)[:15]:
        row(p)

    print("\nBest streamers this week (per-game value x games in the next 7 days)")
    print(cols)
    for p in sorted(fas, key=lambda p: max(ctx.val(p), 0) * len(ctx.games(p, now, week_end)), reverse=True)[:8]:
        row(p)

    print(f"\nTargets for your weakest categories: {', '.join(weak)}")
    for c in weak:
        top = sorted(fas, key=lambda p: ctx.z.get(id(p), {}).get(c, 0), reverse=True)[:4]
        print(f"  {c:<4}: " + " | ".join(f"{p.name} ({fmt(c, ctx.cat_value(ctx._sum([p]), c))})" for p in top))

    print("\nYour lowest-value players (drop candidates, excluding injured/IR):")
    mine = sorted([p for p in ctx.me.roster if not is_out(p)], key=ctx.val)[:4]
    for p in mine:
        row(p)


def report_matchup(ctx):
    cmp = ctx.league.currentMatchupPeriod
    opp = opponent(ctx.me, cmp)
    header(f"MATCHUP PREVIEW - week {cmp}: {name_of(ctx.me)} vs {name_of(opp) if opp else '?'}")
    if not opp:
        print("Couldn't find this week's opponent.")
        return
    start, end = matchup_window(ctx.now)
    now = ctx.now

    live = {}
    try:
        for b in ctx.league.box_scores():
            for side in ("home", "away"):
                t = getattr(b, f"{side}_team")
                if getattr(t, "team_id", t) in (ctx.me.team_id, opp.team_id):
                    live[getattr(t, "team_id", t)] = {k: v.get("value", 0) for k, v in getattr(b, f"{side}_stats", {}).items()}
    except Exception as e:  # live scores are a bonus, not required
        print(f"(Live scores unavailable: {e})")

    rest_me, used_me, poss_me = ctx.project(ctx.me, now, end)
    rest_op, used_op, poss_op = ctx.project(opp, now, end)
    sofar_me, _, _ = ctx.project(ctx.me, start, now)  # used to weight live percentages
    sofar_op, _, _ = ctx.project(opp, start, now)

    def final(team_id, rest, sofar, c):
        cur = live.get(team_id, {}).get(c)
        if cur is None:
            return None, ctx.cat_value(rest, c)
        if c in PCT_PARTS:
            m, a = PCT_PARTS[c]
            att = sofar[a] + rest[a]
            return cur, ((cur * sofar[a] + rest[m]) / att) if att else cur
        return cur, cur + rest[c]

    print(f"\nGames left this week (lineup-capped): you {used_me} | them {used_op}"
          f"   (you have {poss_me - used_me} bench games that won't count)")
    print(f"\n  {'Cat':<5}{'You now':>9}{'Them now':>10}{'You proj':>10}{'Them proj':>11}   Edge")
    w = l = t = 0
    for c in ctx.cats:
        cm, fm = final(ctx.me.team_id, rest_me, sofar_me, c)
        co, fo = final(opp.team_id, rest_op, sofar_op, c)
        res = ctx.better(c, fm, fo)
        w, l, t = w + (res == 1), l + (res == -1), t + (res == 0)
        if c in PCT_PARTS:
            close = abs(fm - fo) < 0.010
        else:
            close = abs(fm - fo) / max(abs(fm), abs(fo), 1e-9) < 0.05
        edge = "TIE" if res == 0 else ("YOU" if res == 1 else "them")
        if res and close:
            edge += "  (toss-up)"
        now_m = fmt(c, cm) if cm is not None else "-"
        now_o = fmt(c, co) if co is not None else "-"
        print(f"  {c:<5}{now_m:>9}{now_o:>10}{fmt(c, fm):>10}{fmt(c, fo):>11}   {edge}")
    print(f"\n  Projected result: {w}-{l}-{t} {'(win)' if w > l else '(loss)' if l > w else '(tie)'}")
    print("  Toss-ups are where a streamer or lineup tweak can flip the week.")


def report_week(ctx):
    now = ctx.now
    days = [(now + timedelta(days=i)).date() for i in range(7)]
    end = datetime.combine(days[-1], datetime.max.time())
    header(f"THE WEEK AHEAD - {days[0]:%a %b %d} to {days[-1]:%a %b %d}")

    print(f"\n  {'Player':<20}{'St':<4}" + "".join(f"{d:%a%d}"[:5].rjust(6) for d in days) + "  Gms")
    players = sorted(ctx.me.roster, key=lambda p: (getattr(p, "lineupSlot", "") == "IR", -ctx.val(p)))
    per_day = defaultdict(int)
    for p in players:
        gm = {g[0].date(): g[1] for g in ctx.games(p, now, end)}
        cells = []
        for d in days:
            opp = gm.get(d, "")
            if opp and not is_out(p):
                per_day[d] += 1
            cells.append(opp[:5].rjust(6) if opp else "     -")
        st = "IR" if getattr(p, "lineupSlot", "") == "IR" else short_status(p)
        print(f"  {cut(p.name, 19):<20}{st:<4}" + "".join(cells) + f"{len(gm):>5}")
    print(f"  {'Players w/ a game':<24}" + "".join(f"{per_day[d]:>6}" for d in days))
    print(f"  {'Starting slots':<24}" + "".join(f"{ctx.slots:>6}" for d in days))
    light = [f"{d:%a}" for d in days if per_day[d] < ctx.slots]
    heavy = [f"{d:%a}" for d in days if per_day[d] > ctx.slots]
    if light:
        print(f"\n  Open slots on: {', '.join(light)} -> best days to stream a free agent.")
    if heavy:
        print(f"  Too many games on: {', '.join(heavy)} -> some of your players will sit; set lineups.")
    hurt = [f"{p.name} ({short_status(p) or 'IR'})" for p in ctx.me.roster
            if is_out(p) or short_status(p) == "DTD"]
    if hurt:
        print(f"  Injury watch: {', '.join(hurt)}")

    # Next week's opponent
    nxt = ctx.league.currentMatchupPeriod + 1
    opp = opponent(ctx.me, nxt)
    if not opp:
        return
    s, _ = matchup_window(ctx.now + timedelta(days=7))
    e = s + timedelta(days=6, hours=23, minutes=59)
    me_p, me_g, _ = ctx.project(ctx.me, s, e)
    op_p, op_g, _ = ctx.project(opp, s, e)
    print(f"\n  NEXT MATCHUP (week {nxt}, {s:%b %d}-{e:%b %d}): vs {name_of(opp)} ({opp.wins}-{opp.losses}-{opp.ties})")
    print(f"  Games (lineup-capped): you {me_g} | them {op_g}")
    print(f"\n    {'Cat':<5}{'You':>9}{'Them':>9}   Edge")
    w = l = 0
    for c in ctx.cats:
        a, b = ctx.cat_value(me_p, c), ctx.cat_value(op_p, c)
        r = ctx.better(c, a, b)
        w, l = w + (r == 1), l + (r == -1)
        print(f"    {c:<5}{fmt(c, a):>9}{fmt(c, b):>9}   {'YOU' if r == 1 else 'them' if r == -1 else 'TIE'}")
    print(f"\n  Early projection: {w}-{l}-{len(ctx.cats) - w - l}")


# ============================== main ==========================================

def main():
    what = (sys.argv[1] if len(sys.argv) > 1 else "all").lower()
    if what not in ("all", "fa", "matchup", "week", "teams"):
        sys.exit(__doc__)
    league = connect()
    ctx = Ctx(league)
    if what in ("all", "fa"):
        print("Loading free agents...")
        ctx.fas = league.free_agents(size=150)
    ctx.compute_values(ctx.fas)

    print(f"\n{league.settings.name} - categories: {', '.join(ctx.cats)}")
    ranks = compute_ranks(ctx)
    if what in ("all", "teams"):
        report_teams(ctx, ranks)
    if what in ("all", "fa"):
        report_free_agents(ctx, ranks)
    if what in ("all", "matchup"):
        report_matchup(ctx)
    if what in ("all", "week"):
        report_week(ctx)
    print()


if __name__ == "__main__":
    main()
