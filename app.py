"""
MR-Stats web app. Start it with:   streamlit run app.py
It opens in your browser at http://localhost:8501
"""
import os
import time

# Always use Pacific time, even on a cloud server (which runs on UTC), so game days and
# Monday-Sunday matchup weeks line up with ESPN.
os.environ["TZ"] = os.getenv("APP_TIMEZONE", "America/Los_Angeles")
if hasattr(time, "tzset"):
    time.tzset()

import hmac  # noqa: E402
import html  # noqa: E402
import json  # noqa: E402
import math  # noqa: E402
import types  # noqa: E402
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import streamlit as st
from dotenv import load_dotenv

import fantasy as F
import valuation as V

st.set_page_config(page_title="MR-Stats", page_icon="🏀", layout="wide")

GREEN = "background-color: rgba(34,197,94,0.28)"
RED = "background-color: rgba(239,68,68,0.28)"
YELLOW = "background-color: rgba(234,179,8,0.28)"


CAT_ORDER = ["FG%", "FT%", "3PT%", "3PM", "PTS", "REB", "OREB", "DREB", "AST", "STL", "BLK", "TO", "A/TO", "DD", "TD"]

CSS = """
<style>
.mr-card{border:1px solid rgba(128,128,128,.25);border-radius:18px;padding:22px 26px;margin:4px 0 18px;
  background:linear-gradient(180deg,rgba(128,128,128,.08),rgba(128,128,128,.02))}
.mr-week{text-align:center;font-size:.78rem;letter-spacing:.1em;text-transform:uppercase;opacity:.6;margin-bottom:10px}
.mr-teams{display:flex;justify-content:space-between;align-items:center;gap:12px}
.mr-team{font-size:1.45rem;font-weight:800;line-height:1.2}
.mr-team.right{text-align:right}
.mr-rec{font-size:.85rem;font-weight:500;opacity:.6}
.mr-vs{font-weight:700;opacity:.45;letter-spacing:.1em}
.mr-scores{display:flex;justify-content:center;flex-wrap:wrap;gap:56px;margin-top:18px;text-align:center}
.mr-label{font-size:.72rem;letter-spacing:.1em;text-transform:uppercase;opacity:.6;margin-bottom:2px}
.mr-big{font-size:2.5rem;font-weight:800;line-height:1.1;font-variant-numeric:tabular-nums}
.mr-dim{opacity:.4;font-weight:500}
.mr-big .mr-dim{font-size:1.2rem}
.mr-badge{display:inline-block;padding:3px 11px;border-radius:999px;font-size:.78rem;font-weight:700;margin-top:6px;white-space:nowrap}
.mr-badge.win{background:rgba(34,197,94,.18);color:#22c55e}
.mr-badge.loss{background:rgba(239,68,68,.18);color:#f05252}
.mr-badge.toss{background:rgba(234,179,8,.18);color:#d4a106}
.mr-summary{margin:18px auto 0;max-width:760px;text-align:center;font-size:1.02rem;line-height:1.55;opacity:.92}
.mr-cats{border:1px solid rgba(128,128,128,.25);border-radius:18px;overflow:hidden;margin-bottom:14px}
.mr-row{display:grid;grid-template-columns:100px 1fr 1fr 1.3fr 120px;align-items:center;gap:14px;
  padding:13px 20px;border-top:1px solid rgba(128,128,128,.14)}
.mr-row.past{grid-template-columns:100px 1.2fr 1fr 110px}
.mr-row.future{grid-template-columns:100px 1.1fr 1.3fr 120px}
.mr-row.head{border-top:none;font-size:.7rem;text-transform:uppercase;letter-spacing:.09em;opacity:.6;
  padding:11px 20px;background:rgba(128,128,128,.06)}
.mr-cat{font-weight:800;font-size:1.05rem}
.mr-sub{font-size:.68rem;font-weight:500;opacity:.55}
.mr-pair{font-size:1.02rem;font-variant-numeric:tabular-nums}
.mr-pair .lead{font-weight:800}
.mr-pair .trail{opacity:.55}
.mr-bar{height:8px;border-radius:999px;background:rgba(239,68,68,.35);overflow:hidden}
.mr-bar>div{height:100%;background:#22c55e;border-radius:999px}
.mr-pct{font-size:.72rem;opacity:.65;margin-top:5px}
@media (max-width:760px){
  .mr-row{grid-template-columns:62px 1fr 1fr 96px;gap:8px;padding:11px 12px}
  .mr-hide-sm{display:none}
  .mr-row.past{grid-template-columns:62px 1.3fr 1fr 70px}
  .mr-row.future{grid-template-columns:62px 1fr 96px}
  .mr-scores{gap:28px}.mr-big{font-size:1.9rem}.mr-team{font-size:1.1rem}
}
</style>
"""


# ------------------------------------------------------------------ data load

@st.cache_resource(ttl=900, show_spinner="Loading your league from ESPN...")
def load_league():
    league = F.connect()
    ctx = F.Ctx(league)
    ctx.fas = league.free_agents(size=150)
    ctx.compute_values(ctx.fas)
    ctx.cats = sorted(ctx.cats, key=lambda c: CAT_ORDER.index(c) if c in CAT_ORDER else 99)
    ctx.roster_limits = roster_limits(league, ctx.me)
    ctx.ranks = F.compute_ranks(ctx)
    ctx.method_cache = {"MR-Stats (current)": (dict(ctx.z), dict(ctx.value), ctx.ranks)}
    ctx.method, ctx.method_key = "MR-Stats (current)", "MR-Stats (current)"
    ctx.loaded_at = datetime.now()
    return ctx


def apply_method(ctx, method, minus_one=True):
    """Switch every player value in the app to the chosen method (computed once, then cached)."""
    key = f"{method}|m1={minus_one}" if method == "DURANT-style H2H" else method
    if key not in ctx.method_cache:
        z, v = V.compute(ctx, method, ctx.fas, minus_one=minus_one)
        ctx.z, ctx.value = z, v
        ctx.method_cache[key] = (z, v, F.compute_ranks(ctx))
    ctx.z, ctx.value, ctx.ranks = ctx.method_cache[key]
    ctx.method, ctx.method_key = method, key


def roster_limits(league, me):
    """(active roster spots, IL spots, source). Reads ESPN's roster settings; falls back to your current roster."""
    try:
        data = league.espn_request.league_get(params={"view": "mSettings"})
        counts = data["settings"]["rosterSettings"]["lineupSlotCounts"]
        il = int(counts.get("13", counts.get(13, 0)))
        total = sum(int(v) for v in counts.values())
        if total - il > 0:
            return total - il, il, "league settings"
    except Exception:
        pass
    il = sum(1 for p in me.roster if getattr(p, "lineupSlot", "") == "IR")
    return len(me.roster) - il, max(il, 1), "estimated from your roster"


def password_ok():
    """If APP_PASSWORD is set (e.g. in Streamlit Cloud secrets), ask for it before showing anything."""
    pw = os.getenv("APP_PASSWORD")
    if not pw or st.session_state.get("pw_ok"):
        return True
    entered = st.text_input("Password", type="password", key="pw_try")
    if entered and hmac.compare_digest(entered, pw):
        st.session_state.pw_ok = True
        st.rerun()
    elif entered:
        st.error("Wrong password.")
    return False


def cookies_ok():
    load_dotenv(Path(__file__).parent / ".env")
    return os.getenv("ESPN_S2") and os.getenv("ESPN_SWID")


# ------------------------------------------------------------------ helpers

def live_scores(ctx, team_ids):
    live = {}
    try:
        for b in ctx.league.box_scores():
            for side in ("home", "away"):
                t = getattr(b, f"{side}_team")
                tid = getattr(t, "team_id", t)
                if tid in team_ids:
                    live[tid] = {k: v.get("value", 0) for k, v in getattr(b, f"{side}_stats", {}).items()}
    except Exception:
        pass
    return live


def edge_style(v):
    if v.startswith("YOU"):
        return GREEN
    if v.startswith("them"):
        return RED
    return YELLOW


def compare_rows(ctx, mine, theirs):
    rows, w, l, t = [], 0, 0, 0
    for c in ctx.cats:
        a, b = mine[c], theirs[c]
        r = ctx.better(c, a, b)
        close = abs(a - b) < 0.010 if c in F.PCT_PARTS else abs(a - b) / max(abs(a), abs(b), 1e-9) < 0.05
        edge = "TIE" if r == 0 else ("YOU" if r == 1 else "them")
        if r and close:
            edge += " (toss-up)"
        w, l, t = w + (r == 1), l + (r == -1), t + (r == 0)
        rows.append((c, a, b, edge))
    return rows, (w, l, t)


def record_text(w, l, t):
    verdict = "win" if w > l else "loss" if l > w else "tie"
    return f"{w}-{l}-{t} ({verdict})"


# ------------------------------------------------------------------ tabs

BENCH_SLOTS = {12, 13}  # BE, IR


@st.cache_data(ttl=120, show_spinner="Getting live stats from ESPN...")
def live_totals(_ctx, team_ids, period, today_sp, days_in):
    """Add up actual stats of players in ACTIVE lineup slots for every day of this matchup so far.
    This is how ESPN's live matchup view is built; its cumulative total only updates after each day ends."""
    league = _ctx.league
    totals = {tid: {} for tid in team_ids}
    filters = {"schedule": {"filterMatchupPeriodIds": {"value": [period]}}}
    for sp in range(max(today_sp - days_in, 1), today_sp + 1):
        data = league.espn_request.league_get(
            params={"view": ["mMatchupScore", "mScoreboard"], "scoringPeriodId": sp},
            headers={"x-fantasy-filter": json.dumps(filters)})
        for m in data.get("schedule", []):
            for side in ("home", "away"):
                t = m.get(side) or {}
                tid = t.get("teamId")
                if tid not in totals:
                    continue
                for e in (t.get("rosterForCurrentScoringPeriod") or {}).get("entries", []):
                    if e.get("lineupSlotId") in BENCH_SLOTS:
                        continue
                    player = (e.get("playerPoolEntry") or {}).get("player") or e.get("player") or {}
                    for split in player.get("stats", []):
                        if (split.get("statSourceId") == 0 and split.get("scoringPeriodId") == sp
                                and split.get("statSplitTypeId", 5) == 5):
                            for k, v in (split.get("stats") or {}).items():
                                name = F.STATS_MAP.get(str(k))
                                if name:
                                    totals[tid][name] = totals[tid].get(name, 0) + v
    return totals


def project_detail(ctx, team, start, end):
    """Lineup-capped projection that also tracks how many games each player gets."""
    totals, used, possible, per = defaultdict(float), 0, 0, defaultdict(int)
    day = start.date()
    while day <= end.date():
        playing = [p for p in team.roster
                   if not F.is_out(p) and ctx.avg(p)
                   and any(g[0].date() == day for g in ctx.games(p, start, end))]
        possible += len(playing)
        for p in sorted(playing, key=ctx.val, reverse=True)[: ctx.slots]:
            per[id(p)] += 1
            used += 1
            ctx._sum([p], totals)
        day += timedelta(days=1)
    return totals, used, possible, per


def _phi(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


NOISE = {"PTS": 2.5, "REB": 1.4, "AST": 1.4, "3PM": 1.3, "STL": 1.1, "BLK": 1.2, "TO": 1.2}


def win_chance(ctx, c, mine, theirs, rest_me, rest_op, sofar_me, sofar_op):
    """Rough chance you win category c, from projected totals and how much is still to be played."""
    if c in F.PCT_PARTS:
        m, a = F.PCT_PARTS[c]

        def var(p, rest, sofar):
            att = sofar[a] + rest[a]
            return rest[a] * p * (1 - p) / att ** 2 if att else 0
        v = var(mine, rest_me, sofar_me) + var(theirs, rest_op, sofar_op)
    else:
        k = NOISE.get(c, 1.3)
        v = k * (rest_me[c] + rest_op[c])
    diff = (theirs - mine) if c in ctx.reverse else (mine - theirs)
    if v <= 0:
        return 1.0 if diff > 0 else 0.0 if diff < 0 else 0.5
    return _phi(diff / math.sqrt(v))


def fetch_period(ctx, team_ids, period, sps):
    """Real stats and games played by players in ACTIVE lineup slots, for the given scoring periods (days)."""
    totals = {tid: {} for tid in team_ids}
    games = {tid: 0 for tid in team_ids}
    filters = {"schedule": {"filterMatchupPeriodIds": {"value": [period]}}}
    for sp in sps:
        data = ctx.league.espn_request.league_get(
            params={"view": ["mMatchupScore", "mScoreboard"], "scoringPeriodId": sp},
            headers={"x-fantasy-filter": json.dumps(filters)})
        for m in data.get("schedule", []):
            for side in ("home", "away"):
                t = m.get(side) or {}
                tid = t.get("teamId")
                if tid not in totals:
                    continue
                for e in (t.get("rosterForCurrentScoringPeriod") or {}).get("entries", []):
                    if e.get("lineupSlotId") in BENCH_SLOTS:
                        continue
                    player = (e.get("playerPoolEntry") or {}).get("player") or e.get("player") or {}
                    for split in player.get("stats", []):
                        if (split.get("statSourceId") == 0 and split.get("scoringPeriodId") == sp
                                and split.get("statSplitTypeId", 5) == 5):
                            stats = split.get("stats") or {}
                            gp = stats.get("42", stats.get(42))
                            if gp is None:
                                gp = 1 if (stats.get("40") or stats.get(40) or 0) > 0 else 0
                            games[tid] += gp
                            for k, v in stats.items():
                                name = F.STATS_MAP.get(str(k))
                                if name:
                                    totals[tid][name] = totals[tid].get(name, 0) + v
    return totals, games


@st.cache_data(ttl=86400, show_spinner="Loading that week from ESPN...")
def past_period(_ctx, team_ids, period, sps):
    return fetch_period(_ctx, team_ids, period, sps)


def week_scoring_periods(ctx, week):
    """ESPN scoring periods (one per day) that make up a matchup week."""
    ids = (getattr(ctx.league, "matchup_ids", None) or {}).get(week)
    if ids:
        return tuple(sorted(int(x) for x in ids))
    now = datetime.now()
    today_sp = getattr(ctx.league, "scoringPeriodId", None) or ctx.league.current_week
    start, _ = F.matchup_window(now)
    week_start = start - timedelta(days=7 * (ctx.league.currentMatchupPeriod - week))
    first = today_sp - (now.date() - week_start.date()).days
    return tuple(sp for sp in range(first, first + 7) if sp >= 1)


def official_scores(ctx, week, team_ids):
    out = {}
    try:
        for b in ctx.league.box_scores(matchup_period=week):
            for side in ("home", "away"):
                t = getattr(b, f"{side}_team")
                tid = getattr(t, "team_id", t)
                if tid in team_ids:
                    out[tid] = {k: v.get("value") for k, v in (getattr(b, f"{side}_stats", {}) or {}).items()}
    except Exception:
        pass
    if not any(any(v for v in d.values() if v) for d in out.values()):
        return {}
    return out


def render_past(ctx, week):
    opp = F.opponent(ctx.me, week)
    if not opp:
        st.info("No opponent found for that week.")
        return
    E = html.escape
    me_name, op_name = F.name_of(ctx.me), F.name_of(opp)
    ids = (ctx.me.team_id, opp.team_id)
    sps = week_scoring_periods(ctx, week)
    try:
        totals, games = past_period(ctx, ids, week, sps)
    except Exception:
        totals, games = {tid: {} for tid in ids}, None
    official = official_scores(ctx, week, ids)

    def value(tid, c):
        v = official.get(tid, {}).get(c)
        if v is not None:
            return v
        return ctx.cat_value(defaultdict(float, totals.get(tid, {})), c)

    if not official and any(not totals.get(tid) for tid in ids):
        st.warning("ESPN didn't return full stats for this week, so this matchup can't be shown accurately. "
                   "Try **Refresh now** in the sidebar.")
        return
    mine = {c: value(ctx.me.team_id, c) for c in ctx.cats}
    theirs = {c: value(opp.team_id, c) for c in ctx.cats}
    res = {c: ctx.better(c, mine[c], theirs[c]) for c in ctx.cats}
    w = sum(r == 1 for r in res.values())
    l = sum(r == -1 for r in res.values())
    t = len(ctx.cats) - w - l
    verdict = "win" if w > l else "loss" if l > w else "toss"
    badge = {"win": "WON", "loss": "LOST", "toss": "TIED"}[verdict]

    today = datetime.now().date()
    today_sp = getattr(ctx.league, "scoringPeriodId", None) or ctx.league.current_week
    d0 = today - timedelta(days=today_sp - sps[0]) if sps else None
    d1 = today - timedelta(days=today_sp - sps[-1]) if sps else None
    dates = f" · {d0:%b %d} – {d1:%b %d}" if sps else ""

    def margin(c):
        a, b = mine[c], theirs[c]
        d = a - b
        if c in F.PCT_PARTS:
            return f"{d:+.3f}".replace("0.", ".")
        return f"{d:+,.0f}"

    close_losses = [c for c in ctx.cats if res[c] == -1 and (
        abs(mine[c] - theirs[c]) < 0.010 if c in F.PCT_PARTS
        else abs(mine[c] - theirs[c]) / max(abs(mine[c]), abs(theirs[c]), 1e-9) < 0.08)]

    summary = f"You <b>{'won' if verdict == 'win' else 'lost' if verdict == 'loss' else 'tied'} {w}–{l}" \
              + (f"–{t}" if t else "") + "</b>."
    games_block = ""
    if games:
        gm, go = games[ctx.me.team_id], games[opp.team_id]
        gap = gm - go
        games_block = (f'<div><div class="mr-label">Games played</div><div class="mr-big">{gm}'
                       f'<span class="mr-dim"> vs </span>{go}</div>'
                       f'<span class="mr-badge {"win" if gap > 0 else "loss" if gap < 0 else "toss"}">'
                       f'{f"+{gap} games" if gap > 0 else f"{gap} games" if gap < 0 else "Even"}</span></div>')
        if gap < 0:
            summary += f" You got <b>{-gap} fewer games</b> in ({gm} vs {go}), which hurts every counting category."
        elif gap > 0:
            summary += f" You got <b>{gap} more games</b> in ({gm} vs {go})."
        else:
            summary += f" You both played <b>{gm} games</b>."
    if close_losses:
        summary += f" Close losses: <b>{', '.join(close_losses)}</b>."

    st.markdown(f"""
<div class="mr-card">
  <div class="mr-week">Week {week}{dates} · Final</div>
  <div class="mr-teams">
    <div class="mr-team">{E(me_name)}</div>
    <div class="mr-vs">VS</div>
    <div class="mr-team right">{E(op_name)}</div>
  </div>
  <div class="mr-scores">
    <div><div class="mr-label">Final score</div><div class="mr-big">{w}–{l}–{t}</div>
         <span class="mr-badge {verdict}">{badge}</span></div>
    {games_block}
  </div>
  <div class="mr-summary">{summary}</div>
</div>
""", unsafe_allow_html=True)

    def show(c, v):
        return F.fmt(c, v) if c in F.PCT_PARTS else f"{v:,.0f}"

    rows = []
    for c in ctx.cats:
        r = res[c]
        kind, label = ("win", "Won") if r == 1 else ("loss", "Lost") if r == -1 else ("toss", "Tied")
        ca = "lead" if r == 1 else "trail" if r == -1 else ""
        cb = "lead" if r == -1 else "trail" if r == 1 else ""
        note = '<div class="mr-sub">lower is better</div>' if c in ctx.reverse else ""
        close = ' <span class="mr-sub">(close)</span>' if c in close_losses else ""
        rows.append(f"""
  <div class="mr-row past">
    <div class="mr-cat">{c}{note}</div>
    <div class="mr-pair"><span class="{ca}">{show(c, mine[c])}</span><span class="mr-dim"> – </span><span class="{cb}">{show(c, theirs[c])}</span></div>
    <div class="mr-pair mr-dim">{margin(c)}{close}</div>
    <div><span class="mr-badge {kind}">{label}</span></div>
  </div>""")
    st.markdown(f"""
<div class="mr-cats">
  <div class="mr-row past head"><div>Category</div><div>You – them</div><div>Margin</div><div>Result</div></div>
  {''.join(rows)}
</div>
""", unsafe_allow_html=True)
    if not games:
        st.caption("Games played couldn't be loaded for this week.")
    st.caption("Games played = games by players in your active lineup that week (bench and IR don't count).")


def render_future(ctx, week):
    opp = F.opponent(ctx.me, week)
    if not opp:
        st.info("No opponent found for that week.")
        return
    E = html.escape
    cmp = ctx.league.currentMatchupPeriod
    me_name, op_name = F.name_of(ctx.me), F.name_of(opp)
    this_start, _ = F.matchup_window(datetime.now())
    start = this_start + timedelta(days=7 * (week - cmp))
    end = start + timedelta(days=6, hours=23, minutes=59, seconds=59)

    me_p, me_g, me_poss, _ = project_detail(ctx, ctx.me, start, end)
    op_p, op_g, op_poss, _ = project_detail(ctx, opp, start, end)
    none = defaultdict(float)
    mine = {c: ctx.cat_value(me_p, c) for c in ctx.cats}
    theirs = {c: ctx.cat_value(op_p, c) for c in ctx.cats}
    chance = {c: win_chance(ctx, c, mine[c], theirs[c], me_p, op_p, none, none) for c in ctx.cats}
    res = {c: ctx.better(c, mine[c], theirs[c]) for c in ctx.cats}
    w = sum(r == 1 for r in res.values())
    l = sum(r == -1 for r in res.values())
    t = len(ctx.cats) - w - l
    verdict = "win" if w > l else "loss" if l > w else "toss"
    gap = me_g - op_g
    swing = [c for c in ctx.cats if 0.35 < chance[c] < 0.65]

    summary = (f"You're projected to <b>{'win' if verdict == 'win' else 'lose' if verdict == 'loss' else 'tie'} "
               f"{w}–{l}" + (f"–{t}" if t else "") + "</b>. ")
    if gap > 0:
        summary += f"You have <b>{gap} more games</b> scheduled ({me_g} vs {op_g})."
    elif gap < 0:
        summary += f"They have <b>{-gap} more games</b> scheduled ({op_g} vs {me_g}), so plan to stream."
    else:
        summary += f"You both have <b>{me_g} games</b> scheduled."
    if swing:
        summary += f" Toss-ups: <b>{', '.join(swing)}</b>."

    when = "Next week" if week == cmp + 1 else f"In {week - cmp} weeks"
    st.markdown(f"""
<div class="mr-card">
  <div class="mr-week">Week {week} · {start:%b %d} – {end:%b %d} · {when} · Preview</div>
  <div class="mr-teams">
    <div class="mr-team">{E(me_name)}<div class="mr-rec">{ctx.me.wins}-{ctx.me.losses}-{ctx.me.ties}</div></div>
    <div class="mr-vs">VS</div>
    <div class="mr-team right">{E(op_name)}<div class="mr-rec">{opp.wins}-{opp.losses}-{opp.ties}</div></div>
  </div>
  <div class="mr-scores">
    <div><div class="mr-label">Projected score</div><div class="mr-big">{w}–{l}–{t}</div>
         <span class="mr-badge {verdict}">{ {"win": "Projected WIN", "loss": "Projected LOSS", "toss": "Projected TIE"}[verdict] }</span></div>
    <div><div class="mr-label">Projected games</div><div class="mr-big">{me_g}<span class="mr-dim"> vs </span>{op_g}</div>
         <span class="mr-badge {"win" if gap > 0 else "loss" if gap < 0 else "toss"}">{f"+{gap} games" if gap > 0 else f"{gap} games" if gap < 0 else "Even"}</span></div>
  </div>
  <div class="mr-summary">{summary}</div>
</div>
""", unsafe_allow_html=True)

    def show(c, v):
        return F.fmt(c, v) if c in F.PCT_PARTS else f"{v:,.0f}"

    rows = []
    for c in ctx.cats:
        r = res[c]
        p = chance[c]
        kind, label = (("win", "Likely win") if p >= 0.65 else ("toss", "Toss-up") if p > 0.35
                       else ("loss", "Likely loss"))
        ca = "lead" if r == 1 else "trail" if r == -1 else ""
        cb = "lead" if r == -1 else "trail" if r == 1 else ""
        note = '<div class="mr-sub">lower is better</div>' if c in ctx.reverse else ""
        pct = round(p * 100)
        rows.append(f"""
  <div class="mr-row future">
    <div class="mr-cat">{c}{note}</div>
    <div class="mr-pair"><span class="{ca}">{show(c, mine[c])}</span><span class="mr-dim"> – </span><span class="{cb}">{show(c, theirs[c])}</span></div>
    <div class="mr-hide-sm"><div class="mr-bar"><div style="width:{pct}%"></div></div>
         <div class="mr-pct">{pct}% chance you win</div></div>
    <div><span class="mr-badge {kind}">{label}</span></div>
  </div>""")
    st.markdown(f"""
<div class="mr-cats">
  <div class="mr-row future head"><div>Category</div><div>Projected · you – them</div>
       <div class="mr-hide-sm">Your chances</div><div>Outlook</div></div>
  {''.join(rows)}
</div>
""", unsafe_allow_html=True)

    # projected games by day
    st.markdown("#### Projected games each day")
    days = [(start + timedelta(days=i)).date() for i in range(7)]

    def day_counts(team):
        used, sched = {}, {}
        for d in days:
            ds = datetime.combine(d, datetime.min.time())
            de = datetime.combine(d, datetime.max.time())
            _, u, poss, _ = project_detail(ctx, team, ds, de)
            used[d], sched[d] = u, poss
        return used, sched

    mu, ms = day_counts(ctx.me)
    ou, _ = day_counts(opp)
    table = pd.DataFrame([
        {"": me_name, **{f"{d:%a %d}": mu[d] for d in days}, "Total": me_g},
        {"": op_name, **{f"{d:%a %d}": ou[d] for d in days}, "Total": op_g},
        {"": "Your open lineup spots", **{f"{d:%a %d}": max(ctx.slots - ms[d], 0) for d in days}, "Total": ""},
    ])

    def edge(df):
        out = pd.DataFrame("", index=df.index, columns=df.columns)
        for d in days:
            col = f"{d:%a %d}"
            if mu[d] > ou[d]:
                out.loc[0, col] = GREEN
            elif mu[d] < ou[d]:
                out.loc[1, col] = RED
            if ms[d] < ctx.slots:
                out.loc[2, col] = YELLOW
        return out
    st.dataframe(table.astype(str).style.apply(edge, axis=None), hide_index=True, width="stretch")
    open_days = [f"{d:%a}" for d in days if ms[d] < ctx.slots]
    if open_days:
        st.caption(f"Open spots on {', '.join(open_days)}: stream a free agent who plays those days to add games.")
    hurt = [p.name for p in ctx.me.roster if F.is_out(p)]
    st.caption("Projection assumes everyone healthy today plays every scheduled game, using last-15-day averages"
               + (f", and that {', '.join(hurt)} stay{'s' if len(hurt) == 1 else ''} out." if hurt else ".")
               + " Lineups are capped at your starting spots each day.")


def week_picker(ctx):
    cmp = ctx.league.currentMatchupPeriod
    last = len(ctx.me.schedule)

    def label(w, tag):
        opp = F.opponent(ctx.me, w)
        return f"Week {w} · vs {F.name_of(opp) if opp else '?'}  {tag}"

    options = [(label(cmp, "(this week)"), cmp)]
    for w in range(cmp + 1, last + 1):
        if F.opponent(ctx.me, w):
            options.append((label(w, "(next week)" if w == cmp + 1 else "(upcoming)"), w))
    for w in range(cmp - 1, 0, -1):
        options.append((label(w, "(final)"), w))
    labels = [o[0] for o in options]
    choice = st.selectbox("Matchup", labels, index=0, label_visibility="collapsed",
                          help="See upcoming weeks' projections or how past weeks finished")
    return options[labels.index(choice)][1]


def tab_matchup(ctx):
    week = week_picker(ctx)
    cmp = ctx.league.currentMatchupPeriod
    if week < cmp:
        render_past(ctx, week)
        return None
    if week > cmp:
        render_future(ctx, week)
        return None
    opp = F.opponent(ctx.me, cmp)
    if not opp:
        st.info("Couldn't find this week's opponent.")
        return None
    now = datetime.now()
    start, end = F.matchup_window(now)
    ids = (ctx.me.team_id, opp.team_id)
    rest_me, used_me, poss_me, per_me = project_detail(ctx, ctx.me, now, end)
    rest_op, used_op, poss_op, per_op = project_detail(ctx, opp, now, end)
    sofar_me, done_me, _, _ = project_detail(ctx, ctx.me, start, now)
    sofar_op, done_op, _, _ = project_detail(ctx, opp, start, now)
    games_started = done_me + done_op > 0

    def empty(d):
        return not any(any(v for v in team.values()) for team in d.values())

    live_source = None
    try:
        today_sp = getattr(ctx.league, "scoringPeriodId", None) or ctx.league.current_week
        mine_live = live_totals(ctx, ids, cmp, today_sp, (now.date() - start.date()).days)
        if games_started and empty(mine_live):
            mine_live = None  # games have started but nothing came back: don't trust it
        else:
            live_source = "box"
    except Exception:
        mine_live = None
    live = {}
    if mine_live is None:
        live = live_scores(ctx, set(ids))
        if live and not (games_started and empty(live)):
            live_source = "espn"
        else:
            live = {}
    has_live = live_source is not None

    def final(tid, rest, sofar, c):
        if mine_live:  # real stats so far + projection for games not yet started
            done = defaultdict(float, mine_live.get(tid, {}))
            both = defaultdict(float)
            for k in set(rest) | set(done):
                both[k] = rest[k] + done[k]
            return ctx.cat_value(done, c), ctx.cat_value(both, c)
        cur = live.get(tid, {}).get(c)
        if cur is None:  # no live score: count games already played as projections too
            both = defaultdict(float)
            for k in set(rest) | set(sofar):
                both[k] = rest[k] + sofar[k]
            return None, ctx.cat_value(both, c)
        if c in F.PCT_PARTS:
            m, a = F.PCT_PARTS[c]
            att = sofar[a] + rest[a]
            return cur, ((cur * sofar[a] + rest[m]) / att) if att else cur
        return cur, cur + rest[c]

    if mine_live:
        sofar_me = defaultdict(float, mine_live.get(ctx.me.team_id, {}))
        sofar_op = defaultdict(float, mine_live.get(opp.team_id, {}))
    now_me, now_op, proj_me, proj_op, chance = {}, {}, {}, {}, {}
    for c in ctx.cats:
        now_me[c], proj_me[c] = final(ctx.me.team_id, rest_me, sofar_me, c)
        now_op[c], proj_op[c] = final(opp.team_id, rest_op, sofar_op, c)
        chance[c] = win_chance(ctx, c, proj_me[c], proj_op[c], rest_me, rest_op, sofar_me, sofar_op)

    def score(a, b):
        w = l = t = 0
        for c in ctx.cats:
            if a[c] is None or b[c] is None:
                continue
            r = ctx.better(c, a[c], b[c])
            w, l, t = w + (r == 1), l + (r == -1), t + (r == 0)
        return w, l, t

    me_name, op_name = F.name_of(ctx.me), F.name_of(opp)
    pw, pl, pt = score(proj_me, proj_op)
    cw, cl, ct = score(now_me, now_op) if has_live else (None, None, None)
    E = html.escape

    def outlook(p):
        if p >= 0.85:
            return "win", "Locked in"
        if p >= 0.65:
            return "win", "Likely win"
        if p > 0.35:
            return "toss", "Toss-up"
        if p > 0.15:
            return "loss", "Likely loss"
        return "loss", "Out of reach"

    verdict = "win" if pw > pl else "loss" if pl > pw else "toss"
    verdict_txt = {"win": "Projected WIN", "loss": "Projected LOSS", "toss": "Projected TIE"}[verdict]

    # ---- plain-English summary ----
    parts = []
    if has_live:
        if cw > cl:
            parts.append(f"You're <b>leading {cw}–{cl}</b> right now")
        elif cl > cw:
            parts.append(f"You're <b>trailing {cw}–{cl}</b> right now")
        else:
            parts.append(f"It's <b>tied {cw}–{cl}</b> right now")
    diff = used_me - used_op
    if diff:
        parts.append(f"you have <b>{abs(diff)} {'more' if diff > 0 else 'fewer'} games left</b> ({used_me} vs {used_op})")
    else:
        parts.append(f"you both have <b>{used_me} games left</b>")
    summary = ", but " if (has_live and cl > cw and diff > 0) else ", and "
    summary = summary.join(parts) + "."
    summary += f" By Sunday you're projected to <b>{'win' if verdict == 'win' else 'lose' if verdict == 'loss' else 'tie'} {pw}–{pl}" \
               + (f"–{pt}" if pt else "") + "</b>."
    swing = [c for c in ctx.cats if 0.35 < chance[c] < 0.65]
    if swing:
        summary += f" Categories to fight for: <b>{', '.join(swing)}</b>."

    now_block = (f'<div><div class="mr-label">Right now</div><div class="mr-big">{cw}–{cl}–{ct}</div></div>'
                 if has_live else "")
    st.markdown(f"""
<div class="mr-card">
  <div class="mr-week">Week {cmp} · {start:%b %d} – {end:%b %d}</div>
  <div class="mr-teams">
    <div class="mr-team">{E(me_name)}<div class="mr-rec">{ctx.me.wins}-{ctx.me.losses}-{ctx.me.ties}</div></div>
    <div class="mr-vs">VS</div>
    <div class="mr-team right">{E(op_name)}<div class="mr-rec">{opp.wins}-{opp.losses}-{opp.ties}</div></div>
  </div>
  <div class="mr-scores">
    {now_block}
    <div><div class="mr-label">Projected final</div><div class="mr-big">{pw}–{pl}–{pt}</div>
         <span class="mr-badge {verdict}">{verdict_txt}</span></div>
    <div><div class="mr-label">Games left</div><div class="mr-big">{used_me}<span class="mr-dim"> vs </span>{used_op}</div></div>
  </div>
  <div class="mr-summary">{summary}</div>
</div>
""", unsafe_allow_html=True)

    # ---- one row per category ----
    def pair(c, a, b):
        if a is None or b is None:
            return '<span class="mr-dim">–</span>'
        r = ctx.better(c, a, b)
        ca = "lead" if r == 1 else "trail" if r == -1 else ""
        cb = "lead" if r == -1 else "trail" if r == 1 else ""
        def show(v):
            return F.fmt(c, v) if c in F.PCT_PARTS else f"{v:,.0f}"
        return (f'<span class="{ca}">{show(a)}</span><span class="mr-dim"> – </span>'
                f'<span class="{cb}">{show(b)}</span>')

    rows_html = []
    for c in ctx.cats:
        kind, label = outlook(chance[c])
        pct = round(chance[c] * 100)
        note = '<div class="mr-sub">lower is better</div>' if c in ctx.reverse else ""
        rows_html.append(f"""
  <div class="mr-row">
    <div class="mr-cat">{c}{note}</div>
    <div class="mr-pair">{pair(c, now_me[c], now_op[c])}</div>
    <div class="mr-pair">{pair(c, proj_me[c], proj_op[c])}</div>
    <div class="mr-hide-sm"><div class="mr-bar"><div style="width:{pct}%"></div></div>
         <div class="mr-pct">{pct}% chance you win</div></div>
    <div><span class="mr-badge {kind}">{label}</span></div>
  </div>""")
    st.markdown(f"""
<div class="mr-cats">
  <div class="mr-row head">
    <div>Category</div><div>Now · you – them</div><div>Sunday · you – them</div>
    <div class="mr-hide-sm">Your chances</div><div>Outlook</div>
  </div>
  {''.join(rows_html)}
</div>
""", unsafe_allow_html=True)

    with st.expander("How is this calculated?"):
        st.markdown(
            f"- **Now** = real stats from players in your active lineup this week (bench and IR don't count, "
            f"just like ESPN). Refreshes every 2 minutes.\n"
            f"- **Sunday** = now + each healthy player's last-15-day average for every game left, using your "
            f"best {ctx.slots} players on busy days.\n"
            f"- **Chance you win** is an estimate based on the projected gap and how many games are left, so "
            f"categories swing more early in the week.\n"
            f"- Games played so far (lineup-capped): you {done_me}, them {done_op}."
            + ("" if live_source == "box" else
               "\n- ⚠️ Live stats weren't available, so games already played are estimated from averages."))


    # ---- games remaining by day ----
    days = [(now + timedelta(days=i)).date() for i in range((end.date() - now.date()).days + 1)]

    def per_day(team):
        out = {}
        for d in days:
            ds = datetime.combine(d, datetime.min.time())
            de = datetime.combine(d, datetime.max.time())
            _, left, _, _ = project_detail(ctx, team, max(ds, now), de)
            if d == now.date():
                _, played, _, _ = project_detail(ctx, team, ds, now)
                out[f"{d:%a %d} (today)"] = f"{played} started · {left} left"
            else:
                out[f"{d:%a %d}"] = str(left)
        return out
    st.markdown("#### Games left each day")
    st.caption("Only games that will count: if more players play than you have starting spots, the extras are left out. "
               "Games that already tipped off today are part of the live score.")
    st.dataframe(pd.DataFrame([{"Team": me_name, **per_day(ctx.me), "Total left": str(used_me)},
                               {"Team": op_name, **per_day(opp), "Total left": str(used_op)}]),
                 hide_index=True, width="stretch")

    # ---- player breakdowns ----
    def player_table(team, per):
        rows = []
        for p in sorted(team.roster, key=lambda p: (-per.get(id(p), 0), -ctx.val(p))):
            g = per.get(id(p), 0)
            sched = len(ctx.games(p, now, end))
            st_ = "IR" if getattr(p, "lineupSlot", "") == "IR" else F.short_status(p)
            row = {"Player": p.name, "Status": st_, "Games left": g,
                   "Sitting": max(sched - g, 0) if not F.is_out(p) else 0}
            line = ctx._sum([p])
            for c in ctx.cats:
                row[c] = F.fmt(c, ctx.cat_value(line, c)) if c in F.PCT_PARTS else F.fmt(c, line[c] * g)
            rows.append(row)
        return pd.DataFrame(rows)

    def status_style(v):
        return RED if v in ("OUT", "IR", "SUS") else YELLOW if v else ""

    st.markdown("#### Who's carrying the rest of your week")
    st.caption("What each player is projected to add from here to Sunday. \"Sitting\" = games they'll miss "
               "because your lineup is full that day.")
    st.dataframe(player_table(ctx.me, per_me).style.map(status_style, subset=["Status"]),
                 hide_index=True, width="stretch")
    with st.expander(f"See {op_name}'s players"):
        st.dataframe(player_table(opp, per_op).style.map(status_style, subset=["Status"]),
                     hide_index=True, width="stretch")
    return opp


def tab_week(ctx):
    now = datetime.now()
    days = [(now + timedelta(days=i)).date() for i in range(7)]
    end = datetime.combine(days[-1], datetime.max.time())
    labels = [f"{d:%a %d}" for d in days]
    st.subheader(f"Your next 7 days: {days[0]:%b %d} – {days[-1]:%b %d}")

    players = sorted(ctx.me.roster, key=lambda p: (getattr(p, "lineupSlot", "") == "IR", -ctx.val(p)))
    rows, per_day = [], {d: 0 for d in days}
    for p in players:
        gm = {g[0].date(): g[1] for g in ctx.games(p, now, end)}
        st_ = "IR" if getattr(p, "lineupSlot", "") == "IR" else F.short_status(p)
        row = {"Player": p.name, "Status": st_}
        for d, lab in zip(days, labels):
            row[lab] = gm.get(d, "")
            if d in gm and not F.is_out(p):
                per_day[d] += 1
        row["Games"] = len(gm)
        rows.append(row)
    grid = pd.DataFrame(rows)

    def cell(v):
        return GREEN if v else ""

    def status_style(v):
        return RED if v in ("OUT", "IR", "SUS") else YELLOW if v else ""

    st.dataframe(grid.style.map(cell, subset=labels).map(status_style, subset=["Status"]),
                 hide_index=True, width="stretch", height=35 * (len(rows) + 1) + 3)

    summary = pd.DataFrame([
        {"": "Healthy players with a game", **{lab: per_day[d] for d, lab in zip(days, labels)}},
        {"": "Starting slots", **{lab: ctx.slots for lab in labels}},
    ])

    def load_style(col):
        if col.name == "":
            return [""] * 2
        n = col.iloc[0]
        s = GREEN if n < ctx.slots else RED if n > ctx.slots else ""
        return [s, ""]

    st.dataframe(summary.style.apply(load_style), hide_index=True, width="stretch")
    light = [f"{d:%a}" for d in days if per_day[d] < ctx.slots]
    heavy = [f"{d:%a}" for d in days if per_day[d] > ctx.slots]
    c1, c2 = st.columns(2)
    if light:
        c1.success(f"**Open lineup slots:** {', '.join(light)}. These are the best days to stream a free agent.")
    if heavy:
        c2.warning(f"**Too many games:** {', '.join(heavy)}. Some players will sit, so set your lineup.")

    nxt = ctx.league.currentMatchupPeriod + 1
    opp = F.opponent(ctx.me, nxt)
    if opp:
        s, _ = F.matchup_window(now + timedelta(days=7))
        e = s + timedelta(days=6, hours=23, minutes=59)
        me_p, me_g, _ = ctx.project(ctx.me, s, e)
        op_p, op_g, _ = ctx.project(opp, s, e)
        rows, (w, l, t) = compare_rows(ctx, {c: ctx.cat_value(me_p, c) for c in ctx.cats},
                                       {c: ctx.cat_value(op_p, c) for c in ctx.cats})
        st.subheader(f"Next matchup – week {nxt}: vs {F.name_of(opp)} ({opp.wins}-{opp.losses}-{opp.ties})")
        a, b, c_ = st.columns(3)
        a.metric("Early projection", record_text(w, l, t))
        b.metric("Your games", me_g)
        c_.metric("Their games", op_g)
        df = pd.DataFrame([{"Category": c, "You": F.fmt(c, x), "Them": F.fmt(c, y), "Edge": e_}
                           for c, x, y, e_ in rows])
        st.dataframe(df.style.map(edge_style, subset=["Edge"]), hide_index=True, width="stretch")


def season_gp_mpg(p):
    s = p.stats.get(f"{F.YEAR}_total") or {}
    gp = (s.get("total") or {}).get("GP")
    mpg = (s.get("avg") or {}).get("MIN")
    return (int(gp) if gp else None), (round(mpg, 1) if mpg else None)


def tab_all_players(ctx):
    now = datetime.now()
    week_end = now + timedelta(days=7)
    owner = {}
    for t in ctx.teams:
        for p in t.roster:
            owner[id(p)] = t
    players, seen = [], set()
    for p in [p for t in ctx.teams for p in t.roster] + list(ctx.fas):
        if id(p) not in seen and ctx.avg(p):
            seen.add(id(p))
            players.append(p)
    players.sort(key=ctx.val, reverse=True)
    rank = {id(p): i for i, p in enumerate(players, 1)}

    st.subheader("All players")
    st.caption(f"Every rostered player plus the top {len(ctx.fas)} free agents, ranked by **{ctx.method}** value. "
               "Stats are per game from the last 15 days when available, otherwise the season. "
               "g and m/g are season games and minutes per game.")
    others = sorted(F.name_of(t) for t in ctx.teams if t.team_id != ctx.me.team_id)
    f1, f2, f3, f4 = st.columns([2, 2, 2, 2])
    search = f1.text_input("Search player", key="ap_search", placeholder="e.g. Jokic")
    who = f2.selectbox("Owner", ["Everyone", "Free agents only", "Rostered only", "My team"] + others, key="ap_owner")
    positions = f3.multiselect("Position", ["PG", "SG", "SF", "PF", "C"], key="ap_pos")
    show = f4.radio("Show", ["Per-game stats", "Category values"], key="ap_show", horizontal=False,
                    help="Category values = each category's z-score under the selected value method.")
    hide_out = st.checkbox("Hide injured (OUT) players", key="ap_hide")

    rows = []
    for p in players:
        t = owner.get(id(p))
        tname = F.name_of(t) if t else "FA"
        if search and search.lower() not in p.name.lower():
            continue
        if who == "Free agents only" and t:
            continue
        if who == "Rostered only" and not t:
            continue
        if who == "My team" and (not t or t.team_id != ctx.me.team_id):
            continue
        if who in others and tname != who:
            continue
        elig = set(getattr(p, "eligibleSlots", []) or [p.position])
        if positions and not (elig & set(positions)) and p.position not in positions:
            continue
        if hide_out and F.is_out(p):
            continue
        gp, mpg = season_gp_mpg(p)
        row = {"Rank": rank[id(p)], "Player": p.name,
               "Owner": ("⭐ You" if t and t.team_id == ctx.me.team_id else tname),
               "Pos": p.position, "Team": p.proTeam,
               "Status": "IR" if getattr(p, "lineupSlot", "") == "IR" else F.short_status(p),
               "Value": round(ctx.val(p), 2), "g": gp, "m/g": mpg,
               "Gms (7d)": len(ctx.games(p, now, week_end))}
        if show == "Per-game stats":
            line = ctx._sum([p])
            for c in ctx.cats:
                v = ctx.cat_value(line, c)
                row[c] = round(v, 3) if c in F.PCT_PARTS else round(v, 1)
        else:
            z = ctx.z.get(id(p), {})
            for c in ctx.cats:
                row[c] = round(z.get(c, 0.0), 2)
        rows.append(row)
    if not rows:
        st.info("No players match those filters.")
        return
    df = pd.DataFrame(rows)
    cfg = {"Value": st.column_config.NumberColumn(format="%.2f"),
           "Rank": st.column_config.NumberColumn(width="small")}
    for c in ctx.cats:
        if show == "Per-game stats":
            cfg[c] = st.column_config.NumberColumn(format="%.3f" if c in F.PCT_PARTS else "%.1f")
        else:
            cfg[c] = st.column_config.NumberColumn(format="%+.2f")

    def owner_style(v):
        return "font-weight:700; color:#22c55e" if v == "⭐ You" else ("opacity:0.6" if v == "FA" else "")

    def z_style(v):
        if not isinstance(v, (int, float)):
            return ""
        return GREEN if v >= 1 else RED if v <= -1 else ""

    sty = df.style.map(owner_style, subset=["Owner"]).format(precision=2)
    if show == "Category values":
        sty = sty.map(z_style, subset=ctx.cats)
    st.dataframe(sty, hide_index=True, width="stretch", height=min(35 * (len(df) + 1) + 3, 740),
                 column_config=cfg)
    st.caption(f"{len(df)} players · click any column header to sort.")


def tab_players(ctx):
    view = st.segmented_control("View", ["🛒 Free agents", "📋 All players"], default="🛒 Free agents",
                                key="players_view", label_visibility="collapsed")
    if view == "📋 All players":
        tab_all_players(ctx)
    else:
        tab_free_agents(ctx)


def tab_free_agents(ctx):
    now = datetime.now()
    week_end = now + timedelta(days=7)
    my_ranks = ctx.ranks[F.MY_TEAM_ID]
    weakest = sorted(ctx.cats, key=lambda c: -my_ranks[c])[:3]

    st.subheader("Free-agent finder")
    f1, f2, f3, f4 = st.columns([3, 2, 2, 2])
    focus = f1.multiselect("Focus categories (ranks by these only)", ctx.cats, default=weakest,
                           help="Defaults to your 3 weakest categories. Clear it to rank by overall value.")
    positions = f2.multiselect("Position", ["PG", "SG", "SF", "PF", "C"])
    min_games = f3.slider("Min games next 7 days", 0, 5, 0)
    sort_by = f4.radio("Sort by", ["Per game", "This week (× games)"], horizontal=False)
    hide_dtd = st.checkbox("Hide day-to-day players")

    rows = []
    for p in ctx.fas:
        if F.is_out(p) or not ctx.avg(p):
            continue
        if hide_dtd and F.short_status(p) == "DTD":
            continue
        elig = set(getattr(p, "eligibleSlots", []) or [p.position])
        if positions and not (elig & set(positions)) and p.position not in positions:
            continue
        g = len(ctx.games(p, now, week_end))
        if g < min_games:
            continue
        z = ctx.z.get(id(p), {})
        score = sum(z.get(c, 0) for c in focus) if focus else ctx.val(p)
        helps = ", ".join(c for c in sorted(z, key=z.get, reverse=True)[:3] if z[c] > 0.3)
        row = {"Player": p.name, "Pos": p.position, "Team": p.proTeam, "Status": F.short_status(p),
               "Score": round(score, 2), "Overall value": round(ctx.val(p), 2), "Games (7d)": g,
               "Week score": round(max(score, 0) * g, 2), "Helps in": helps}
        for c in ctx.cats:
            row[c] = F.fmt(c, ctx.cat_value(ctx._sum([p]), c))
        rows.append(row)
    if not rows:
        st.info("No free agents match those filters.")
        return
    df = pd.DataFrame(rows).sort_values("Score" if sort_by == "Per game" else "Week score", ascending=False)
    st.caption("Score = z-score in your focus categories (higher is better). Stats are per game, last 15 days "
               "when available, otherwise season averages. Week score = Score × games in the next 7 days.")
    st.dataframe(df.head(40), hide_index=True, width="stretch",
                 column_config={"Score": st.column_config.ProgressColumn(
                     "Score", min_value=float(min(0, df["Score"].min())),
                     max_value=float(max(df["Score"].max(), 0.01)), format="%.2f")})

    st.subheader("Drop candidates on your roster")
    mine = sorted([p for p in ctx.me.roster if not F.is_out(p)], key=ctx.val)[:5]
    st.dataframe(pd.DataFrame([{
        "Player": p.name, "Pos": p.position, "Team": p.proTeam, "Status": F.short_status(p),
        "Overall value": round(ctx.val(p), 2), "Games (7d)": len(ctx.games(p, now, week_end)),
    } for p in mine]), hide_index=True, width="stretch")


def tab_league(ctx):
    ranks, n = ctx.ranks, len(ctx.teams)
    st.subheader("Strengths & weaknesses – every team")
    st.caption("Rank 1 = best in the league in that category, based on each team's best healthy players right now. "
               f"Best players chosen by: {ctx.method}.")
    rows = []
    for t in ctx.teams:
        r = ranks[t.team_id]
        rows.append({"Team": ("⭐ " if t.team_id == F.MY_TEAM_ID else "") + F.name_of(t),
                     "Record": f"{t.wins}-{t.losses}-{t.ties}", **{c: r[c] for c in ctx.cats},
                     "Avg rank": round(sum(r.values()) / len(ctx.cats), 1)})
    df = pd.DataFrame(rows).sort_values("Avg rank")

    def rank_style(v):
        return GREEN if v <= 3 else RED if v >= n - 2 else ""

    st.dataframe(df.style.map(rank_style, subset=ctx.cats).format({"Avg rank": "{:.1f}"}),
                 hide_index=True, width="stretch", height=35 * (n + 1) + 3)

    st.subheader("Team breakdowns")
    order = sorted(ctx.teams, key=lambda t: (t.team_id != F.MY_TEAM_ID, sum(ranks[t.team_id].values())))
    for t in order:
        r = ranks[t.team_id]
        best = sorted(ctx.cats, key=lambda c: r[c])[:3]
        worst = sorted(ctx.cats, key=lambda c: -r[c])[:3]
        punt = [c for c in ctx.cats if r[c] >= n - 1]
        with st.expander(f"{'⭐ ' if t.team_id == F.MY_TEAM_ID else ''}{F.name_of(t)}  ·  {t.wins}-{t.losses}-{t.ties}",
                         expanded=t.team_id == F.MY_TEAM_ID):
            a, b = st.columns(2)
            a.markdown("**Strong:** " + ", ".join(f"{c} (#{r[c]})" for c in best))
            b.markdown("**Weak:** " + ", ".join(f"{c} (#{r[c]})" for c in worst))
            if len(punt) >= 2:
                st.markdown(f"Looks like they're punting **{', '.join(punt)}**.")
            roster = sorted(t.roster, key=lambda p: -ctx.val(p))
            st.dataframe(pd.DataFrame([{
                "Player": p.name, "Pos": p.position, "Team": p.proTeam,
                "Status": "IR" if getattr(p, "lineupSlot", "") == "IR" else F.short_status(p),
                "Value": round(ctx.val(p), 2),
                **{c: F.fmt(c, ctx.cat_value(ctx._sum([p]), c)) for c in ctx.cats},
            } for p in roster]), hide_index=True, width="stretch")


# ================================================================== chat (Ask tab)

CHAT_MODEL = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-5-5")


def _d(s):
    """'2026-12-01' -> date"""
    return datetime.strptime(str(s)[:10], "%Y-%m-%d").date()


def _window(start, end):
    s = datetime.combine(_d(start), datetime.min.time())
    e = datetime.combine(_d(end), datetime.max.time())
    return max(s, datetime.now()) if s.date() == datetime.now().date() else s, e


def week_bounds(ctx, week):
    cmp = ctx.league.currentMatchupPeriod
    this_start, _ = F.matchup_window(datetime.now())
    start = this_start + timedelta(days=7 * (week - cmp))
    return start, start + timedelta(days=6, hours=23, minutes=59, seconds=59)


def team_games(ctx, abbrev, s, e):
    return [g for g in ctx.sched.get(abbrev, []) if s <= g[0] <= e]


def back_to_backs(games):
    days = sorted({g[0].date() for g in games})
    return [(a, b) for a, b in zip(days, days[1:]) if (b - a).days == 1]


def fmt_day(d):
    return f"{d:%a %m/%d}"


def player_line(ctx, p):
    line = ctx._sum([p])
    return {c: round(ctx.cat_value(line, c), 3 if c in F.PCT_PARTS else 1) for c in ctx.cats}


def player_info(ctx, p, s, e, extra_windows=None):
    games = team_games(ctx, p.proTeam, s, e)
    z = ctx.z.get(id(p), {})
    info = {
        "name": p.name, "positions": [x for x in (getattr(p, "eligibleSlots", None) or [p.position])
                                      if x in ("PG", "SG", "SF", "PF", "C")] or [p.position],
        "nba_team": p.proTeam, "status": F.status(p),
        "value_per_game": round(ctx.val(p), 2),
        "best_categories": [c for c in sorted(z, key=z.get, reverse=True)[:3] if z.get(c, 0) > 0.3],
        "per_game": player_line(ctx, p),
        "games_in_window": len(games), "game_days": [fmt_day(g[0]) for g in games],
        "back_to_backs": [f"{fmt_day(a)} + {fmt_day(b)}" for a, b in back_to_backs(games)],
    }
    for label, (ws, we) in (extra_windows or {}).items():
        info[label] = len(team_games(ctx, p.proTeam, ws, we))
    return info


def find_player(ctx, name):
    pool = {p.name: p for p in ctx.fas}
    for t in ctx.teams:
        for p in t.roster:
            pool.setdefault(p.name, p)
    if name in pool:
        return pool[name]
    low = {k.lower(): v for k, v in pool.items()}
    if name.lower() in low:
        return low[name.lower()]
    import difflib
    m = difflib.get_close_matches(name.lower(), list(low), n=1, cutoff=0.6)
    return low[m[0]] if m else None


def owner_of(ctx, p):
    for t in ctx.teams:
        if any(x is p for x in t.roster):
            return t
    return None


def project_matchup(ctx, week, my_team=None):
    """Projection for a matchup week. my_team lets us swap in a hypothetical roster."""
    cmp = ctx.league.currentMatchupPeriod
    team = my_team or ctx.me
    opp = F.opponent(ctx.me, week)
    if not opp:
        return {"error": f"No opponent found for week {week}."}
    if week < cmp:
        return {"error": "That week is over. Use the Matchup tab's week picker to see final results."}
    start, end = week_bounds(ctx, week)
    now = datetime.now()
    none = defaultdict(float)
    live_used = False
    if week == cmp:
        rest_me, left_me, _, _ = project_detail(ctx, team, now, end)
        rest_op, left_op, _, _ = project_detail(ctx, opp, now, end)
        done_me = done_op = None
        try:
            today_sp = getattr(ctx.league, "scoringPeriodId", None) or ctx.league.current_week
            live = live_totals(ctx, (ctx.me.team_id, opp.team_id), cmp, today_sp, (now.date() - start.date()).days)
            if any(live.values()):
                done_me = defaultdict(float, live.get(ctx.me.team_id, {}))
                done_op = defaultdict(float, live.get(opp.team_id, {}))
                live_used = True
        except Exception:
            pass
        if done_me is None:
            done_me, _, _, _ = project_detail(ctx, ctx.me, start, now)
            done_op, _, _, _ = project_detail(ctx, opp, start, now)
    else:
        rest_me, left_me, _, _ = project_detail(ctx, team, start, end)
        rest_op, left_op, _, _ = project_detail(ctx, opp, start, end)
        done_me, done_op = none, none

    def total(a, b):
        out = defaultdict(float)
        for k in set(a) | set(b):
            out[k] = a[k] + b[k]
        return out
    tm, to = total(done_me, rest_me), total(done_op, rest_op)
    cats = {}
    w = l = 0
    for c in ctx.cats:
        a, b = ctx.cat_value(tm, c), ctx.cat_value(to, c)
        r = ctx.better(c, a, b)
        w, l = w + (r == 1), l + (r == -1)
        cats[c] = {"you": round(a, 3 if c in F.PCT_PARTS else 1), "them": round(b, 3 if c in F.PCT_PARTS else 1),
                   "your_win_chance": f"{win_chance(ctx, c, a, b, rest_me, rest_op, done_me, done_op) * 100:.0f}%"}
        if week == cmp:
            cats[c]["you_now"] = round(ctx.cat_value(done_me, c), 3 if c in F.PCT_PARTS else 1)
            cats[c]["them_now"] = round(ctx.cat_value(done_op, c), 3 if c in F.PCT_PARTS else 1)
    return {
        "week": week, "dates": f"{start:%a %m/%d} - {end:%a %m/%d}", "opponent": F.name_of(opp),
        "games_left_you": left_me, "games_left_them": left_op,
        "projected_score_you_them_ties": f"{w}-{l}-{len(ctx.cats) - w - l}",
        "categories": cats,
        "note": ("current totals are real stats" if live_used else
                 "current totals are estimates (live stats unavailable)") if week == cmp else "full-week projection",
    }


# ---------------- tools the model can call ----------------

def tool_nba_schedule(ctx, start_date, end_date, team=None):
    s, e = _window(start_date, end_date)
    out = []
    for abbrev in sorted(ctx.sched):
        if not abbrev or abbrev == "FA" or (team and abbrev != team.upper()):
            continue
        g = team_games(ctx, abbrev, s, e)
        out.append({"team": abbrev, "games": len(g),
                    "game_days": [f"{fmt_day(x[0])} {x[1]}" for x in g],
                    "back_to_backs": [f"{fmt_day(a)} + {fmt_day(b)}" for a, b in back_to_backs(g)]})
    out.sort(key=lambda r: (-len(r["back_to_backs"]), -r["games"]))
    return {"window": f"{s:%a %m/%d %I:%M%p} - {e:%a %m/%d}", "teams": out}


def tool_free_agents(ctx, start_date, end_date, min_games=0, back_to_back_only=False, positions=None,
                     focus_categories=None, sort_by="value", limit=15):
    s, e = _window(start_date, end_date)
    cmp = ctx.league.currentMatchupPeriod
    tw_s, tw_e = datetime.now(), week_bounds(ctx, cmp)[1]
    nw_s, nw_e = week_bounds(ctx, cmp + 1)
    rows = []
    for p in ctx.fas:
        if F.is_out(p) or not ctx.avg(p):
            continue
        info = player_info(ctx, p, s, e, {"games_rest_of_this_week": (tw_s, tw_e), "games_next_week": (nw_s, nw_e)})
        if info["games_in_window"] < (min_games or 0):
            continue
        if back_to_back_only and not info["back_to_backs"]:
            continue
        if positions and not set(positions) & set(info["positions"]):
            continue
        z = ctx.z.get(id(p), {})
        score = sum(z.get(c, 0) for c in focus_categories) if focus_categories else ctx.val(p)
        info["focus_score"] = round(score, 2)
        info["window_value"] = round(max(score, 0) * info["games_in_window"], 2)
        rows.append(info)
    key = {"value": "focus_score", "window_value": "window_value", "games": "games_in_window"}.get(sort_by, "focus_score")
    rows.sort(key=lambda r: (r[key], r["focus_score"]), reverse=True)
    return {"window": f"{s:%a %m/%d} - {e:%a %m/%d}", "count": len(rows), "players": rows[: int(limit or 15)],
            "note": f"Free agents and waiver-wire players. value_per_game uses the {ctx.method} method."}


def tool_my_roster(ctx, start_date, end_date, team_name=None):
    team = ctx.me
    if team_name:
        team = next((t for t in ctx.teams if team_name.lower() in F.name_of(t).lower()), None)
        if not team:
            return {"error": f"No team matching '{team_name}'."}
    s, e = _window(start_date, end_date)
    players = []
    for p in sorted(team.roster, key=lambda p: -ctx.val(p)):
        info = player_info(ctx, p, s, e)
        info["lineup_slot"] = getattr(p, "lineupSlot", "")
        players.append(info)
    days, d = [], s.date()
    while d <= e.date():
        playing = [p.name for p in team.roster if not F.is_out(p)
                   and any(g[0].date() == d for g in team_games(ctx, p.proTeam, s, e))]
        days.append({"day": fmt_day(d), "healthy_players_with_game": len(playing),
                     "starting_spots": ctx.slots, "open_spots": max(ctx.slots - len(playing), 0),
                     "players_sitting_because_full": max(len(playing) - ctx.slots, 0),
                     **({"note": "today: only games that haven't tipped off yet are counted"}
                        if d == datetime.now().date() else {})})
        d += timedelta(days=1)
    return {"team": F.name_of(team), "record": f"{team.wins}-{team.losses}-{team.ties}",
            "players": players, "daily_lineup": days}


def tool_matchup(ctx, week="this_week"):
    cmp = ctx.league.currentMatchupPeriod
    w = cmp if week in (None, "this_week") else cmp + 1 if week == "next_week" else int(week)
    return project_matchup(ctx, w)


def tool_simulate(ctx, add_players=None, drop_players=None):
    adds, drops, errors = [], [], []
    for n in add_players or []:
        p = find_player(ctx, n)
        if not p:
            errors.append(f"Couldn't find '{n}'.")
        elif owner_of(ctx, p):
            errors.append(f"{p.name} is on {F.name_of(owner_of(ctx, p))}, not a free agent.")
        else:
            adds.append(p)
    for n in drop_players or []:
        p = next((x for x in ctx.me.roster if x is find_player(ctx, n) or x.name.lower() == n.lower()), None)
        if not p:
            errors.append(f"'{n}' isn't on your roster.")
        else:
            drops.append(p)
    if errors:
        return {"error": " ".join(errors)}
    new = types.SimpleNamespace(team_id=ctx.me.team_id,
                                roster=[p for p in ctx.me.roster if p not in drops] + adds)
    cmp = ctx.league.currentMatchupPeriod
    out = {"move": {"add": [p.name for p in adds], "drop": [p.name for p in drops]}}
    for label, w in (("this_week", cmp), ("next_week", cmp + 1)):
        before, after = project_matchup(ctx, w), project_matchup(ctx, w, new)
        if "error" in before:
            continue
        out[label] = {
            "opponent": before["opponent"],
            "score_before": before["projected_score_you_them_ties"],
            "score_after": after["projected_score_you_them_ties"],
            "games_before": before["games_left_you"], "games_after": after["games_left_you"],
            "category_changes": {c: {"before": before["categories"][c]["you"], "after": after["categories"][c]["you"],
                                     "them": before["categories"][c]["them"],
                                     "win_chance_before": before["categories"][c]["your_win_chance"],
                                     "win_chance_after": after["categories"][c]["your_win_chance"]}
                                 for c in ctx.cats},
        }
    lim = getattr(ctx.league.settings, "matchup_acquisition_limit", None)
    if lim:
        out["reminder"] = f"Your league allows {lim} pickups per matchup week."
    return out


def tool_league(ctx):
    rows = []
    for t in ctx.teams:
        r = ctx.ranks[t.team_id]
        rows.append({"team": F.name_of(t), "record": f"{t.wins}-{t.losses}-{t.ties}", "category_ranks": r,
                     "strengths": sorted(r, key=r.get)[:3], "weaknesses": sorted(r, key=r.get, reverse=True)[:3],
                     "injured_out": [p.name for p in t.roster if F.is_out(p)]})
    return {"note": "Ranks 1 (best) to %d, from each team's best healthy players' per-game averages." % len(ctx.teams),
            "teams": rows}


DATE = {"type": "string", "description": "YYYY-MM-DD"}
CATS_SCHEMA = {"type": "array", "items": {"type": "string"}}
TOOLS = [
    {"name": "nba_schedule",
     "description": "NBA games per team in a date range, including back-to-backs (games on consecutive days). "
                    "Sorted by most back-to-backs, then most games. If start_date is today, only games that haven't started count.",
     "input_schema": {"type": "object", "properties": {"start_date": DATE, "end_date": DATE,
                      "team": {"type": "string", "description": "Optional NBA team abbreviation, e.g. LAL"}},
                      "required": ["start_date", "end_date"]}},
    {"name": "free_agents",
     "description": "Search available free agents with their games, back-to-backs and per-game stats in a date range. "
                    "Also returns games_rest_of_this_week and games_next_week for each player.",
     "input_schema": {"type": "object", "properties": {
         "start_date": DATE, "end_date": DATE,
         "min_games": {"type": "integer"},
         "back_to_back_only": {"type": "boolean"},
         "positions": {"type": "array", "items": {"type": "string", "enum": ["PG", "SG", "SF", "PF", "C"]}},
         "focus_categories": {**CATS_SCHEMA, "description": "Rank by these league categories only"},
         "sort_by": {"type": "string", "enum": ["value", "window_value", "games"],
                     "description": "value = per-game quality; window_value = quality x games in window; games = most games"},
         "limit": {"type": "integer"}}, "required": ["start_date", "end_date"]}},
    {"name": "roster",
     "description": "A fantasy team's players (default: the user's team) with status, value, per-game stats and games in a "
                    "date range, plus a day-by-day count of open starting spots. Use to find who to drop and when to stream.",
     "input_schema": {"type": "object", "properties": {"start_date": DATE, "end_date": DATE,
                      "team_name": {"type": "string", "description": "Optional: another fantasy team's name"}},
                      "required": ["start_date", "end_date"]}},
    {"name": "matchup_projection",
     "description": "Projected category totals, win chances and games left for the user's matchup.",
     "input_schema": {"type": "object", "properties": {
         "week": {"type": "string", "description": "'this_week', 'next_week', or a week number"}}}},
    {"name": "simulate_add_drop",
     "description": "Simulate adding free agents and/or dropping the user's players. Returns the projected score, games and "
                    "each category before vs after, for BOTH this week and next week.",
     "input_schema": {"type": "object", "properties": {
         "add_players": {"type": "array", "items": {"type": "string"}},
         "drop_players": {"type": "array", "items": {"type": "string"}}}}},
    {"name": "league_rankings",
     "description": "Every fantasy team's category ranks, strengths, weaknesses and injured players.",
     "input_schema": {"type": "object", "properties": {}}},
]
TOOL_FUNCS = {"nba_schedule": tool_nba_schedule, "free_agents": tool_free_agents, "roster": tool_my_roster,
              "matchup_projection": tool_matchup, "simulate_add_drop": tool_simulate, "league_rankings": tool_league}
TOOL_LABELS = {"nba_schedule": "Checked the NBA schedule", "free_agents": "Searched free agents",
               "roster": "Looked at a roster", "matchup_projection": "Projected a matchup",
               "simulate_add_drop": "Simulated an add/drop", "league_rankings": "Checked league rankings"}


def call_tool(ctx, name, args):
    try:
        return TOOL_FUNCS[name](ctx, **(args or {}))
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"}


def system_prompt(ctx):
    now = datetime.now()
    cmp = ctx.league.currentMatchupPeriod
    ts, te = week_bounds(ctx, cmp)
    ns, ne = week_bounds(ctx, cmp + 1)
    opp, nopp = F.opponent(ctx.me, cmp), F.opponent(ctx.me, cmp + 1)
    lim = getattr(ctx.league.settings, "matchup_acquisition_limit", None)
    return f"""You are MR-Stats, a sharp, friendly fantasy basketball assistant for {F.name_of(ctx.me)} in the ESPN league "{ctx.league.settings.name}".

Facts:
- Now: {now:%A %Y-%m-%d %I:%M %p} (Pacific time).
- Format: head-to-head, each category is one win. Categories: {', '.join(ctx.cats)}. Lower is better for: {', '.join(sorted(ctx.reverse)) or 'none'}.
- This matchup week ({cmp}): {ts:%a %Y-%m-%d} to {te:%a %Y-%m-%d}, vs {F.name_of(opp) if opp else '?'}.
- Next week ({cmp + 1}): {ns:%a %Y-%m-%d} to {ne:%a %Y-%m-%d}, vs {F.name_of(nopp) if nopp else '?'}.
- Starting spots per day: {ctx.slots}. Games only count if the player is in a starting spot that day; bench and IR don't count.
- Pickups per matchup week: {lim if lim else 'no limit found in league settings'}.
- "This week" means today through Sunday unless the user says otherwise.
- Player values (value_per_game, trade gains, rankings) use the "{ctx.method}" method: {V.METHOD_HELP[ctx.method]}

How to answer:
- Always use the tools for schedules, players, stats and projections. Never guess games, dates or stats.
- For "maximize this week without hurting next week": look at open spots per day this week and next (roster tool), find free agents who fill this week's open days AND still have a good number of games next week, consider who on the roster is droppable, and confirm the best idea with simulate_add_drop before recommending it.
- Give a clear recommendation first, then short reasons with numbers (games, days, categories). Use short bullet lists or a small table. Keep it skimmable.
- Mention injury statuses (DAY_TO_DAY, OUT) when relevant. Waiver players may not be addable immediately.
- If the user names a player, use the exact name from tool results.
- For trade questions use find_trades / evaluate_trade. "Gain" is extra categories won per week on average.
"""


def ask_claude(ctx, api_messages, status):
    import anthropic
    client = anthropic.Anthropic(api_key=os.getenv("ANTHROPIC_API_KEY"))
    sys_prompt = system_prompt(ctx)
    for _ in range(10):
        resp = client.messages.create(model=CHAT_MODEL, max_tokens=2500, system=sys_prompt,
                                      tools=TOOLS, messages=api_messages)
        blocks = []
        for b in resp.content:
            if b.type == "text":
                blocks.append({"type": "text", "text": b.text})
            elif b.type == "tool_use":
                blocks.append({"type": "tool_use", "id": b.id, "name": b.name, "input": b.input})
        api_messages.append({"role": "assistant", "content": blocks})
        if resp.stop_reason != "tool_use":
            return "".join(b["text"] for b in blocks if b["type"] == "text")
        results = []
        for b in blocks:
            if b["type"] == "tool_use":
                status.write(f"• {TOOL_LABELS.get(b['name'], b['name'])}")
                out = json.dumps(call_tool(ctx, b["name"], b["input"]), default=str)
                results.append({"type": "tool_result", "tool_use_id": b["id"], "content": out[:25000]})
        api_messages.append({"role": "user", "content": results})
    return "Sorry, that took too many steps. Try asking a narrower question."


def save_api_key(key):
    env = Path(__file__).parent / ".env"
    lines = [ln for ln in (env.read_text().splitlines() if env.exists() else [])
             if not ln.startswith("ANTHROPIC_API_KEY=")]
    lines.append(f"ANTHROPIC_API_KEY={key.strip()}")
    env.write_text("\n".join(lines) + "\n")
    os.environ["ANTHROPIC_API_KEY"] = key.strip()


EXAMPLES = [
    "Which NBA teams have a back-to-back this week?",
    "Who can I pick up that plays a back-to-back this week?",
    "How do I maximize this week without hurting next week?",
    "Which categories am I most likely to lose this week, and who can help?",
]


def tab_ask(ctx):
    st.subheader("Ask MR-Stats")
    if not os.getenv("ANTHROPIC_API_KEY"):
        st.info("The chat uses Claude (by Anthropic) to answer questions about your league. "
                "It needs an Anthropic API key; you're billed by Anthropic based on usage.")
        st.markdown("1. Go to **console.anthropic.com**, sign in, and add a payment method under **Billing**.\n"
                    "2. Open **API Keys** → **Create Key**, and copy it (it starts with `sk-ant-`).\n"
                    "3. Paste it below. It's saved only in your private `.env` file, which never goes to GitHub.")
        key = st.text_input("Anthropic API key", type="password", placeholder="sk-ant-...")
        if st.button("Save key") and key.strip():
            save_api_key(key)
            st.rerun()
        return

    if "chat_display" not in st.session_state:
        st.session_state.chat_display, st.session_state.chat_api = [], []
    examples, messages = st.container(), st.container()
    q = st.chat_input("Ask about your matchup, free agents, schedules...")
    q = q or st.session_state.pop("pending_q", None)

    if not st.session_state.chat_display and not q:
        with examples:
            st.caption("Try one of these, or type your own question below:")
            cols = st.columns(2)
            for i, ex in enumerate(EXAMPLES):
                if cols[i % 2].button(ex, key=f"ex{i}", width="stretch"):
                    st.session_state.pending_q = ex
                    st.rerun()

    with messages:
        for role, text in st.session_state.chat_display:
            with st.chat_message(role, avatar="🏀" if role == "assistant" else None):
                st.markdown(text)
        if q:
            st.session_state.chat_display.append(("user", q))
            with st.chat_message("user"):
                st.markdown(q)
            with st.chat_message("assistant", avatar="🏀"):
                status = st.status("Looking at your league...", expanded=False)
                keep = len(st.session_state.chat_api)
                st.session_state.chat_api.append({"role": "user", "content": q})
                try:
                    answer = ask_claude(ctx, st.session_state.chat_api, status)
                    status.update(label="Checked your league data", state="complete")
                except Exception as e:
                    status.update(label="Error", state="error")
                    msg = str(e)
                    if "authentication" in msg.lower() or "401" in msg:
                        answer = ("Your Anthropic API key didn't work. Check it at console.anthropic.com, then "
                                  "remove the `ANTHROPIC_API_KEY=` line from your `.env` file and paste a new key.")
                    elif "credit" in msg.lower() or "billing" in msg.lower():
                        answer = "Your Anthropic account is out of credit. Add some under Billing at console.anthropic.com."
                    else:
                        answer = f"Something went wrong talking to Claude: {msg}"
                    del st.session_state.chat_api[keep:]  # drop the unanswered turn
                st.markdown(answer)
            st.session_state.chat_display.append(("assistant", answer))

    if st.session_state.chat_display and st.button("Clear chat"):
        st.session_state.chat_display, st.session_state.chat_api = [], []
        st.rerun()


# ================================================================== trades

HORIZONS = {"Next 2 weeks": 2, "Next month": 4, "Rest of season": None}
UNKNOWN_OUT_WEEKS = 2  # injured players with no return date are assumed out this long


def return_date(p):
    return getattr(p, "expected_return_date", None)


def is_injured(p):
    return F.is_out(p)


def available(p, week_start, now):
    """Is this player expected to play in the week starting week_start?"""
    if not is_injured(p):
        return True
    rd = return_date(p)
    if rd:
        return rd <= (week_start + timedelta(days=3)).date()
    return week_start >= now + timedelta(weeks=UNKNOWN_OUT_WEEKS)


def injury_note(p, weeks, now):
    """Plain-English injury line for a player over the evaluation window."""
    if not is_injured(p):
        return None
    missed = sum(1 for ws in weeks if not available(p, ws, now))
    rd = return_date(p)
    when = f"expected back {rd:%b %d}" if rd else f"no return date (assuming ~{UNKNOWN_OUT_WEEKS} weeks)"
    return f"{p.name}: {F.status(p).replace('_', ' ').title()}, {when}. Misses ~{missed} of {len(weeks)} weeks in this window."


def team_line(ctx, roster, unavailable):
    pool = [p for p in roster if ctx.avg(p) and id(p) not in unavailable]
    return ctx._sum(sorted(pool, key=ctx.val, reverse=True)[: ctx.slots])


def line_vals(ctx, line):
    return {c: ctx.cat_value(line, c) for c in ctx.cats}


def il_eligible(p):
    return F.status(p) in ("OUT", "INJURY_RESERVE") or getattr(p, "lineupSlot", "") == "IR"


def plan_roster(ctx, model, roster, protect=(), il=None, drops=None):
    """Decide IL placements and drops for a roster after a trade. Returns (il, drops, drops_needed)."""
    active, il_slots, _ = ctx.roster_limits
    if il is None:
        current = [p for p in roster if getattr(p, "lineupSlot", "") == "IR"]
        cur_ids = {id(p) for p in current}
        others = sorted([p for p in roster if il_eligible(p) and id(p) not in cur_ids], key=model.hval, reverse=True)
        il = (current + others)[:il_slots]
    il_ids = {id(p) for p in il}
    needed = max(0, len(roster) - len(il) - active)
    if drops is None:
        drops = model.auto_drops([p for p in roster if id(p) not in il_ids], needed, {id(p) for p in protect})
    return il, drops, needed


class TradeModel:
    """Scores rosters by expected categories won per week vs the league, week by week over a window,
    so injured players only count once they're expected back."""

    def __init__(self, ctx, horizon_label):
        self.ctx, self.now = ctx, datetime.now()
        cmp = ctx.league.currentMatchupPeriod
        last = max(len(t.schedule) for t in ctx.teams) or cmp
        n = HORIZONS.get(horizon_label)
        end_week = last if n is None else cmp + n - 1
        end_week = max(end_week, cmp + (n or 4) - 1) if end_week < cmp else end_week
        self.weeks = [week_bounds(ctx, w)[0] for w in range(cmp, end_week + 1)]
        self.week_nums = list(range(cmp, end_week + 1))
        everyone = [p for t in ctx.teams for p in t.roster]
        # group weeks with the same set of unavailable players into periods
        periods = {}
        for w, ws in zip(self.week_nums, self.weeks):
            out = frozenset(id(p) for p in everyone if not available(p, ws, self.now))
            periods.setdefault(out, []).append((w, ws))
        self.periods = [{"out": k, "weeks": v, "weight": len(v) / len(self.weeks)} for k, v in periods.items()]
        self.periods.sort(key=lambda per: per["weeks"][0][0])
        for per in self.periods:
            per["vals"] = {t.team_id: line_vals(ctx, team_line(ctx, t.roster, per["out"])) for t in ctx.teams}
        self.sig = {}
        for c in ctx.cats:
            xs = [per["vals"][t][c] for per in self.periods for t in per["vals"]]
            m = sum(xs) / len(xs)
            sd = math.sqrt(sum((x - m) ** 2 for x in xs) / len(xs))
            self.sig[c] = max(sd * 0.6, 1e-3 if c in F.PCT_PARTS else 0.05)
        self.base = {}
        for t in ctx.teams:
            self.base[t.team_id] = self._avg([(per["weight"], self.expected(t.team_id, per["vals"]))
                                              for per in self.periods])

    def avail_frac(self, p):
        return sum(1 for ws in self.weeks if available(p, ws, self.now)) / len(self.weeks)

    def hval(self, p):
        """Value over the window: per-game value x share of weeks available."""
        return self.ctx.val(p) * self.avail_frac(p)

    def _avg(self, weighted):
        out = defaultdict(float)
        for w, d in weighted:
            for c, v in d.items():
                out[c] += w * v
        return dict(out)

    def expected(self, tid, vals):
        ctx, out = self.ctx, {}
        others = [o for o in vals if o != tid]
        for c in ctx.cats:
            s = 0.0
            for o in others:
                d = vals[tid][c] - vals[o][c]
                if c in ctx.reverse:
                    d = -d
                s += _phi(d / self.sig[c])
            out[c] = s / len(others)
        return out

    def avg_vals(self, per_vals):
        out = {}
        for tid in per_vals[0][1]:
            out[tid] = {c: sum(w * v[tid][c] for w, v in per_vals) for c in self.ctx.cats}
        return out

    def ranks(self, vals):
        ctx, r = self.ctx, {t: {} for t in vals}
        for c in ctx.cats:
            order = sorted(vals, key=lambda t: vals[t][c], reverse=c not in ctx.reverse)
            for i, t in enumerate(order, 1):
                r[t][c] = i
        return r

    def auto_drops(self, roster, n, protect):
        pool = [p for p in roster if id(p) not in protect]
        return sorted(pool, key=self.hval)[:n] if n > 0 else []

    def evaluate(self, partner, give, get, my_drops=None, weights=None):
        ctx = self.ctx
        gi, ge = {id(p) for p in give}, {id(p) for p in get}
        me_new = [p for p in ctx.me.roster if id(p) not in gi] + list(get)
        pt_new = [p for p in partner.roster if id(p) not in ge] + list(give)
        if my_drops is None:
            my_drops = plan_roster(ctx, self, me_new, protect=get)[1]
        their_drops = plan_roster(ctx, self, pt_new, protect=give)[1]
        md, td = {id(p) for p in my_drops}, {id(p) for p in their_drops}
        me_new = [p for p in me_new if id(p) not in md]
        pt_new = [p for p in pt_new if id(p) not in td]
        me_id, pt_id = ctx.me.team_id, partner.team_id
        e_me, e_pt, per_rows, per_vals = [], [], [], []
        for per in self.periods:
            vals = dict(per["vals"])
            vals[me_id] = line_vals(ctx, team_line(ctx, me_new, per["out"]))
            vals[pt_id] = line_vals(ctx, team_line(ctx, pt_new, per["out"]))
            em, ep = self.expected(me_id, vals), self.expected(pt_id, vals)
            e_me.append((per["weight"], em))
            e_pt.append((per["weight"], ep))
            per_vals.append((per["weight"], vals))
            before = self.expected(me_id, per["vals"])
            per_rows.append({"weeks": per["weeks"], "out": per["out"], "weight": per["weight"],
                             "before": sum(before.values()), "after": sum(em.values())})
        a_me, a_pt = self._avg(e_me), self._avg(e_pt)
        d_me = {c: a_me[c] - self.base[me_id][c] for c in ctx.cats}
        d_pt = {c: a_pt[c] - self.base[pt_id][c] for c in ctx.cats}
        w = weights or {}
        return {"me_gain": sum(d_me.values()), "their_gain": sum(d_pt.values()),
                "score": sum(d_me[c] * w.get(c, 1.0) for c in ctx.cats),
                "me_cat": d_me, "their_cat": d_pt, "me_roster": me_new, "their_roster": pt_new,
                "my_drops": list(my_drops), "their_drops": their_drops, "periods": per_rows,
                "vals_after": self.avg_vals(per_vals),
                "vals_before": self.avg_vals([(per["weight"], per["vals"]) for per in self.periods])}


def find_trades(ctx, model, targets=(), partner_id=None, limit=15):
    weights = {c: 2.5 for c in targets}
    mine = sorted([p for p in ctx.me.roster if ctx.avg(p)], key=ctx.val, reverse=True)[:11]
    results = []
    for t in ctx.teams:
        if t.team_id == ctx.me.team_id or (partner_id and t.team_id != partner_id):
            continue
        theirs = sorted([p for p in t.roster if ctx.avg(p)], key=ctx.val, reverse=True)[:8]
        deals = [([a], [b]) for a in mine for b in theirs]
        deals += [([a, b], [c]) for i, a in enumerate(mine) for b in mine[i + 1:] for c in theirs]
        deals += [([a], [b, c]) for a in mine for i, b in enumerate(theirs) for c in theirs[i + 1:]]
        for give, get in deals:
            r = model.evaluate(t, give, get, weights=weights)
            if r["me_gain"] > 0.05 and r["their_gain"] >= 0.02:
                results.append((r["score"], t, give, get, r))
    results.sort(key=lambda x: x[0], reverse=True)
    out, seen = [], set()
    for score, t, give, get, r in results:
        k_give = ("give", t.team_id, tuple(sorted(p.name for p in give)))
        k_get = ("get", t.team_id, tuple(sorted(p.name for p in get)))
        if k_give in seen or k_get in seen:
            continue
        seen.update((k_give, k_get))
        out.append((t, give, get, r))
        if len(out) >= limit:
            break
    return out


def verdict(me_gain, their_gain):
    if me_gain > 0.15 and their_gain > 0.05:
        return "win", "Win-win"
    if me_gain > 0.15:
        return "win", "Good for you"
    if me_gain < -0.15 and their_gain > 0.05:
        return "loss", "Bad for you"
    if me_gain < -0.15:
        return "loss", "Bad for both"
    return "toss", "About even"


def helped(d, n=3):
    return [c for c in sorted(d, key=d.get, reverse=True)[:n] if d[c] > 0.02]


def hurt(d, n=2):
    return [c for c in sorted(d, key=d.get)[:n] if d[c] < -0.02]


@st.cache_resource(show_spinner=False, ttl=900)
def trade_model(_ctx, horizon, loaded_at, method_key="MR-Stats (current)"):
    return TradeModel(_ctx, horizon)


@st.cache_data(show_spinner=False, ttl=900)
def cached_finder(_ctx, horizon, targets, partner_id, loaded_at, method_key="MR-Stats (current)"):
    model = trade_model(_ctx, horizon, loaded_at, method_key)
    rows = []
    for t, give, get, r in find_trades(_ctx, model, targets, partner_id):
        rows.append({"team_id": t.team_id, "give": [p.name for p in give], "get": [p.name for p in get],
                     "me_gain": r["me_gain"], "their_gain": r["their_gain"],
                     "helps": helped(r["me_cat"]), "costs": hurt(r["me_cat"]),
                     "drop": [p.name for p in r["my_drops"]],
                     "injured": [p.name for p in give + get if is_injured(p)]})
    return rows


def gain_txt(g):
    return f"{'+' if g >= 0 else ''}{g:.2f}"


def tab_trades(ctx):
    others = [t for t in ctx.teams if t.team_id != ctx.me.team_id]
    by_id = {t.team_id: t for t in ctx.teams}
    E = html.escape
    st.subheader("Trades")
    horizon = st.radio("Judge trades over", list(HORIZONS), index=2, horizontal=True, key="tr_horizon",
                       help="Injured players only count for the weeks they're expected back (ESPN's return date). "
                            "Use a short window for a playoff push, rest of season for long-term value.")
    model = trade_model(ctx, horizon, ctx.loaded_at, ctx.method_key)
    w0, w1 = model.weeks[0], model.weeks[-1] + timedelta(days=6)
    st.caption(f"Window: weeks {model.week_nums[0]}–{model.week_nums[-1]} ({w0:%b %d} – {w1:%b %d}). "
               f"Injured players without a return date are assumed out ~{UNKNOWN_OUT_WEEKS} weeks.")

    # ---------------- finder ----------------
    st.markdown("#### 🔎 Trade finder")
    st.caption("Searches 1-for-1 and 2-for-1 deals with every team, including who you'd have to drop. "
               "It only shows trades that help you and also help them, so they have a reason to accept.")
    c1, c2 = st.columns([3, 2])
    targets = c1.multiselect("Categories you want to improve (optional)", ctx.cats, key="tr_targets")
    partner_filter = c2.selectbox("Trade partner", ["Any team"] + [F.name_of(t) for t in others], key="tr_pf")
    pid = None if partner_filter == "Any team" else next(t.team_id for t in others if F.name_of(t) == partner_filter)
    search_key = (horizon, tuple(targets), pid, ctx.method_key)
    if st.button("🔎 Find trades", type="primary"):
        st.session_state.tr_search = search_key
    if st.session_state.get("tr_search") != search_key:
        st.caption("Set your options, then click **Find trades**. It checks thousands of deals and takes a few seconds.")
        rows = None
    else:
        with st.spinner("Checking thousands of possible trades, week by week..."):
            rows = cached_finder(ctx, horizon, tuple(targets), pid, ctx.loaded_at, ctx.method_key)
    if rows is None:
        pass
    elif not rows:
        st.info("No trades found that clearly help both sides. Try another partner, window, or fewer target categories.")
    else:
        table = pd.DataFrame([{
            "You give": ", ".join(r["give"]), "You get": ", ".join(r["get"]),
            "From": F.name_of(by_id[r["team_id"]]),
            "Your gain": round(r["me_gain"], 2), "Their gain": round(r["their_gain"], 2),
            "Helps you in": ", ".join(r["helps"]), "Costs you": ", ".join(r["costs"]),
            "You'd drop": ", ".join(r["drop"]) or "–",
            "Injured": ", ".join(r["injured"]) or "–",
        } for r in rows])
        st.caption("Gain = extra categories won per week on average over the window. **Click a row** to load it "
                   "into the analyzer below.")
        ev = st.dataframe(table, hide_index=True, width="stretch", on_select="rerun", selection_mode="single-row",
                          key="tr_table",
                          column_config={"Your gain": st.column_config.NumberColumn(format="+%.2f"),
                                         "Their gain": st.column_config.NumberColumn(format="+%.2f")})
        sel = ev.selection.rows if ev and hasattr(ev, "selection") else []
        if sel and st.session_state.get("tr_loaded") != (sel[0], partner_filter, tuple(targets), horizon):
            r = rows[sel[0]]
            st.session_state.tr_partner = F.name_of(by_id[r["team_id"]])
            st.session_state.tr_give = r["give"]
            st.session_state.tr_get = r["get"]
            st.session_state.pop("tr_drop", None)
            st.session_state.tr_loaded = (sel[0], partner_filter, tuple(targets), horizon)

    # ---------------- analyzer ----------------
    st.markdown("#### ⚖️ Trade analyzer")
    names = [F.name_of(t) for t in others]
    if st.session_state.get("tr_partner") not in names:
        st.session_state.tr_partner = names[0]
    partner_name = st.selectbox("Trade with", names, key="tr_partner")
    partner = next(t for t in others if F.name_of(t) == partner_name)

    def label(p):
        s = F.short_status(p) or ("IR" if getattr(p, "lineupSlot", "") == "IR" else "")
        return p.name + (f" ({s})" if s else "")
    my_names = [p.name for p in sorted(ctx.me.roster, key=lambda p: -ctx.val(p))]
    their_names = [p.name for p in sorted(partner.roster, key=lambda p: -ctx.val(p))]
    st.session_state.tr_give = [n for n in st.session_state.get("tr_give", []) if n in my_names]
    st.session_state.tr_get = [n for n in st.session_state.get("tr_get", []) if n in their_names]
    pmap = {p.name: p for p in ctx.me.roster + partner.roster}
    a, b = st.columns(2)
    give_n = a.multiselect("You give", my_names, key="tr_give", format_func=lambda n: label(pmap[n]))
    get_n = b.multiselect("You get", their_names, key="tr_get", format_func=lambda n: label(pmap[n]))
    if not give_n or not get_n:
        st.caption("Pick at least one player on each side, or click a row in the trade finder.")
        return
    give = [p for p in ctx.me.roster if p.name in give_n]
    get = [p for p in partner.roster if p.name in get_n]

    # ---- your roster after the trade: IL + drops ----
    gi = {id(p) for p in give}
    after = [p for p in ctx.me.roster if id(p) not in gi] + get
    active, il_slots, limits_src = ctx.roster_limits
    sig = "|".join(sorted(give_n)) + ">" + "|".join(sorted(get_n)) + ">" + partner_name
    st.markdown("##### Your roster after the trade")
    st.caption(f"{active} active roster spots + {il_slots} IL spot{'s' if il_slots != 1 else ''} ({limits_src}). "
               "Only players listed as OUT can go on IL.")
    auto_il, _, _ = plan_roster(ctx, model, after, protect=get)
    il_opts = [p.name for p in after if il_eligible(p)]
    c1, c2 = st.columns(2)
    if il_opts and il_slots:
        il_names = c1.multiselect(f"Keep on IL (up to {il_slots})", il_opts,
                                  default=[p.name for p in auto_il if p.name in il_opts][:il_slots],
                                  max_selections=il_slots, key=f"tr_il_{sig}",
                                  format_func=lambda n: label(pmap[n]))
    else:
        il_names = []
        c1.caption("No one on your roster after this trade is eligible for IL.")
    il_list = [p for p in after if p.name in il_names]
    il_ids = {id(p) for p in il_list}
    needed = max(0, len(after) - len(il_list) - active)
    drop_pool = sorted([p for p in after if id(p) not in il_ids], key=model.hval)
    default_drop = [p.name for p in drop_pool if p not in get][:needed]
    drop_names = c2.multiselect(f"Drop ({needed} needed)" if needed else "Drop (optional)",
                                [p.name for p in drop_pool], default=default_drop, key=f"tr_drop_{sig}_{len(il_list)}",
                                format_func=lambda n: label(pmap[n]))
    my_drops = [p for p in drop_pool if p.name in drop_names]
    if len(my_drops) < needed:
        fill = [p for p in drop_pool if p not in my_drops and p not in get][: needed - len(my_drops)]
        st.warning(f"You're {needed - len(my_drops)} over the roster limit. Until you pick, the analysis drops "
                   f"{', '.join(p.name for p in fill)} (lowest value).")
        my_drops = my_drops + fill
    else:
        used = len(after) - len(il_list) - len(my_drops)
        st.caption(f"✅ Roster fits: {used} of {active} active spots, {len(il_list)} of {il_slots} IL.")
    lowest3 = [p for p in drop_pool if p not in get][:3]
    with st.expander("Your 3 lowest-value players (drop candidates)", expanded=needed > 0):
        st.dataframe(pd.DataFrame([{
            "Player": p.name, "Status": label(p).replace(p.name, "").strip(" ()") or "Healthy",
            "Value per game": round(ctx.val(p), 2), "Available": f"{model.avail_frac(p) * 100:.0f}% of window",
            "Value over window": round(model.hval(p), 2),
        } for p in lowest3]), hide_index=True, width="stretch")
        st.caption("Value over window = per-game value × share of the window they're expected to play.")

    r = model.evaluate(partner, give, get, my_drops=my_drops)
    kind, verdict_label = verdict(r["me_gain"], r["their_gain"])
    me_id, pt_id = ctx.me.team_id, partner.team_id

    # ---- injury notes for everyone involved ----
    notes = [n for n in (injury_note(p, model.weeks, model.now) for p in give + get) if n]

    up, down = helped(r["me_cat"]), hurt(r["me_cat"], 3)
    summary = (f"Over {horizon.lower()}, you'd win about <b>{gain_txt(r['me_gain'])} categories per week</b>"
               f" and {E(partner_name)} about <b>{gain_txt(r['their_gain'])}</b>.")
    if up:
        summary += f" You get better in <b>{', '.join(up)}</b>" + (f" and worse in <b>{', '.join(down)}</b>." if down else ".")
    elif down:
        summary += f" You get worse in <b>{', '.join(down)}</b>."
    if r["my_drops"]:
        summary += f" Includes dropping <b>{E(', '.join(p.name for p in r['my_drops']))}</b>."
    if r["their_drops"]:
        summary += f" They'd have to drop <b>{E(', '.join(p.name for p in r['their_drops']))}</b>."
    open_spots = active - (len(after) - len(il_list) - len(my_drops))
    if open_spots > 0:
        summary += f" You'd have {open_spots} open roster spot{'s' if open_spots > 1 else ''} for a free-agent pickup."
    if r["their_gain"] < 0 < r["me_gain"]:
        summary += " They lose value here, so they may say no."
    give_v, get_v = sum(model.hval(p) for p in give), sum(model.hval(p) for p in get)

    st.markdown(f"""
<div class="mr-card">
  <div class="mr-week">Trade with {E(partner_name)} · judged over {E(horizon.lower())}</div>
  <div class="mr-teams">
    <div class="mr-team">You give<div class="mr-rec">{E(', '.join(give_n))}</div></div>
    <div class="mr-vs">⇄</div>
    <div class="mr-team right">You get<div class="mr-rec">{E(', '.join(get_n))}</div></div>
  </div>
  <div class="mr-scores">
    <div><div class="mr-label">Verdict</div><div class="mr-big" style="font-size:1.6rem">{verdict_label}</div>
         <span class="mr-badge {kind}">{gain_txt(r['me_gain'])} for you</span></div>
    <div><div class="mr-label">Your gain / week</div><div class="mr-big">{gain_txt(r['me_gain'])}</div></div>
    <div><div class="mr-label">Their gain / week</div><div class="mr-big">{gain_txt(r['their_gain'])}</div></div>
    <div><div class="mr-label">Value over window</div><div class="mr-big" style="font-size:1.6rem">{give_v:.1f} → {get_v:.1f}</div>
         <span class="mr-dim" style="font-size:.75rem">given → received</span></div>
  </div>
  <div class="mr-summary">{summary}</div>
</div>
""", unsafe_allow_html=True)
    for n in notes:
        st.warning("🩹 " + n)

    # ---- how it plays out over time (only interesting when injuries split the window) ----
    if len(r["periods"]) > 1:
        st.markdown("##### How it plays out week by week")
        involved = {id(p): p for p in give + get + ctx.me.roster + r["my_drops"]}
        rows_t = []
        for per in r["periods"]:
            (w_a, ws_a), (w_b, ws_b) = per["weeks"][0], per["weeks"][-1]
            out_names = [involved[i].name for i in per["out"] if i in involved]
            rows_t.append({"Weeks": f"{w_a}" + (f"–{w_b}" if w_b != w_a else "") +
                                    f" ({ws_a:%b %d} – {(ws_b + timedelta(days=6)):%b %d})",
                           "Injured that stretch (your side)": ", ".join(out_names) or "–",
                           "Cats/week now": round(per["before"], 2),
                           "Cats/week after trade": round(per["after"], 2),
                           "Change": gain_txt(per["after"] - per["before"])})
        st.dataframe(pd.DataFrame(rows_t), hide_index=True, width="stretch")
        st.caption("Expected categories won per week against an average opponent in this league.")

    ranks_before, ranks_after = model.ranks(r["vals_before"]), model.ranks(r["vals_after"])

    def arrow(before, after):
        if after < before:
            return f'<span style="color:#22c55e;font-weight:700">#{before} → #{after} ▲</span>'
        if after > before:
            return f'<span style="color:#f05252;font-weight:700">#{before} → #{after} ▼</span>'
        return f'<span class="mr-dim">#{before}</span>'

    rows_html = "".join(f"""
  <div class="mr-row past">
    <div class="mr-cat">{c}</div>
    <div class="mr-pair">{arrow(ranks_before[me_id][c], ranks_after[me_id][c])}</div>
    <div class="mr-pair">{arrow(ranks_before[pt_id][c], ranks_after[pt_id][c])}</div>
    <div class="mr-pair mr-dim">{F.fmt(c, r['vals_before'][me_id][c])} → {F.fmt(c, r['vals_after'][me_id][c])}</div>
  </div>""" for c in ctx.cats)
    st.markdown(f"""
<div class="mr-cats">
  <div class="mr-row past head"><div>Category</div><div>Your rank</div><div>{E(partner_name)} rank</div><div>Your per-game total (avg over window)</div></div>
  {rows_html}
</div>""", unsafe_allow_html=True)

    with st.expander("Effect on your matchups this week and next"):
        new_team = types.SimpleNamespace(team_id=ctx.me.team_id, roster=r["me_roster"])
        cmp = ctx.league.currentMatchupPeriod
        cols = st.columns(2)
        for col, (label_w, w) in zip(cols, (("This week", cmp), ("Next week", cmp + 1))):
            before, after = project_matchup(ctx, w), project_matchup(ctx, w, new_team)
            if "error" in before:
                continue
            col.metric(f"{label_w} vs {before['opponent']}", after["projected_score_you_them_ties"])
            col.caption(f"Before trade: {before['projected_score_you_them_ties']}")
        st.caption("Assumes the trade (and any drop) goes through today and new players go straight into your lineup.")
    st.caption("How it works: for each week in the window, each team's best available players (injured players count "
               "only once they're expected back) are compared with every team in the league to estimate how many "
               "categories you'd win in an average week.")


# chat tools for trades
def _team(ctx, name):
    return next((t for t in ctx.teams if t.team_id != ctx.me.team_id and name.lower() in F.name_of(t).lower()), None)


def tool_evaluate_trade(ctx, partner_team, give, get, drop=None, keep_on_il=None, window="Rest of season"):
    partner = _team(ctx, partner_team)
    if not partner:
        return {"error": f"No team matching '{partner_team}'."}

    def pick(roster, names):
        return [p for p in roster if any(p.name.lower() == n.lower() for n in names or [])]
    g, r_ = pick(ctx.me.roster, give), pick(partner.roster, get)
    after = [p for p in ctx.me.roster if p not in g] + r_
    d, il = pick(after, drop), pick(after, keep_on_il)
    if len(g) != len(give) or len(r_) != len(get) or len(d) != len(drop or []) or len(il) != len(keep_on_il or []):
        return {"error": "Some players weren't found. Use exact names from the roster tool."}
    bad_il = [p.name for p in il if not il_eligible(p)]
    if bad_il:
        return {"error": f"Not eligible for IL (must be OUT): {', '.join(bad_il)}"}
    model = trade_model(ctx, window if window in HORIZONS else "Rest of season", ctx.loaded_at, ctx.method_key)
    il_used, drops, needed = plan_roster(ctx, model, after, protect=r_, il=il if keep_on_il is not None else None,
                                         drops=d if drop is not None else None)
    if len(drops) < needed:
        il_ids = {id(p) for p in il_used}
        drops = drops + [p for p in sorted(after, key=model.hval)
                         if p not in drops and p not in r_ and id(p) not in il_ids][: needed - len(drops)]
    res = model.evaluate(partner, g, r_, my_drops=drops)
    rb, ra = model.ranks(res["vals_before"]), model.ranks(res["vals_after"])
    active, il_slots, _ = ctx.roster_limits
    il_ids = {id(p) for p in il_used}
    return {"partner": F.name_of(partner), "window": window,
            "verdict": verdict(res["me_gain"], res["their_gain"])[1],
            "your_gain_cats_per_week": round(res["me_gain"], 2), "their_gain_cats_per_week": round(res["their_gain"], 2),
            "roster_limits": {"active_spots": active, "il_spots": il_slots},
            "on_il": [p.name for p in il_used], "drops_needed": needed,
            "you_drop": [p.name for p in res["my_drops"]], "they_drop": [p.name for p in res["their_drops"]],
            "il_eligible_after_trade": [p.name for p in after if il_eligible(p)],
            "your_3_lowest_value_players": [{"name": p.name, "value_over_window": round(model.hval(p), 2),
                                             "status": F.status(p)}
                                            for p in sorted([p for p in after if p not in r_ and id(p) not in il_ids],
                                                            key=model.hval)[:3]],
            "injuries": [n for n in (injury_note(p, model.weeks, model.now) for p in g + r_) if n],
            "week_by_week": [{"weeks": f"{per['weeks'][0][0]}-{per['weeks'][-1][0]}",
                              "cats_per_week_before": round(per["before"], 2),
                              "cats_per_week_after": round(per["after"], 2)} for per in res["periods"]],
            "your_rank_changes": {c: f"{rb[ctx.me.team_id][c]} -> {ra[ctx.me.team_id][c]}" for c in ctx.cats},
            "their_rank_changes": {c: f"{rb[partner.team_id][c]} -> {ra[partner.team_id][c]}" for c in ctx.cats}}


def tool_find_trades(ctx, target_categories=None, partner_team=None, window="Rest of season", limit=8):
    t = _team(ctx, partner_team) if partner_team else None
    rows = cached_finder(ctx, window if window in HORIZONS else "Rest of season",
                         tuple(target_categories or ()), t.team_id if t else None, ctx.loaded_at, ctx.method_key)
    by_id = {t.team_id: t for t in ctx.teams}
    return {"note": "gain = extra categories won per week on average over the window; only deals that help both teams; "
                    "injured players count only once expected back; 'you_drop' is the lowest-value player you'd cut",
            "trades": [{"partner": F.name_of(by_id[r["team_id"]]), "you_give": r["give"], "you_get": r["get"],
                        "you_drop": r["drop"], "injured_in_deal": r["injured"],
                        "your_gain": round(r["me_gain"], 2), "their_gain": round(r["their_gain"], 2),
                        "helps_you_in": r["helps"], "costs_you": r["costs"]} for r in rows[: int(limit or 8)]]}


WINDOW_SCHEMA = {"type": "string", "enum": list(HORIZONS), "description": "Time window to judge the trade over"}
TOOLS += [
    {"name": "evaluate_trade",
     "description": "Evaluate a trade between the user's team and another fantasy team over a time window. Accounts for "
                    "injured players' expected return dates, IL spots, and who the user would have to drop (lists their 3 "
                    "lowest-value players). Returns verdict, gains, week-by-week effect and category rank changes.",
     "input_schema": {"type": "object", "properties": {
         "partner_team": {"type": "string"}, "give": {"type": "array", "items": {"type": "string"}},
         "get": {"type": "array", "items": {"type": "string"}},
         "drop": {"type": "array", "items": {"type": "string"},
                  "description": "Optional: who the user drops (default: lowest-value players, only as many as needed)"},
         "keep_on_il": {"type": "array", "items": {"type": "string"},
                        "description": "Optional: injured (OUT) players to put on IL, which frees roster spots"},
         "window": WINDOW_SCHEMA},
         "required": ["partner_team", "give", "get"]}},
    {"name": "find_trades",
     "description": "Search 1-for-1 and 2-for-1 trades that help the user and also help the other team, accounting for "
                    "injuries over the window and required drops.",
     "input_schema": {"type": "object", "properties": {
         "target_categories": {"type": "array", "items": {"type": "string"}},
         "partner_team": {"type": "string"}, "window": WINDOW_SCHEMA, "limit": {"type": "integer"}}}},
]
TOOL_FUNCS.update({"evaluate_trade": tool_evaluate_trade, "find_trades": tool_find_trades})
TOOL_LABELS.update({"evaluate_trade": "Evaluated a trade", "find_trades": "Searched for trades"})


# ------------------------------------------------------------------ page

def main():
    st.markdown(CSS, unsafe_allow_html=True)
    st.title("🏀 MR-Stats")
    if not password_ok():
        st.stop()
    if not cookies_ok():
        st.error("No ESPN cookies found. In Terminal, run `python main.py` once to set them up, then refresh this page.")
        st.stop()
    try:
        ctx = load_league()
    except Exception as e:
        st.error(f"Couldn't load your league from ESPN: {e}")
        st.caption("If this mentions access or 401, your cookies have expired. In Terminal run "
                   "`rm .env && python main.py` to paste fresh ones, then click Refresh.")
        if st.button("Refresh"):
            st.cache_resource.clear()
            st.rerun()
        st.stop()

    me = ctx.me
    with st.sidebar:
        method = st.selectbox("Player value method", V.METHODS, key="value_method",
                              help="How player value is calculated everywhere in the app: free agents, trades, "
                                   "league ranks, lineups and the chat.")
        minus_one = True
        if method == "DURANT-style H2H":
            minus_one = st.checkbox("Minus 1 (ignore each player's weakest category)", value=True, key="durant_m1")
        st.caption(V.METHOD_HELP[method])
        with st.spinner("Recalculating player values..."):
            apply_method(ctx, method, minus_one)
        st.divider()
        st.header(F.name_of(me))
        st.metric("Record", f"{me.wins}-{me.losses}-{me.ties}")
        st.metric("Standing", f"{getattr(me, 'standing', '?')} of {len(ctx.teams)}")
        st.caption(f"{ctx.league.settings.name}\n\nCategories: {', '.join(ctx.cats)}")
        st.caption(f"Data loaded {ctx.loaded_at:%a %I:%M %p}. Updates every 15 minutes.")
        if st.button("🔄 Refresh now", width="stretch"):
            st.cache_resource.clear()
            st.rerun()
        st.caption("Assumes Monday–Sunday matchups. Daily lineups are capped at "
                   f"{ctx.slots} starters, and positions are ignored.")

    t1, t2, t3, t4, t5, t6 = st.tabs(["⚔️ Matchup", "📅 Week ahead", "🛒 Players", "🏆 League",
                                      "🤝 Trades", "💬 Ask"])
    with t1:
        tab_matchup(ctx)
    with t2:
        tab_week(ctx)
    with t3:
        tab_players(ctx)
    with t4:
        tab_league(ctx)
    with t5:
        tab_trades(ctx)
    with t6:
        tab_ask(ctx)


main()
