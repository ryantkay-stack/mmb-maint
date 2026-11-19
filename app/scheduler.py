"""The daily preventive maintenance run.

The same job runs in three places:
- On the laptop, the launcher runs it at startup (catching up on any missed days)
  and again at each midnight while the app is open.
- On a server, a platform scheduler runs `flask --app app generate-pm` every day at midnight.
- By hand, from the PM schedules page ("Create due work orders now").

Running it more than once is harmless. A schedule's next due date moves past the
day's date when its work order is created, so a second run creates nothing new.

Midnight and "today" use the building's time zone (MMB_TIMEZONE, default
America/New_York), not the time zone of the computer or server running the app.
"""
import datetime as dt
import os
import threading
import time
from zoneinfo import ZoneInfo

DEFAULT_TIMEZONE = "America/New_York"


def pm_timezone() -> ZoneInfo:
    return ZoneInfo(os.environ.get("MMB_TIMEZONE") or DEFAULT_TIMEZONE)


def local_now() -> dt.datetime:
    return dt.datetime.now(pm_timezone())


def local_today() -> dt.date:
    return local_now().date()


def seconds_until_next_midnight(now: dt.datetime | None = None) -> float:
    now = now or local_now()
    tomorrow = now.date() + dt.timedelta(days=1)
    midnight = dt.datetime.combine(tomorrow, dt.time(0, 0), tzinfo=now.tzinfo)
    return max(1.0, (midnight - now).total_seconds())


def run_pm_once(app) -> str:
    """Runs the same command the platform scheduler runs, and returns its output."""
    result = app.test_cli_runner().invoke(args=["generate-pm"])
    text = (result.output or "").strip()
    if result.exit_code != 0:
        return f"PM run failed: {text}"
    return text


def start_daily_pm(app) -> threading.Thread:
    """Runs the PM job at every midnight (building time) for as long as the app is running."""
    def loop():
        while True:
            time.sleep(seconds_until_next_midnight())
            try:
                print(f"[{local_now():%Y-%m-%d %H:%M}] Midnight PM run: {run_pm_once(app)}")
            except Exception as exc:  # keep the schedule alive if one run fails
                print(f"[{local_now():%Y-%m-%d %H:%M}] Midnight PM run failed: {exc}")

    thread = threading.Thread(target=loop, name="daily-pm", daemon=True)
    thread.start()
    return thread
