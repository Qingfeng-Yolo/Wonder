"""Run the observation API on loopback against the configured PostgreSQL database.

Uses the existing DATABASE_URL from the environment or backend/.env. Media stays in
a disposable local folder; the startup table creation is skipped so the configured
database is never migrated implicitly.
"""

import argparse
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8019)
    parser.add_argument("--with-habits", action="store_true", help="Enable the optional text model using local LLM_* settings")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("Port must be between 1 and 65535")

    backend = Path(__file__).resolve().parents[1] / "backend"
    from dotenv import dotenv_values
    from sqlalchemy.engine import make_url

    local = dotenv_values(backend / ".env", interpolate=False)
    database_url = os.environ.get("DATABASE_URL") or local.get("DATABASE_URL")
    if not database_url:
        parser.error("Set DATABASE_URL in the environment or backend/.env (PostgreSQL is required)")
    if make_url(database_url).get_backend_name() != "postgresql":
        parser.error("DATABASE_URL must be a PostgreSQL URL; SQLite is not used by this preview")
    os.environ["DATABASE_URL"] = database_url

    model_settings = {}
    if args.with_habits:
        for name in ("LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY"):
            value = os.environ.get(name) or local.get(name)
            if not value:
                parser.error(f"Set {name} in the environment or backend/.env to enable habit summaries")
            model_settings[name] = value

    origin = f"http://127.0.0.1:{args.port}"
    storage_backend = os.environ.get("STORAGE_BACKEND") or local.get("STORAGE_BACKEND") or "local"
    model_settings.setdefault("STORAGE_BACKEND", storage_backend)
    if storage_backend == "s3":
        for name in ("S3_ENDPOINT_URL", "S3_REGION", "S3_BUCKET", "S3_ACCESS_KEY_ID", "S3_SECRET_ACCESS_KEY"):
            value = os.environ.get(name) or local.get(name)
            if not value:
                parser.error(f"Set {name} in the environment or backend/.env to use STORAGE_BACKEND=s3")
            model_settings[name] = value
    model_settings["PUBLIC_API_BASE_URL"] = origin
    with TemporaryDirectory(prefix="wonder-preview-") as temp:
        os.environ.update(
            REDIS_URL="memory://",
            LOCAL_MEDIA_DIR=str(Path(temp) / "media"),
            CELERY_TASK_ALWAYS_EAGER="true",
            DEMO_PREVIEW_ENABLED="true",
            HABIT_SUMMARY_ENABLED=str(args.with_habits).lower(),
            **model_settings,
        )
        sys.path.insert(0, str(backend))
        from app.db.session import engine
        from app.main import app
        from app.workers.celery_app import celery_app
        import uvicorn

        celery_app.conf.result_backend = "cache+memory://"
        print(f"Preview: {origin}/demo (database from DATABASE_URL)", flush=True)
        try:
            # lifespan off skips create_all/migration on the configured PostgreSQL database.
            uvicorn.run(app, host="127.0.0.1", port=args.port, access_log=True, lifespan="off")
        finally:
            engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
