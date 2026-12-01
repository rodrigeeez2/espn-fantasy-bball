"""
MR-Stats web app. Start it with:   streamlit run app.py
It opens in your browser at http://localhost:8501
"""
import os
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


# ------------------------------------------------------------------ data load

@st.cache_resource(ttl=900, show_spinner="Loading your league from ESPN...")
def load_league():
    league = F.connect()
    ctx = F.Ctx(league)
    ctx.fas = league.free_agents(size=150)
    ctx.compute_values(ctx.fas)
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

def tab_matchup(ctx):
    cmp = ctx.league.currentMatchupPeriod
    opp = F.opponent(ctx.me, cmp)
    if not opp:
        st.info("Couldn't find this week's opponent.")
        return None
    now = datetime.now()
    start, end = F.matchup_window(now)
    live = live_scores(ctx, {ctx.me.team_id, opp.team_id})

    rest_me, used_me, poss_me = ctx.project(ctx.me, now, end)
    rest_op, used_op, _ = ctx.project(opp, now, end)
    sofar_me, _, _ = ctx.project(ctx.me, start, now)
    sofar_op, _, _ = ctx.project(opp, start, now)

    def final(tid, rest, sofar, c):
        cur = live.get(tid, {}).get(c)
        if cur is None:
            return None, ctx.cat_value(rest, c)
        if c in F.PCT_PARTS:
            m, a = F.PCT_PARTS[c]
            att = sofar[a] + rest[a]
            return cur, ((cur * sofar[a] + rest[m]) / att) if att else cur
        return cur, cur + rest[c]

    now_me, now_op, proj_me, proj_op = {}, {}, {}, {}
    for c in ctx.cats:
        now_me[c], proj_me[c] = final(ctx.me.team_id, rest_me, sofar_me, c)
        now_op[c], proj_op[c] = final(opp.team_id, rest_op, sofar_op, c)
    rows, (w, l, t) = compare_rows(ctx, proj_me, proj_op)

    st.subheader(f"Week {cmp}: {F.name_of(ctx.me)} vs {F.name_of(opp)}")
    st.caption(f"{start:%a %b %d} – {end:%a %b %d}. Projection = live score + your best "
               f"{ctx.slots} healthy players for each remaining game.")
    a, b, c_, d = st.columns(4)
    a.metric("Projected result", record_text(w, l, t))
    b.metric("Your games left", used_me)
    c_.metric("Their games left", used_op)
    d.metric("Wasted bench games", poss_me - used_me,
             help="Games by your players that won't count because your lineup is full")

    df = pd.DataFrame([{
        "Category": c,
        "You now": F.fmt(c, now_me[c]) if now_me[c] is not None else "–",
        "Them now": F.fmt(c, now_op[c]) if now_op[c] is not None else "–",
        "You (proj)": F.fmt(c, a_),
        "Them (proj)": F.fmt(c, b_),
        "Edge": e,
    } for c, a_, b_, e in rows])
    st.dataframe(df.style.map(edge_style, subset=["Edge"]), hide_index=True, width="stretch")
    toss = [r[0] for r in rows if "toss-up" in r[3]]
    if toss:
        st.info(f"Toss-ups: **{', '.join(toss)}**. These are the categories a streamer or lineup tweak can flip. "
                "Check the Free Agents tab with these selected as focus categories.")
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
