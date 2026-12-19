"""A deterministic stand-in for an embedder: a hashed bag of words, unit length. No model, no extra, no network."""
import hashlib

from invoice_desk.guidance.embed import E5_ID, Embedder, unit
from invoice_desk.guidance.normalize import tokenize

DIM = 64


def vec(text: str) -> list[float]:
    v = [0.0] * DIM
    for t in tokenize(text):
        v[int(hashlib.md5(t.encode()).hexdigest(), 16) % DIM] += 1.0
    return unit(v)


class FakeEmbedder(Embedder):
    """id defaults to the local model's id so an index built with it opens as a "local" index."""
    dim = DIM

    def __init__(self, id: str = E5_ID, fail: Exception | None = None):
        self.id, self.fail, self.passage_calls, self.query_calls = id, fail, 0, 0

    def embed_query(self, text):
        self.query_calls += 1
        if self.fail:
            raise self.fail
        return vec(text)

    def embed_passages(self, texts):
        self.passage_calls += len(texts)
        if self.fail:
            raise self.fail
        return [vec(t) for t in texts]
