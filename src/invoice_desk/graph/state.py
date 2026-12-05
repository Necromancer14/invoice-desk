"""The shared state that flows through the review graph.

Each node reads this dict and returns only the keys it changes. Every key is replaced by the new value, except trace:
it has an append reducer, so each node's steps are added to the list instead of overwriting it.
"""
from __future__ import annotations

import operator
from typing import Annotated, TypedDict


class ReviewState(TypedDict, total=False):
    run_id: int            # the stored invoice being processed
    filename: str          # its file name, for the reviewer
    mode: str              # reading mode of the run: "rules" or "ai" (never an API key; that stays out of the state)
    fields: dict           # what the reader extracted
    extraction: dict       # reader metadata: confidence, extractor, model, notes, tokens
    results: list          # one entry per rule that ran (re-run on the corrected fields when a reviewer edits)
    route: str             # where the check step sent the invoice: auto_approve, auto_reject, copilot or human_review
    proposal: dict | None  # the copilot's advice, if it ran. Advice only: it never changes status
    human: dict | None     # the reviewer's answer after a resume: decision, edits, changed, note, actor
    status: str            # approved, rejected, needs_review, or approved_human / rejected_human after a person decided
    trace: Annotated[list, operator.add]   # steps, appended by every node
