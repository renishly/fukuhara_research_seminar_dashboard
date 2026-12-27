"""The site's drawings, worked out here as plain numbers for the templates:
the forecast graph behind the week columns, the change bars, and the pies.
No chart library is needed.
"""

import math

from web import templates

# ---------------------------------------------------------------------------
# The forecast graph (partials/forecast_macros.html: band())
# ---------------------------------------------------------------------------

HEIGHT, TOP, BOTTOM = 146, 34, 92  # pixels: the row, and where the lines may go


def _path(points: list[tuple[int, float]]) -> str:
    """A line through these (column, y) points, broken where a column is missing."""
    path, before = "", None
    for column, y in points:
        path += f"{'L' if before == column - 1 else 'M'}{column * 100 + 50} {y:.1f}"
        before = column
    return path


def band(row, weeks: int) -> dict:
    """One row's graph over its last `weeks` weeks: a height for every point,
    the forecast's and the market's lines, and today's price at the end."""
    points = row.points[-weeks:]
    values = [p.value for p in points if p.value is not None] + [p.market for p in points if p.market is not None]
    if row.today is not None:
        values.append(row.today)
    low, high = (min(values), max(values)) if values else (0.0, 1.0)
    middle, half = (low + high) / 2, max((high - low) / 2, abs(low + high) / 2 * 0.01, 1e-9)
    y = lambda value: (TOP + BOTTOM) / 2 - (value - middle) / half * (BOTTOM - TOP) / 2  # noqa: E731
    today_y = y(row.today) if row.today is not None else None
    latest = max((i for i, p in enumerate(points) if p.value is not None), default=None)
    cells = []
    for index, point in enumerate(points):
        cell = {"point": point, "y": None, "last": index == latest}
        if point.value is not None:
            here = y(point.value)
            lines = [at for at in (today_y, y(point.market) if point.market is not None else None) if at is not None]
            crowd = lambda top, bottom: sum(top < at < bottom for at in lines)  # noqa: E731
            below = crowd(here - 31, here - 4) > crowd(here + 4, here + 31)  # keep the number off the market's lines
            gap = 5 if index == latest else 0  # room for the ring
            cell |= {"y": here, "text_y": here + 8 + gap if below else here - 26 - gap}
        cells.append(cell)
    market = [(i, y(p.market)) for i, p in enumerate(points) if p.market is not None]
    market_path = _path(market)
    if market and today_y is not None:
        market_path += f"L{len(points) * 100} {today_y:.1f}"
    return {"weeks": len(points), "height": HEIGHT, "cells": cells, "today_y": today_y, "market_path": market_path,
            "path": _path([(i, y(p.value)) for i, p in enumerate(points) if p.value is not None])}


def bar(percent: float, edge: float) -> dict:
    """A bar from the middle, reaching the edge at ±edge %."""
    side = "up" if percent > 0.005 else "down" if percent < -0.005 else "flat"
    return {"side": side, "arrow": {"up": "▲", "down": "▼", "flat": "="}[side],
            "width": round(min(1, abs(percent) / edge) * 50, 1), "from": "right" if side == "down" else "left"}


# ---------------------------------------------------------------------------
# Pies
# ---------------------------------------------------------------------------

# Agents' colours, in this fixed order (an agent keeps its colour on every tab).
AGENT_COLOURS = ["#2f5bff", "#d9822b", "#0f9d8a", "#a3368c", "#7a8b1f", "#6b4fd0"]
REST_COLOUR = "#8a94a6"


def _at(share: float, radius: float, centre: float) -> str:
    angle = 2 * math.pi * share
    return f"{centre + radius * math.sin(angle):.2f} {centre - radius * math.cos(angle):.2f}"


def pie(parts: list[dict], centre: float = 60, radius: float = 56) -> dict:
    """Slices for parts that have a "count": each gets its path, its share, and
    where its number goes."""
    total = sum(part["count"] for part in parts)
    slices, start = [], 0.0
    for part in parts:
        share = part["count"] / total
        end = start + share
        path = None  # a whole circle can't be drawn as an arc: the template draws a circle
        if share < 0.999:
            path = (f"M{centre} {centre}L{_at(start, radius, centre)}A{radius} {radius} 0 {int(share > .5)} 1 "
                    f"{_at(end, radius, centre)}Z")
        x, y = _at((start + end) / 2, 43 if path else 0, centre).split()
        slices.append(part | {"share": share * 100, "path": path, "x": x, "y": y, "numbered": share >= 0.07})
        start = end
    return {"slices": slices, "total": total}


templates.env.globals["band"] = band
templates.env.globals["change_bar"] = bar
templates.env.globals["pie"] = pie
