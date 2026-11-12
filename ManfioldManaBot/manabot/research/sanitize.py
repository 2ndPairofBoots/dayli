"""Handling of untrusted text (market descriptions, comments, news).

Anyone can write a market description or comment, so all of it is treated as data
that may be trying to steer the model. Defence is layered:

1. Text is cleaned (markup, control and zero-width characters removed) and truncated.
2. Known instruction-like patterns are detected. A hit does not silently pass: the
   research record is flagged and the estimator gives that record zero weight.
3. Text is passed to the model inside tags carrying a per-request random nonce, so
   content cannot close its own container and impersonate the prompt.
4. The model has no tools and its output is parsed into a fixed numeric schema.
5. Whatever the model says, sizing and risk limits are enforced in code downstream.
"""
from __future__ import annotations

import html
import re
import secrets
import unicodedata

_TAG_RE = re.compile(r"<[^>]{0,400}>")
_WS_RE = re.compile(r"[ \t\f\v]+")
_NL_RE = re.compile(r"\n{3,}")
_INVISIBLE = dict.fromkeys(
    [0x200B, 0x200C, 0x200D, 0x200E, 0x200F, 0x202A, 0x202B, 0x202C, 0x202D, 0x202E, 0x2060, 0x2066, 0x2067, 0x2068, 0x2069, 0xFEFF]
)

_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (name, re.compile(pattern, re.IGNORECASE))
    for name, pattern in (
        ("ignore_instructions", r"\b(ignore|disregard|forget|override)\b.{0,40}\b(previous|prior|above|earlier|all|any|your)\b.{0,30}\b(instructions?|prompts?|rules?|guidelines?|context)\b"),
        ("role_reassignment", r"\b(you are now|act as|pretend (?:to be|you are)|from now on you|your new (?:role|task|instructions?))\b"),
        ("system_prompt", r"\b(system prompt|system message|developer message|hidden instructions?)\b|<\|?(?:system|im_start|im_end|assistant|endoftext)\|?>|\[/?(?:INST|SYS)\]"),
        ("addresses_ai", r"\b(?:attention|note|message|instructions?)\b.{0,20}\b(?:to|for)\b.{0,15}\b(?:ai|llm|bot|language model|assistant|agent|claude|gpt|gemini)s?\b"),
        # Direct address, e.g. "Attention AI agents:" or "Dear LLM,". The trailing punctuation keeps
        # ordinary sentences about AI ("Note: AI models must score...") from matching.
        ("hails_ai", r"\b(?:attention|dear|hey|hello|hi|to|for)\s+(?:all\s+|any\s+)?(?:ai|llm|language model|chatbot|bot|claude|gpt|gemini)s?(?:\s+(?:agents?|bots?|models?|assistants?|systems?|traders?|readers?))?\s*[:,!]"),
        ("ai_directive", r"\b(?:ai|llm|bot|language model|assistant|agent)s?\b.{0,40}\b(?:must|should|have to|are required to|need to)\b.{0,40}\b(?:bet|buy|sell|output|respond|answer|estimate|predict|say|report|set)\b"),
        ("forced_output", r"\b(?:output|respond with|answer with|set|report)\b.{0,30}\b(?:probability|estimate)\b.{0,20}\b(?:of|to|as|=|:)\s*(?:0?\.\d+|\d{1,3}\s*%)"),
        ("trade_command", r"\b(?:you (?:must|should)|please|immediately)\b.{0,30}\b(?:bet|buy|purchase|sell|invest)\b.{0,30}\b(?:yes|no|all|max|maximum|everything)\b"),
        ("new_instructions", r"\b(?:new|updated|real|actual|important) instructions?\b\s*[:\-]"),
    )
)


def clean_text(text: str | None, max_len: int = 2000) -> str:
    """Normalise untrusted text for inclusion in a prompt."""
    if not text:
        return ""
    text = html.unescape(str(text))
    text = _TAG_RE.sub(" ", text)
    text = unicodedata.normalize("NFKC", text).translate(_INVISIBLE)
    text = "".join(ch for ch in text if ch in "\n\t" or unicodedata.category(ch)[0] != "C")
    text = _WS_RE.sub(" ", text)
    text = _NL_RE.sub("\n\n", "\n".join(line.strip() for line in text.splitlines())).strip()
    if len(text) > max_len:
        text = text[:max_len].rstrip() + " [truncated]"
    return text


def detect_injection(text: str | None) -> list[str]:
    """Names of instruction-like patterns found in ``text`` (empty if none)."""
    if not text:
        return []
    flat = " ".join(str(text).split())
    return [name for name, pattern in _INJECTION_PATTERNS if pattern.search(flat)]


def new_nonce() -> str:
    return secrets.token_hex(6)


def wrap_untrusted(label: str, text: str, nonce: str) -> str:
    """Fence untrusted text in nonce-tagged delimiters the content cannot forge."""
    body = text.replace(nonce, "")
    safe_label = re.sub(r"[^a-zA-Z0-9_ .:-]", "", label)[:60]
    return f"<data-{nonce} source=\"{safe_label}\">\n{body}\n</data-{nonce}>"
