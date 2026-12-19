"""Guidance store and BM25 retrieval: rank fusion, FTS5 search in both languages, the rules corpus in memory, index stamps."""
import importlib.util
import shutil
import sqlite3
from pathlib import Path

import pytest

from invoice_desk.guidance.ingest import CHUNKER_VERSION, RULES_DOC, Chunk, rules_chunks
from invoice_desk.guidance.normalize import normalize
from invoice_desk.guidance.retrieve import bm25, fuse, open_guidance, rrf
from invoice_desk.guidance.store import MAX_QUERY_TOKENS, GuidanceStore, Hit, IndexMismatch, SqliteStore, fts5_available, fts_query
from invoice_desk.rules import RULE_TYPES

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "guidance_sample.pdf"

# ---- rank fusion: hand-made rankings, no database --------------------------------------------------------------------


def test_rrf_scores_follow_the_formula():
    out = dict(rrf([["a", "b", "c"]]))
    assert out == pytest.approx({"a": 1 / 61, "b": 1 / 62, "c": 1 / 63})
    assert [i for i, _ in rrf([["a", "b", "c"]])] == ["a", "b", "c"]


def test_rrf_rewards_agreement_between_rankings():
    result = rrf([["a", "b", "c"], ["c", "a", "d"]])
    scores = dict(result)
    assert scores["a"] == pytest.approx(1 / 61 + 1 / 62) and scores["c"] == pytest.approx(1 / 63 + 1 / 61)
    assert scores["b"] == pytest.approx(1 / 62) and scores["d"] == pytest.approx(1 / 63)
    assert [i for i, _ in result] == ["a", "c", "b", "d"]


def test_an_id_in_both_lists_beats_an_id_that_tops_only_one():
    assert rrf([["x", "a"], ["y", "a"]])[0][0] == "a"


def test_rrf_ties_are_broken_by_best_rank_then_first_seen():
    result = rrf([["a", "b"], ["b", "a"]])
    assert result[0][0] == "a" and result[0][1] == pytest.approx(result[1][1])  # a tie: the first seen is first
    assert rrf([["a", "b"], ["c", "d"]]) == rrf([["a", "b"], ["c", "d"]])        # deterministic


def test_rrf_counts_a_repeated_id_once_per_ranking():
    assert dict(rrf([["a", "a", "b"]])) == pytest.approx({"a": 1 / 61, "b": 1 / 63})


def test_rrf_limit_k_and_empty_inputs():
    assert len(rrf([["a", "b", "c", "d"]], limit=2)) == 2
    assert rrf([]) == [] and rrf([[], []]) == []
    assert rrf([["a"]], k=1)[0][1] == pytest.approx(1 / 2)
    assert rrf([["a", "b"]], k=0)[0][1] == pytest.approx(1.0)


def chunk(chunk_id, text, *, lang="en", corpus="pdf", doc="d", page=1, section=""):
    return Chunk(chunk_id=chunk_id, corpus=corpus, doc=doc, title=doc, page=page, page_end=page, section=section, lang=lang,
                 text_raw=text, text_norm=normalize(text), source_sha256="x")


def test_fuse_merges_hit_lists_and_renumbers():
    a, b, c = chunk("a", "one"), chunk("b", "two"), chunk("c", "three")
    first = [Hit(a, 3.0, 1), Hit(b, 2.0, 2)]
    second = [Hit(c, 0.9, 1), Hit(b, 0.8, 2)]
    fused = fuse([first, second])
    assert [h.chunk.chunk_id for h in fused] == ["b", "a", "c"] and [h.rank for h in fused] == [1, 2, 3]
    assert fused[0].score == pytest.approx(1 / 62 + 1 / 62)
    assert len(fuse([first, second], limit=2)) == 2


# ---- the store ------------------------------------------------------------------------------------------------------------
if not fts5_available():  # pragma: no cover
    pytest.skip("SQLite FTS5 is not available in this Python: guidance search cannot run here", allow_module_level=True)


def test_fts5_is_available():
    assert fts5_available()


@pytest.fixture
def store():
    s = SqliteStore()
    yield s
    s.close()


def test_add_get_stats_and_replace(store):
    store.add([chunk("a", "The seller must keep invoices", doc="d1"), chunk("b", "يجب الاحتفاظ بالفواتير", lang="ar", doc="d2")])
    assert store.get("a").text_raw == "The seller must keep invoices" and store.get("zzz") is None
    assert store.stats() == {"chunks": 2, "by_corpus": {"pdf": 2}, "by_doc": {"d1": 1, "d2": 1}, "by_lang": {"ar": 1, "en": 1}}
    store.add([chunk("a", "Completely new text about penalties", doc="d1")])
    assert store.stats()["chunks"] == 2 and store.get("a").text_raw.startswith("Completely")
    assert bm25(store, "seller") == [] and bm25(store, "penalties")[0].chunk.chunk_id == "a"   # the old text is gone from the index


def test_clear_by_corpus_and_doc(store):
    store.add([chunk("a", "alpha text", doc="d1"), chunk("b", "beta text", doc="d2"), chunk("r", "gamma text", corpus="rules", doc="rules")])
    store.clear(doc="d1")
    assert {c.chunk_id for c in store.iter_chunks()} == {"b", "r"} and bm25(store, "alpha") == []
    store.clear(corpus="pdf")
    assert {c.chunk_id for c in store.iter_chunks()} == {"r"} and bm25(store, "beta") == []
    store.clear()
    assert store.stats()["chunks"] == 0 and bm25(store, "gamma") == []


def test_bm25_ranks_the_better_match_first_and_scores_descend(store):
    store.add([chunk("one", "invoice invoice invoice retention records"), chunk("two", "payment terms and delivery"),
               chunk("three", "retention of invoice records for six years")])
    hits = bm25(store, "invoice retention records", k=5)
    assert [h.chunk.chunk_id for h in hits][:2] == ["one", "three"] and "two" not in [h.chunk.chunk_id for h in hits]
    assert [h.rank for h in hits] == [1, 2] and hits[0].score >= hits[1].score > 0
    assert len(bm25(store, "invoice", k=1)) == 1


def test_a_rare_word_outweighs_a_common_one(store):
    store.add([chunk("a", "invoice invoice invoice invoice rules"), chunk("b", "invoice quokka"), chunk("c", "invoice rules"), chunk("d", "invoice")])
    assert bm25(store, "invoice quokka")[0].chunk.chunk_id == "b"


def test_arabic_query_matches_across_diacritics_and_alef_variants(store):
    store.add([chunk("a", "يجب أن تتضمن الفاتورة الإلكترونية اسم البائع", lang="ar"), chunk("b", "أحكام عامة حول الاستيراد", lang="ar"),
               chunk("c", "The electronic invoice must name the seller")])
    for query in ("الفاتورة الالكترونية", "الفَاتُورَة الإِلِكْتْرُونِيَّة", "اإللكترونية", "الفاتورة الإلكترونية للبائع"):
        assert bm25(store, query)[0].chunk.chunk_id == "a", query
    assert bm25(store, "احكام")[0].chunk.chunk_id == "b"        # alef with hamza vs bare alef


def test_taa_marbuta_and_lam_alef_forms_match(store):
    store.add([chunk("a", "الفاتورة المبسطة", lang="ar"), chunk("b", "لا يجوز إصدار الفاتورة", lang="ar")])
    assert bm25(store, "الفاتوره")[0].chunk.chunk_id == "a"      # taa marbuta as heh
    assert bm25(store, "ال يجوز")[0].chunk.chunk_id == "b"       # lam-alef written the other way round


def test_filters_by_corpus_lang_and_doc(store):
    store.add([chunk("a", "invoice records", doc="d1"), chunk("b", "invoice records", doc="d2", lang="ar"),
               chunk("r", "invoice records", doc="rules", corpus="rules")])
    assert {h.chunk.chunk_id for h in bm25(store, "invoice")} == {"a", "b", "r"}
    assert {h.chunk.chunk_id for h in bm25(store, "invoice", corpus="rules")} == {"r"}
    assert {h.chunk.chunk_id for h in bm25(store, "invoice", lang="ar")} == {"b"}
    assert {h.chunk.chunk_id for h in bm25(store, "invoice", doc="d1")} == {"a"}
    assert {h.chunk.chunk_id for h in bm25(store, "invoice", corpus="pdf", lang="en")} == {"a"}
    assert bm25(store, "invoice", lang=None)  # None means no filter
    with pytest.raises(ValueError):
        store.bm25("invoice", 5, {"page": 3})


@pytest.mark.parametrize("query", ["", "   ", "?!.,", "AND", "OR NOT NEAR", 'say "hello" now', "a* b^ c:", "x" * 5000, "'; drop table chunks; --",
                                   "(((", "‏‎", "title:foo", "-bar +baz"])
def test_odd_queries_never_raise(store, query):
    store.add([chunk("a", "say hello now and drop the table")])
    assert isinstance(bm25(store, query), list)
    assert store.stats()["chunks"] == 1


def test_operator_words_are_plain_words(store):
    store.add([chunk("a", "this and that"), chunk("b", "something else")])
    assert fts_query("this AND NOT that") == '"this" OR "and" OR "not" OR "that"'
    assert [h.chunk.chunk_id for h in bm25(store, "AND", stopwords=False)] == ["a"]
    assert fts_query("") is None and fts_query("?!") is None


def test_query_words_are_capped_and_deduplicated():
    q = fts_query(" ".join(f"w{i}" for i in range(200)) + " w1 w1")
    assert q.count(" OR ") == MAX_QUERY_TOKENS - 1
    assert fts_query("a a A a") == '"a"'


def test_results_are_deterministic_for_ties(store):
    store.add([chunk(str(i), "same text here") for i in range(5)])
    assert [h.chunk.chunk_id for h in bm25(store, "same text")] == ["0", "1", "2", "3", "4"]


# ---- the rules corpus, in memory --------------------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def rules_store():
    s = open_guidance(None)
    yield s
    s.close()


def test_open_guidance_without_an_index_holds_only_the_rules_corpus(rules_store):
    stats = rules_store.stats()
    assert stats["chunks"] == 2 * len(RULE_TYPES) and stats["by_corpus"] == {"rules": 2 * len(RULE_TYPES)}
    assert stats["by_doc"] == {RULES_DOC: 2 * len(RULE_TYPES)} and stats["by_lang"] == {"ar": len(RULE_TYPES), "en": len(RULE_TYPES)}
    assert rules_store.meta()["embedder"] == "none"


@pytest.mark.parametrize("query,expected", [
    ("What does the VAT rate check do?", "rules:vat_rate:en"),
    ("VAT number format 15 digits", "rules:vat_number:en"),
    ("duplicate invoice received twice", "rules:duplicate:en"),
    ("purchase order amount tolerance", "rules:po_amount:en"),
    ("IBAN matches the vendor master high risk", "rules:vendor_iban:en"),
    ("custom expression condition", "rules:expression:en"),
    ("ما نسبة ضريبة القيمة المضافة المطلوبة", "rules:vat_rate:ar"),
    ("الفاتورة المكررة", "rules:duplicate:ar"),
    ("التحقق من تطابق الآيبان مع المورد", "rules:vendor_iban:ar"),
    ("تعبير مخصص", "rules:expression:ar"),
])
def test_questions_find_the_right_rule_chunk(rules_store, query, expected):
    hits = bm25(rules_store, query, k=3)
    assert hits and hits[0].chunk.chunk_id == expected, [h.chunk.chunk_id for h in hits]


def test_language_filter_keeps_answers_in_the_question_language(rules_store):
    assert {h.chunk.lang for h in bm25(rules_store, "VAT", k=20, lang="en")} == {"en"}
    assert {h.chunk.lang for h in bm25(rules_store, "ضريبة", k=20, lang="ar")} == {"ar"}


def test_a_question_with_no_overlap_finds_nothing(rules_store):
    # plain BM25 has no notion of "not relevant": a question made only of filler words ("how do I") still matches on them.
    # Refusing those is the relevance gate's job (step 4). Here: words that appear nowhere give nothing.
    assert bm25(rules_store, "cook rice") == []
    assert bm25(rules_store, "أطبخ الأرز") == []


# ---- index stamps and files ----------------------------------------------------------------------------------------------------
def test_index_file_roundtrip_and_meta(tmp_path):
    path = tmp_path / "idx" / "index.sqlite"
    s = SqliteStore(path)
    s.add([chunk("a", "alpha beta")])
    assert s.meta() == {"schema_version": "2", "chunker_version": CHUNKER_VERSION, "normalizer_version": "1", "embedder": "none"}
    s.close()
    again = SqliteStore(path)
    assert again.get("a") is not None and bm25(again, "alpha")[0].chunk.chunk_id == "a"
    again.close()


@pytest.mark.parametrize("key,value", [("chunker_version", "0"), ("normalizer_version", "0"), ("schema_version", "0"), ("embedder", "local-e5-small")])
def test_an_index_built_differently_is_refused(tmp_path, key, value):
    path = tmp_path / "index.sqlite"
    SqliteStore(path).close()
    con = sqlite3.connect(path)
    con.execute("update meta set value = ? where key = ?", (value, key))
    con.commit()
    con.close()
    with pytest.raises(IndexMismatch) as err:
        SqliteStore(path)
    assert key in str(err.value) and "--rebuild" in str(err.value)


def test_asking_with_another_embedder_is_refused_and_does_not_change_the_file(tmp_path):
    path = tmp_path / "index.sqlite"
    s = SqliteStore(path)
    s.add([chunk("a", "alpha")])
    s.close()
    with pytest.raises(IndexMismatch, match="embedder"):
        SqliteStore(path, embedder="gemini-embedding-001")
    again = SqliteStore(path)
    assert again.stats()["chunks"] == 1
    again.close()


def test_reset_on_mismatch_starts_a_fresh_index(tmp_path):
    path = tmp_path / "index.sqlite"
    s = SqliteStore(path)
    s.add([chunk("a", "alpha")])
    s.close()
    fresh = SqliteStore(path, embedder="local", reset_on_mismatch=True)
    assert fresh.stats()["chunks"] == 0 and fresh.meta()["embedder"] == "local"
    fresh.close()


def test_open_guidance_refuses_a_mismatched_pdf_index(tmp_path):
    path = tmp_path / "index.sqlite"
    SqliteStore(path).close()
    con = sqlite3.connect(path)
    con.execute("update meta set value = '0' where key = 'chunker_version'")
    con.commit()
    con.close()
    with pytest.raises(IndexMismatch):
        open_guidance(path)


def test_open_guidance_adds_pdf_chunks_to_the_rules(tmp_path):
    path = tmp_path / "index.sqlite"
    disk = SqliteStore(path)
    disk.add([chunk("p1", "Quokka retention policy", doc="manual", page=4, section="2 Retention"),
              chunk("r-ignored", "stray rules row", corpus="rules", doc=RULES_DOC)])
    disk.close()
    store = open_guidance(path)
    assert store.stats()["by_corpus"] == {"pdf": 1, "rules": 2 * len(RULE_TYPES)}      # only pdf chunks are read from the file
    hit = bm25(store, "quokka retention")[0].chunk
    assert (hit.doc, hit.page, hit.section) == ("manual", 4, "2 Retention")
    assert bm25(store, "VAT rate", k=1)[0].chunk.corpus == "rules"
    assert bm25(open_guidance(tmp_path / "missing.sqlite"), "VAT rate")                # no file: rules only
    store.close()


def test_the_interface_is_what_retrieval_needs():
    assert issubclass(SqliteStore, GuidanceStore)
    assert {"add", "clear", "bm25", "get", "iter_chunks", "stats", "meta", "close"} <= GuidanceStore.__abstractmethods__


# ---- tools/build_guidance_index.py -----------------------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def tool():
    spec = importlib.util.spec_from_file_location("build_guidance_index", ROOT / "tools" / "build_guidance_index.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_build_index_from_pdfs(tool, tmp_path):
    src, out = tmp_path / "src", tmp_path / "out" / "index.sqlite"
    src.mkdir()
    shutil.copy(FIXTURE, src / "sample.pdf")
    first = tool.build(src, out)
    assert first["docs"]["sample"]["status"] == "indexed" and first["docs"]["sample"]["empty_pages"] == [3]
    assert first["chunks"] == first["docs"]["sample"]["chunks"] > 3 and out.exists() and first["bytes"] > 0
    store = open_guidance(out)
    hit = bm25(store, "quokka accepted record keeping", k=1)[0].chunk
    assert (hit.doc, hit.page, hit.section, hit.corpus) == ("sample", 4, "2 Retention", "pdf")
    assert bm25(store, "الفاتورة الالكترونية", k=1)[0].chunk.section == "المادة الأولى"
    store.close()
    # unchanged: skipped
    assert tool.build(src, out)["docs"]["sample"]["status"] == "unchanged"
    # a removed file leaves the index; a file that is not a PDF is reported, not indexed
    (src / "sample.pdf").unlink()
    (src / "bad.pdf").write_bytes(b"not a pdf")
    third = tool.build(src, out)
    assert third["removed"] == ["sample"] and third["docs"]["bad"]["status"] == "not indexed" and third["chunks"] == 0


def test_build_index_rebuild_and_mismatch(tool, tmp_path):
    src, out = tmp_path / "src", tmp_path / "index.sqlite"
    src.mkdir()
    shutil.copy(FIXTURE, src / "sample.pdf")
    tool.build(src, out)
    con = sqlite3.connect(out)
    con.execute("update meta set value = '0' where key = 'chunker_version'")
    con.commit()
    con.close()
    with pytest.raises(IndexMismatch):
        tool.build(src, out)
    assert tool.build(src, out, rebuild=True)["docs"]["sample"]["status"] == "indexed"


def test_build_index_with_no_source_folder_is_empty(tool, tmp_path):
    assert tool.build(tmp_path / "nothing", tmp_path / "i.sqlite")["chunks"] == 0
