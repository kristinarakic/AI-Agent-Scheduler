"""Testovi planera: po jedan za svaku granicu guard-a. Bez API ključa."""
import asyncio
import json

import pytest

import config
from agent.llm import MockLLM, Step
from agent.planner import run_planner
from config import Limits
from domain import db, seed

REQUEST = {"action": "book", "service": "haircut", "start": "2026-12-15T11:00"}


@pytest.fixture(autouse=True)
def database(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    monkeypatch.setattr(config, "DOMAIN_DB", path)
    seed.populate(path)

def run(*args):
    """Pokreće async planer iz običnog testa."""
    return asyncio.run(run_planner(*args))


class ScriptedLLM:
    """Vraća unapred zadate korake; poslednji ponavlja zauvek."""
    def __init__(self, *steps, delay=0.0):
        self.steps, self.delay, self.calls = list(steps), delay, 0

    async def complete(self, request, history):
        await asyncio.sleep(self.delay)
        step = self.steps[min(self.calls, len(self.steps) - 1)]
        self.calls += 1
        if isinstance(step, Exception):
            raise step
        return step


class EndlessLLM:
    """Svaki put traži drugi dan, pa ga detekcija petlje ne hvata."""
    def __init__(self):
        self.day = 0

    async def complete(self, request, history):
        self.day += 1
        return Step(tool="free_slots", args={"service": "haircut", "day": f"2027-01-{self.day:02}"})


def error_kinds():
    con = db.connect()
    kinds = [r["kind"] for r in con.execute("SELECT kind FROM errors ORDER BY id")]
    con.close()
    return kinds


LIST = Step(tool="list_services", tokens=100)
GOOD = Step(answer=json.dumps({"status": "unavailable", "alternatives": []}), tokens=100)


# --- normalan rad ----------------------------------------------------------
def test_finds_free_hairdresser():
    out = run(MockLLM(), "t", REQUEST)
    assert out["status"] == "ok"
    assert out["answer"]["hairdresser_id"] == "marko"     # jedini slobodan u 11
    assert out["steps"] == 3
    assert error_kinds() == []


def test_offers_alternatives_when_busy():
    out = run(MockLLM(), "t", {**REQUEST, "service": "coloring"})   # Jelena zauzeta do 12
    assert out["status"] == "ok"
    assert out["answer"]["status"] == "unavailable"
    assert out["answer"]["alternatives"]


# --- granice guard-a -------------------------------------------------------
def test_max_steps():
    out = run(EndlessLLM(), "t", REQUEST)
    assert (out["status"], out["steps"]) == ("max_steps", 8)
    assert error_kinds() == ["max_steps"]


def test_token_budget():
    out = run(ScriptedLLM(LIST), "t", REQUEST, Limits(token_budget=100))
    assert (out["status"], out["steps"]) == ("token_budget", 1)


def test_time_budget():
    out = run(ScriptedLLM(LIST, delay=0.05), "t", REQUEST, Limits(time_budget_s=0.04))
    assert (out["status"], out["steps"]) == ("time_budget", 1)


def test_loop():
    out = run(ScriptedLLM(LIST), "t", REQUEST)
    assert out["status"] == "loop"
    assert len(out["history"]) == 2                       # treći isti poziv nije izvršen


def test_too_many_failures():
    out = run(ScriptedLLM(TimeoutError("spor")), "t", REQUEST)
    assert (out["status"], out["steps"]) == ("too_many_failures", 3)
    assert error_kinds() == ["TimeoutError"] * 3 + ["too_many_failures"]


# --- oporavak --------------------------------------------------------------
def test_recovers_after_model_error():
    out = run(ScriptedLLM(TimeoutError("spor"), GOOD), "t", REQUEST)
    assert (out["status"], out["detected_errors"]) == ("ok", 1)


def test_unknown_tool_and_bad_answer_do_not_crash():
    out = run(ScriptedLLM(Step(tool="nema_ga"), Step(answer="ne znam"), GOOD), "t", REQUEST)
    assert (out["status"], out["detected_errors"]) == ("ok", 2)
    assert error_kinds() == ["ValueError", "bad_answer"]


# --- prekid poziva koji visi -----------------------------------------------
def test_hanging_model_is_interrupted():
    out = run(MockLLM(p_timeout=1), "t", REQUEST, Limits(call_timeout_s=0.02))
    assert (out["status"], out["steps"]) == ("too_many_failures", 3)


def test_total_time_cuts_a_long_call():
    out = run(ScriptedLLM(GOOD, delay=5), "t", REQUEST, Limits(time_budget_s=0.05))
    assert out["status"] == "time_budget"
    assert out["elapsed_s"] < 1                           # nije čekao svih 5 s