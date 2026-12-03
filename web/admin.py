"""CHRONOS founder dashboard: private, aggregate-only usage numbers.

Access: only a signed-in user whose email is listed in the ADMIN_EMAILS env var (comma separated) gets anything.
Everyone else (signed out, or signed in but not listed) receives a plain 404, so the page and API look absent.
Nothing here returns emails, password hashes or per-user rows: only counts and percentages.

Data sources (no paid service, same database as the rest of the app):
  * users.created_at                         -> sign-ups
  * strategies / strategy_runs / practice_sessions / practice_trades / journal_trades (created_at)
                                             -> historical activity and feature usage
  * activity_events (new, this module)       -> 'seen' (once per user per UTC day), 'signin', 'backtest'
                                                 from the day this ships; earlier days are simply empty.
"""
import datetime as dt
import os
import threading

from flask import Blueprint, jsonify, request
from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, Table, func, insert, select

import auth

bp = Blueprint("admin", __name__)

activity_events = Table(
    "activity_events", auth.metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    # NULL user_id = a signed-out visitor's backtest (counted, never attributed). No IP or other data is stored.
    Column("user_id", Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True),
    Column("kind", String(16), nullable=False, index=True),   # seen | signin | backtest
    Column("created_at", DateTime(timezone=True), nullable=False, index=True),
)

_seen_lock = threading.Lock()
_seen = {}  # uid -> UTC date already recorded as 'seen' by this process


def admin_emails():
    raw = os.environ.get("ADMIN_EMAILS") or ""
    return {e.strip().lower() for e in raw.split(",") if e.strip()}


def is_admin_user(u):
    return bool(u) and (u.get("email") or "").strip().lower() in admin_emails()


def _now():
    return dt.datetime.now(dt.timezone.utc)


def record_event(uid, kind):
    """Best-effort: tracking must never break a request."""
    try:
        with auth.engine().begin() as c:
            c.execute(insert(activity_events).values(user_id=uid, kind=kind, created_at=_now()))
    except Exception:
        pass


def touch(uid):
    """Record that a signed-in user was around today (at most one row per user per UTC day per process)."""
    today = _now().date()
    with _seen_lock:
        if _seen.get(uid) == today:
            return
        if len(_seen) > 50000:
            _seen.clear()
        _seen[uid] = today
    record_event(uid, "seen")


def reset_seen():
    with _seen_lock:
        _seen.clear()


def _aware(v):
    return auth._aware(v)


def _pct(a, b):
    return round(100.0 * a / b, 1) if b else None


def compute_stats(days=30, now=None):
    from library import strategies, strategy_runs
    from practice import practice_sessions, practice_trades
    from journal import journal_trades
    now = now or _now()
    today = now.date()
    days = max(7, min(int(days), 180))
    eng = auth.engine()
    with eng.connect() as c:
        user_rows = c.execute(select(auth.users.c.id, auth.users.c.created_at, auth.users.c.plan)).all()
        # (user_id, timestamp, source) for every recorded action
        act = []
        for name, t in (("strategy", strategies), ("strategy_run", strategy_runs), ("replay", practice_sessions),
                        ("replay_trade", practice_trades), ("journal", journal_trades)):
            for uid, ts in c.execute(select(t.c.user_id, t.c.created_at)).all():
                act.append((uid, _aware(ts), name))
        ev_rows = c.execute(select(activity_events.c.user_id, activity_events.c.kind, activity_events.c.created_at)).all()
        for uid, kind, ts in ev_rows:
            if uid is not None and kind in ("seen", "signin", "backtest"):
                act.append((uid, _aware(ts), "event:" + kind))
        replay_modes = dict(c.execute(select(practice_sessions.c.mode, func.count()).group_by(practice_sessions.c.mode)).all())
        replay_finished = c.execute(select(func.count()).select_from(practice_sessions)
                                    .where(practice_sessions.c.status == "finished")).scalar_one()
        journal_closed = c.execute(select(func.count()).select_from(journal_trades)
                                   .where(journal_trades.c.closed_at.is_not(None))).scalar_one()
        users_by = {}
        for tbl, key in ((strategies, "strategies"), (strategy_runs, "strategy_runs"), (practice_sessions, "replays"),
                         (journal_trades, "journal_trades")):
            users_by[key] = c.execute(select(func.count(func.distinct(tbl.c.user_id)))).scalar_one()
        feature_totals = {
            "saved_strategies": c.execute(select(func.count()).select_from(strategies)).scalar_one(),
            "saved_backtest_runs": c.execute(select(func.count()).select_from(strategy_runs)).scalar_one(),
            "replay_sessions": c.execute(select(func.count()).select_from(practice_sessions)).scalar_one(),
            "replay_trades": c.execute(select(func.count()).select_from(practice_trades)).scalar_one(),
            "journal_trades": c.execute(select(func.count()).select_from(journal_trades)).scalar_one(),
        }
        ev_counts = {}
        first_ev = None
        for uid, kind, ts in ev_rows:
            ts = _aware(ts)
            first_ev = ts if first_ev is None or ts < first_ev else first_ev
            if kind == "backtest":
                ev_counts["backtests_all"] = ev_counts.get("backtests_all", 0) + 1
                if uid is None:
                    ev_counts["backtests_anonymous"] = ev_counts.get("backtests_anonymous", 0) + 1
                if (now - ts).days < 30:
                    ev_counts["backtests_30d"] = ev_counts.get("backtests_30d", 0) + 1

    signup_day = {}
    for uid, created, _plan in user_rows:
        signup_day[uid] = _aware(created)
    total_users = len(user_rows)

    # ---- sign-ups per day
    per_day = {}
    for _uid, created, _plan in user_rows:
        d = _aware(created).date()
        per_day[d] = per_day.get(d, 0) + 1
    series_days = [today - dt.timedelta(days=i) for i in range(days - 1, -1, -1)]
    signups = [{"date": d.isoformat(), "count": per_day.get(d, 0)} for d in series_days]
    cum_before = sum(v for d, v in per_day.items() if d < series_days[0])
    run = cum_before
    for row in signups:
        run += row["count"]
        row["total"] = run
    signup_windows = {k: sum(v for d, v in per_day.items() if (today - d).days < n)
                      for k, n in (("today", 1), ("last_7_days", 7), ("last_30_days", 30))}

    # ---- active users (any recorded action by a signed-in user, counted once per user per UTC day)
    by_day = {}
    for uid, ts, _src in act:
        by_day.setdefault(ts.date(), set()).add(uid)
    dau = [{"date": d.isoformat(), "count": len(by_day.get(d, ()))} for d in series_days]

    def active_in(n):
        s = set()
        for i in range(n):
            s |= by_day.get(today - dt.timedelta(days=i), set())
        return len(s)

    wau_series = []
    for d in series_days:
        s = set()
        for i in range(7):
            s |= by_day.get(d - dt.timedelta(days=i), set())
        wau_series.append({"date": d.isoformat(), "count": len(s)})
    active = {"dau_today": active_in(1), "wau": active_in(7), "mau": active_in(30)}

    # ---- retention: a user "returned" if they did something on a later UTC day than their sign-up day,
    # inside the window. Only users whose window has fully elapsed are counted, so numbers never flatter.
    acts = {}
    for uid, ts, _src in act:
        acts.setdefault(uid, []).append(ts)

    def returned(uid, lo, hi):
        s = signup_day[uid]
        sd = s.date()
        for ts in acts.get(uid, ()):
            off = (ts.date() - sd).days
            if lo <= off < hi:
                return True
        return False

    retention = {}
    for label, lo, hi in (("day_1_to_7", 1, 8), ("day_8_to_30", 8, 31)):
        eligible = [u for u in signup_day if (today - signup_day[u].date()).days >= hi - 1]
        ok = sum(1 for u in eligible if returned(u, lo, hi))
        retention[label] = {"eligible_users": len(eligible), "returned": ok, "percent": _pct(ok, len(eligible))}
    # weekly cohorts: week k = days 7k..7k+6 after the sign-up day
    cohorts = {}
    for u, s in signup_day.items():
        monday = s.date() - dt.timedelta(days=s.date().weekday())
        cohorts.setdefault(monday, []).append(u)
    cohort_rows = []
    for monday in sorted(cohorts)[-8:]:
        members = cohorts[monday]
        cells = []
        for k in range(0, 5):
            # a cell is complete only once every member's week-k window has finished
            done = all((today - signup_day[u].date()).days >= 7 * k + 6 for u in members)
            if not done:
                cells.append(None)
                continue
            n = sum(1 for u in members if returned(u, max(1, 7 * k) if k == 0 else 7 * k, 7 * k + 7))
            cells.append({"returned": n, "percent": _pct(n, len(members))})
        cohort_rows.append({"week_of": monday.isoformat(), "users": len(members), "weeks": cells})

    plans = {}
    for _u, _c, plan in user_rows:
        plans[plan or "free"] = plans.get(plan or "free", 0) + 1

    return {
        "generated_at": now.isoformat(),
        "range_days": days,
        "totals": {"users": total_users, "plans": plans},
        "signups": {"windows": signup_windows, "daily": signups},
        "active": dict(active, daily=dau, weekly_rolling=wau_series),
        "features": {
            "totals": feature_totals,
            "users_who_used": {"saved_strategies": users_by["strategies"], "saved_backtest_runs": users_by["strategy_runs"],
                               "replays": users_by["replays"], "journal_trades": users_by["journal_trades"]},
            "replay_by_mode": replay_modes,
            "replay_finished": replay_finished,
            "journal_closed_trades": journal_closed,
            "backtests_tracked": {"total": ev_counts.get("backtests_all", 0), "last_30_days": ev_counts.get("backtests_30d", 0),
                                  "signed_out": ev_counts.get("backtests_anonymous", 0),
                                  "tracking_since": first_ev.isoformat() if first_ev else None},
        },
        "retention": retention, "cohorts": cohort_rows,
        "notes": {
            "active_definition": "A user is active on a UTC day if they created a strategy, saved a backtest run, ran a replay "
                                 "session or trade, logged a journal trade, or (from the day this shipped) opened the app or signed in.",
            "retention_definition": "Share of sign-ups who were active on a later UTC day inside the window (days 1-7, or 8-30 after "
                                    "sign-up day). Only users whose window has fully passed are counted.",
            "tracked_since": first_ev.isoformat() if first_ev else None,
            "limits": [
                "Backtests that were not saved to a strategy were never recorded before tracking started; the backtest count starts at 0 "
                "and grows from then. Saved backtest runs are real historic data.",
                "Days before tracking started only show users who saved or logged something, so early active-user numbers are a floor.",
                "Page views, Copy trading visits, compare and scan runs are not recorded.",
            ],
        },
    }


def _gate():
    """Return the admin user, or None (callers then answer a plain 404)."""
    u = auth.current_user()
    return u if is_admin_user(u) else None


@bp.get("/api/admin/stats")
def stats():
    if not _gate():
        return jsonify(error="Not found."), 404
    try:
        days = int(request.args.get("days", "30"))
    except ValueError:
        days = 30
    resp = jsonify(compute_stats(days))
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["X-Robots-Tag"] = "noindex"
    return resp
