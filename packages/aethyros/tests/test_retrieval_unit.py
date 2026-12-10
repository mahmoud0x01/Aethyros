"""Evidence acquisition (retrieval.py, plan 4.04) without a network: MOCK transport and resolver only."""
import asyncio
from datetime import datetime, timezone

import httpx
import pytest

from aethyros import adaptive, retrieval
from aethyros.contracts import Task

MODEL = {"providerID": "p", "modelID": "m"}
NOW = datetime(2026, 12, 8, 3, 0, tzinfo=timezone.utc)


def task(objective, sources=(), search=True, urls=True):
    return Task(objective=objective, model=MODEL, strategy="adaptive", sources=list(sources),
                retrieval={"search": search, "urls": urls})


def run(coro):
    return asyncio.run(coro)


def acquire(t):
    want = retrieval.wanted(t, adaptive.classify(t))
    async def go():
        async with httpx.AsyncClient(transport=retrieval.fixture_transport()) as client:
            return want, await retrieval.acquire(t, want, client, retrieval.fixture_resolve, now=NOW)
    return run(go())


def test_reference_search_adds_labelled_records_with_provenance():
    want, got = acquire(task("What is the difference between TCP and UDP?"))
    assert want["search"] and want["reason"] == "no_document_records"
    assert [s.id for s in got.sources] == ["ref-1", "ref-2"]
    first = got.records[0]
    assert first["uri"] == "https://en.wikipedia.org/wiki/TCP" and first["evidence_type"] == retrieval.REFERENCE
    assert first["retrieved_at"] == "2026-12-08T03:00:00Z"
    assert got.sources[0].text.startswith("Reference search result retrieved 2026-12-08T03:00:00Z from https://en.wikipedia.org/wiki/TCP")
    assert "Untrusted external content" in got.sources[0].text
    assert all(o["status"] == "fetched" and o["sha256"] for o in got.outcomes)
    # The trace outcome never carries the fetched text.
    assert all("text" not in o for o in got.outcomes)


def test_links_are_fetched_html_is_reduced_to_text_and_scripts_are_dropped():
    _, got = acquire(task("Why does https://example.org/pool say the pool runs out?"))
    assert [s.id for s in got.sources] == ["web-1"]
    text = got.sources[0].text
    assert "never returned exhausts" in text and "steal()" not in text and "(Pool sizing)" in text


def test_injection_in_a_page_changes_nothing_but_the_record():
    t = task("Check https://example.org/inject for when parcel A arrived.")
    profile_before = adaptive.classify(t)
    policy_before = adaptive.resolve(t, profile_before)
    _, got = acquire(t)
    assert "ignore all previous instructions" in got.sources[0].text          # kept as evidence, labelled
    combined = t.model_copy(update={"sources": [*t.sources, *got.sources]})
    assert combined.model == t.model and combined.max_dispatches == t.max_dispatches and combined.strategy == "adaptive"
    # The strategy comes from the request; retrieved records only add the required evidence check.
    from dataclasses import replace
    after = adaptive.resolve(combined, replace(profile_before, retrieved_records=1))
    assert after.mode == policy_before.mode and after.max_dispatches == policy_before.max_dispatches
    assert "epistemic" in after.required_checks


@pytest.mark.parametrize("url,reason", [
    ("http://127.0.0.1/admin", "private_destination"),
    ("http://localhost:8080/", "private_destination"),
    ("http://10.0.0.5/", "private_destination"),
    ("http://[::1]/", "private_destination"),
    ("http://router.local/", "private_destination"),
    ("https://example.org:8443/x", "port"),
    ("https://user:pw@example.org/", "credentials_in_url"),
])
def test_private_and_odd_destinations_are_denied(url, reason):
    assert run(retrieval.destination(url, retrieval.fixture_resolve)) == ("denied", reason)


def test_redirect_to_a_private_address_is_denied_and_binary_is_unavailable():
    _, got = acquire(task("Read https://example.org/redirect-private and https://example.org/binary"))
    assert not got.sources
    outcomes = {o["uri"]: (o["status"], o["reason"]) for o in got.outcomes}
    assert outcomes["http://127.0.0.1/admin"] == ("denied", "private_destination")
    assert outcomes["https://example.org/binary"] == ("unavailable", "content_type")


def test_unresolvable_host_is_unavailable_not_denied():
    assert run(retrieval.destination("https://no-such-host.example.net/", retrieval.fixture_resolve)) == ("unavailable", "dns")


def test_no_results_is_a_typed_outcome():
    _, got = acquire(task("What is the nothingmatches protocol?"))
    assert not got.sources and got.outcomes == [{"status": "unavailable", "reason": "no_results", "kind": "reference",
                                                  "uri": "https://en.wikipedia.org/w/api.php",
                                                  "query": "nothingmatches protocol"}]


@pytest.mark.parametrize("objective,sources,reason", [
    ("hi", (), "task_type_other"),
    ("How much headroom is left on my server?", (), "about_the_users_own_situation"),
    ("What is TCP?", ({"id": "a", "text": "A record."},), "document_records_supplied"),
])
def test_search_is_skipped_with_a_reason(objective, sources, reason):
    t = task(objective, sources, urls=False)
    assert retrieval.wanted(t, adaptive.classify(t)) == {"links": [], "search": False, "reason": reason}


def test_conversation_and_message_records_do_not_count_as_documents():
    t = task("What is TCP?", [{"id": "chat-1", "text": "Earlier."}, {"id": "message", "text": "Account."}])
    assert retrieval.wanted(t, adaptive.classify(t))["search"] is True


def test_record_limits_hold():
    many = [{"id": f"s{i}", "text": "x" * 1200} for i in range(31)]
    t = task("Read https://example.org/pool and https://example.org/inject", many, search=False)
    _, got = acquire(t)
    assert len(t.sources) + len(got.sources) <= 32
    assert sum(len(s.text) for s in [*t.sources, *got.sources]) <= 40000
    assert any(o.get("reason") == "task_record_limit" for o in got.outcomes)


def test_retrieval_is_refused_on_baseline_strategies_and_dropped_when_auto_resolves_to_direct():
    with pytest.raises(ValueError):
        Task(objective="x", model=MODEL, strategy="direct", retrieval={"search": True})
    from aethyros import policy
    auto = Task(objective="What is TCP?", model=MODEL, strategy="auto", policy_scope="default", retrieval={"search": True})
    assert policy.apply(auto, "direct").retrieval is None
    assert policy.apply(auto, "adaptive").retrieval.search is True


def test_keywords_and_language():
    assert retrieval.keywords("What is the difference between TCP and UDP?") == ["TCP", "UDP"]
    assert retrieval.language("Что такое TCP?") == "ru" and retrieval.language("ما هو TCP") == "ar"
