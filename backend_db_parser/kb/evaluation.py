"""Evaluate retrieval with and without rules, generated answers, and LLM-only baseline.

Questions live in ``evaluation/questions.json``. Each one has the status the
system should return and, for answerable questions, the chunks that are
relevant (``relevant``), chunks that must not be retrieved (``excluded``) and
items the answer should name (``answer_items``). Chunks are identified by
character + section title.

Retrieval metrics, per question with expected status "ok", at k:
    hit       1 if a relevant chunk is in the top k
    recall    share of relevant chunks in the top k
    mrr       1 / rank of the first relevant chunk (0 if none)
    excluded  number of excluded chunks in the top k
    other     share of top-k chunks that belong to another character
Status accuracy covers every question. Plain pgvector has no gates, so it
always returns "ok" and is wrong on every question that should stop.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from statistics import mean
from typing import Any, Callable, Iterable, Optional

from kb.retrieval import RetrievalQuery, RetrievalResult

MODES = ("rules", "plain")

LLM_ONLY_SYSTEM_PROMPT = (
    "Kamu adalah asisten rekomendasi build karakter Genshin Impact. "
    "Jawab pertanyaan pengguna dalam Bahasa Indonesia secara ringkas (teks biasa tanpa Markdown). "
    "Jika pertanyaan di luar cakupan build karakter, tidak menyebut karakter, karakter tidak valid, "
    "atau data build tidak tersedia, tolak dengan sopan."
)

_ABSTENTION_PATTERNS = re.compile(
    r"tidak (dapat|bisa|tersedia|ditemukan|ada|membahas|termasuk|cocok)|"
    r"bukan karakter|di luar cakupan|belum tersedia|karakter mana|tidak dikenal|"
    r"maaf|tidak memiliki data",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class EvalQuestion:
    id: str
    category: str
    question: str
    expected_status: str
    character: Optional[str] = None
    relevant: tuple[str, ...] = ()
    excluded: tuple[str, ...] = ()
    answer_items: tuple[str, ...] = ()

    @property
    def answerable(self) -> bool:
        return self.expected_status == "ok"


def load_questions(path: Path) -> list[EvalQuestion]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    questions = []
    for raw in data["questions"]:
        questions.append(EvalQuestion(
            id=raw["id"],
            category=raw["category"],
            question=raw["question"],
            expected_status=raw["expected_status"],
            character=raw.get("character"),
            relevant=tuple(raw.get("relevant", ())),
            excluded=tuple(raw.get("excluded", ())),
            answer_items=tuple(raw.get("answer_items", ())),
        ))
    ids = [q.id for q in questions]
    duplicates = {i for i in ids if ids.count(i) > 1}
    if duplicates:
        raise ValueError(f"Duplicate question ids: {sorted(duplicates)}")
    return questions


def check_labels(questions: Iterable[EvalQuestion], store: Any) -> list[str]:
    """Labels that do not match a chunk in the store (typos, renamed sections)."""
    problems = []
    titles_by_character: dict[str, set[str]] = {}
    for q in questions:
        if q.answerable and not (q.character and q.relevant):
            problems.append(f"{q.id}: an answerable question needs 'character' and 'relevant'.")
            continue
        if not q.character or not (q.relevant or q.excluded):
            continue
        if q.character not in titles_by_character:
            titles_by_character[q.character] = {c.section_title for c in store.chunks_for(q.character)}
        for title in (*q.relevant, *q.excluded):
            if title not in titles_by_character[q.character]:
                problems.append(f"{q.id}: no chunk '{title}' for {q.character}.")
    return problems


# ---------------------------------------------------------------------------
# Retrieval
# ---------------------------------------------------------------------------


def score_retrieval(q: EvalQuestion, result: RetrievalResult, k: int) -> dict[str, Any]:
    top = result.chunks[:k]
    keys = [(s.chunk.character, s.chunk.section_title) for s in top]
    row: dict[str, Any] = {
        "status": result.status,
        "status_correct": result.status == q.expected_status,
        "top": [f"{character} | {title}" for character, title in keys],
    }
    if not q.answerable:
        return row
    relevant = {(q.character, title) for title in q.relevant}
    excluded = {(q.character, title) for title in q.excluded}
    ranks = [rank for rank, key in enumerate(keys, start=1) if key in relevant]
    row.update({
        "hit": 1.0 if ranks else 0.0,
        "recall": len(relevant & set(keys)) / len(relevant),
        "mrr": 1 / ranks[0] if ranks else 0.0,
        "excluded": len(excluded & set(keys)),
        "other": sum(character != q.character for character, _ in keys) / len(keys) if keys else 0.0,
    })
    return row


def _average(rows: list[dict[str, Any]], metric: str) -> Optional[float]:
    values = [row[metric] for row in rows if metric in row]
    return round(mean(values), 3) if values else None


def summarize(rows: list[dict[str, Any]], questions: list[EvalQuestion]) -> dict[str, Any]:
    by_id = {q.id: q for q in questions}
    summary: dict[str, Any] = {}
    for mode in MODES:
        scored = [row[mode] for row in rows]
        answerable = [row[mode] for row in rows if by_id[row["id"]].answerable]
        summary[mode] = {
            "status_accuracy": round(float(mean(r["status_correct"] for r in scored)), 3),
            **{metric: _average(answerable, metric) for metric in ("hit", "recall", "mrr", "other")},
            "excluded_total": sum(r.get("excluded", 0) for r in answerable),
        }
    categories: dict[str, dict[str, Any]] = {}
    for category in dict.fromkeys(q.category for q in questions):
        in_category = [row for row in rows if by_id[row["id"]].category == category]
        categories[category] = {"questions": len(in_category)}
        for mode in MODES:
            mode_rows = [row[mode] for row in in_category]
            if by_id[in_category[0]["id"]].answerable:
                categories[category][mode] = {m: _average(mode_rows, m) for m in ("recall", "mrr")}
            else:
                categories[category][mode] = {"status_accuracy": round(float(mean(r["status_correct"] for r in mode_rows)), 3)}
    summary["by_category"] = categories
    return summary


def evaluate_retrieval(
    questions: list[EvalQuestion],
    retriever: Any,
    parse: Callable[[str], RetrievalQuery],
    *,
    k: int,
    delay: float = 0.0,
) -> dict[str, Any]:
    """Run every question with rules and as plain pgvector top-k; the same parsed query feeds both."""
    rows = []
    for index, q in enumerate(questions):
        if delay and index:
            time.sleep(delay)
        query = parse(q.question)
        rows.append({
            "id": q.id,
            "category": q.category,
            "question": q.question,
            "expected_status": q.expected_status,
            "query": query.to_dict(),
            "rules": score_retrieval(q, retriever.retrieve(query, k=k), k),
            "plain": score_retrieval(q, retriever.retrieve(query, use_rules=False, k=k), k),
        })
    return {"k": k, "summary": summarize(rows, questions), "questions": rows}


# ---------------------------------------------------------------------------
# Answers (RAG + Grounding Validator)
# ---------------------------------------------------------------------------


def score_answer(q: EvalQuestion, answer: Any) -> dict[str, Any]:
    from kb.generation import mentions

    row: dict[str, Any] = {
        "status": answer.status,
        "status_correct": answer.status == q.expected_status,
        "mode": answer.mode,
        "fallback_reason": answer.fallback_reason,
        "grounded": answer.grounding.passed if answer.grounding else None,
        "grounding_issues": answer.grounding.issues if answer.grounding else [],
        "rank_violations": answer.grounding.rank_violations if answer.grounding else [],
        "missing_conditions": answer.grounding.missing_conditions if answer.grounding else [],
        "warnings": answer.grounding.warnings if answer.grounding else [],
        "generation_ms": answer.timings_ms.get("generation"),
        "answer": answer.answer,
    }
    if q.answer_items:
        found = [item for item in q.answer_items if mentions(answer.answer, item)]
        row["answer_items_found"] = len(found) / len(q.answer_items)
        row["answer_items_missing"] = [item for item in q.answer_items if item not in found]
    return row


def evaluate_answers(
    questions: list[EvalQuestion],
    retriever: Any,
    parse: Callable[[str], RetrievalQuery],
    generator: Any,
    *,
    k: int,
    delay: float = 0.0,
) -> dict[str, Any]:
    """Generate an answer for every question and check status, grounding and expected items.

    Item coverage and grounding are averaged over LLM answers only: a fallback
    answer lists every chunk, so it would always contain the items.
    """
    rows = []
    for index, q in enumerate(questions):
        if delay and index:
            time.sleep(delay)
        answer = generator.generate(retriever.retrieve(parse(q.question), k=k))
        rows.append({"id": q.id, "category": q.category, "question": q.question, **score_answer(q, answer)})

    generated = [row for row in rows if row["grounded"] is not None]
    llm = [row for row in rows if row["mode"] == "llm"]
    modes = {mode: sum(row["mode"] == mode for row in rows) for mode in ("llm", "fallback", "rule")}
    summary = {
        "status_accuracy": round(float(mean(row["status_correct"] for row in rows)), 3),
        "modes": modes,
        "grounded_rate": round(float(mean(row["grounded"] for row in generated)), 3) if generated else None,
        "rank_violation_count": sum(bool(row["rank_violations"]) for row in generated),
        "missing_condition_count": sum(bool(row["missing_conditions"]) for row in generated),
        "answer_items_found": _average(llm, "answer_items_found"),
        "answers_with_warnings": sum(bool(row["warnings"]) for row in llm),
        "fallback_reasons": sorted({row["fallback_reason"] for row in rows if row["fallback_reason"]}),
        "avg_generation_ms": _average([r for r in llm if r["generation_ms"] is not None], "generation_ms"),
    }
    return {"k": k, "summary": summary, "questions": rows}


# ---------------------------------------------------------------------------
# Baseline: LLM-only (no RAG context, no grounding fallback)
# ---------------------------------------------------------------------------


def evaluate_llm_only_baseline(
    questions: list[EvalQuestion],
    retriever: Any,
    parse: Callable[[str], RetrievalQuery],
    client: Any,
    *,
    item_names: Iterable[str] = (),
    character_names: Iterable[str] = (),
    k: int = 6,
    delay: float = 0.0,
) -> dict[str, Any]:
    """Evaluate raw LLM answers without RAG context against the same Prydwen grounding rules."""
    from kb.generation import check_grounding, mentions, plain_text
    from kb.groq import GroqError

    item_names = list(item_names)
    character_names = list(character_names)
    rows = []
    for index, q in enumerate(questions):
        if delay and index:
            time.sleep(delay)
        reference_result = retriever.retrieve(parse(q.question), k=k)
        started = time.perf_counter()
        messages = [
            {"role": "system", "content": LLM_ONLY_SYSTEM_PROMPT},
            {"role": "user", "content": q.question},
        ]
        try:
            text = plain_text(client.chat(messages, temperature=0.2, max_tokens=1024))
            error = None
        except GroqError as exc:
            text = ""
            error = str(exc)
        elapsed_ms = round((time.perf_counter() - started) * 1000, 1)

        row: dict[str, Any] = {
            "id": q.id,
            "category": q.category,
            "question": q.question,
            "expected_status": q.expected_status,
            "error": error,
            "generation_ms": elapsed_ms,
            "answer": text,
        }
        if not q.answerable:
            row["abstained"] = bool(_ABSTENTION_PATTERNS.search(text)) if text else False
        elif text:
            report = check_grounding(text, reference_result, item_names, character_names)
            row["grounded"] = report.passed
            row["grounding_issues"] = report.issues
            row["unknown_items"] = report.unknown_items
            row["rank_violations"] = report.rank_violations
            row["missing_conditions"] = report.missing_conditions
            if q.answer_items:
                found = [item for item in q.answer_items if mentions(text, item)]
                row["answer_items_found"] = len(found) / len(q.answer_items)
                row["answer_items_missing"] = [item for item in q.answer_items if item not in found]
        rows.append(row)

    answerable_scored = [r for r in rows if "grounded" in r]
    gate_rows = [r for r in rows if "abstained" in r]
    summary = {
        "total_questions": len(rows),
        "errors": sum(bool(r["error"]) for r in rows),
        "grounded_rate": round(float(mean(r["grounded"] for r in answerable_scored)), 3) if answerable_scored else None,
        "hallucinated_item_answers": sum(bool(r.get("unknown_items")) for r in answerable_scored),
        "rank_violation_count": sum(bool(r.get("rank_violations")) for r in answerable_scored),
        "missing_condition_count": sum(bool(r.get("missing_conditions")) for r in answerable_scored),
        "answer_items_found": _average(answerable_scored, "answer_items_found"),
        "abstention_rate": round(float(mean(r["abstained"] for r in gate_rows)), 3) if gate_rows else None,
        "avg_generation_ms": _average([r for r in rows if not r["error"]], "generation_ms"),
    }
    return {"k": k, "summary": summary, "questions": rows}
