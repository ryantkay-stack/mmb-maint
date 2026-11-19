import datetime as dt

from app.scheduler import local_today, pm_timezone, seconds_until_next_midnight


def test_building_time_zone_is_philadelphia_by_default(monkeypatch):
    monkeypatch.delenv("MMB_TIMEZONE", raising=False)
    assert str(pm_timezone()) == "America/New_York"


def test_seconds_until_midnight_uses_building_time():
    tz = pm_timezone()
    now = dt.datetime(2026, 10, 19, 1, 15, tzinfo=tz)
    assert seconds_until_next_midnight(now) == (22 * 60 + 45) * 60


def test_just_before_midnight_waits_a_short_time():
    tz = pm_timezone()
    now = dt.datetime(2026, 10, 19, 23, 59, 30, tzinfo=tz)
    assert seconds_until_next_midnight(now) == 30


def test_today_follows_the_configured_zone(monkeypatch):
    monkeypatch.setenv("MMB_TIMEZONE", "Pacific/Auckland")
    assert isinstance(local_today(), dt.date)
    assert str(pm_timezone()) == "Pacific/Auckland"


def test_cli_pm_run_reports_the_date_and_count(app):
    result = app.test_cli_runner().invoke(args=["generate-pm"])
    assert result.exit_code == 0
    assert "PM run for" in result.output
    assert "created" in result.output
