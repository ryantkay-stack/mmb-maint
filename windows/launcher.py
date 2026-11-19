"""Double-click entry point for Maj Management CMMS on Windows.

Keeps all data in %LOCALAPPDATA%\\MMB Maint, creates a local secret key on first
run, seeds the pilot data the first time, opens the browser, and serves the app
on this computer only. Close the window to stop the app.
"""
import os
import secrets
import shutil
import socket
import sys
import threading
import webbrowser
from pathlib import Path

if not getattr(sys, "frozen", False):
    # Running from source: make the project folder importable.
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

HOST_THIS_COMPUTER = "127.0.0.1"  # the default: only this computer can open the app
HOST_NETWORK = "0.0.0.0"          # phones and other computers on the same network (opt-in)
PORT = 5000
# Create an empty file with this name in the data folder to allow phones and other computers
# on your network to reach the app. Delete the file to turn that off again.
PHONE_ACCESS_SWITCH = "phone-access.txt"


def data_dir() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "MMB Maint"
    base.mkdir(parents=True, exist_ok=True)
    return base


def starter_database() -> Path | None:
    """A test database packaged next to the mmb-maint folder (test-data/mmb_maint.db), if there is one."""
    if getattr(sys, "frozen", False):
        base = Path(sys.executable).resolve().parent.parent  # dist sits inside mmb-maint
    else:
        base = Path(__file__).resolve().parent.parent
    candidate = base / "test-data" / "mmb_maint.db"
    return candidate if candidate.exists() else None


def configure_environment(folder: Path) -> bool:
    """Sets the paths the app reads. Returns True on the first run."""
    db_file = folder / "mmb_maint.db"
    if not db_file.exists():
        starter = starter_database()
        if starter is not None:
            # Test data was packaged with the program: use it instead of the empty pilot setup.
            shutil.copy2(starter, db_file)
            starter_uploads = starter.parent / "uploads"
            if starter_uploads.exists():
                shutil.copytree(starter_uploads, folder / "uploads", dirs_exist_ok=True)
    first_run = not db_file.exists()
    os.environ.setdefault("DATABASE_URL", "sqlite:///" + db_file.as_posix())
    os.environ.setdefault("MMB_UPLOADS", str(folder / "uploads"))
    # Emails the app would send are saved here as .eml files you can open. Inside the packaged
    # program the default location is a temporary folder that is deleted on exit, so set it here.
    os.environ.setdefault("MMB_OUTBOX", str(folder / "outbox"))
    key_file = folder / "secret.key"
    if not key_file.exists():
        key_file.write_text(secrets.token_hex(32))
    os.environ.setdefault("MMB_SECRET_KEY", key_file.read_text().strip())
    return first_run


def phone_access_on(folder: Path, first_run: bool) -> bool:
    """True if the switch file exists. The very first sign-in is always set up on this computer,
    so phone access waits until the admin account exists."""
    if first_run:
        return False
    return (folder / PHONE_ACCESS_SWITCH).exists()


def lan_address() -> str | None:
    """This computer's address on the local network. No packets are sent; this only asks which
    network interface the system would use."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("10.255.255.255", 1))
            return probe.getsockname()[0]
    except OSError:
        return None


def main() -> int:
    folder = data_dir()
    first_run = configure_environment(folder)

    from app import create_app  # imported after the environment is set
    from app.version import FULL_NAME

    app = create_app()
    if first_run:
        print("First run: loading pilot data...")
        result = app.test_cli_runner().invoke(args=["seed", "--reset"])
        if result.exit_code != 0:
            print(result.output)
            input("Setup failed. Press Enter to close.")
            return 1

    from app.scheduler import run_pm_once, start_daily_pm
    print("Checking preventive maintenance...")
    print(run_pm_once(app))  # catches up on any days missed while the app was closed
    start_daily_pm(app)      # then runs again at every midnight while this window is open

    url = f"http://{HOST_THIS_COMPUTER}:{PORT}"
    phone = phone_access_on(folder, first_run)
    print(f"{FULL_NAME} is running at {url}")
    if phone:
        address = lan_address()
        print("Phone access is ON. Phones and other computers on this network can open:")
        print(f"    http://{address or '<this computer address>'}:{PORT}")
        print("Anyone on this network who can reach that address will see the sign-in page.")
        print("Phone cameras do not work on that address; see docs/PHONE_ACCESS.md for camera scanning.")
    else:
        print(f"Phone access is OFF. Only this computer can open the app.")
        if first_run:
            print("Phone access can be turned on after the first sign-in is set up here.")
    print(f"Your data is stored in: {folder}")
    print("Close this window to stop the app.")
    threading.Timer(1.5, webbrowser.open, args=[url]).start()
    host = HOST_NETWORK if phone else HOST_THIS_COMPUTER
    app.run(host=host, port=PORT, debug=False, threaded=True, use_reloader=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
