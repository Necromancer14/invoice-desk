"""Search over guidance documents (PDFs the owner supplies) and the app's own rule descriptions, in English and Arabic.

normalize.py  text normalisation, applied the same way to indexed text and to queries
ingest.py     PDF to pages to sections to chunks, plus the rules corpus
store.py      the store interface and the SQLite implementation (FTS5 for BM25)
retrieve.py   BM25 retrieval and rank fusion
"""
