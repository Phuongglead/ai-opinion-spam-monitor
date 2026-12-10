"""Monitoring dashboard.   streamlit run webmining/dashboard.py"""
import json
import os
import sqlite3
import sys
from pathlib import Path

import networkx as nx
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from webmining import config, privacy, storage, watchlist  # noqa: E402

st.set_page_config(page_title="AI opinion-spam monitor", layout="wide")


@st.cache_resource
def db():
    return sqlite3.connect(f"file:{config.DB_PATH.as_posix()}?mode=ro", uri=True, check_same_thread=False)


@st.cache_data(ttl=60)
def q(sql, params=()):
    return pd.read_sql_query(sql, db(), params=params)


if not config.DB_PATH.exists():
    st.error("No database yet. Run: python -m webmining.run_daily --replay 2026-10-01 2026-10-27")
    st.stop()

storage.connect().close()  # make sure the warning-list tables exist in older databases
days = q("SELECT as_of FROM daily_metrics ORDER BY as_of").as_of.tolist()
if not days:
    st.warning("No snapshots yet — run the pipeline first.")
    st.stop()

st.sidebar.title("AI opinion-spam monitor")
hide = st.sidebar.checkbox("Pseudonymise ordinary accounts", value=True)
owners = set(q("SELECT DISTINCT lower(influencer) i FROM tweets").i)
show_name = privacy.make_anon(owners) if hide else (lambda u: u)
as_of = st.sidebar.select_slider("Snapshot date", options=days, value=days[-1])
runs = q("SELECT run_id, started_at, mode, as_of, status, n_new_tweets, message FROM runs ORDER BY run_id DESC LIMIT 10")
last = runs.iloc[0] if len(runs) else None
if last is not None:
    st.sidebar.caption(f"Last run #{last.run_id} ({last['mode']}) {last.started_at} — **{last.status}**")

m = q("SELECT * FROM daily_metrics WHERE as_of = ?", (as_of,)).iloc[0]
dm = q("SELECT * FROM daily_metrics ORDER BY as_of")

tabs = st.tabs(["Overview", "Link analysis", "Communities", "Opinion spam", "Suspicious accounts", "Pipeline",
                "Warning list", "Review (admin)"])

# ------------------------------------------------------------------ overview
with tabs[0]:
    c = st.columns(6)
    c[0].metric("Tweets", f"{m.n_tweets:,}", f"+{m.n_new_tweets:,} today")
    c[1].metric("Accounts (nodes)", f"{m.n_users:,}")
    c[2].metric("Interactions (edges)", f"{m.n_edges:,}")
    c[3].metric("AI-like comments", f"{m.ai_ratio:.1%}",
                None if pd.isna(m.ai_ratio_new) else f"{m.ai_ratio_new:.1%} today", delta_color="off")
    c[4].metric("Communities", int(m.n_communities), f"Q = {m.modularity:.3f}", delta_color="off")
    c[5].metric("AI assortativity", "n/a" if pd.isna(m.ai_assortativity) else f"{m.ai_assortativity:+.3f}")
    left, right = st.columns(2)
    fig = go.Figure()
    fig.add_bar(x=dm.as_of, y=dm.n_new_tweets, name="new tweets", marker_color="#bdc3c7")
    fig.add_scatter(x=dm.as_of, y=dm.ai_ratio_new, name="AI-like share (new)", yaxis="y2",
                    line=dict(color="#c0392b"))
    fig.update_layout(title="Daily volume and AI-like share", height=360,
                      yaxis2=dict(overlaying="y", side="right", range=[0, 0.6], tickformat=".0%"))
    left.plotly_chart(fig, width="stretch")
    sent = dm[["as_of", "pos_ratio", "neu_ratio", "neg_ratio"]].melt("as_of", var_name="sentiment", value_name="share")
    right.plotly_chart(px.area(sent, x="as_of", y="share", color="sentiment", height=360,
                               color_discrete_map={"pos_ratio": "#27ae60", "neu_ratio": "#95a5a6",
                                                   "neg_ratio": "#c0392b"},
                               title="Sentiment of all comments (cumulative)"), width="stretch")

# ------------------------------------------------------------------ link analysis
with tabs[1]:
    users = q("SELECT * FROM user_metrics WHERE as_of = ?", (as_of,))
    shown = users.assign(user=users.user.map(show_name))
    cols = ["user", "pagerank", "authority", "hub", "in_degree", "out_degree", "n_scored", "ai_mean"]
    a, b, c3 = st.columns(3)
    a.subheader("PageRank"); a.dataframe(shown.nlargest(15, "pagerank")[cols[:3] + ["ai_mean"]], hide_index=True)
    b.subheader("HITS authority"); b.dataframe(shown.nlargest(15, "authority")[["user", "authority", "in_degree"]], hide_index=True)
    c3.subheader("HITS hub (commenters)")
    c3.dataframe(shown[shown.is_influencer == 0].nlargest(15, "hub")[["user", "hub", "out_degree", "ai_mean"]], hide_index=True)

    st.subheader("Ego network")
    who = st.selectbox("Account", users.nlargest(300, "pagerank").user.tolist())
    end = f"{as_of}T23:59:59Z"
    edges = q("""SELECT lower(t.author) u, lower(p.author) v, COUNT(*) w FROM tweets t
                 JOIN tweets p ON p.tweet_id = t.parent_tweet_id
                 WHERE t.created_at <= ? AND (lower(t.author) = ? OR lower(p.author) = ?) AND t.author <> p.author
                 GROUP BY 1, 2 ORDER BY w DESC LIMIT 200""", (end, who, who))
    ai = q("""SELECT lower(t.author) user, AVG(s.ai_confidence) ai FROM tweets t JOIN scores s USING(tweet_id)
              WHERE t.created_at <= ? GROUP BY 1""", (end,)).set_index("user").ai
    G = nx.from_pandas_edgelist(edges, "u", "v", "w")
    if G.number_of_nodes():
        pos = nx.spring_layout(G, seed=1, k=0.3)
        ex, ey = [], []
        for u, v in G.edges():
            ex += [pos[u][0], pos[v][0], None]; ey += [pos[u][1], pos[v][1], None]
        nodes = list(G.nodes())
        fig = go.Figure([go.Scatter(x=ex, y=ey, mode="lines", line=dict(color="#ccc", width=.5), hoverinfo="skip"),
                         go.Scatter(x=[pos[n][0] for n in nodes], y=[pos[n][1] for n in nodes], mode="markers",
                                    text=[f"{show_name(n)}<br>AI={ai.get(n, float('nan')):.2f}" for n in nodes], hoverinfo="text",
                                    marker=dict(size=[18 if n == who else 7 for n in nodes],
                                                color=[ai.get(n, 0.5) for n in nodes], colorscale="RdYlGn_r",
                                                cmin=0, cmax=1, colorbar=dict(title="AI score")))])
        fig.update_layout(showlegend=False, height=520, xaxis_visible=False, yaxis_visible=False,
                          title=f"{show_name(who)}: top {len(edges)} reply ties (colour = mean AI score)")
        st.plotly_chart(fig, width="stretch")

# ------------------------------------------------------------------ communities
with tabs[2]:
    cm = q("SELECT * FROM community_metrics WHERE as_of = ? ORDER BY size DESC", (as_of,))
    min_lab = st.slider("Min. labelled accounts per community", 5, 100, 20)
    show = cm[cm.n_scored_users >= min_lab].copy()
    show["top_users"] = show.top_users.map(lambda s: ", ".join(map(show_name, json.loads(s))))
    show["influencers"] = show.influencers.map(lambda s: ", ".join(json.loads(s)[:6]))
    overall = (users.ai_label.dropna().mean())
    fig = px.bar(show.head(40), x="community", y="ai_user_ratio", hover_data=["size", "top_users"],
                 title="Share of AI-labelled accounts per Louvain community", height=360)
    fig.add_hline(y=overall, line_dash="dash", annotation_text=f"overall {overall:.1%}")
    fig.update_xaxes(type="category")
    st.plotly_chart(fig, width="stretch")
    st.dataframe(show[["community", "size", "n_scored_users", "ai_user_ratio", "top_users", "influencers"]],
                 hide_index=True, width="stretch")

# ------------------------------------------------------------------ opinion spam
with tabs[3]:
    op = q("SELECT * FROM influencer_opinion WHERE as_of = ?", (as_of,))
    min_ai = st.slider("Min. AI-like comments per thread owner", 10, 200, 50)
    big = op[op.n_ai >= min_ai]
    fig = px.scatter(big, x="hype_lift", y="defame_lift", size="n_comments", color="spam_type",
                     hover_name="influencer", hover_data=["ai_ratio", "pos_ai", "pos_human", "neg_ai", "neg_human", "hype_lo", "hype_hi", "defame_lo", "defame_hi"],
                     color_discrete_map={"hype": "#27ae60", "defaming": "#c0392b", "polarising": "#8e44ad",
                                         "none": "#7f8c8d"}, height=480,
                     title="Hype vs defaming opinion spam (lift of AI vs human sentiment)")
    fig.add_vline(x=1.2, line_dash="dash"); fig.add_hline(y=1.2, line_dash="dash")
    st.plotly_chart(fig, width="stretch")
    st.dataframe(big.sort_values("n_ai", ascending=False), hide_index=True, width="stretch")

# ------------------------------------------------------------------ suspicious accounts
with tabs[4]:
    sus = users[users.is_influencer == 0].nlargest(100, "suspicion")
    st.dataframe(sus.assign(user=sus.user.map(show_name))[["user", "suspicion", "ai_mean", "propagated_ai", "n_scored", "out_degree", "community",
                      "pos_ratio", "neg_ratio"]], hide_index=True, width="stretch")
    pick = st.selectbox("Inspect account", sus.user.tolist(), format_func=show_name)
    tw = q("""SELECT t.created_at, t.influencer, t.content, s.ai_confidence, s.sentiment_label, t.link
              FROM tweets t LEFT JOIN scores s USING(tweet_id) WHERE lower(t.author) = ?
              ORDER BY t.created_at DESC LIMIT 50""", (pick,))
    if hide:
        tw = tw.drop(columns=["link"])
    st.dataframe(tw, hide_index=True, width="stretch",
                 column_config={"link": st.column_config.LinkColumn()})

# ------------------------------------------------------------------ pipeline
with tabs[5]:
    st.subheader("Recent runs")
    st.dataframe(runs, hide_index=True, width="stretch")
    st.subheader("Crawl statistics (per account, per run)")
    cs = q("SELECT * FROM crawl_stats ORDER BY run_id DESC, influencer")
    if cs.empty:
        st.caption("No live crawl yet.")
    else:
        st.dataframe(cs.groupby("crawl_date").agg(accounts=("influencer", "count"), errors=("error", "count"), posts=("posts", "sum"), comments=("comments", "sum"), replies=("replies", "sum"), seconds=("seconds", "sum")).reset_index(), hide_index=True)
        st.dataframe(cs, hide_index=True, width="stretch")
    st.subheader("Ingest (parsed vs new = duplicates)")
    st.dataframe(q("SELECT * FROM ingest_stats ORDER BY file DESC"), hide_index=True)
    st.subheader("Data sources")
    st.dataframe(q("SELECT source, COUNT(*) tweets, MIN(created_at) first, MAX(created_at) last FROM tweets GROUP BY source"),
                 hide_index=True)

# ------------------------------------------------------------------ warning list (public)
PUBLIC_HANDLES = os.environ.get("WATCHLIST_PUBLIC_HANDLES") == "1"   # off: confirmed accounts are pseudonymised

with tabs[6]:
    st.subheader("Warning list: accounts confirmed as bot-like rage-baiters")
    st.caption("Each account was flagged by the detector (AI-like text and a hostile tone across several "
               "snapshots) and then confirmed by independent human reviewers. Scores are probabilities, not "
               "proof of identity or intent. To request a review or removal, contact the maintainers.")
    wl = watchlist.public_list(db())
    if not wl:
        st.info("No confirmed accounts yet. Candidates appear in the Review tab.")
    label = (lambda u: "@" + u) if PUBLIC_HANDLES else privacy.pseudonym
    st.dataframe(pd.DataFrame([{"account": label(w["user"]), "listed since": w["confirmed_at"][:10],
                                "AI-like score": round(w["ai_mean"], 2), "negative share": round(w["neg_ratio"], 2),
                                "comments": w["n_comments"]} for w in wl]), hide_index=True, width="stretch")
    for w in wl:
        with st.expander(f"Evidence: {label(w['user'])}"):
            for e in w["evidence"]:
                st.markdown(f"**{e['created_at'][:10]}**, reply in {e['thread_owner']}'s thread, "
                            f"AI score {e['ai_confidence']:.2f}")
                st.text(e["text"])
    if wl:
        st.download_button("Download list (JSON)", json.dumps(wl, indent=2, ensure_ascii=False),
                           "warning_list.json", "application/json")

# ------------------------------------------------------------------ review queue (admin)
with tabs[7]:
    admin_pw = os.environ.get("WATCHLIST_ADMIN_PASSWORD")
    if not admin_pw:
        st.info("Reviewing is disabled. Start the dashboard with WATCHLIST_ADMIN_PASSWORD set to enable it.")
    elif st.text_input("Admin password", type="password") != admin_pw:
        st.caption("Enter the admin password to review candidates.")
    else:
        reviewer = st.text_input("Your name (recorded with each vote)")
        queue = q("""SELECT user, status, n_snapshots, ai_mean, neg_ratio, n_scored FROM watchlist
                     WHERE status IN ('candidate', 'confirmed') ORDER BY status, ai_mean * neg_ratio DESC""")
        st.dataframe(queue, hide_index=True, width="stretch")
        if len(queue):
            who = st.selectbox("Account to review", queue.user.tolist())
            votes = q("SELECT reviewer, verdict, note, voted_at FROM watchlist_votes WHERE user = ?", (who,))
            st.write(f"Votes so far (need {config.WATCH_MIN_VOTES} agreeing):")
            st.dataframe(votes, hide_index=True)
            ev = q("""SELECT t.created_at, t.influencer, t.content, s.ai_confidence, s.sentiment_label, t.link
                      FROM tweets t LEFT JOIN scores s USING(tweet_id)
                      WHERE lower(t.author) = ? AND t.level > 0 ORDER BY t.created_at DESC LIMIT 20""", (who,))
            st.dataframe(ev, hide_index=True, width="stretch", column_config={"link": st.column_config.LinkColumn()})
            note = st.text_input("Note (why)")
            b1, b2, b3 = st.columns(3)
            wcon = storage.connect()
            try:
                if reviewer:
                    if b1.button("Confirm as bot rage-baiter"):
                        st.success(f"status: {watchlist.vote(wcon, who, reviewer, 'confirm', note)}"); st.cache_data.clear()
                    if b2.button("Reject (not a bot / not rage-bait)"):
                        st.success(f"status: {watchlist.vote(wcon, who, reviewer, 'reject', note)}"); st.cache_data.clear()
                    if b3.button("Delist"):
                        watchlist.delist(wcon, who, reviewer, note or "no reason given")
                        st.success("delisted"); st.cache_data.clear()
                else:
                    st.caption("Enter your name to vote.")
            finally:
                wcon.close()
        st.subheader("Audit log")
        st.dataframe(q("SELECT ts, user, action, actor, detail FROM watchlist_log ORDER BY id DESC LIMIT 100"),
                     hide_index=True, width="stretch")
