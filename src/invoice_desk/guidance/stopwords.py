"""Stopwords for English and Arabic, used on the QUERY side only (the BM25 query and the relevance gate). The index is built
from the full text and never changes with these lists.

The Arabic words are written in plain form and run through normalize(), so they match the normalised tokens of a query
(alef variants, taa marbuta and the lam-alef order are already folded there).
"""
from __future__ import annotations

from .normalize import normalize

_ENGLISH = """
a an the and or but if then else of to in on at by for from with without into onto about as is are was were be been being am
do does did done have has had having can could may might shall should will would must it its this that these those there
here what which who whom whose when where why how whether than so such very also just only any some each every both
i me my we us our you your he him his she her they them their one ones etc per via
"""
_ARABIC = """
في من على الى إلى عن هذا هذه ذلك تلك هذان هاتان اولئك أولئك التي الذي الذين اللذان اللتان اللواتي
ما ماذا هل كيف متى اين أين لماذا لما من هو هي هم هن انت أنت انا أنا نحن
ان أن إن او أو و ثم قد كان كانت يكون تكون يكن لا لم لن ليس ليست مع بين عند عندما كل بعض اي أي ايه
ايضا أيضا كما حيث اذا إذا اذ إذ بعد قبل خلال حتى ضد دون غير فقط او اما أما لكن لكنه بل به بها بهم له لها لهم منه منها
عنه عنها فيه فيها فيهم الى تم يتم يمكن
"""

ENGLISH = frozenset(_ENGLISH.split())
ARABIC = frozenset(normalize(w) for w in _ARABIC.split() if normalize(w))
STOPWORDS = ENGLISH | ARABIC


def content_tokens(tokens: list[str]) -> list[str]:
    """The tokens that are not stopwords. Tokens are already normalised."""
    return [t for t in tokens if t not in STOPWORDS and (len(t) > 1 or t.isdigit())]
