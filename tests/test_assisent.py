"""Testovi celog puta: poruka -> glasanje -> planer. Bez API ključa."""
import asyncio

import pytest

import config
from agent.assistant import build_assistant, run_assistant
from agent.llm import MockLLM
from agent.versions import mock_versions
from domain import db, seed
from messages import MESSAGES


@pytest.fixture(autouse=True)
def database(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    monkeypatch.setattr(config, "DOMAIN_DB", path)
    seed.populate(path)


def run(message_id, planner=None):
    message = next(m for m in MESSAGES if m.id == message_id)
    assistant = build_assistant(mock_versions(faults=False), planner or MockLLM())
    return asyncio.run(run_assistant(assistant, "t", message.text))


def test_clear_message_gets_proposal():
    out = run("M01")
    assert out["status"] == "ok"
    assert out["proposal"]["hairdresser_id"] == "marko"


def test_unclear_message_does_not_reach_planner():
    out = run("M11")                                      # "posle 5"
    assert (out["status"], out["missing"]) == ("incomplete", ["start"])
    assert out["proposal"] is None


def test_cancel_does_not_need_planner():
    out = run("M06")
    assert (out["status"], out["proposal"]) == ("ok", None)


def test_unknown_customer():
    con = db.connect()
    con.execute("DELETE FROM customers WHERE id = 'K006'")
    con.commit()
    con.close()
    assert run("M01")["status"] == "unknown_customer"


def test_silent_planner_error_is_caught():
    """Planer kaže ok, ali sa pogrešnim vremenom (19:45)."""
    out = run("M01", MockLLM(p_wrong_answer=1))
    assert (out["status"], out["proposal"]) == ("bad_proposal", None)


def test_planner_failure_is_reported():
    out = run("M01", MockLLM(p_error=1))
    assert out["status"] == "planner_too_many_failures"