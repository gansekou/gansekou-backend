"""Text formatting helpers for social networks that expect plain text."""

import re


def clean_social_copy(value: str) -> str:
    """Remove common Markdown decoration without changing publication facts."""
    text = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    text = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r"\1 — \2", text)
    text = re.sub(r"(?m)^\s{0,3}#{1,6}\s+", "", text)
    text = re.sub(r"(?m)^\s*>\s?", "", text)
    text = re.sub(r"(?m)^\s*[-+]\s+", "• ", text)
    text = re.sub(r"(?m)^\s*\d+[.)]\s+", "• ", text)
    text = text.replace("**", "").replace("__", "")
    text = re.sub(r"(?<!\*)\*(?!\s)([^*\n]+?)(?<!\s)\*(?!\*)", r"\1", text)
    text = re.sub(r"(?<!_)_([^_\n]+?)_(?!_)", r"\1", text)
    text = text.replace(chr(96), "")
    text = re.sub(r"(?m)^\s*(?:-{3,}|_{3,})\s*$", "", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()
