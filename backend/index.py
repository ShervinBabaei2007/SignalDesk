"""Vercel entrypoint for the backend service: exposes the FastAPI app and prepares the database on cold start."""

import logging
import re
import time
import traceback

logger = logging.getLogger("signaldesk")


def _safe_error(exc: BaseException) -> str:
    """Return a short startup error without credentials or huge tracebacks."""
    text = traceback.format_exc()
    text = re.sub(r"://[^/@\s]+@", "://***@", text)
    tail = "\n".join(text.strip().splitlines()[-8:])
    return tail[-1800:]


try:
    from app.main import app, init_database  # noqa: F401
    _startup_error = None
except Exception as exc:  # noqa: BLE001 - keep the function alive so the real error can be reported
    logger.exception("[boot] backend failed to import")
    _startup_error = f"{type(exc).__name__}: {_safe_error(exc)}"

    from fastapi import FastAPI
    from fastapi.responses import JSONResponse

    app = FastAPI(title="SignalDesk API (startup failed)")

    @app.api_route("/{path:path}", methods=["GET", "POST", "PATCH", "DELETE", "PUT"])
    def startup_failed(path: str = ""):
        """Report the startup error instead of Vercel's generic FUNCTION_INVOCATION_FAILED."""
        return JSONResponse(status_code=503, content={"status": "unhealthy", "detail": "Backend failed to start",
                                                       "startup_error": _startup_error})


if _startup_error is None:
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
