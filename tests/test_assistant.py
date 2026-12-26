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
    out = run("M12")                                      # nema ni klijenta ni vremena
    assert (out["status"], out["missing"]) == ("incomplete", ["customer_id", "start"])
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


# --- željeni frizer --------------------------------------------------------
class IgnoresWish(MockLLM):
    """Planer koji zaboravi kog frizera klijent želi."""
    async def complete(self, request, history):
        return await super().complete({**request, "hairdresser_id": None}, history)


def test_wanted_hairdresser_is_proposed():
    out = run("M15")
    assert (out["status"], out["proposal"]["hairdresser_id"]) == ("ok", "jelena")


def test_ignored_wish_is_caught():
    out = run("M15", IgnoresWish())
    assert (out["status"], out["proposal"]) == ("bad_proposal", None)


def test_unknown_hairdresser_does_not_reach_planner():
    out = run("M16")
    assert (out["status"], out["proposal"]) == ("unknown_hairdresser", None)


def test_busy_wanted_hairdresser_gives_only_their_slots():
    con = db.connect()
    con.execute("""INSERT INTO appointments (customer_id, hairdresser_id, service, start_at, end_at)
                   VALUES ('K001', 'jelena', 'haircut', '2026-12-17T12:00', '2026-12-17T12:30')""")
    con.commit()
    con.close()
    proposal = run("M15")["proposal"]
    assert proposal["status"] == "unavailable"
    assert {a["hairdresser_id"] for a in proposal["alternatives"]} == {"jelena"}


# --- ponuda termina --------------------------------------------------------
def make_busy(hairdresser_id, start, end):
    con = db.connect()
    con.execute("""INSERT INTO appointments (customer_id, hairdresser_id, service, start_at, end_at)
                   VALUES ('K001', ?, 'haircut', ?, ?)""", (hairdresser_id, start, end))
    con.commit()
    con.close()


def offered(out):
    return {o["hairdresser_id"] for o in out["options"]}


def test_after_five_offers_slots():
    out = run("M11")                                      # "posle 5", bilo koji frizer
    assert (out["status"], out["proposal"]) == ("offer", None)
    assert out["options"] and all(o["start"] >= "2026-12-15T17:00" for o in out["options"])


def test_wanted_hairdresser_is_offered_first():
    out = run("M17")                                      # "kod Jelene sutra posle 5"
    assert (out["status"], offered(out)) == ("offer", {"jelena"})


def test_others_are_offered_when_wanted_is_full():
    make_busy("jelena", "2026-12-15T12:00", "2026-12-15T20:00")
    out = run("M17")
    assert out["status"] == "offer"
    assert offered(out) and "jelena" not in offered(out)


def test_busy_time_leads_to_offer():
    make_busy("jelena", "2026-12-17T12:00", "2026-12-17T12:30")
    out = run("M15")                                      # "kod Jelene u četvrtak u 12h"
    assert (out["status"], offered(out)) == ("offer", {"jelena"})
    assert out["options"][0]["start"] == "2026-12-17T12:30"


def test_no_slots_at_all():
    for hairdresser_id in ("ana", "marko", "jelena"):
        make_busy(hairdresser_id, "2026-12-15T09:00", "2026-12-15T21:00")
    out = run("M17")
    assert (out["status"], out["options"]) == ("no_slots", [])