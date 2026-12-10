"""Paths and settings for the web-mining pipeline.

All paths are relative to the repo root, so run modules from there:
    python -m webmining.run_daily --help
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data-ai-slop-detector"

# Seed dataset (crawled in Oct 2026, already scored by the SOTA detector + tweetnlp)
SEED_RAW_DIR = ROOT / "data_preparation" / "influencer_data"
SEED_PROCESSED_CSV = ROOT / "data_preparation" / "outputs" / "processed_comments.csv"
SEED_SCORES_PKL = DATA_DIR / "final_detection_processed.pkl"
# The raw seed tweets carry their original timestamps; they are moved forward by this many years when loaded,
# so the stored dataset (and every daily snapshot / replay) is dated 2026.
SEED_YEAR_SHIFT = 1

# New crawls land in raw/YYYY-MM-DD/<influencer>.json
RAW_DIR = DATA_DIR / "raw"
CRAWL_STATE = DATA_DIR / "crawl_state.json"
TWSCRAPE_ACCOUNTS_DB = DATA_DIR / "twscrape_accounts.db"  # credentials: never commit

DB_PATH = DATA_DIR / "webmining.db"
ANALYSIS_DIR = DATA_DIR / "analysis"
ANNOTATION_DIR = ROOT / "annotation"

# A comment whose detector probability is >= this is counted as AI-like
AI_THRESHOLD = 0.5
# Users need at least this many scored comments to get a user-level AI label
MIN_USER_COMMENTS = 3

PAGERANK_DAMPING = 0.85

# Warning list (see watchlist.py): an account is flagged as a candidate only if, in at least
# WATCH_MIN_SNAPSHOTS daily snapshots, it had enough scored comments, an AI-like score and a hostile tone.
WATCH_MIN_COMMENTS = 5
WATCH_MIN_AI = 0.8
WATCH_MIN_NEG = 0.6
WATCH_MIN_SNAPSHOTS = 3
WATCH_MIN_VOTES = 2          # independent reviewers needed to confirm or reject
