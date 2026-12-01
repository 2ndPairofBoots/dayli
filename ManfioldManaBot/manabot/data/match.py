"""Match Manifold questions to external markets and parse price-threshold markets.

Matching is deliberately conservative: a wrong match is worse than no match, because
it would feed a false "edge" straight into sizing.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from ..discovery.categorize import content_tokens
from ..discovery.engine import question_similarity
from .models import ExternalMarket

# Deadlines like "by December 31, 2026", "before 2027", "EOY 2026", "end of 2026".
_DEADLINE = re.compile(
    r"\b(?:by|before|until|prior to|no later than|by (?:the )?end of|eoy)\s+"
    r"(?P<month>jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|"
    r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)?\s*"
    r"(?P<day>\d{1,2})?(?:st|nd|rd|th)?,?\s*"
    r"(?P<year>20\d{2})\b|"
    r"\b(?:in|during)\s+(?P<year2>20\d{2})\b|"
    r"\b(?P<year3>20\d{2})\?",
    re.IGNORECASE,
)
_MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3, "apr": 4, "april": 4,
    "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7, "aug": 8, "august": 8, "sep": 9, "sept": 9,
    "september": 9, "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}

# "Bitcoin above $90,000", "S&P 500 close above 7,500", "oil reach $150"
_THRESHOLD = re.compile(
    r"\b(?P<asset>bitcoin|btc|ethereum|eth|s(?:&| and )?p(?:\s*500)?|spx|nasdaq|dow(?:\s*jones)?|"
    r"oil|crude|wti|gold|nvidia|nvda|tesla|tsla)\b.{0,40}?\b(?P<dir>above|below|over|under|reach|hit|close\s+above|close\s+below)\b"
    r".{0,20}?(?P<level>\$?\d[\d,]*(?:\.\d+)?)\s*(?P<unit>[kmb]|thousand|million|billion)?",
    re.IGNORECASE,
)
_ASSET_ALIASES = {
    "bitcoin": "BTC-USD", "btc": "BTC-USD", "ethereum": "ETH-USD", "eth": "ETH-USD",
    "s&p": "^GSPC", "s and p": "^GSPC", "s&p 500": "^GSPC", "sp 500": "^GSPC", "spx": "^GSPC",
    "nasdaq": "^IXIC", "dow": "^DJI", "dow jones": "^DJI",
    "oil": "CL=F", "crude": "CL=F", "wti": "CL=F", "gold": "GC=F",
    "nvidia": "NVDA", "nvda": "NVDA", "tesla": "TSLA", "tsla": "TSLA",
}


@dataclass(frozen=True)
class Deadline:
    year: int
    month: int | None = None
    day: int | None = None

    def compatible(self, other: "Deadline") -> bool:
        if self.year != other.year:
            return abs(self.year - other.year) == 0
        if self.month and other.month and self.month != other.month:
            return False
        if self.day and other.day and self.month == other.month and self.day != other.day:
            return False
        return True


@dataclass(frozen=True)
class ThresholdSpec:
    symbol: str
    asset_name: str
    direction: str  # above | below
    level: float
    anytime: bool  # True for "reach/hit/above before date"; False for "close above on date"


def extract_deadline(question: str) -> Deadline | None:
    match = _DEADLINE.search(question or "")
    if not match:
        return None
    year = int(match.group("year") or match.group("year2") or match.group("year3") or 0)
    if not year:
        return None
    month_name = (match.group("month") or "").lower()
    month = _MONTHS.get(month_name) if month_name else None
    day = int(match.group("day")) if match.group("day") else None
    return Deadline(year=year, month=month, day=day)


def parse_threshold(question: str) -> ThresholdSpec | None:
    match = _THRESHOLD.search(question or "")
    if not match:
        return None
    asset = re.sub(r"\s+", " ", match.group("asset").lower().replace("&", " and "))
    symbol = _ASSET_ALIASES.get(asset) or _ASSET_ALIASES.get(asset.replace(" 500", ""))
    if not symbol:
        # try first token
        symbol = _ASSET_ALIASES.get(asset.split()[0])
    if not symbol:
        return None
    raw = match.group("level").replace("$", "").replace(",", "")
    level = float(raw)
    unit = (match.group("unit") or "").lower()
    if unit in ("k", "thousand"):
        level *= 1_000
    elif unit in ("m", "million"):
        level *= 1_000_000
    elif unit in ("b", "billion"):
        level *= 1_000_000_000
    direction_raw = match.group("dir").lower()
    direction = "below" if "below" in direction_raw or "under" in direction_raw else "above"
    anytime = direction_raw in ("reach", "hit") or "close" not in direction_raw
    # "above X before 2027" is anytime; "close above X at end of 2026" is not
    if "close" in direction_raw:
        anytime = False
    return ThresholdSpec(symbol=symbol, asset_name=asset, direction=direction, level=level, anytime=anytime)


# Event wording differs a lot across venues ("leave" vs "resignation"). Expand
# tokens through small synonym groups before scoring.
_SYNONYM_GROUPS: tuple[frozenset[str], ...] = (
    frozenset({"leave", "leaving", "left", "resign", "resignation", "resigned", "removal", "removed", "depart", "departure", "quit", "quits", "stepping", "retire", "retirement", "ousted", "fired"}),
    frozenset({"ipo", "lists", "listing", "listed", "public", "float"}),
    frozenset({"beat", "defeat", "defeats", "win", "wins", "winner", "victory"}),
    frozenset({"above", "over", "exceed", "exceeds", "reach", "reaches", "hit", "hits"}),
    frozenset({"below", "under", "fall", "falls", "drop", "drops"}),
)
# "Will X stop being Y?" vs "Will X be Y?" are related people/topics but opposite bets.
_NEGATION = re.compile(
    r"\b(stop|stops|stopped|not|no longer|out|ousted|leave|leaves|leaving|left|resign|resignation|"
    r"removed|removal|impeach|impeached|fired|fail|fails|never|won't|will not)\b",
    re.IGNORECASE,
)


def _expand(tokens: frozenset[str] | set[str]) -> set[str]:
    out = set(tokens)
    for group in _SYNONYM_GROUPS:
        if out & group:
            out |= group
    return out


def polarity_conflict(a: str, b: str) -> bool:
    return bool(_NEGATION.search(a or "")) != bool(_NEGATION.search(b or ""))


# War / geopolitics vs sports fixtures share country names ("Ukraine") and must not match.
_WAR_GEO = re.compile(
    r"\b(war|russo|invasion|invade|ceasefire|troops|missile|nato|putin|zelensky|donbas|crimea|"
    r"geopolitic|armed conflict|front.?line|territory)\b",
    re.IGNORECASE,
)
_SPORTS_FIXTURE = re.compile(
    r"\b(vs\.?|v\.|@|fifa|uefa|wwc|premier league|champions league|world cup|nfl|nba|mlb|nhl|"
    r"kickoff|moneyline|handicap|spread|over/?under|match day|fixtures?)\b",
    re.IGNORECASE,
)
_SPORTS_URL = re.compile(
    r"(wwc|uefa|fifa|nfl|nba|mlb|nhl|epl|soccer|football|premier|champions-league|"
    r"-\d{4}-\d{2}-\d{2}-[a-z]{3}$|[a-z]{3}-[a-z]{3}-\d{4})",
    re.IGNORECASE,
)


def domain_conflict(manifold_question: str, external: ExternalMarket) -> bool:
    """True when one side is war/geopolitics and the other looks like a sports fixture."""
    a, b = manifold_question or "", external.question or ""
    url = external.url or ""
    a_war, b_war = bool(_WAR_GEO.search(a)), bool(_WAR_GEO.search(b))
    a_sport = bool(_SPORTS_FIXTURE.search(a))
    b_sport = bool(_SPORTS_FIXTURE.search(b)) or bool(_SPORTS_URL.search(url))
    # "Will Ukraine win on DATE" sports markets rarely say "war"; treat date-win + sports URL as sport.
    if not b_sport and re.search(r"\bwin on\b", b, re.IGNORECASE) and not b_war:
        b_sport = bool(_SPORTS_URL.search(url)) or bool(re.search(r"\b(england|france|germany|spain|brazil)\b", b, re.I))
    return (a_war and b_sport and not b_war) or (b_war and a_sport and not a_war)


def match_score(manifold_question: str, external: ExternalMarket) -> float:
    """0..1 similarity, with a hard zero when deadlines clearly disagree."""
    if domain_conflict(manifold_question, external):
        return 0.0
    d1, d2 = extract_deadline(manifold_question), extract_deadline(external.question)
    if d1 and d2 and not d1.compatible(d2):
        return 0.0
    raw_a, raw_b = content_tokens(manifold_question), content_tokens(external.question)
    ta, tb = _expand(raw_a), _expand(raw_b)
    if not ta or not tb:
        return 0.0
    jaccard = len(ta & tb) / len(ta | tb)
    # Proper-name style tokens (long shared words) matter more than filler verbs.
    rare = {t for t in (raw_a & raw_b) if len(t) >= 5}
    if len(rare) >= 2:
        jaccard = max(jaccard, 0.45 + 0.05 * min(3, len(rare) - 2))
    elif len(rare) == 1:
        jaccard = max(jaccard, 0.30)
    # Keep the plain question_similarity as a floor for near-identical wording.
    base = max(jaccard, question_similarity(manifold_question, external.question))
    # "in 2026" on Manifold usually means by year-end; early-month cuts are a different bet.
    if d1 and d2 and d1.month is None and d2.month is not None and d2.month <= 10:
        base -= 0.15
    # Same person/topic but opposite claim ("leave office" vs "become leader"): reject unless
    # the non-name overlap is already very strong.
    if polarity_conflict(manifold_question, external.question):
        non_name = {t for t in (raw_a & raw_b) if len(t) >= 4}
        # If almost all shared tokens look like names/titles and polarity differs, kill it.
        if len(non_name) <= 3 or base < 0.75:
            return 0.0
        base -= 0.20
    return min(1.0, max(0.0, base))


def _deadline_rank(manifold_question: str, external_question: str) -> tuple[int, int, int]:
    """Later / more specific deadlines win ties when Manifold only names a year."""
    d1, d2 = extract_deadline(manifold_question), extract_deadline(external_question)
    if not d2:
        return (0, 0, 0)
    return (d2.year, d2.month or (12 if d1 and d1.month is None else 0), d2.day or 0)


def best_match(
    manifold_question: str,
    candidates: list[ExternalMarket],
    *,
    min_score: float = 0.42,
) -> tuple[ExternalMarket, float] | None:
    best: tuple[ExternalMarket, float, tuple[int, int, int]] | None = None
    for candidate in candidates:
        score = match_score(manifold_question, candidate)
        if score < min_score:
            continue
        rank = _deadline_rank(manifold_question, candidate.question)
        if best is None or score > best[1] + 1e-9 or (abs(score - best[1]) <= 1e-9 and rank > best[2]):
            best = (candidate, score, rank)
    return (best[0], best[1]) if best else None


def threshold_probability(spec: ThresholdSpec, spot: float, *, days_left: float | None) -> tuple[float, str]:
    """Crude but honest probability from a spot price. Prefer cross-market odds when available."""
    if spot <= 0 or spec.level <= 0:
        return 0.5, "invalid spot or level"
    ratio = spot / spec.level
    crossed = (spec.direction == "above" and spot >= spec.level) or (spec.direction == "below" and spot <= spec.level)
    if spec.anytime and crossed:
        return 0.97, f"{spec.asset_name} already at {spot:,.2f} vs {spec.level:,.2f} ({spec.direction})"
    # Distance in log space; shrink toward 0.5 when the deadline is far away.
    distance = abs(ratio - 1.0)
    if spec.direction == "above":
        raw = 0.5 + 0.5 * _tanh((ratio - 1.0) / 0.12)
    else:
        raw = 0.5 + 0.5 * _tanh((1.0 - ratio) / 0.12)
    if days_left is not None and days_left > 30 and not crossed:
        # Far deadline, not yet crossed: pull toward 0.5; we do not pretend to know the path.
        pull = min(0.7, days_left / 365)
        raw = raw * (1 - pull) + 0.5 * pull
    raw = min(0.95, max(0.05, raw))
    note = f"spot {spot:,.2f} vs {spec.direction} {spec.level:,.2f} (distance {distance:.1%})"
    if days_left is not None:
        note += f", {days_left:.0f}d left"
    return raw, note


def _tanh(x: float) -> float:
    # Avoid importing math just for one call's overflow behaviour.
    if x > 20:
        return 1.0
    if x < -20:
        return -1.0
    e2 = __import__("math").exp(2 * x)
    return (e2 - 1) / (e2 + 1)


def days_until(close_time: float | None, now: float | None = None) -> float | None:
    if not close_time:
        return None
    now = now or datetime.now(tz=timezone.utc).timestamp()
    return max(0.0, (close_time - now) / 86400.0)


def sports_tokens(question: str) -> frozenset[str]:
    """Tokens useful for matching team/player names in sports questions."""
    return content_tokens(question)
