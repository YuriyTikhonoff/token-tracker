from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from token_tracker import queries


def _usage(db, uuid, ts, model="m", inp=1, out=1, cc=1, cr=1, account=None, session="s"):
    db.execute(
        "INSERT INTO usage (assistant_uuid, session_id, model, input_tokens, output_tokens, "
        "cache_creation_tokens, cache_read_tokens, timestamp, account_uuid) VALUES (?,?,?,?,?,?,?,?,?)",
        (uuid, session, model, inp, out, cc, cr, ts, account),
    )


def _iso(moment):
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def test_cost_uses_the_rate_of_each_model_and_the_default_for_unknown_ones(db, pricing):
    _usage(db, "a", "2026-10-13T09:00:00.000Z", model="m", inp=1_000_000, out=0, cc=0, cr=0)
    _usage(db, "b", "2026-10-13T09:00:00.000Z", model="nope", inp=1_000_000, out=0, cc=0, cr=0)
    totals = queries.get_totals(db, pricing)
    assert totals["cost"] == 1 + 10  # $1/M for "m", $10/M default for "nope"
    assert totals["total_tokens"] == 2_000_000
    assert queries.get_unknown_models(db, pricing) == ["nope"]


def test_account_filter_restricts_every_total(db, pricing):
    _usage(db, "a", "2026-10-13T09:00:00.000Z", inp=10, out=0, cc=0, cr=0, account="me")
    _usage(db, "b", "2026-10-13T09:00:00.000Z", inp=5, out=0, cc=0, cr=0, account="guest")
    assert queries.get_totals(db, pricing)["input_tokens"] == 15
    assert queries.get_totals(db, pricing, account="me")["input_tokens"] == 10
    assert queries.get_totals(db, pricing, account="guest")["input_tokens"] == 5
    assert queries.get_totals(db, pricing, account="nobody")["input_tokens"] == 0


def test_summary_per_account_has_shares_that_add_up(db, pricing):
    db.executemany("INSERT INTO accounts VALUES (?,?,?,?,?)", [("me", "Me", None, None, 1), ("guest", "Guest", None, None, 0)])
    now = _iso(datetime.now(UTC))
    _usage(db, "a", now, inp=3_000_000, out=0, cc=0, cr=0, account="me")
    _usage(db, "b", now, inp=1_000_000, out=0, cc=0, cr=0, account="guest")
    summary = {entry["label"]: entry for entry in queries.get_accounts_summary(db, pricing)}
    assert summary["Me"]["cost_share"] == 0.75
    assert summary["Guest"]["cost_share"] == 0.25
    assert summary["Me"]["today"]["input_tokens"] == 3_000_000
    assert summary["Me"]["is_default"] is True


def test_day_buckets_follow_the_configured_time_zone(db, pricing, monkeypatch):
    zone = ZoneInfo("Pacific/Kiritimati")  # UTC+14, so its "today" starts well before UTC's
    monkeypatch.setattr(queries, "LOCAL_TZ", zone)
    local_noon = datetime.now(zone).replace(hour=12, minute=0, second=0, microsecond=0)
    _usage(db, "a", _iso(local_noon), inp=7, out=0, cc=0, cr=0)

    today = queries.get_daily_usage(db, pricing, days=3)[-1]

    assert today["date"] == local_noon.strftime("%Y-%m-%d")
    assert today["input_tokens"] == 7


def test_chart_buckets_stay_exact_in_a_half_hour_zone_and_sum_rows_of_one_bucket(db, pricing, monkeypatch):
    zone = ZoneInfo("Asia/Kolkata")  # UTC+5:30: local midnight falls on a half hour in UTC
    monkeypatch.setattr(queries, "LOCAL_TZ", zone)
    midnight = datetime.now(zone).replace(hour=0, minute=0, second=0, microsecond=0)
    _usage(db, "late-yesterday", _iso(midnight - timedelta(minutes=1)), inp=1, out=0, cc=0, cr=0)
    _usage(db, "early-today-1", _iso(midnight), inp=10, out=0, cc=0, cr=0)
    _usage(db, "early-today-2", _iso(midnight + timedelta(minutes=14)), inp=100, out=0, cc=0, cr=0)

    yesterday, today = queries.get_daily_usage(db, pricing, days=3)[-2:]

    assert yesterday["input_tokens"] == 1
    assert today["input_tokens"] == 110


def test_a_limited_prompt_log_keeps_the_newest_prompts_with_their_totals(db, pricing):
    for index in range(5):
        prompt = f"p{index}"
        db.execute(
            "INSERT INTO prompts (prompt_id, session_id, preview, timestamp) VALUES (?,?,?,?)",
            (prompt, "s", prompt, f"2026-10-1{index}T09:00:00.000Z"),
        )
        _usage(db, f"a{index}", f"2026-10-1{index}T09:00:05.000Z", inp=index + 1, out=0, cc=0, cr=0)
        db.execute("UPDATE usage SET prompt_id = ? WHERE assistant_uuid = ?", (prompt, f"a{index}"))

    limited = queries.get_prompt_log(db, pricing, limit=2)

    assert [row["prompt_id"] for row in limited] == ["p4", "p3"]
    assert [row["tokens"] for row in limited] == [5, 4]
    assert limited == queries.get_prompt_log(db, pricing)[:2]


def test_today_total_starts_at_local_midnight(db, pricing, monkeypatch):
    zone = ZoneInfo("Pacific/Kiritimati")
    monkeypatch.setattr(queries, "LOCAL_TZ", zone)
    midnight = datetime.now(zone).replace(hour=0, minute=0, second=0, microsecond=0)
    _usage(db, "before", _iso(midnight - timedelta(minutes=1)), inp=100, out=0, cc=0, cr=0)
    _usage(db, "after", _iso(midnight + timedelta(minutes=1)), inp=1, out=0, cc=0, cr=0)
    totals = queries.get_totals_by_period(db, pricing)
    assert totals["today"]["input_tokens"] == 1
    assert totals["all"]["input_tokens"] == 101


def test_by_project_and_session_rank_by_cost(db, pricing):
    db.execute("INSERT INTO sessions VALUES ('s1', 'proj-a', 't', 't')")
    db.execute("INSERT INTO sessions VALUES ('s2', 'proj-b', 't', 't')")
    _usage(db, "a", "2026-10-13T09:00:00.000Z", inp=1_000_000, out=0, cc=0, cr=0, session="s1")
    _usage(db, "b", "2026-10-13T09:00:00.000Z", inp=3_000_000, out=0, cc=0, cr=0, session="s2")
    assert [row["project"] for row in queries.get_by_project(db, pricing)] == ["proj-b", "proj-a"]
    assert [row["session_id"] for row in queries.get_by_session(db, pricing)] == ["s2", "s1"]


def test_account_filter_also_restricts_tables_charts_and_prompts(db, pricing):
    db.executemany("INSERT INTO sessions VALUES (?,?,?,?)", [("s1", "proj-a", "t", "t"), ("s2", "proj-b", "t", "t")])
    db.executemany("INSERT INTO prompts (prompt_id, session_id, preview, timestamp, account_uuid) VALUES (?,?,?,?,?)", [
        ("p1", "s1", "mine", "2026-10-13T09:00:00.000Z", "me"),
        ("p2", "s2", "theirs", "2026-10-13T09:00:00.000Z", "guest"),
    ])
    now = _iso(datetime.now(UTC))
    _usage(db, "a", now, inp=1_000_000, out=0, cc=0, cr=0, account="me", session="s1")
    _usage(db, "b", now, inp=3_000_000, out=0, cc=0, cr=0, account="guest", session="s2")
    db.execute("UPDATE usage SET prompt_id = 'p1' WHERE assistant_uuid = 'a'")
    db.execute("UPDATE usage SET prompt_id = 'p2' WHERE assistant_uuid = 'b'")

    assert [row["project"] for row in queries.get_by_project(db, pricing, account="me")] == ["proj-a"]
    assert [row["session_id"] for row in queries.get_by_session(db, pricing, account="guest")] == ["s2"]
    assert [row["prompt_id"] for row in queries.get_by_prompt(db, pricing, account="me")] == ["p1"]
    assert [row["prompt_id"] for row in queries.get_prompt_log(db, pricing, account="guest")] == ["p2"]
    assert queries.get_daily_usage(db, pricing, days=2, account="me")[-1]["input_tokens"] == 1_000_000
    assert queries.get_weekly_usage(db, pricing, weeks=2, account="guest")[-1]["input_tokens"] == 3_000_000
    assert queries.get_monthly_usage(db, pricing, months=2, account="me")[-1]["input_tokens"] == 1_000_000


def test_daily_usage_splits_a_day_by_account_only_when_asked(db, pricing):
    now = _iso(datetime.now(queries.LOCAL_TZ).replace(hour=12, minute=0, second=0, microsecond=0))
    for uuid, account, tokens in (("a1", "me", 1_000_000), ("a2", "guest", 3_000_000), ("a3", None, 5)):
        _usage(db, uuid, now, inp=tokens, out=0, cc=0, cr=0)
        db.execute("UPDATE usage SET account_uuid = ? WHERE assistant_uuid = ?", (account, uuid))

    plain = queries.get_daily_usage(db, pricing, days=2)[-1]
    split = queries.get_daily_usage(db, pricing, days=2, by_account=True)

    assert "by_account" not in plain
    today, yesterday = split[-1], split[-2]
    assert {a["account_uuid"]: a["input_tokens"] for a in today["by_account"]} == {"me": 1_000_000, "guest": 3_000_000, None: 5}
    assert sum(a["cost"] for a in today["by_account"]) == pytest.approx(today["cost"])
    assert today["total_tokens"] == plain["total_tokens"]
    assert yesterday["by_account"] == []


def test_weekly_and_monthly_usage_split_by_account_only_when_asked(db, pricing):
    now = _iso(datetime.now(queries.LOCAL_TZ).replace(hour=12, minute=0, second=0, microsecond=0))
    for uuid, account, tokens in (("a1", "me", 1_000_000), ("a2", "guest", 3_000_000)):
        _usage(db, uuid, now, inp=tokens, out=0, cc=0, cr=0)
        db.execute("UPDATE usage SET account_uuid = ? WHERE assistant_uuid = ?", (account, uuid))

    for fetch in (queries.get_weekly_usage, queries.get_monthly_usage):
        plain = fetch(db, pricing, 2)[-1]
        split = fetch(db, pricing, 2, by_account=True)[-1]
        assert "by_account" not in plain
        assert {a["account_uuid"]: a["input_tokens"] for a in split["by_account"]} == {"me": 1_000_000, "guest": 3_000_000}
        assert sum(a["cost"] for a in split["by_account"]) == pytest.approx(split["cost"])
        assert split["total_tokens"] == plain["total_tokens"]


def test_limit_snapshots_are_kept_per_account(db):
    for account, pct in (("me", 10.0), ("guest", 90.0)):
        db.execute(
            "INSERT INTO usage_snapshots (captured_at, scope, pct_used, resets_at, account_uuid) VALUES (?,?,?,?,?)",
            ("2026-10-13T09:00:00Z", "Current session", pct, None, account),
        )
    assert [s["captured_pct_used"] for s in queries.get_usage_snapshots_trend(db, account="me")] == [10.0]
    assert [s["captured_pct_used"] for s in queries.get_usage_snapshots_trend(db, account="guest")] == [90.0]
    assert len(queries.get_usage_snapshots_trend(db)) == 1  # everyone: one entry per scope


def test_weekly_limits_are_listed_per_account_and_only_for_weekly_scopes(db):
    db.execute("INSERT INTO accounts (account_uuid, label, email, is_default) VALUES ('me', 'Me', NULL, 1)")
    db.execute("INSERT INTO accounts (account_uuid, label, email, is_default) VALUES ('guest', 'Gus', NULL, 0)")
    db.execute("INSERT INTO accounts (account_uuid, label, email, is_default) VALUES ('idle', 'Idle', NULL, 0)")
    resets = (datetime.now(UTC) + timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
    captured = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    for account, scope, pct in (("me", "Current week (all models)", 5.0), ("guest", "Current week (all models)", 40.0), ("guest", "Current session", 80.0)):
        db.execute(
            "INSERT INTO usage_snapshots (captured_at, scope, pct_used, resets_at, account_uuid) VALUES (?,?,?,?,?)",
            (captured, scope, pct, resets, account),
        )

    limits = queries.get_weekly_limits_by_account(db)

    assert [entry["account_uuid"] for entry in limits] == ["me", "guest"]  # no readings: left out
    assert [[s["scope"] for s in entry["snapshots"]] for entry in limits] == [["Current week (all models)"]] * 2
    assert [entry["snapshots"][0]["captured_pct_used"] for entry in limits] == [5.0, 40.0]
    # Each account's chart draws from its own history.
    assert [[p["pct_used"] for p in entry["snapshots"][0]["history"]] for entry in limits] == [[5.0], [40.0]]


def test_limit_history_covers_the_current_window_and_drops_flat_runs(db):
    samples = [
        ("2026-10-12T20:00:00Z", 90.0, "2026-10-13T15:00:00Z"),  # previous week
        ("2026-10-13T16:00:00Z", 0.0, "2026-10-20T15:00:00Z"),
        ("2026-10-13T17:00:00Z", 3.0, "2026-10-20T15:00:00Z"),
        ("2026-10-13T18:00:00Z", 3.0, "2026-10-20T15:00:00Z"),
        ("2026-10-13T19:00:00Z", 3.0, "2026-10-20T15:00:00Z"),
        ("2026-10-13T20:00:00Z", 3.0, "2026-10-20T15:00:00Z"),
        ("2026-10-14T09:00:00Z", 5.0, "2026-10-20T15:00:00Z"),
        ("2026-10-14T10:00:00Z", 5.0, "2026-10-20T15:00:00Z"),
    ]
    for captured_at, pct, resets_at in samples:
        db.execute(
            "INSERT INTO usage_snapshots (captured_at, scope, pct_used, resets_at) VALUES (?,?,?,?)",
            (captured_at, "Current week (all models)", pct, resets_at),
        )
    [trend] = queries.get_usage_snapshots_trend(db)
    assert [(point["captured_at"][11:13], point["pct_used"]) for point in trend["history"]] == [
        ("16", 0.0), ("17", 3.0), ("20", 3.0), ("09", 5.0), ("10", 5.0),
    ]


def test_today_and_week_totals_leave_out_older_usage(db, pricing):
    now = datetime.now(UTC)
    _usage(db, "now", _iso(now), model="m", inp=1_000_000, out=0, cc=0, cr=0)
    _usage(db, "old", _iso(now - timedelta(days=8)), model="m", inp=5_000_000, out=0, cc=0, cr=0)
    _usage(db, "other", _iso(now), model="m", inp=2_000_000, out=0, cc=0, cr=0, account="guest")
    totals = queries.get_today_and_week_totals(db, pricing)
    assert totals["today"]["input_tokens"] == 3_000_000  # both accounts, nothing from 8 days ago
    assert totals["week"]["input_tokens"] == 3_000_000
    assert totals["week"]["cost"] == 3  # $1/M for "m"
    only_guest = queries.get_today_and_week_totals(db, pricing, account="guest")
    assert only_guest["today"]["input_tokens"] == 2_000_000


def test_snapshot_trend_can_leave_out_the_history(db):
    for hour, pct in ((16, 0.0), (17, 3.0), (18, 5.0)):
        db.execute(
            "INSERT INTO usage_snapshots (captured_at, scope, pct_used, resets_at) VALUES (?,?,?,?)",
            (f"2026-10-13T{hour}:00:00Z", "Current session", pct, "2026-10-13T21:00:00Z"),
        )
    [full] = queries.get_usage_snapshots_trend(db)
    [light] = queries.get_usage_snapshots_trend(db, with_history=False)
    assert len(full["history"]) == 3
    assert light["history"] == []
    assert {k: v for k, v in light.items() if k != "history"} == {k: v for k, v in full.items() if k != "history"}


def test_a_closed_window_keeps_its_last_reading_and_projects_nothing(db, pricing):
    now = datetime.now(UTC)
    closed = (now - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
    for minutes_ago, pct in ((260, 40.0), (250, 61.0)):
        db.execute(
            "INSERT INTO usage_snapshots (captured_at, scope, pct_used, resets_at) VALUES (?,?,?,?)",
            ((now - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ"), "Current session", pct, closed),
        )
    [trend] = queries.get_usage_snapshots_trend(db)
    # without the fix this climbs to 100% and says the limit is hit now
    assert trend["stale"] is True
    assert trend["pct_used"] == 61.0 == trend["captured_pct_used"]
    assert trend["rate_per_hour"] == 0.0 and trend["hours_to_limit"] is None


def test_an_open_window_is_not_stale_and_still_projects(db, pricing):
    now = datetime.now(UTC)
    opens = (now + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    for minutes_ago, pct in ((30, 10.0), (0, 20.0)):
        db.execute(
            "INSERT INTO usage_snapshots (captured_at, scope, pct_used, resets_at) VALUES (?,?,?,?)",
            ((now - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ"), "Current session", pct, opens),
        )
    [trend] = queries.get_usage_snapshots_trend(db)
    assert trend["stale"] is False
    assert trend["rate_per_hour"] > 0 and trend["hours_to_limit"] is not None


def test_account_labels_carry_no_totals_and_mark_the_logged_in_one(db, login):
    db.execute("INSERT INTO accounts (account_uuid, label, email, is_default) VALUES ('me', 'Me', 'me@x.c', 1)")
    db.execute("INSERT INTO accounts (account_uuid, label, email, is_default) VALUES ('g', 'Gus', NULL, 0)")
    login("g")
    assert queries.get_account_labels(db) == [
        {"account_uuid": "me", "label": "Me", "is_default": True, "is_current": False},
        {"account_uuid": "g", "label": "Gus", "is_default": False, "is_current": True},
    ]


def test_one_hour_cache_writes_cost_their_own_rate_or_twice_the_input():
    pricing = {
        "_default": {"input": 1, "output": 1, "cache_creation": 1, "cache_read": 1},
        "with": {"input": 4, "output": 20, "cache_creation": 5, "cache_creation_1h": 8, "cache_read": 0.2},
        "without": {"input": 4, "output": 20, "cache_creation": 5, "cache_read": 0.2},
    }
    # 1M cache writes, 400K of them to the 1-hour cache
    assert queries.cost_for_row(pricing, "with", 0, 0, 1_000_000, 0, 400_000) == 600_000 * 5 / 1e6 + 400_000 * 8 / 1e6
    assert queries.cost_for_row(pricing, "without", 0, 0, 1_000_000, 0, 400_000) == 3.0 + 400_000 * 8 / 1e6
    assert queries.cost_for_row(pricing, "with", 0, 0, 1_000_000, 0) == 5.0


def test_totals_charts_and_tables_price_one_hour_cache_writes(db):
    pricing = {"_default": {"input": 0, "output": 0, "cache_creation": 1, "cache_creation_1h": 3, "cache_read": 0}}
    db.execute(
        "INSERT INTO usage (assistant_uuid, session_id, prompt_id, model, cache_creation_tokens, "
        "cache_creation_1h_tokens, timestamp) VALUES ('a', 's', 'p', 'm', 2000000, 1000000, ?)",
        (_iso(datetime.now(ZoneInfo("UTC"))),),
    )
    db.execute("INSERT INTO sessions (session_id, project) VALUES ('s', 'proj')")
    db.execute("INSERT INTO prompts (prompt_id, session_id, timestamp) VALUES ('p', 's', '2026-01-01T00:00:00Z')")
    expected = 1.0 + 3.0
    assert queries.get_totals(db, pricing)["cost"] == expected
    assert queries.get_daily_usage(db, pricing, days=1)[-1]["cost"] == expected
    assert queries.get_by_project(db, pricing)[0]["cost"] == expected
    assert queries.get_by_session(db, pricing)[0]["cost"] == expected
    assert queries.get_by_prompt(db, pricing)[0]["cost"] == expected
    assert queries.get_prompt_log(db, pricing)[0]["cost"] == expected


def test_a_cost_audit_is_due_until_one_is_recorded_and_again_when_things_change(db):
    assert queries.get_cost_audit_status(db, "2026-11-17")["reasons"] == ["never audited"]

    queries.record_cost_audit(db, "2026-11-17", note="checked", audited_at="2026-11-17T10:00:00Z")
    status = queries.get_cost_audit_status(db, "2026-11-17", now=datetime(2026, 11, 20, 12, tzinfo=ZoneInfo("UTC")))
    assert status["due"] is False
    assert status["age_days"] == 3
    assert status["last"]["algorithm_version"] == queries.COST_ALGORITHM_VERSION

    two_weeks = datetime(2026, 12, 1, 9, tzinfo=ZoneInfo("UTC"))
    assert queries.get_cost_audit_status(db, "2026-11-17", now=two_weeks)["due"] is False
    late = datetime(2026, 12, 2, 11, tzinfo=ZoneInfo("UTC"))
    overdue = queries.get_cost_audit_status(db, "2026-11-17", now=late)
    assert (overdue["overdue"], overdue["reasons"]) == (True, ["last audit 15 days ago"])
    newer_prices = queries.get_cost_audit_status(db, "2026-12-01", now=datetime(2026, 11, 20, tzinfo=ZoneInfo("UTC")))
    assert newer_prices["reasons"] == ["the price list changed since"]

