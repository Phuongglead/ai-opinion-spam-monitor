"""Warning list of confirmed bot-like rage-baiters.

An account reaches the public list only through three steps:
    1. refresh_candidates(): the pipeline flags accounts that are AI-like AND hostile in several snapshots
    2. reviewers read the account's comments and vote confirm / reject (WATCH_MIN_VOTES independent votes)
    3. delist(): any listed account can be removed again (appeal, mistake, account deleted)

Every change is written to watchlist_log. The detector gives probabilities, not proof, which is why a
human decision is required before anything is published.

    python -m webmining.watchlist refresh
    python -m webmining.watchlist queue                      # candidates waiting for votes
    python -m webmining.watchlist vote <user> <reviewer> confirm|reject [note]
    python -m webmining.watchlist delist <user> <actor> <reason>
    python -m webmining.watchlist export                     # -> data-ai-slop-detector/analysis/warning_list.json
"""
import json
import sys
from datetime import datetime, timezone

from . import config, storage


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _log(con, user, action, actor, detail=""):
    con.execute("INSERT INTO watchlist_log (ts, user, action, actor, detail) VALUES (?,?,?,?,?)",
                (_now(), user, action, actor, detail))


def refresh_candidates(con) -> int:
    """Flag accounts that met the criteria in enough snapshots. Never touches reviewed accounts' status."""
    rows = con.execute("""
        SELECT lower(user), COUNT(*), MIN(as_of), MAX(as_of), AVG(ai_mean), AVG(neg_ratio), MAX(n_scored)
        FROM user_metrics
        WHERE is_influencer = 0 AND n_scored >= ? AND ai_mean >= ? AND neg_ratio >= ?
        GROUP BY lower(user) HAVING COUNT(*) >= ?""",
        (config.WATCH_MIN_COMMENTS, config.WATCH_MIN_AI, config.WATCH_MIN_NEG,
         config.WATCH_MIN_SNAPSHOTS)).fetchall()
    new = 0
    for user, n, first, last, ai, neg, n_scored in rows:
        known = con.execute("SELECT status FROM watchlist WHERE user = ?", (user,)).fetchone()
        if known is None:
            con.execute("""INSERT INTO watchlist (user, status, first_flagged, last_flagged, n_snapshots,
                           ai_mean, neg_ratio, n_scored) VALUES (?, 'candidate', ?, ?, ?, ?, ?, ?)""",
                        (user, first, last, n, ai, neg, n_scored))
            _log(con, user, "flagged", "pipeline", f"{n} snapshots, ai={ai:.2f}, neg={neg:.2f}")
            new += 1
        else:
            con.execute("""UPDATE watchlist SET last_flagged=?, n_snapshots=?, ai_mean=?, neg_ratio=?, n_scored=?
                           WHERE user=?""", (last, n, ai, neg, n_scored, user))
    con.commit()
    return new


def vote(con, user, reviewer, verdict, note="") -> str:
    """Record one reviewer's vote and return the account's resulting status."""
    user = user.lower().lstrip("@")
    if verdict not in ("confirm", "reject"):
        raise ValueError("verdict must be 'confirm' or 'reject'")
    cur = con.execute("SELECT status FROM watchlist WHERE user = ?", (user,)).fetchone()
    if cur is None:
        raise KeyError(f"{user} is not a candidate")
    if cur[0] == "delisted":
        raise ValueError(f"{user} was delisted; it cannot be re-listed without a new flag")
    con.execute("INSERT OR REPLACE INTO watchlist_votes VALUES (?,?,?,?,?)",
                (user, reviewer, verdict, note, _now()))
    _log(con, user, f"vote:{verdict}", reviewer, note)
    return _resolve(con, user)


def _resolve(con, user) -> str:
    c, r = (con.execute("SELECT COUNT(*) FROM watchlist_votes WHERE user=? AND verdict=?", (user, v)).fetchone()[0]
            for v in ("confirm", "reject"))
    need = config.WATCH_MIN_VOTES
    status = "candidate"
    if c >= need and r == 0 or c + r >= need + 1 and c > r:
        status = "confirmed"
    elif r >= need and c == 0 or c + r >= need + 1 and r > c:
        status = "rejected"
    old = con.execute("SELECT status FROM watchlist WHERE user=?", (user,)).fetchone()[0]
    if status != old:
        con.execute("UPDATE watchlist SET status=?, confirmed_at=? WHERE user=?",
                    (status, _now() if status == "confirmed" else None, user))
        _log(con, user, f"status:{status}", "system", f"{c} confirm / {r} reject")
    con.commit()
    return status


def delist(con, user, actor, reason):
    user = user.lower().lstrip("@")
    con.execute("UPDATE watchlist SET status='delisted', delisted_at=?, delist_reason=? WHERE user=?",
                (_now(), reason, user))
    _log(con, user, "delisted", actor, reason)
    con.commit()


def public_list(con):
    """Rows safe to publish: confirmed accounts only, with the comments that justify the listing."""
    out = []
    for user, since, ai, neg, n in con.execute(
            """SELECT user, confirmed_at, ai_mean, neg_ratio, n_scored FROM watchlist
               WHERE status='confirmed' ORDER BY confirmed_at DESC"""):
        ev = con.execute("""SELECT t.created_at, t.influencer, t.content, s.ai_confidence, s.sentiment_label, t.link
                            FROM tweets t JOIN scores s USING(tweet_id)
                            WHERE lower(t.author)=? AND t.level>0 AND s.sentiment_label='negative'
                            ORDER BY s.ai_confidence DESC LIMIT 3""", (user,)).fetchall()
        out.append({"user": user, "confirmed_at": since, "ai_mean": ai, "neg_ratio": neg, "n_comments": n,
                    "evidence": [dict(zip(("created_at", "thread_owner", "text", "ai_confidence", "sentiment", "link"), e))
                                 for e in ev]})
    return out


def export(con):
    path = config.ANALYSIS_DIR / "warning_list.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"generated_at": _now(), "accounts": public_list(con),
            "disclaimer": "Automated detector scores reviewed by humans; not proof of identity or intent. "
                          "Contact the maintainers to request removal."}
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def main(argv=None):
    a = argv if argv is not None else sys.argv[1:]
    con = storage.connect()
    cmd = a[0] if a else "queue"
    if cmd == "refresh":
        print(f"{refresh_candidates(con)} new candidates")
    elif cmd == "queue":
        for r in con.execute("""SELECT user, n_snapshots, ai_mean, neg_ratio, n_scored FROM watchlist
                                WHERE status='candidate' ORDER BY ai_mean*neg_ratio DESC LIMIT 50"""):
            print("%-24s snaps=%-3d ai=%.2f neg=%.2f n=%d" % r)
    elif cmd == "vote":
        print(vote(con, a[1], a[2], a[3], " ".join(a[4:])))
    elif cmd == "delist":
        delist(con, a[1], a[2], " ".join(a[3:]))
    elif cmd == "export":
        print(export(con))
    else:
        print(__doc__)
    con.close()


if __name__ == "__main__":
    main()
