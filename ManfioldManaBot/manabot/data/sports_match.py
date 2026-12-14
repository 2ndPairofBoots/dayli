"""Helpers for deciding when an external moneyline / win-prob is valid for a Manifold question."""
from __future__ import annotations

import re

from ..discovery.categorize import content_tokens

# ESPN/Odds H2H is "who wins". Manifold often lists spreads/props — those must not use H2H WP.
_SPREAD_OR_PROP = re.compile(
    r"\bby\s+\d+|spread|over/?under|\bo/?u\b|handicap|ATS\b|"
    r"\b\d+\+?\s*(points?|yards?|goals?|runs?|rebounds?|assists?|touchdowns?|strikeouts?)\b|"
    r"\b(exactly|at least|more than|fewer than|less than)\s+\d+",
    re.I,
)
_MONEYLINE_HINT = re.compile(
    r"\b(win|wins|beat|beats|defeat|defeats|victor|champion|moneyline|ML)\b|"
    r"cover the moneyline|\bvs\.?\b|@",
    re.I,
)

# Nickname / city aliases → tokens that count as the same team for matching.
_TEAM_ALIASES: dict[str, frozenset[str]] = {
    "blazers": frozenset({"portland", "trail", "blazers"}),
    "trail": frozenset({"portland", "trail", "blazers"}),
    "sixers": frozenset({"philadelphia", "76ers", "sixers"}),
    "76ers": frozenset({"philadelphia", "76ers", "sixers"}),
    "cavs": frozenset({"cleveland", "cavaliers", "cavs"}),
    "cavaliers": frozenset({"cleveland", "cavaliers", "cavs"}),
    "avs": frozenset({"colorado", "avalanche", "avs"}),
    "caps": frozenset({"washington", "capitals", "caps"}),
    "preds": frozenset({"nashville", "predators", "preds"}),
    "bolts": frozenset({"tampa", "lightning", "bolts"}),
    "hawks": frozenset({"atlanta", "hawks", "chicago", "blackhawks"}),  # ambiguous; city tokens disambiguate
    "jackets": frozenset({"columbus", "blue", "jackets"}),
    "leafs": frozenset({"toronto", "maple", "leafs"}),
    "canes": frozenset({"carolina", "hurricanes", "canes"}),
    "pens": frozenset({"pittsburgh", "penguins", "pens"}),
    "sens": frozenset({"ottawa", "senators", "sens"}),
    "wings": frozenset({"detroit", "red", "wings"}),
    "yotes": frozenset({"utah", "arizona", "coyotes", "yotes"}),
    "knicks": frozenset({"new", "york", "knicks"}),
    "nets": frozenset({"brooklyn", "nets"}),
    "wolves": frozenset({"minnesota", "timberwolves", "wolves"}),
    "timberwolves": frozenset({"minnesota", "timberwolves", "wolves"}),
    "magic": frozenset({"orlando", "magic"}),
    "heat": frozenset({"miami", "heat"}),
    "spurs": frozenset({"san", "antonio", "spurs"}),
    "clips": frozenset({"los", "angeles", "clippers", "clips", "la"}),
    "clippers": frozenset({"los", "angeles", "clippers", "clips", "la"}),
    "lakers": frozenset({"los", "angeles", "lakers", "la"}),
    "dubs": frozenset({"golden", "state", "warriors", "dubs"}),
    "warriors": frozenset({"golden", "state", "warriors", "dubs"}),
    "mavs": frozenset({"dallas", "mavericks", "mavs"}),
    "mavericks": frozenset({"dallas", "mavericks", "mavs"}),
    "pats": frozenset({"new", "england", "patriots", "pats"}),
    "patriots": frozenset({"new", "england", "patriots", "pats"}),
    "niners": frozenset({"san", "francisco", "49ers", "niners"}),
    "49ers": frozenset({"san", "francisco", "49ers", "niners"}),
    "bucs": frozenset({"tampa", "bay", "buccaneers", "bucs"}),
    "buccaneers": frozenset({"tampa", "bay", "buccaneers", "bucs"}),
    "comms": frozenset({"washington", "commanders", "comms"}),
    "commanders": frozenset({"washington", "commanders", "comms"}),
    "jags": frozenset({"jacksonville", "jaguars", "jags"}),
    "jaguars": frozenset({"jacksonville", "jaguars", "jags"}),
    # Soccer / Euro clubs (Manifold vs ESPN naming).
    "psg": frozenset({"paris", "saint", "germain", "psg"}),
    "germain": frozenset({"paris", "saint", "germain", "psg"}),
    "inter": frozenset({"internazionale", "inter", "milan"}),
    "internazionale": frozenset({"internazionale", "inter", "milan"}),
    "barca": frozenset({"barcelona", "barca"}),
    "barcelona": frozenset({"barcelona", "barca"}),
    "atletico": frozenset({"atletico", "atlético", "madrid"}),
    "atlético": frozenset({"atletico", "atlético", "madrid"}),
    "tottenham": frozenset({"tottenham", "spurs", "hotspur"}),
    "spurs": frozenset({"tottenham", "spurs", "hotspur", "san", "antonio"}),
    "man": frozenset({"manchester", "man", "city", "united"}),
    "manchester": frozenset({"manchester", "man", "city", "united"}),
    "bayern": frozenset({"bayern", "munich", "münchen"}),
    "munich": frozenset({"bayern", "munich", "münchen"}),
    "dortmund": frozenset({"borussia", "dortmund", "bvb"}),
    "bvb": frozenset({"borussia", "dortmund", "bvb"}),
    "leverkusen": frozenset({"bayer", "leverkusen"}),
    "wolves": frozenset({"wolverhampton", "wolves", "minnesota", "timberwolves"}),
    "nottingham": frozenset({"nottingham", "forest"}),
    "brighton": frozenset({"brighton", "hove", "albion"}),
    "newcastle": frozenset({"newcastle", "united"}),
    "west": frozenset({"west", "ham", "united"}),
}


def is_moneyline_compatible(question: str) -> bool:
    """True if a binary H2H / win-probability signal can fairly price this question."""
    q = (question or "").strip()
    if not q:
        return False
    if _SPREAD_OR_PROP.search(q):
        return False
    return bool(_MONEYLINE_HINT.search(q))


def expand_team_tokens(name: str) -> frozenset[str]:
    """Tokens for a team name, plus nickname aliases."""
    base = set(content_tokens(name))
    expanded = set(base)
    for tok in list(base):
        alias = _TEAM_ALIASES.get(tok)
        if alias:
            expanded |= set(alias)
    # Also map last word nicknames ("Trail Blazers" → blazers).
    parts = (name or "").lower().split()
    if parts:
        alias = _TEAM_ALIASES.get(parts[-1].strip(".,"))
        if alias:
            expanded |= set(alias)
    return frozenset(expanded)
