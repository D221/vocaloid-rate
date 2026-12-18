from datetime import datetime, timedelta, timezone

from app.utils.view_helpers import time_ago_filter

now = datetime.now(timezone.utc)


def test_time_ago_today():
    assert time_ago_filter(now) == "Today"
    assert time_ago_filter(now - timedelta(hours=5)) == "Today"


def test_time_ago_days_and_months():
    assert time_ago_filter(now - timedelta(days=1)) == "1 day ago"
    assert time_ago_filter(now - timedelta(days=7)) == "7 days ago"
    assert time_ago_filter(now - timedelta(days=30)) == "1 month ago"
    assert time_ago_filter(now - timedelta(days=60)) == "2 months ago"


def test_time_ago_no_zero_years_gap():
    # A track 360-364 days old used to hit months=12 (not < 12) then
    # years = days // 365 = 0, rendering "0 years ago".
    for days in (360, 361, 362, 363, 364):
        result = time_ago_filter(now - timedelta(days=days))
        assert result != "0 years ago", (days, result)
        assert result == "12 months ago", (days, result)


def test_time_ago_years():
    assert time_ago_filter(now - timedelta(days=365)) == "1 year ago"
    assert time_ago_filter(now - timedelta(days=400)) == "1 year ago"
    assert time_ago_filter(now - timedelta(days=730)) == "2 years ago"


def test_time_ago_none():
    assert time_ago_filter(None) == ""
