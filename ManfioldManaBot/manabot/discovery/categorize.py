"""Deterministic market categorisation and text utilities.

No LLM is involved: categorisation runs on every discovered market, so it has to be
free, instant, and reproducible (the backtester uses exactly the same function).
Topic slugs, when present, outrank question keywords.
"""
from __future__ import annotations

import re
from functools import lru_cache

CATEGORIES = (
    "ai",
    "technology",
    "social_media",
    "internet_culture",
    "celebrity",
    "entertainment",
    "politics",
    "world_events",
    "science",
    "finance",
    "crypto",
    "sports",
    "personal",
    "meta",
    "other",
)

# Categories the system gives research priority to (see PART 3 of the brief).
PRIORITY_CATEGORIES = frozenset(
    {"ai", "technology", "social_media", "internet_culture", "celebrity", "politics", "world_events", "science"}
)

_SLUG_HINTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("ai", ("ai", "artificial-intelligence", "openai", "anthropic", "llm", "gpt", "chatgpt", "agi", "ai-safety", "ai-alignment", "machine-learning", "deepmind", "claude", "gemini", "xai")),
    ("crypto", ("crypto", "bitcoin", "ethereum", "cryptocurrency", "defi", "solana")),
    ("finance", ("stocks", "finance", "economics", "economy", "wall-street", "investing", "fed", "inflation", "sp-500", "tsla", "markets")),
    ("sports", ("sports", "nfl", "nba", "soccer", "football", "mlb", "nhl", "tennis", "f1", "formula-1", "olympics", "chess", "ufc", "mma", "cricket", "golf", "esports", "baseball", "basketball")),
    ("politics", ("politics", "us-politics", "elections", "election", "trump", "congress", "democrats", "republicans", "uk-politics", "supreme-court", "geopolitics", "2028-election", "midterms")),
    ("world_events", ("world", "war", "ukraine", "russia", "israel", "china", "iran", "middle-east", "international", "europe", "news", "current-events", "disasters")),
    ("science", ("science", "space", "spacex", "nasa", "physics", "biology", "medicine", "health", "climate", "math", "mathematics", "astronomy", "biotech", "covid", "longevity", "energy")),
    ("technology", ("technology", "tech", "apple", "google", "microsoft", "tesla", "startups", "software", "programming", "hardware", "nvidia", "semiconductors", "robotics", "meta", "amazon", "big-tech")),
    ("social_media", ("twitter", "x", "tiktok", "youtube", "social-media", "instagram", "reddit", "twitch", "streaming", "bluesky")),
    ("internet_culture", ("memes", "internet", "internet-culture", "viral", "influencers", "streamers", "mrbeast")),
    ("celebrity", ("celebrities", "celebrity", "elon-musk", "taylor-swift", "kanye", "royal-family", "gossip")),
    ("entertainment", ("movies", "music", "tv", "television", "film", "gaming", "video-games", "anime", "books", "oscars", "grammys", "entertainment", "culture", "box-office", "netflix")),
    ("meta", ("manifold", "manifold-markets", "meta-markets", "prediction-markets", "metaculus", "polymarket", "kalshi")),
    ("personal", ("personal", "personal-goals", "nonpredictive", "fun", "dating", "school")),
)

_KEYWORDS: tuple[tuple[str, str], ...] = (
    ("personal", r"\b(will i|am i|do i|should i|my (?:wife|husband|girlfriend|boyfriend|mom|dad|friend|boss|cat|dog|exam|thesis|grade|gpa)|will my|i will)\b"),
    ("meta", r"\b(manifold|mana\b|this market|metaculus|polymarket|kalshi|prediction market)"),
    ("ai", r"\b(a\.?i\.?|agi|asi|llms?|gpt[- ]?\d*|chatgpt|openai|anthropic|claude|gemini|deepmind|mistral|llama|grok|xai|sora|midjourney|stable diffusion|language model|neural net|machine learning|superintelligence|alignment|frontier model|ai (?:lab|safety|model|agent)s?|benchmark|swe-bench|arc-agi|sam altman|dario amodei|demis hassabis|copilot|cursor|deepseek|hugging ?face)\b"),
    ("crypto", r"\b(bitcoin|btc|ethereum|eth|crypto|solana|dogecoin|doge|stablecoin|memecoin|binance|coinbase|nft|altcoin|xrp)\b"),
    ("sports", r"\b(nfl|nba|mlb|nhl|ufc|fifa|uefa|premier league|champions league|world cup|super bowl|playoffs?|grand prix|formula 1|f1|wimbledon|olympics?|world series|stanley cup|ballon d'or|tournament|vs\.?|defeat|beat the|win the (?:game|match|series|title|championship)|quarterback|touchdown|chess|esports|league of legends|dota|counter-strike|ncaa|march madness)\b"),
    ("finance", r"\b(s&p|s&p ?500|nasdaq|dow jones|stock|shares|market cap|ipo|earnings|fed(?:eral reserve)?|interest rates?|inflation|cpi|gdp|recession|treasury|bond yields?|oil price|gold price|unemployment|tariffs?|\$[a-z]{2,5}\b|nyse|close (?:above|below))"),
    ("politics", r"\b(election|elected|president|presidential|senate|senator|congress|house of representatives|governor|parliament|prime minister|democrat|republican|gop|trump|biden|harris|vance|newsom|desantis|supreme court|scotus|impeach|veto|legislation|bill pass|executive order|cabinet|nominee|primary|midterms?|referendum|poll(?:s|ing)?|approval rating|labour|tories|mayor|shutdown|filibuster)\b"),
    ("world_events", r"\b(war|ceasefire|invasion|invade|military|troops|strike on|missile|nuclear|sanctions?|treaty|nato|united nations|\bun\b|ukraine|russia|putin|zelensky|israel|gaza|hamas|iran|china|taiwan|xi jinping|north korea|coup|earthquake|hurricane|pandemic|outbreak|terror|hostage|refugee|summit|g7|g20|brics)\b"),
    ("science", r"\b(nasa|spacex|starship|rocket|launch|orbit|mars|moon|artemis|telescope|jwst|fusion|quantum|crispr|vaccine|clinical trial|fda|cancer|alzheimer|superconductor|climate|temperature record|nobel|physics|theorem|conjecture|proof|arxiv|peer[- ]review|study|asteroid|exoplanet|genome|longevity)\b"),
    ("technology", r"\b(apple|iphone|google|alphabet|microsoft|windows|amazon|aws|meta|facebook|tesla|nvidia|amd|intel|tsmc|samsung|chip|semiconductor|startup|unicorn|acquisition|acquire|merger|software|app store|android|ios|robotaxi|waymo|self-driving|humanoid|robot|vr|ar headset|vision pro|neuralink|starlink|data ?center|cloud|open[- ]source|github|browser|launch(?:es|ed)? (?:a|the|its))\b"),
    ("social_media", r"\b(twitter|tweet|x\.com|tiktok|youtube|youtuber|instagram|reddit|subreddit|twitch|bluesky|threads|snapchat|discord|followers|subscribers|views|likes|retweets|go viral|trending|hashtag|podcast)\b"),
    ("internet_culture", r"\b(meme|viral|mrbeast|streamer|influencer|drama|cancelled|ratio|copypasta|lesswrong|acx|astral codex|slate star|effective altruism|\bea\b|rationalist|hacker news|substack|blog post|kick stream)\b"),
    ("celebrity", r"\b(taylor swift|kanye|ye\b|kardashian|drake|beyonc[eé]|rihanna|elon musk|musk|bezos|zuckerberg|celebrity|divorce|engaged|pregnan|married|wedding|dating|break ?up|prince|princess|king charles|royal|arrested|sentenced|lawsuit|sued?|diddy|bieber|kelce|oprah|rogan)\b"),
    ("entertainment", r"\b(movie|film|box office|oscar|academy award|emmy|grammy|golden globe|album|song|billboard|spotify|netflix|disney|marvel|star wars|hbo|season \d|episode|series finale|anime|manga|video game|gta|nintendo|playstation|xbox|steam|game awards?|rotten tomatoes|imdb|trailer|concert|tour|eurovision|book|novel|bestseller)\b"),
)

_COMPILED = tuple((cat, re.compile(pattern, re.IGNORECASE)) for cat, pattern in _KEYWORDS)
_SLUG_INDEX = {slug: cat for cat, slugs in _SLUG_HINTS for slug in slugs}

_STOPWORDS = frozenset(
    """a an the of in on at to for by from with and or not no yes will be is are was were been being this that these
    those it its as if than then before after during until by end year month week day any at least most more less
    above below over under between into out up down do does did have has had can could would should may might must
    there their they he she his her him who whom whose which what when where why how new first next last one two
    three ever happen happens announced announce officially official per about during within prior later least 2024
    2025 2026 2027 2028 2029 2030 january february march april may june july august september october november
    december jan feb mar apr jun jul aug sep sept oct nov dec q1 q2 q3 q4 eoy market resolve resolves""".split()
)

_TOKEN = re.compile(r"[a-z0-9][a-z0-9'&.+-]*")
DEADLINE_RE = re.compile(
    r"\b(by|before|until|prior to|no later than|by the end of|by end of|within|this (?:year|month|week)|in 20\d\d|during 20\d\d|eoy)\b",
    re.IGNORECASE,
)


def categorize(question: str, group_slugs: list[str] | tuple[str, ...] = (), description: str = "") -> str:
    """Map a market to one category. Topic slugs first, then question keywords."""
    for slug in group_slugs or ():
        cat = _SLUG_INDEX.get(str(slug).lower())
        if cat:
            return cat
    text = question or ""
    for cat, pattern in _COMPILED:
        if pattern.search(text):
            return cat
    if description:
        head = description[:400]
        for cat, pattern in _COMPILED:
            if cat != "personal" and pattern.search(head):
                return cat
    return "other"


@lru_cache(maxsize=20000)
def content_tokens(question: str) -> frozenset[str]:
    """Distinctive lower-case tokens of a question, for similarity and clustering."""
    tokens = set()
    for tok in _TOKEN.findall((question or "").lower()):
        tok = tok.strip(".'-+")
        if len(tok) >= 2 and tok not in _STOPWORDS and not tok.isdigit():
            tokens.add(tok)
    return frozenset(tokens)


def is_deadline_question(question: str) -> bool:
    """True for "will X happen by <date>" style questions."""
    return bool(DEADLINE_RE.search(question or ""))
