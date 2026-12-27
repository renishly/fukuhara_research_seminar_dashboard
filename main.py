"""The Fukuhara Research Seminar Dashboard: the FastAPI app.

Run locally with:   fastapi dev main.py
Then open:          http://127.0.0.1:8000

This file only sets the app up. The pages and the API live in routes/:
  routes/auth.py        login, register, guest, logout, account
  routes/classes.py     the timeline, classes, and the class page with its tabs
  routes/coursework.py  assignments, exams, submissions and file downloads
  routes/outputs.py     what members' AI agents produced: people, outputs, forecasts
  routes/submit_api.py  the API agents send their work to (with an upload key)
  routes/old_api.py     the same for agents from before v2, with their own key
  routes/chat.py, alumni.py, members.py   the seminar chat, OB/OG, the admins' Members page

There is no background work: everything happens when a page is opened.
"""

import traceback
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.exception_handlers import http_exception_handler, request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy.exc import SQLAlchemyError
from fastapi.staticfiles import StaticFiles

# Importing db also loads your .env file (see the top of db.py).
import storage
from db import create_db_and_tables
from routes import alumni, auth, chat, classes, coursework, members, old_api, outputs, submit_api
from web import BASE_DIR, alert_html, templates


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Runs once when the server starts: create tables and Gen 1-12 if missing,
    and say in the log where uploaded files are kept (and whether that works)."""
    create_db_and_tables()
    status = storage.check()
    print(f"File storage: {status['where']}. {'OK' if status['ok'] else 'PROBLEM'}: {status['message']}")
    yield


app = FastAPI(title="Fukuhara Research Seminar Dashboard", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")

# Compress pages, stylesheets and scripts before sending them (the stylesheet
# shrinks from about 127 KB to 19 KB). Files that are already compressed, or
# that people download, are sent as they are: compressing them again would
# only cost the server time.
app.add_middleware(
    GZipMiddleware,
    minimum_size=1000,
    exclude_content_types=("application/pdf", "application/octet-stream", "application/zip", "image/png",
                           "image/jpeg", "image/gif", "image/webp", "text/event-stream"),
)

# The order matters where addresses look alike: e.g. POST /classes/1/links
# (outputs.py) must be found before POST /classes/1/{assignments or exams}
# (coursework.py), so coursework comes last.
for module in (auth, classes, outputs, alumni, chat, submit_api, old_api, members, coursework):
    app.include_router(module.router)


@app.middleware("http")
async def never_store_private_pages(request: Request, call_next):
    """Tell browsers (and anything in between) never to keep a copy of a page.

    Otherwise a restored tab or the Back button could show a signed-in page
    without asking the server, and so without checking the sign-in. Replies
    that set their own caching (static files, downloads) keep it.
    """
    response = await call_next(request)
    if not request.url.path.startswith("/static/"):
        response.headers.setdefault("Cache-Control", "no-store")
    elif "v" in request.query_params:
        # static_url() puts a fingerprint of the file's contents in the address
        # (?v=...), so a given address never changes: browsers may keep it for
        # a year without asking again. A changed file gets a new address.
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    return response


def _wants_html_page(request: Request) -> bool:
    return request.method == "GET" and "text/html" in request.headers.get("accept", "")


@app.exception_handler(HTTPException)
async def friendly_errors(request: Request, error: HTTPException):
    """Show errors in a way that fits where they happened.

    - "Go to the login page" redirects (303) are just followed.
    - A button or form using HTMX gets a pop-up message (a "toast").
    - A page opened in the browser gets a simple error page.
    - Anything else (the agent API, scripts) gets the usual JSON.
    """
    headers = getattr(error, "headers", None) or {}
    if error.status_code == 303 and "Location" in headers:
        return RedirectResponse(headers["Location"], status_code=303)
    message = error.detail if isinstance(error.detail, str) else "Something went wrong."
    if request.headers.get("HX-Request") and "HX-Redirect" not in headers:
        return HTMLResponse(
            alert_html("error", message),
            status_code=error.status_code,
            headers={"HX-Retarget": "#toasts", "HX-Reswap": "beforeend", **headers},
        )
    if _wants_html_page(request) and not request.url.path.startswith("/api/"):
        return templates.TemplateResponse(
            request, "error.html",
            {"status": error.status_code, "message": message, "viewer": None},
            status_code=error.status_code,
        )
    return await http_exception_handler(request, error)


@app.exception_handler(RequestValidationError)
async def friendly_validation_errors(request: Request, error: RequestValidationError):
    """A form or address the site can't read: a toast for HTMX, JSON otherwise."""
    if request.headers.get("HX-Request"):
        return HTMLResponse(
            alert_html("error", "Please check the form and try again."),
            status_code=422,
            headers={"HX-Retarget": "#toasts", "HX-Reswap": "beforeend"},
        )
    return await request_validation_exception_handler(request, error)


DATABASE_FULL = (
    "The database is full, so the site can't save anything right now (pages can still be read). "
    "Please tell an admin: they can free space by deleting old classes or outputs."
)
SOMETHING_WENT_WRONG = "Something went wrong on the server. Please try again; if it keeps happening, tell an admin."


def database_is_read_only(error: Exception) -> bool:
    """True for the error Postgres gives when Supabase has made a full database read-only."""
    message = str(error).lower()
    return isinstance(error, SQLAlchemyError) and ("read-only" in message or "read only" in message)


@app.exception_handler(Exception)
async def friendly_server_errors(request: Request, error: Exception):
    """Any unexpected error: a plain explanation instead of "Internal Server Error".

    The full details still go to the server's log (Render's "Logs" tab).
    Agents get 503, which the connector treats as "try again later".
    """
    traceback.print_exception(error)
    full = database_is_read_only(error)
    message = DATABASE_FULL if full else SOMETHING_WENT_WRONG
    status_code = 503 if full else 500
    if request.url.path.startswith("/api/"):
        return JSONResponse({"detail": message}, status_code=503)
    if request.headers.get("HX-Request"):
        return HTMLResponse(alert_html("error", message), status_code=status_code,
                            headers={"HX-Retarget": "#toasts", "HX-Reswap": "beforeend"})
    return templates.TemplateResponse(
        request, "error.html", {"status": status_code, "message": message, "viewer": None},
        status_code=status_code,
    )
