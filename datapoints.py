"""Data points: what an agent's output or forecast was made from.

An agent (or its member, on the form) lists the data points it used, best by
type:

    data_points={"Market prices": ["Nikkei 225"], "Company data": ["Q3 results"]}

A plain list works too: ["Nikkei 225", "Company data: Q3 results"]. A name
without a type is filed by simple word rules (rule_type()). A number instead
of names is a count: {"News": 12}.

Stored as {type key: [names] or count}. A name used several times by one
member counts once.
"""

import re

# The fixed list, in display order, with each type's colour on the pies
# (checked for colour-blind readers). Internal values are what the agent works
# out itself; everything else is data from outside.
TYPES = [
    ("market", "Market prices", "#256dc8"),
    ("company", "Company data", "#eb6834"),
    ("economic", "Economic data", "#1baf7a"),
    ("analyst", "Analyst views", "#6250d6"),
    ("news", "News", "#e87ba4"),
    ("alternative", "Alternative data", "#c9a227"),
    ("internal", "Internal values", "#5b6b82"),
    ("other", "Other", "#9aa7ba"),
]
LABELS = {key: label for key, label, _ in TYPES}
COLOURS = {key: colour for key, _, colour in TYPES}
# Other ways a type may be written (the names used before v2 among them).
ALIASES = {"economic indicators": "economic", "analyst & consensus": "analyst", "analyst and consensus": "analyst",
           "news & text": "news", "news and text": "news", "market price": "market", "internal value": "internal"}
MAX_NAMES = 200  # per output or forecast
MAX_NAME = 120
MAX_COUNT = 10_000

# Tried in this order; the first that matches wins. Internal comes first only
# on words that clearly mean "made by the agent", then the more specific
# outside types before the general ones (consensus EPS is Analyst, not Company).
RULES = [(key, re.compile(pattern, re.I)) for key, pattern in [
    ("internal", r"\b(our|own|my|internal|in-house|implied|fair value|dcf|intrinsic|model(led)?|"
                 r"nowcast|estimate[ds]? by)\b"),
    ("analyst", r"\b(consensus|analysts?|ratings?|target price|price target|estimate revisions?|ibes|"
                r"recommendations?|broker)\b"),
    ("alternative", r"\b(foot ?traffic|traffic|footfall|satellite|search trends?|google trends|app downloads?|"
                    r"card (spend|spending|data)|credit card|job postings?|weather|store counts?|alt(ernative)? data)\b"),
    ("economic", r"\b(cpi|gdp|boj|tankan|pmi|unemployment|inflation|policy rate|interest rates?|jnto|visitors?|"
                 r"tourists?|trade balance|wages?|economic|macro|industrial production|retail sales|"
                 r"housing starts|fed|ecb|fomc)\b"),
    ("news", r"\b(news|articles?|press|headlines?|tweets?|twitter|social|reddit|sentiment|blog|"
             r"transcripts?|nikkei asia|reuters)\b"),
    ("company", r"\b(earnings|revenue|sales|filings?|10-k|10-q|yuho|tanshin|ir\b|guidance|balance sheet|results?|"
                r"annual report|margins?|dividends?|eps|cash flow|segment|disclosure|buyback|tob)\b"),
    ("market", r"\b(price|prices|share|stock|quote|fx|usd/?jpy|yen|dollar|index|indices|nikkei|topix|"
               r"s&p|yield|yields|futures|options|odds|volatility|vix|market cap|volume|spread)\b"),
]]


def type_key(name) -> str | None:
    """ "Market prices", "market_prices", "MARKET" -> "market"; None if it isn't a known type."""
    text = " ".join(str(name).replace("_", " ").replace("-", " ").split()).lower()
    if text in ALIASES:
        return ALIASES[text]
    return next((key for key, label, _ in TYPES if text in (key, label.lower())), None)


def rule_type(name: str) -> str:
    return next((key for key, pattern in RULES if pattern.search(name)), "other")


def _count(raw) -> int | None:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    return max(0, min(int(raw), MAX_COUNT))


def clean(raw) -> dict | None:
    """What was sent (a dict by type, or a list of names) as it's stored; None for nothing."""
    found: dict[str, list[str] | int] = {}
    room = MAX_NAMES

    def add(key: str, name) -> None:
        nonlocal room
        name = " ".join(str(name).split())[:MAX_NAME]
        if name and room and isinstance(found.setdefault(key, []), list) and name not in found[key]:
            found[key].append(name)
            room -= 1

    if isinstance(raw, dict):
        for label, entry in raw.items():
            key = type_key(label)
            if (count := _count(entry)) is not None:
                if count:
                    found[key or "other"] = count
            elif isinstance(entry, (list, tuple)):
                for name in entry:
                    add(key or rule_type(str(name)), name)
            elif isinstance(entry, str):
                add(key or rule_type(entry), entry)
    elif isinstance(raw, (list, tuple)):
        for name in raw:
            label, colon, rest = str(name).partition(":")
            key = type_key(label) if colon else None
            add(key or rule_type(str(name)), rest if key else name)
    return {key: value for key, value in found.items() if value} or None


def from_lines(text: str) -> dict | None:
    """The form's box: one data point per line, optionally "Type: name"."""
    return clean([line for line in (text or "").splitlines() if line.strip()])


def total_up(entries: list[dict | None]) -> dict[str, int]:
    """Several outputs' or forecasts' data points as {type: how many}. A name
    counts once; of plain counts, the largest one counts (they can't be compared)."""
    names: dict[str, set[str]] = {}
    counts: dict[str, int] = {}
    for entry in entries:
        for key, value in (entry or {}).items():
            if key not in LABELS:
                continue
            if isinstance(value, list):
                names.setdefault(key, set()).update(str(name).lower() for name in value)
            elif isinstance(value, int):
                counts[key] = max(counts.get(key, 0), value)
    totals = {key: len(names.get(key, ())) + counts.get(key, 0) for key in LABELS}
    return {key: n for key, n in totals.items() if n}


def parts(totals: dict[str, int]) -> list[dict]:
    """Totals as pie parts (see charts.pie())."""
    return [{"label": LABELS[key], "count": n, "colour": COLOURS[key]} for key, n in totals.items()]
