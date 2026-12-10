"""Phase 6 · memory helpers that need no database."""
from datetime import datetime, timezone

import pytest

from aethyros import memory


def test_settings_merge_validates_every_key():
    merged = memory.merge_settings(memory.DEFAULT_SETTINGS, {"semantic": {"retrieve": True}, "retention_days": 30})
    assert merged["semantic"] == {"record": False, "retrieve": True} and merged["retention_days"] == 30
    assert memory.DEFAULT_SETTINGS["semantic"]["retrieve"] is False   # the defaults are not mutated
    for bad in ({"semantic": {"retrieve": "yes"}}, {"semantic": {"other": True}}, {"retention_days": 0},
                {"retention_days": True}, {"store_text": 1}, {"unknown": True}):
        with pytest.raises(ValueError):
            memory.merge_settings(memory.DEFAULT_SETTINGS, bad)


def test_defaults_are_off():
    assert not any(v for kind in ("episodic", "semantic") for v in memory.DEFAULT_SETTINGS[kind].values())
    assert memory.DEFAULT_SETTINGS["store_text"] is False


def test_query_terms_are_safe_or_queries_without_stopwords():
    assert memory.query_terms("Where did the crate-91 go? Crate & (dock) | x") == "crate | dock"
    assert memory.query_terms("Where is it now?") == ""
    assert memory.query_terms("a b ?") == ""
    assert "'" not in memory.query_terms("O'Brien's box") and "&" not in memory.query_terms("a & b")


def test_coverage_needs_the_topic_words_not_shared_filler():
    fact = {"statement": "The record is present.", "evidence": [{"text": "The wombatbarrel left dock 4 at 09:00 UTC."}]}
    assert memory.coverage(memory.terms("where is the wombatbarrel now"), fact) == 1.0
    assert memory.coverage(memory.terms("where is the zanzibarcrate now"), fact) == 0.0
    assert memory.coverage(memory.terms("zanzibarcrate dock"), fact) == 0.5
    assert memory.coverage([], fact) == 0.0


def test_embedding_is_local_deterministic_and_normalized():
    a = memory.embed("Trailer TR-88 was loaded at dock door 6")
    assert a == memory.embed("Trailer TR-88 was loaded at dock door 6") and len(a) == memory.EMBEDDING["dims"]
    assert abs(sum(v * v for v in a) - 1) < 1e-4
    near = memory.similarity(a, memory.embed("Which dock door did trailer TR-88 load at?"))
    far = memory.similarity(a, memory.embed("Freezer FZ-6 temperature reading at the morning check"))
    assert near > memory.MIN_SIMILARITY > far
    assert memory.embed("the and of") == [0.0] * memory.EMBEDDING["dims"]


def test_rank_modes_accept_by_their_own_rule():
    rows = [{"content": {"statement": "Trailer TR-88 was loaded at dock door 6.", "evidence": []}},
            {"content": {"statement": "Freezer FZ-6 read -79 C.", "evidence": []}}]
    text = memory.rank("Where was trailer TR-88 loaded?", rows, "text")
    vector = memory.rank("Where was trailer TR-88 loaded?", rows, "vector")
    hybrid = memory.rank("Where was trailer TR-88 loaded?", rows, "hybrid")
    assert [r[3] for r in text] == [rows[0]] and [r[3] for r in vector] == [rows[0]] and hybrid[0][3] is rows[0]
    with pytest.raises(ValueError):
        memory.merge_settings(memory.DEFAULT_SETTINGS, {"retrieval": "semantic"})
    assert memory.DEFAULT_SETTINGS["retrieval"] == "text"


def test_wilson_interval():
    assert memory.wilson(0, 0) is None
    low, high = memory.wilson(8, 10)
    assert 0.49 < low < 0.8 < high < 0.95


def test_render_labels_memory_as_not_a_record_of_this_task():
    row = {"id": "mem_1", "verified_at": datetime(2026, 12, 7, tzinfo=timezone.utc),
           "content": {"statement": "Crate left at 09:00.", "evidence": [{"source_id": "r1", "text": "Left 09:00."}]}}
    text = memory.render(row)
    assert "mem_1" in text and "not a record of this task" in text and "r1: Left 09:00." in text
    assert len(memory.render({**row, "content": {**row["content"], "statement": "x" * 5000}})) == 1500


def test_strategies_are_immutable_definitions():
    rows = memory.strategies("adaptive-records-v7", {"adaptive-reserve": {"budget_policy": "reserve_revision"}})
    assert [r["id"] for r in rows] == ["adaptive-records-v7:fast", "adaptive-records-v7:adaptive",
                                      "adaptive-records-v7:deep", "adaptive-records-v7:adaptive-reserve"]
    assert all(r["immutable"] for r in rows)
