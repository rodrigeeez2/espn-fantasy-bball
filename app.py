"""
MR-Stats web app. Start it with:   streamlit run app.py
It opens in your browser at http://localhost:8501
"""
import html
import json
import math
import os
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import streamlit as st
from dotenv import load_dotenv

import fantasy as F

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
    ctx.ranks = F.compute_ranks(ctx)
    ctx.loaded_at = datetime.now()
    return ctx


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


def tab_matchup(ctx):
    cmp = ctx.league.currentMatchupPeriod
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
    st.caption("Rank 1 = best in the league in that category, based on each team's best healthy players right now.")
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


# ------------------------------------------------------------------ page

def main():
    st.markdown(CSS, unsafe_allow_html=True)
    st.title("🏀 MR-Stats")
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

    t1, t2, t3, t4 = st.tabs(["⚔️ Matchup", "📅 Week ahead", "🛒 Free agents", "🏆 League"])
    with t1:
        tab_matchup(ctx)
    with t2:
        tab_week(ctx)
    with t3:
        tab_free_agents(ctx)
    with t4:
        tab_league(ctx)


main()
