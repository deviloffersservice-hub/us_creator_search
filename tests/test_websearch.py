import sys
import time

import pytest

from v2 import websearch


def child(monkeypatch, code):
    monkeypatch.setattr(websearch.DDGS, "command", [sys.executable, "-c", code])


def test_stuck_search_is_killed(monkeypatch):
    """26 Dec 2026: a ddgs search that never returned held two India runs until the 2-hour limit."""
    child(monkeypatch, "import time; time.sleep(60)")
    monkeypatch.setattr(websearch, "LIMIT_SECONDS", 0.5)
    started = time.monotonic()
    with pytest.raises(RuntimeError, match="timed out"):
        websearch.DDGS().text("q")
    assert time.monotonic() - started < 10


def test_results_errors_and_crashes_come_back(monkeypatch):
    child(monkeypatch, "import json, sys; q, o = json.load(sys.stdin); "
                       "print(json.dumps({'results': [{'href': q + o['backend']}]}))")
    assert websearch.DDGS().text("q-", backend="auto") == [{"href": "q-auto"}]
    child(monkeypatch, "print('{\"error\": \"No results found.\"}')")
    with pytest.raises(RuntimeError, match="No results found."):  # emails.search looks for this text
        websearch.DDGS().text("q")
    child(monkeypatch, "raise SystemExit('boom')")
    with pytest.raises(RuntimeError, match="boom"):
        websearch.DDGS().text("q")


def test_the_real_child_process_answers():
    with pytest.raises(RuntimeError, match="query is mandatory"):  # refused by ddgs before any request
        websearch.DDGS().text("")
