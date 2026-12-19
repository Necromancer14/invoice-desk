"""Text normalisation for search, applied identically to indexed text and to queries.

The raw text is always kept separately for quoting; what comes out of normalize() is only for matching.

Steps, in order:
  1. Unicode NFKC (folds Arabic presentation forms and ligatures back to base letters).
  2. Drop bidi and invisible marks, tatweel, Arabic diacritics and small Quranic marks.
  3. Arabic-Indic and Persian digits to ASCII; Arabic comma and decimal separators to ASCII.
  4. Alef variants to bare alef, alef maqsura and Persian yeh to yeh, Persian kaf to kaf, taa marbuta to heh
     (switch: taa_marbuta). Hamza on waw and yeh is left alone.
  5. Lam-alef order: the ligature lam + alef is often extracted as alef + lam, so both orders are written as
     alef + lam. This merges the word "no" with the article "al" in the index; the effect on ranking is small and
     it makes flipped text from PDFs match the query.
  6. Latin letters: accents removed, lower case.
  7. Anything that is not a letter or digit becomes a space; runs of spaces collapse.
Optional (off by default): strip the common prefixes al, wal, bil, fal, kal, lil from Arabic tokens.
"""
from __future__ import annotations

import re
import unicodedata

from ..textnorm import normalize as _digits_and_marks

# tatweel (0640), Arabic diacritics (064B to 065F, 0670), small high and low marks (06D6 to 06ED)
_ARABIC_MARKS = dict.fromkeys([0x0640, *range(0x064B, 0x0660), 0x0670, *range(0x06D6, 0x06EE)], None)
_LETTER_MAP = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ی": "ي", "ک": "ك"})
_NON_ARABIC = re.compile(r"[^؀-ۿ]+")
_SEPARATORS = re.compile(r"[\W_]+")
_PREFIXES = ("وال", "بال", "فال", "كال", "ال")
NORMALIZER_VERSION = "1"   # stamped into an index; change it whenever normalize() would give different text for the same input
_ARABIC_LETTER = re.compile(r"[ء-يٮ-ۓۺ-ۿ]")
_LATIN_LETTER = re.compile(r"[A-Za-zÀ-ɏ]")


def _fold_latin(match: re.Match) -> str:
    decomposed = unicodedata.normalize("NFKD", match.group())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def normalize(text: str, *, taa_marbuta: bool = True, strip_prefixes: bool = False) -> str:
    """The searchable form of a text. See the module docstring for the steps."""
    if not text:
        return ""
    text = unicodedata.normalize("NFKC", text)
    text = _digits_and_marks(text).translate(_ARABIC_MARKS)
    text = text.translate(_LETTER_MAP)
    if taa_marbuta:
        text = text.replace("ة", "ه")
    text = text.replace("لا", "ال")
    if not text.isascii():
        text = _NON_ARABIC.sub(_fold_latin, text)
    text = _SEPARATORS.sub(" ", text.casefold()).strip()
    if strip_prefixes:
        text = " ".join(_strip_prefix(t) for t in text.split())
    return text


def _strip_prefix(token: str) -> str:
    for p in _PREFIXES:
        if token.startswith(p) and len(token) - len(p) >= 2:
            return token[len(p):]
    if token.startswith("لل") and len(token) - 2 >= 2:  # lil: for the
        return token[2:]
    return token


def tokenize(text: str, **options) -> list[str]:
    """Normalised words."""
    return normalize(text, **options).split()


def clean_raw(text: str) -> str:
    """What is shown when a passage is quoted: compatibility forms folded (NFKC, so Arabic presentation forms become plain
    letters), tatweel and invisible marks removed, spaces collapsed, line breaks kept."""
    text = unicodedata.normalize("NFKC", text or "").replace("ـ", "").replace("ی", "ي").replace("ک", "ك")  # Persian yeh and kaf, from PDF forms
    text = re.sub(r"[‎‏‪-‮⁦-⁩﻿]", "", text)
    lines = (re.sub(r"[ \t ]+", " ", line).strip() for line in text.splitlines())
    return "\n".join(line for line in lines if line)


_BIDI = re.compile(r"[‎‏‪-‮⁦-⁩﻿]")
_FLIPPED_LAM_ALEF = re.compile("ا([أإآ])ل")   # pypdf writes the ligature lam + hamza-alef as hamza-alef + lam: الإل comes out as اإلل


def embed_query_text(text: str) -> str:
    """The query as the embedding model should see it: the text as typed, with only light cleanup (NFKC, bidi marks, tatweel,
    diacritics, spaces). None of the BM25-only steps of normalize() (alef and yeh folding, ة to ه, the lam-alef swap, digits,
    dropping punctuation) are applied, because the model reads real words."""
    text = unicodedata.normalize("NFKC", text or "")
    text = _BIDI.sub("", text).translate(_ARABIC_MARKS)
    return " ".join(text.split())


def embed_passage_text(text: str) -> str:
    """A copy of a passage for the embedding model: NFKC, bidi marks and tatweel removed, flipped lam-alef from pypdf undone,
    everything else kept (diacritics, punctuation, line breaks). Only the clearly flipped pattern is repaired: a bare لا / ال
    cannot be told apart from the real word, so it is left alone. The stored raw text is never changed."""
    text = unicodedata.normalize("NFKC", text or "").replace("ـ", "")
    text = _BIDI.sub("", text)
    return _FLIPPED_LAM_ALEF.sub("ال\\1", text)


def detect_lang(text: str) -> str:
    """'ar' when most letters are Arabic, otherwise 'en'."""
    ar = len(_ARABIC_LETTER.findall(text or ""))
    latin = len(_LATIN_LETTER.findall(text or ""))
    return "ar" if ar > latin else "en"
