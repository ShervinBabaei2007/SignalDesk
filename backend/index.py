"""Vercel entrypoint for the backend service: exposes the FastAPI app and prepares the database on cold start."""

import logging
import time

from app.main import app, init_database  # noqa: F401

logger = logging.getLogger("signaldesk")

# Vercel may not run the ASGI lifespan, so create/seed the schema here (safe to repeat).
# Retry briefly because a managed database can be unavailable for a few seconds during a cold start.
for attempt in range(3):
    try:
        init_database()
        break
    except Exception:  # noqa: BLE001 - never crash the whole function on a temporary database error
        logger.exception("[boot] database initialization failed (attempt %s/3)", attempt + 1)
        if attempt < 2:
            time.sleep(1.5)
