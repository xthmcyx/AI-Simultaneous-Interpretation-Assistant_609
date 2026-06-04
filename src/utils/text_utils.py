"""Text processing utilities."""

import re


# Sentence-ending punctuation in English and Chinese
EN_SENTENCE_ENDS = {".", "!", "?"}
ZH_SENTENCE_ENDS = {"。", "！", "？", "…"}
SENTENCE_ENDS = EN_SENTENCE_ENDS | ZH_SENTENCE_ENDS

# Punctuation that suggests a pause but not necessarily sentence end
PAUSE_MARKS = {",", "，", ";", "；", ":", "：", "—", "-"}


def is_sentence_end(text: str) -> bool:
    """Check if text ends with sentence-ending punctuation."""
    if not text:
        return False
    return text.strip()[-1] in SENTENCE_ENDS


def is_clause_end(text: str) -> bool:
    """Check if text ends with a pause marker."""
    if not text:
        return False
    return text.strip()[-1] in PAUSE_MARKS


def count_chinese_chars(text: str) -> int:
    """Count the number of Chinese characters in text."""
    return sum(1 for c in text if "一" <= c <= "鿿")


def count_english_words(text: str) -> int:
    """Count English words in text."""
    return len(re.findall(r"[a-zA-Z]+", text))


def sanitize_for_tts(text: str) -> str:
    """Clean text for TTS output (remove markdown, normalize whitespace)."""
    # Remove markdown formatting
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    text = re.sub(r"\*(.+?)\*", r"\1", text)
    text = re.sub(r"`(.+?)`", r"\1", text)
    # Remove URLs
    text = re.sub(r"https?://\S+", "", text)
    # Normalize whitespace
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def estimate_reading_time(text: str, chars_per_second: float = 4.0) -> float:
    """Estimate reading time in seconds for Chinese text.

    Chinese reading speed: ~4 chars/second for comfortable subtitle reading.
    """
    chinese_chars = count_chinese_chars(text)
    english_words = count_english_words(text)
    # Approximate: English words take ~2 chars worth of time each
    effective_chars = chinese_chars + english_words * 2
    return effective_chars / chars_per_second


def split_long_text(text: str, max_chars: int = 40) -> list[str]:
    """Split long text into subtitle-friendly chunks."""
    if len(text) <= max_chars:
        return [text]

    chunks = []
    current = ""
    for char in text:
        current += char
        if len(current) >= max_chars and char in SENTENCE_ENDS | PAUSE_MARKS | {" "}:
            chunks.append(current.strip())
            current = ""
    if current.strip():
        chunks.append(current.strip())
    return chunks if chunks else [text]
