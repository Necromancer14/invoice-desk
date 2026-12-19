"""Stopwords on the query, corpus balance, vector storage and search, hybrid fusion, the relevance gate, the embedders."""
import json
import sys

import httpx
import pytest

from fake_embedder import DIM, FakeEmbedder, vec
from invoice_desk.guidance import embed
from invoice_desk.guidance.embed import (E5_ID, GEMINI_ID, EmbedderUnavailable, GeminiEmbedder, LocalOnnxEmbedder, NoEmbedder,
                                         build_embedder, embed_mode, embedder_id_for, fingerprint, passage_fingerprint,
                                         passages_to_embed)
from invoice_desk.guidance.ingest import Chunk, rules_chunks
from invoice_desk.guidance.normalize import normalize
from invoice_desk.guidance.retrieve import RetrievalConfig, Retriever, bm25, open_guidance
from invoice_desk.guidance.stopwords import ARABIC, ENGLISH, content_tokens
from invoice_desk.guidance.normalize import tokenize
from invoice_desk.guidance.store import IndexMismatch, SqliteStore, fts_query

CFG = RetrievalConfig(min_bm25=0.05)


def chunk(chunk_id, text, *, lang="en", corpus="pdf", doc="d", page=1, section=""):
    return Chunk(chunk_id=chunk_id, corpus=corpus, doc=doc, title=doc, page=page if corpus == "pdf" else None,
                 page_end=page if corpus == "pdf" else None, section=section, lang=lang, text_raw=text, text_norm=normalize(text),
                 source_sha256="x")


@pytest.fixture
def store():
    """A store that already holds 12 unrelated chunks: BM25's idf is about nothing in a corpus of two."""
    s = SqliteStore(":memory:")
    s.add([chunk(f"filler{i}", f"unrelated filler paragraph number{i} about shipping pallets") for i in range(12)])
    yield s
    s.close()


# ---- stopwords on the query only ------------------------------------------------------------------------------------------------
def test_stopword_lists_cover_both_languages():
    assert {"the", "what", "is", "how", "of"} <= ENGLISH
    assert {normalize(w) for w in ("ما", "هي", "في", "هل", "كيف")} <= ARABIC
    assert content_tokens(tokenize("What is the QR code?")) == ["qr", "code"]
    assert content_tokens(tokenize("ما هي الفاتورة الضريبية؟")) == ["الفاتوره", "الضريبيه"]


def test_stopwords_leave_the_query_but_not_the_index(store):
    store.add([chunk("a", "the invoice is valid")])
    assert fts_query("What is the invoice?", stopwords=True) == '"invoice"'
    assert fts_query("What is the invoice?") == '"what" OR "is" OR "the" OR "invoice"'      # the low-level default keeps them
    assert store.get("a").text_norm == "the invoice is valid"                                # the index text is unchanged
    assert bm25(store, "the is") == []                                                       # nothing but stopwords: nothing to search for
    assert [h.chunk.chunk_id for h in bm25(store, "the is", stopwords=False)] == ["a"]       # the switch turns it back off


def test_stopwords_switch_defaults_on_and_has_an_env_override(monkeypatch):
    assert RetrievalConfig.from_env().stopwords is True
    monkeypatch.setenv("INVOICE_DESK_GUIDANCE_STOPWORDS", "0")
    assert RetrievalConfig.from_env().stopwords is False


def test_a_filler_word_no_longer_decides_the_ranking(store):
    store.add([chunk("filler", "what is what is what is how"), chunk("real", "simplified tax invoice example")])
    on = Retriever(store, config=RetrievalConfig(min_bm25=0.0, stopwords=True)).search("what is a simplified tax invoice")
    assert on.passages[0].chunk.chunk_id == "real" and [p.chunk.chunk_id for p in on.passages] == ["real"]


# ---- corpus balance ------------------------------------------------------------------------------------------------------------------
def test_at_most_one_rules_chunk_when_guidance_passes_the_gate(store):
    store.add([chunk(f"r{i}", "qr code rule setting", corpus="rules", doc="Invoice Desk rules") for i in range(4)])
    store.add([chunk("p1", "the qr code is required on a simplified invoice " * 3), chunk("p2", "qr code format tlv fields and tags")])
    res = Retriever(store, config=CFG).search("qr code")
    corpora = [p.chunk.corpus for p in res.passages]
    assert corpora.count("rules") == 1 and corpora.count("pdf") == 2 and res.answered


def test_rules_chunks_are_not_capped_when_no_guidance_passage_answers(store):
    store.add([chunk(f"r{i}", "qr code rule setting", corpus="rules", doc="Invoice Desk rules") for i in range(4)])
    store.add([chunk("p1", "something about payment terms")])
    res = Retriever(store, config=CFG).search("qr code")
    assert [p.chunk.corpus for p in res.passages] == ["rules"] * 4


# ---- the relevance gate ---------------------------------------------------------------------------------------------------------------
def test_nothing_shared_means_nothing_found(store):
    store.add([chunk("a", "invoice number and issue date")])
    res = Retriever(store, config=CFG).search("How do I cook rice?")
    assert not res.answered and res.passages == []


def test_a_score_threshold_is_part_of_the_gate(store):
    store.add([chunk("a", "invoice number and issue date"), chunk("b", "other text"), chunk("c", "more text")])
    assert Retriever(store, config=RetrievalConfig(min_bm25=0.05)).search("invoice").answered
    res = Retriever(store, config=RetrievalConfig(min_bm25=50.0)).search("invoice")
    assert not res.answered and res.considered and not res.considered[0].passed      # it matched; the score was too low


def test_a_vector_neighbour_with_no_shared_word_cannot_answer_alone(store):
    store.add([chunk("a", "alpha beta gamma delta"), chunk("b", "unrelated words here")])
    emb = FakeEmbedder()
    r = Retriever(store, emb, RetrievalConfig(min_bm25=0.05, min_cosine=0.0))
    res = r.search("epsilon", mode="hybrid")
    assert res.considered and not res.answered                 # vector search returns neighbours; the gate refuses: no word is shared


def test_the_gate_looks_at_content_words_not_stopwords(store):
    store.add([chunk("a", "what is the how of it")])
    assert not Retriever(store, config=CFG).search("what is the how").answered


# ---- vectors in the store ------------------------------------------------------------------------------------------------------------
def test_vectors_are_stored_searched_and_filtered(store):
    store.add([chunk("a", "alpha"), chunk("b", "beta", lang="ar"), chunk("c", "gamma", corpus="rules", doc="r")])
    store.put_vectors([(c.chunk_id, passage_fingerprint(c.text_raw), vec(c.text_raw)) for c in store.iter_chunks()])
    assert [h.chunk.chunk_id for h in store.vectors(vec("alpha"), 3)][0] == "a"
    assert [h.chunk.chunk_id for h in store.vectors(vec("beta"), 3, {"lang": "ar"})] == ["b"]
    assert [h.chunk.chunk_id for h in store.vectors(vec("alpha"), 5, {"corpus": "rules"})] == ["c"]
    assert store.vectors(vec("alpha"), 0) == []
    assert store.vector_info()["a"] == passage_fingerprint("alpha")
    with pytest.raises(IndexMismatch, match="different sizes"):
        store.vectors([1.0, 0.0], 3)


def test_vectors_follow_their_chunks(store):
    store.add([chunk("a", "alpha"), chunk("b", "beta")])
    store.put_vectors([("a", "f", vec("alpha")), ("b", "f", vec("beta"))])
    store.clear(doc="d")
    assert store.vector_info() == {} and store.vectors(vec("alpha")) == []
    store.add([chunk("a", "alpha")])
    store.put_vectors([("a", "f", vec("alpha"))])
    store.add([chunk("a", "alpha changed")])                 # replacing a chunk drops its old vector
    assert store.vector_info() == {}


def test_the_numpy_free_path_gives_the_same_ranking(store, monkeypatch):
    store.add([chunk("a", "alpha"), chunk("b", "beta")])
    store.put_vectors([("a", "f", vec("alpha")), ("b", "f", vec("beta"))])
    with_np = [(h.chunk.chunk_id, round(h.score, 6)) for h in store.vectors(vec("alpha"), 2)]
    monkeypatch.setitem(sys.modules, "numpy", None)           # makes "import numpy" raise ImportError
    store._matrix = None
    assert [(h.chunk.chunk_id, round(h.score, 6)) for h in store.vectors(vec("alpha"), 2)] == with_np


# ---- hybrid -----------------------------------------------------------------------------------------------------------------------------
def test_hybrid_fuses_bm25_and_vectors_and_embeds_missing_vectors_once(store):
    store.add([chunk("a", "simplified invoice reporting within 24 hours"), chunk("b", "credit note issued to the buyer"),
               chunk("c", "xml schema validation rules")])
    emb = FakeEmbedder()
    r = Retriever(store, emb, CFG)
    res = r.search("simplified invoice reporting", mode="hybrid")
    assert res.mode == "hybrid" and res.passages[0].chunk.chunk_id == "a" and res.passages[0].cosine is not None
    assert emb.passage_calls == 15                             # every chunk (12 fillers and 3) lacked a vector: embedded now
    r.search("credit note", mode="hybrid")
    assert emb.passage_calls == 15 and emb.query_calls == 2    # not embedded again


def test_hybrid_falls_back_to_bm25_with_a_note_when_the_embedder_fails(store):
    store.add([chunk("a", "simplified invoice reporting")])
    res = Retriever(store, FakeEmbedder(fail=EmbedderUnavailable("model files missing")), CFG).search("simplified invoice", mode="hybrid")
    assert res.mode == "bm25" and res.answered and "model files missing" in res.note


def test_auto_mode_is_bm25_when_embeddings_are_off_and_hybrid_asked_says_so(store):
    store.add([chunk("a", "simplified invoice")])
    r = Retriever(store, NoEmbedder(), CFG)
    assert r.search("simplified invoice").mode == "bm25" and r.search("simplified invoice").note is None
    assert "embeddings are off" in r.search("simplified invoice", mode="hybrid").note


def test_the_rerank_hook_reorders_candidates_and_is_off_by_default(store):
    store.add([chunk("a", "qr code first"), chunk("b", "qr code second qr")])
    base = Retriever(store, config=CFG).search("qr code")
    assert Retriever(store, config=CFG).rerank is None
    flipped = Retriever(store, config=CFG, rerank=lambda q, hits: list(reversed(hits))).search("qr code")
    assert [p.chunk.chunk_id for p in flipped.passages] == [p.chunk.chunk_id for p in reversed(base.passages)]


# ---- opening an index with vectors ---------------------------------------------------------------------------------------------------
def build_index(path, embedder_id):
    s = SqliteStore(path, embedder=embedder_id)
    s.add([chunk("p1", "the uuid is a unique identifier", doc="guide", page=3)])
    if embedder_id != "none":
        s.put_vectors([("p1", passage_fingerprint("the uuid is a unique identifier"), vec("the uuid is a unique identifier"))])
    s.close()


def test_open_guidance_loads_vectors_built_by_the_same_embedder(tmp_path):
    path = tmp_path / "i.sqlite"
    build_index(path, E5_ID)
    store = open_guidance(path, FakeEmbedder())
    assert set(store.vector_info()) == {"p1"} and store.meta()["embedder"] == E5_ID
    assert store.stats()["by_corpus"] == {"pdf": 1, "rules": len(rules_chunks())}


def test_open_guidance_refuses_vectors_from_another_embedder(tmp_path):
    path = tmp_path / "i.sqlite"
    build_index(path, E5_ID)
    with pytest.raises(IndexMismatch, match="vectors from"):
        open_guidance(path, embedder_id=GEMINI_ID)
    build_index(tmp_path / "j.sqlite", "none")
    with pytest.raises(IndexMismatch, match="rebuild|Rebuild"):
        open_guidance(tmp_path / "j.sqlite", FakeEmbedder())


def test_bm25_only_opens_any_index_and_does_not_load_its_vectors(tmp_path):
    path = tmp_path / "i.sqlite"
    build_index(path, E5_ID)
    store = open_guidance(path)
    assert store.vector_info() == {} and store.get("p1") is not None


# ---- embedders ----------------------------------------------------------------------------------------------------------------------------
def test_embed_mode_comes_from_the_environment(monkeypatch):
    monkeypatch.delenv("INVOICE_DESK_EMBED", raising=False)
    assert embed_mode() == "off"
    for m in ("local", "gemini", "OFF"):
        monkeypatch.setenv("INVOICE_DESK_EMBED", m)
        assert embed_mode() == m.lower()
    monkeypatch.setenv("INVOICE_DESK_EMBED", "turbo")
    with pytest.raises(EmbedderUnavailable, match="must be one of"):
        embed_mode()
    assert embedder_id_for("off") == "none" and embedder_id_for("local") == E5_ID and embedder_id_for("gemini") == GEMINI_ID


def test_no_embedder_refuses_to_embed():
    with pytest.raises(EmbedderUnavailable):
        NoEmbedder().embed_query("x")
    assert isinstance(build_embedder("off"), NoEmbedder) and isinstance(build_embedder("local"), LocalOnnxEmbedder)


def test_the_local_embedder_loads_nothing_until_asked(tmp_path):
    before = {m for m in ("onnxruntime", "sentencepiece") if m in sys.modules}
    e = LocalOnnxEmbedder(tmp_path)
    reason = e.available()                      # looks, does not import
    assert reason and ("not installed" in reason or "not found" in reason)
    assert not e.ready and {m for m in ("onnxruntime", "sentencepiece") if m in sys.modules} == before
    with pytest.raises(EmbedderUnavailable):
        e.embed_query("x")


def test_the_local_embedder_checks_the_model_files_hash(tmp_path):
    pytest.importorskip("onnxruntime")
    pytest.importorskip("sentencepiece")
    for name in embed.E5_FILES:
        (tmp_path / name).write_bytes(b"not the model")
    with pytest.raises(EmbedderUnavailable, match="sha256"):
        LocalOnnxEmbedder(tmp_path).embed_query("x")


def test_the_real_local_model_when_it_is_installed():
    e = LocalOnnxEmbedder()
    if e.available():
        pytest.skip("the rag extra or the model files are not installed here")
    q, same, other = e.embed_query("what is a simplified tax invoice"), e.embed_passages(["a simplified tax invoice is issued to consumers"])[0], \
        e.embed_passages(["how to cook rice"])[0]
    assert len(q) == 384 and sum(x * y for x, y in zip(q, same)) > sum(x * y for x, y in zip(q, other))


KEY = "AIzaFakeKeyForEmbeddingTests0123456789"


def gemini_transport(seen, values=None, status=200):
    def handler(req: httpx.Request):
        seen.append(req)
        body = json.loads(req.content)
        if status != 200:
            return httpx.Response(status, json={"error": {"message": "nope"}})
        vals = values or [3.0] + [0.0] * 767
        if req.url.path.endswith(":batchEmbedContents"):
            return httpx.Response(200, json={"embeddings": [{"values": vals} for _ in body["requests"]]})
        return httpx.Response(200, json={"embedding": {"values": vals}})
    return httpx.MockTransport(handler)


def test_gemini_embedder_sends_the_key_in_a_header_with_task_types_and_normalises():
    seen = []
    g = GeminiEmbedder(KEY, transport=gemini_transport(seen))
    q = g.embed_query("what is a uuid")
    docs = g.embed_passages(["one", "two"])
    assert len(q) == 768 and q[0] == pytest.approx(1.0) and len(docs) == 2
    assert seen[0].headers["x-goog-api-key"] == KEY and KEY not in str(seen[0].url) and KEY not in seen[0].content.decode()
    assert json.loads(seen[0].content)["taskType"] == "RETRIEVAL_QUERY" and json.loads(seen[0].content)["outputDimensionality"] == 768
    assert {r["taskType"] for r in json.loads(seen[1].content)["requests"]} == {"RETRIEVAL_DOCUMENT"}
    assert g.id == GEMINI_ID and KEY not in repr(g.id)


def test_gemini_embedder_errors_never_contain_the_key():
    for status in (401, 403, 429, 500):
        g = GeminiEmbedder(KEY, transport=gemini_transport([], status=status))
        with pytest.raises(EmbedderUnavailable) as err:
            g.embed_query("x")
        assert KEY not in str(err.value) and str(status) in str(err.value)
    with pytest.raises(EmbedderUnavailable, match="expected 768"):
        GeminiEmbedder(KEY, transport=gemini_transport([], values=[1.0, 2.0])).embed_query("x")
    with pytest.raises(EmbedderUnavailable, match="need an API key"):
        GeminiEmbedder("")
    with pytest.raises(EmbedderUnavailable, match="not allowed"):
        GeminiEmbedder(KEY, model="bad/model")


def test_gemini_embedder_batches_fifty_passages_at_a_time():
    seen = []
    GeminiEmbedder(KEY, transport=gemini_transport(seen)).embed_passages([f"t{i}" for i in range(120)])
    assert [len(json.loads(r.content)["requests"]) for r in seen] == [50, 50, 20]


def test_unit_and_fingerprint_helpers():
    assert embed.unit([3.0, 4.0]) == pytest.approx([0.6, 0.8]) and embed.unit([0.0, 0.0]) == [0.0, 0.0]
    assert fingerprint("a") == fingerprint("a") != fingerprint("b") and len(vec("x")) == DIM


# ---- clean text for embeddings: the model never sees the BM25 text -------------------------------------------------------------------
FLIPPED = "اإللكترونية"           # pypdf's output for الإلكترونية: alef, hamza-alef, lam, lam, kaf ...
REPAIRED = "الإلكترونية"


def test_the_embedding_query_is_the_text_as_typed_with_light_cleanup_only():
    from invoice_desk.guidance.normalize import embed_query_text
    typed = "ما هو المعرِّف الفريد للفاتورة الإلكترونيّة؟‏  (UUID) 5"
    got = embed_query_text(typed)
    assert got == "ما هو المعرف الفريد للفاتورة الإلكترونية؟ (UUID) 5"      # bidi mark, diacritics and double space gone
    assert "إ" in got and "ة" in got and "؟" in got and "UUID" in got   # hamza-alef, taa marbuta, punctuation, case kept
    assert embed_query_text("يجــب") == "يجب" and embed_query_text("ﻣﺤﻤﺪ") == "محمد"   # tatweel, presentation forms
    assert embed_query_text("What is the Stamp?") == "What is the Stamp?" and embed_query_text(None) == ""
    assert got != normalize(typed)                                                 # not the BM25 form


def test_the_embedding_passage_repairs_flipped_lam_alef_and_nothing_else():
    from invoice_desk.guidance.normalize import embed_passage_text
    assert embed_passage_text(f"{FLIPPED} و{FLIPPED}") == f"{REPAIRED} و{REPAIRED}"
    assert embed_passage_text("يجــب‏ أن") == "يجب أن"                          # tatweel and bidi mark go
    kept = "إلى الفاتورة لا يجوز\nأُلغيت ٣ ة"                                          # real words, diacritics, digits, taa marbuta, newline
    assert embed_passage_text(kept) == kept
    assert embed_passage_text("") == "" and embed_passage_text(None) == ""


def test_vectors_are_made_from_the_repaired_text_and_notice_when_it_changes():
    assert passage_fingerprint(FLIPPED) == passage_fingerprint(REPAIRED) != fingerprint(FLIPPED)   # old-style fingerprints are stale
    assert passages_to_embed([chunk("a", f"{FLIPPED} يجــب")]) == [f"{REPAIRED} يجب"]


class Recording(FakeEmbedder):
    def __init__(self):
        super().__init__()
        self.queries, self.passages = [], []

    def embed_query(self, text):
        self.queries.append(text)
        return super().embed_query(text)

    def embed_passages(self, texts):
        self.passages.extend(texts)
        return super().embed_passages(texts)


def test_the_retriever_gives_the_embedder_clean_text_not_text_norm():
    s = SqliteStore(":memory:", embedder=E5_ID)
    s.add([chunk("p1", f"{FLIPPED} للفاتورة", lang="ar", page=2)])
    rec = Recording()
    Retriever(s, rec, CFG).search("ما هو المعرِّف الفريد للفاتورة الإلكترونية؟", mode="hybrid")
    assert rec.queries == ["ما هو المعرف الفريد للفاتورة الإلكترونية؟"]
    assert f"{REPAIRED} للفاتورة" in rec.passages and normalize(f"{FLIPPED} للفاتورة") not in rec.passages
    s.close()


def test_the_local_embedder_prefixes_query_and_passage_exactly():
    np = pytest.importorskip("numpy")

    class Sp:
        def __init__(self):
            self.seen = []

        def encode(self, text):
            self.seen.append(text)
            return [5, 6]

    class Session:
        def get_inputs(self):
            return [type("I", (), {"name": "input_ids"}), type("I", (), {"name": "attention_mask"})]

        def run(self, _, feed):
            return [np.ones((feed["input_ids"].shape[0], feed["input_ids"].shape[1], 384), dtype="float32")]

    e = LocalOnnxEmbedder("nowhere")
    e._session, e._sp, e._inputs = Session(), Sp(), ["input_ids", "attention_mask"]
    e.embed_query("what is a uuid")
    e.embed_passages(["a uuid is an identifier", "second"])
    assert e._sp.seen == ["query: what is a uuid", "passage: a uuid is an identifier", "passage: second"]
