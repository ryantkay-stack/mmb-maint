"""Maj Management CMMS application factory.

Run locally:      flask --app app run --debug
Create database:  flask --app app init-db
Load demo data:   flask --app app seed
Daily PM job:     flask --app app generate-pm
"""
import datetime as dt
import os
import uuid

import click
from flask import Flask, current_app, g, session
from flask.cli import with_appcontext
from werkzeug.middleware.proxy_fix import ProxyFix
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from .models import Base, User

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

# Safari and Chrome need the web app manifest served with its proper type.
import mimetypes  # noqa: E402
mimetypes.add_type("application/manifest+json", ".webmanifest")

# Brand settings: Maj Management (logo in static/logo.jpg, colors set in BRAND below).
# When there are multiple companies, this moves into a tenant brand record.
from .version import FULL_NAME, VERSION  # noqa: E402

BRAND = {
    "name": "Maj Management",
    "version": FULL_NAME,
    "company": "Maj Management",
    "primary": "#4b5721",     # toolbar (dark green)
    "accent": "#4b5721",      # links and buttons (dark green, readable on white)
    "menu": "#dae2e6",        # side menu (light grey)
    "lime": "#c1ff72",        # highlight and focus ring
    "logo_url": "/static/logo.jpg",
}


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=os.environ.get("MMB_SECRET_KEY", "dev-only-change-me"),
        DATABASE_URL=os.environ.get(
            "DATABASE_URL", "sqlite:///" + os.path.join(BASE_DIR, "mmb_maint.db")),
        UPLOAD_FOLDER=os.environ.get("MMB_UPLOADS", os.path.join(BASE_DIR, "uploads")),
        BRAND=BRAND,
        # The "Working as" switcher skips sign-in. Off unless MMB_DEV_SWITCHER=1 (tests turn it on).
        DEV_SWITCHER=os.environ.get("MMB_DEV_SWITCHER") == "1",
    )
    if test_config:
        app.config.update(test_config)
    _apply_cookie_and_hosting_settings(app)
    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
    # Phone photos are often 5–15 MB; cap uploads at 25 MB.
    app.config.setdefault("MAX_CONTENT_LENGTH", 25 * 1024 * 1024)

    engine = create_engine(app.config["DATABASE_URL"], future=True)
    # Creates any tables that are new since the database was first made. Existing
    # tables and data are left alone. (Column changes still need a reset or a migration.)
    Base.metadata.create_all(engine)
    _add_missing_columns(engine)
    from .migrations import run as run_migrations
    run_migrations(engine)  # numbered data migrations; each runs once
    app.extensions["engine"] = engine
    app.extensions["session_factory"] = sessionmaker(bind=engine, expire_on_commit=False)
    with app.extensions["session_factory"]() as db:
        from .services import backfill_unit_sort_keys
        backfill_unit_sort_keys(db)  # units saved before 0.06 get their numeric sort key

    @app.before_request
    def open_db():
        g.db = app.extensions["session_factory"]()
        g.db.info["actor_id"] = None
        g.user = None
        user_id = session.get("user_id")
        if user_id:
            g.user = g.db.get(User, user_id)
            if g.user is not None and not g.user.active:
                g.user = None
        if g.user is not None:
            g.db.info["actor_id"] = g.user.id

    @app.teardown_request
    def close_db(exc):
        db = g.pop("db", None)
        if db is not None:
            if exc is not None:
                db.rollback()
            db.close()

    from .routes import bp
    app.register_blueprint(bp)
    from .import_routes import bp_import
    app.register_blueprint(bp_import)
    from .report_routes import bp_reports
    app.register_blueprint(bp_reports)

    @app.context_processor
    def inject_globals():
        from sqlalchemy import select
        switchable = []
        if app.config.get("DEV_SWITCHER") and g.get("db") is not None:
            switchable = list(g.db.scalars(
                select(User).where(User.active.is_(True)).order_by(User.display_name)))
        return {"brand": app.config["BRAND"], "today": dt.date.today(),
                "switchable_users": switchable}

    _register_cli(app)
    app.cli.add_command(set_sign_in_command)
    return app


def _add_missing_columns(engine):
    """Adds columns that are new since a database was first made.

    Only adds nullable columns, and never changes or removes existing ones, so
    existing data is kept. Code treats an empty new column as its default.
    """
    from sqlalchemy import inspect, text
    inspector = inspect(engine)
    for table in Base.metadata.sorted_tables:
        if not inspector.has_table(table.name):
            continue
        existing = {c["name"] for c in inspector.get_columns(table.name)}
        for column in table.columns:
            if column.name in existing or not column.nullable:
                continue
            ddl = column.type.compile(dialect=engine.dialect)
            with engine.begin() as conn:
                conn.execute(text(f'ALTER TABLE "{table.name}" ADD COLUMN "{column.name}" {ddl}'))


def _register_cli(app: Flask):
    from . import services

    @app.cli.command("init-db")
    def init_db():
        """Create all tables (no migrations yet)."""
        Base.metadata.create_all(app.extensions["engine"])
        click.echo("Database ready.")

    @app.cli.command("seed")
    @click.option("--reset", is_flag=True, help="Delete the existing database file first.")
    def seed_cmd(reset):
        """Load lookup lists, the pilot building, and demo users."""
        from .seed import seed_demo
        engine = app.extensions["engine"]
        if reset:
            Base.metadata.drop_all(engine)
        Base.metadata.create_all(engine)
        factory = app.extensions["session_factory"]
        with factory() as db:
            seed_demo(db)
        click.echo("Demo data loaded.")

    @app.cli.command("generate-pm")
    def generate_pm_cmd():
        """Create work orders for PM schedules that are due. Safe to run more than once a day."""
        factory = app.extensions["session_factory"]
        with factory() as db:
            db.info["actor_id"] = None
            created = services.generate_due_pm(db, actor=None)
            db.commit()
            from .scheduler import local_today
            click.echo(f"PM run for {local_today():%Y-%m-%d}: created {len(created)} work order(s).")


DEFAULT_SECRET = "dev-only-change-me"


def _apply_cookie_and_hosting_settings(app: Flask) -> None:
    """Cookie and proxy settings. Local installs (the default) keep their current behaviour.
    MMB_HOSTED=1 turns on the settings a shared, internet-facing install needs: a real secret
    key, secure cookies, an 8-hour session limit, and trust in the reverse proxy's headers."""
    hosted = os.environ.get("MMB_HOSTED") == "1" or bool(app.config.get("HOSTED"))
    app.config["HOSTED"] = hosted
    # Setup code for the first sign-in on a hosted install (see the login page). It must be long enough to guess-proof.
    setup_code = os.environ.get("MMB_SETUP_CODE", "").strip() or app.config.get("SETUP_CODE", "")
    if hosted and setup_code and len(setup_code) < 16:
        raise RuntimeError("MMB_SETUP_CODE must be at least 16 characters.")
    app.config["SETUP_CODE"] = setup_code if hosted else ""
    app.config.update(
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=hosted,
        PERMANENT_SESSION_LIFETIME=dt.timedelta(hours=8),
    )
    if hosted:
        secret = app.config.get("SECRET_KEY") or ""
        if secret == DEFAULT_SECRET or len(secret) < 32:
            raise RuntimeError("MMB_HOSTED=1 needs MMB_SECRET_KEY set to a random value of at least 32 characters.")
        # The app sits behind a reverse proxy, so the real client address and scheme come from its headers.
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)


@click.command("set-sign-in")
@click.argument("login_name")
@click.option("--name", default="Emergency administrator", show_default=True,
              help="Display name, used when the account is created.")
@click.option("--role", default="Administrator", show_default=True,
              type=click.Choice(["Administrator", "Manager", "Technician", "Viewer"]))
@with_appcontext
def set_sign_in_command(login_name, name, role):
    """Creates or resets a local sign-in, for example the emergency administrator.

    The password is typed at a hidden prompt and is never written to a file.
    """
    from . import services
    from .models import User as _User
    from sqlalchemy import select as _select
    with current_app.extensions["session_factory"]() as db:
        user = db.scalar(_select(_User).where(_User.login_name == login_name.strip().lower()))
        if user is None:
            user = _User(display_name=name, role=role, active=True)
            db.add(user)
            db.flush()
        user.active = True
        password = click.prompt("New password (at least 8 characters)", hide_input=True,
                                confirmation_prompt=True)
        try:
            services.set_sign_in(user, login_name, password)
        except ValueError as exc:
            raise click.ClickException(str(exc))
        db.commit()
    click.echo(f"Sign-in '{login_name.strip().lower()}' is set for {user.display_name} ({user.role}).")
