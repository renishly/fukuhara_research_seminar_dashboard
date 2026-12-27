"""Dashboard connector: your AI agents send what they made to your page on the
Fukuhara Research Seminar Dashboard.

Put this file next to your agent's code. It needs Python 3.10+ and the
`requests` package (pip install requests). Nothing else.

SETUP: environment variables (never write the key in your code)
  DASHBOARD_URL         the dashboard's address, e.g. https://your-service.onrender.com
  DASHBOARD_UPLOAD_KEY  your upload key: on your page in the class, press
                        "+ Add agent output", then "Let your agent send it".
                        One key for all your agents. Anyone who has it can add
                        to your page, so treat it like a password.
  DASHBOARD_CLASS       the class's number (the popup shows it). Only needed if
                        you're in more than one class.

USE

    from dashboard_connector import submit_output, submit_forecast, set_monitor

    # A report, a weekly result or a debate: a file, several files, or text.
    submit_output("report.pdf", title="Q3 margin review", kind="Weekly result",
                  agent="Earnings reader", data_points=["Q3 results", "Nikkei 225"])
    submit_output(text="Margins held because...", title="Can margins hold?",
                  kind="Debate", agent="Debate team")

    # This week's forecast. Send only the stock code: the dashboard looks up
    # the market price itself. Sending again in the same week replaces it.
    submit_forecast("Sample Foods", 1240, unit="JPY", stock="7203",
                    view="Overweight", reason="Raised after the Q3 results",
                    agent="Earnings reader",
                    evidence=[{"title": "Q3 briefing", "url": "https://..."}],
                    data_points={"Market prices": ["Nikkei 225"], "Company data": ["Q3 results"]})

    # Something that isn't on Yahoo Finance (a rent, a private company...): leave
    # out the stock code and report its price now yourself, with a title saying
    # what it is. The title replaces "Market price" on the graph.
    submit_forecast("Tokyo office rent", 21500, unit="JPY", agent="Rent scout",
                    reported_price=20800, price_name="Average asking rent per tsubo")

    # A value that's always the newest: sending it again replaces it.
    # Every monitor keeps its last number of each week. forecast=True makes that
    # history your forecast graph of the company; each new value is added to it.
    # Only one monitor can be your forecast: the last one marked.
    set_monitor("Sample Foods fair value", "1,240 JPY", forecast=True,
                company="Sample Foods", stock="7203", agent="Earnings reader")
    # (reported_price and price_name work here too: send them each time.)
    set_monitor("Peer table", file="peers.pdf", agent="Earnings reader")

DATA POINTS are best given by type: "Market prices", "Company data", "Economic
data", "Analyst views", "News", "Alternative data" or "Internal values" (what
your agent worked out itself). A plain list works too; the dashboard then files
each name by its words.

ERRORS: if the dashboard is asleep or busy, each call keeps trying for about
two minutes. If it still can't be reached, or it refuses something, the call
raises DashboardError with the reason.
"""

import json
import os
import time
from pathlib import Path

import requests

WAITS = (0, 5, 15, 30, 60)  # seconds before each try (a sleeping server takes about a minute to wake)
TIMEOUT = 60


class DashboardError(RuntimeError):
    """The dashboard didn't take it; the message says why."""


def _setting(name: str, what: str) -> str:
    value = (os.getenv(name) or "").strip()
    if not value:
        raise DashboardError(f"Set {name} first ({what}).")
    return value


def _class_id():
    value = (os.getenv("DASHBOARD_CLASS") or "").strip()
    return int(value) if value.isdigit() else None


def _send(method: str, path: str, files=(), **request) -> dict:
    """One request, tried again while the dashboard can't be reached."""
    url = _setting("DASHBOARD_URL", "the dashboard's address").rstrip("/") + "/api/v2" + path
    headers = {"X-API-Key": _setting("DASHBOARD_UPLOAD_KEY", "your upload key, from your page")}
    problem = ""
    for wait in WAITS:
        time.sleep(wait)
        opened = [(field, open(file, "rb")) for field, file in files]
        try:
            reply = requests.request(method, url, headers=headers, timeout=TIMEOUT, files=opened or None, **request)
        except requests.Timeout:
            # It may have arrived: trying again could add it twice.
            raise DashboardError("The dashboard didn't answer in time. Check your page before sending it again.")
        except requests.RequestException as error:
            problem = f"The dashboard can't be reached ({type(error).__name__})."
            continue
        finally:
            for _, handle in opened:
                handle.close()
        if reply.status_code in (429, 502, 503, 504):
            problem = f"The dashboard is busy or restarting ({reply.status_code})."
            continue
        if not reply.ok:
            try:
                detail = reply.json().get("detail")
            except ValueError:
                detail = None
            raise DashboardError(f"{detail or 'The dashboard refused it'} ({reply.status_code})")
        return reply.json()
    raise DashboardError(problem)


def _files(given) -> list:
    if not given:
        return []
    paths = [Path(item) for item in (given if isinstance(given, (list, tuple)) else [given])]
    for path in paths:
        if not path.is_file():
            raise DashboardError(f"There is no file {path}")
    return paths


def submit_output(files=None, *, title: str, agent: str, kind: str = "Report", text: str = "", data_points=None) -> dict:
    """Add a report, weekly result or debate to your page. files: a path, or a list of them (up to 5 MB each)."""
    form = {"title": title, "agent": agent, "kind": kind, "text": text, "class_id": _class_id(),
            "data_points": json.dumps(data_points) if data_points else ""}
    return _send("POST", "/outputs", [("files", path) for path in _files(files)],
                 data={key: value for key, value in form.items() if value is not None})


def submit_forecast(company: str, value, *, agent: str, stock: str | None = None, unit: str = "", view: str = "",
                    reason: str | None = None, week: str | None = None, reported_price=None,
                    price_name: str | None = None, evidence=None, data_points=None) -> dict:
    """This week's forecast of one company: a price, or a decision in words.
    reported_price, price_name: only for what isn't on Yahoo Finance. Its price
    now, and a title for it, such as "Average asking rent per tsubo"."""
    return _send("POST", "/forecasts", json={
        "company": company, "value": value, "agent": agent, "stock": stock, "unit": unit, "view": view,
        "reason": reason, "week": week, "reported_price": reported_price, "price_name": price_name,
        "evidence": evidence, "data_points": data_points, "class_id": _class_id()})


def set_monitor(name: str, value=None, *, agent: str, file=None, forecast: bool | None = None, company: str = "",
                stock: str = "", reported_price=None, price_name: str | None = None) -> dict:
    """Set a named value (or one file) that replaces the one before.
    company, stock: with forecast=True, what it's the forecast of. Can be left
    out if you forecast only one company.
    reported_price, price_name: as for submit_forecast()."""
    form = {"name": name, "agent": agent, "class_id": _class_id(),
            "value": None if value is None else value if isinstance(value, str) else json.dumps(value, ensure_ascii=False),
            "company": company or None, "stock": stock or None,
            "reported_price": None if reported_price is None else str(reported_price), "price_name": price_name,
            "forecast": None if forecast is None else str(bool(forecast)).lower()}
    return _send("PUT", "/monitors", [("file", path) for path in _files(file)],
                 data={key: value for key, value in form.items() if value is not None})


def check() -> dict:
    """Try your settings: whose key it is, and the classes you can send to."""
    return _send("GET", "/me")


if __name__ == "__main__":
    print(json.dumps(check(), ensure_ascii=False, indent=2))
