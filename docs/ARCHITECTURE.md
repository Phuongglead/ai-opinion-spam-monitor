# System architecture

The system monitors comment threads under public X accounts, detects AI-like opinion spam with link analysis
and opinion mining, and publishes a human-reviewed warning list.

## Full system

Images: [system.png](system.png), [watchlist_lifecycle.png](watchlist_lifecycle.png). Sources: `system.mmd`, `watchlist_lifecycle.mmd`.

```mermaid
flowchart TD
    subgraph SRC["1. Data sources"]
        X["X (Twitter)<br/>posts of the last 3 days + replies"]
        SEED["Seed dataset (Oct 2026)<br/>HF: ronanhansel/data-ai-slop-detector"]
    end

    subgraph ING["2. Collection (daily, scheduled)"]
        CR["crawler.py<br/>twscrape, incremental, polite delays"]
        RAW[("raw/YYYY-MM-DD/*.json")]
        IN["ingest.py<br/>dedup by tweet id, text features"]
    end

    subgraph STORE["3. Storage: SQLite webmining.db"]
        T[("tweets, mentions,<br/>text_features")]
        SC[("scores")]
        SNAP[("daily_metrics, user_metrics,<br/>community_metrics, influencer_opinion")]
        WL[("watchlist, watchlist_votes,<br/>watchlist_log")]
    end

    subgraph ANA["4. Analysis"]
        SCO["scoring.py<br/>AI detector + RoBERTa sentiment"]
        LA["linkanalysis.py<br/>PageRank, HITS, Louvain,<br/>betweenness, AI-score propagation"]
        OP["opinion.py<br/>hype / defaming lift per thread owner"]
        SN["snapshot.py<br/>one snapshot per day"]
    end

    subgraph REV["5. Warning list (human in the loop)"]
        CAND["watchlist.refresh_candidates()<br/>AI-like AND hostile in >= 3 snapshots"]
        VOTE["Reviewers vote confirm / reject<br/>>= 2 independent votes"]
        PUB["Confirmed accounts<br/>+ evidence comments"]
        DEL["Delist / appeal"]
    end

    subgraph OUT["6. Outputs"]
        DASH["Streamlit dashboard<br/>Overview, Link analysis, Communities,<br/>Opinion spam, Suspicious, Pipeline,<br/>Warning list (public), Review (admin)"]
        JSON["warning_list.json<br/>(export)"]
        REP["reports/ (LaTeX report, figures)"]
    end

    X --> CR --> RAW --> IN
    SEED --> IN
    IN --> T
    T --> SCO --> SC
    T --> LA
    SC --> LA
    SC --> OP
    LA --> SN
    OP --> SN
    SN --> SNAP
    SNAP --> CAND --> WL
    WL --> VOTE --> WL
    WL --> PUB
    PUB --> DEL --> WL
    SNAP --> DASH
    WL --> DASH
    PUB --> JSON
    SNAP --> REP

    SCHED(["Scheduler: run_daily.py<br/>crawl, ingest, score, snapshot, flag"]) -.-> CR
    SCHED -.-> CAND
```

## Daily run

| Step | Module | Output |
|---|---|---|
| Crawl | `crawler.py` | `raw/<date>/*.json` (only new posts and replies) |
| Ingest | `ingest.py` | new rows in `tweets`, `mentions`, `text_features` |
| Score | `scoring.py` | `scores` for unscored comments |
| Snapshot | `snapshot.py` | graph metrics, communities, opinion spam for that day |
| Flag | `watchlist.refresh_candidates` | new `candidate` rows in `watchlist` |

## Warning list life cycle

```mermaid
stateDiagram-v2
    [*] --> candidate: flagged by pipeline
    candidate --> confirmed: >= 2 confirm votes, no reject
    candidate --> rejected: >= 2 reject votes, no confirm
    candidate --> candidate: split votes (a third reviewer decides)
    confirmed --> delisted: appeal, mistake, account gone
    rejected --> [*]
    delisted --> [*]
```

Flag criteria (`config.py`): at least `WATCH_MIN_COMMENTS` scored comments, mean AI score of at least
`WATCH_MIN_AI`, negative-comment share of at least `WATCH_MIN_NEG`, in at least `WATCH_MIN_SNAPSHOTS` snapshots.

## Safeguards

- The detector gives probabilities and was not trained on short tweets, so nothing is published without human votes.
- Public view shows pseudonyms by default. Set `WATCHLIST_PUBLIC_HANDLES=1` to show handles, only after you have
  decided you accept the legal and platform risk of naming accounts.
- Reviewing needs `WATCHLIST_ADMIN_PASSWORD`. Every vote, status change and delisting is stored in `watchlist_log`.
- Each listing shows the comments that justify it, and a contact route for removal requests.

## Running

```bash
python -m webmining.run_daily                       # daily pipeline (also flags candidates)
python -m webmining.watchlist queue                 # candidates waiting for votes
python -m webmining.watchlist vote <user> <reviewer> confirm|reject [note]
python -m webmining.watchlist delist <user> <actor> <reason>
python -m webmining.watchlist export                # JSON for publishing
WATCHLIST_ADMIN_PASSWORD=... streamlit run webmining/dashboard.py
```
