"""Testovi pauze: sistem ponudi termine, klijent izabere. Bez API ključa."""
import asyncio

import pytest
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from datetime import datetime, timedelta, timezone

import config
from agent.assistant import (answer_assistant, build_assistant, close_if_expired, question_for_customer, run_assistant)
from agent.extraction import MockExtractor
from agent.llm import MockLLM
from agent.versions import mock_versions
from domain import db, seed
from messages import MESSAGES


@pytest.fixture(autouse=True)
def database(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    monkeypatch.setattr(config, "DOMAIN_DB", path)
    seed.populate(path)


def text_of(message_id):
    return next(m.text for m in MESSAGES if m.id == message_id)


def make_assistant(checkpointer=None, versions=None):
    return build_assistant(versions or mock_versions(faults=False), MockLLM(), checkpointer=checkpointer)


def talk(message_id, *answers, versions=None):
    """Pošalje poruku, pa redom odgovore. Vraća poslednje stanje."""
    async def run():
        assistant = make_assistant(versions=versions)
        out = await run_assistant(assistant, "t", text_of(message_id))
        for answer in answers:
            out = await answer_assistant(assistant, "t", answer)
        return out
    return asyncio.run(run())


def test_system_stops_and_asks():
    question = question_for_customer(talk("M17"))         # "kod Jelene sutra posle 5"
    assert len(question["options"]) == 3


def test_choice_becomes_proposal():
    second = talk("M17")["options"][1]
    out = talk("M17", "2")
    assert "Potvrđujete?" in question_for_customer(out)["question"]
    assert out["proposal"]["start"] == second["start"]
    assert out["proposal"]["hairdresser_id"] == second["hairdresser_id"]


def test_customer_can_refuse():
    out = talk("M17", "0")
    assert (out["status"], out["proposal"]) == ("declined", None)


def test_unclear_answer_is_asked_again():
    assert question_for_customer(talk("M17", "može"))["options"]
    assert talk("M17", "može", "7", "1")["status"] == "ok"


def test_answer_without_question_is_rejected():
    with pytest.raises(ValueError):
        talk("M06", "1")         # otkazivanje ništa ne pita

def test_slot_taken_while_waiting_leads_to_new_offer():
    """Dok je klijent razmišljao, neko drugi je zauzeo termin."""
    async def run():
        assistant = make_assistant()
        out = await run_assistant(assistant, "t", text_of("M17"))
        chosen = out["options"][0]
        con = db.connect()
        con.execute("""INSERT INTO appointments (customer_id, hairdresser_id, service, start_at, end_at)
                       VALUES ('K001', ?, 'haircut', ?, '2026-12-15T18:00')""",
                    (chosen["hairdresser_id"], chosen["start"]))
        con.commit()
        con.close()
        return chosen, await answer_assistant(assistant, "t", "1")
    chosen, out = asyncio.run(run())
    assert chosen not in question_for_customer(out)["options"]


def test_answer_after_restart(tmp_path):
    """Prvi program se ugasi, a drugi nastavi iz sačuvanog stanja."""
    path = str(tmp_path / "checkpoints.db")

    async def first():
        async with AsyncSqliteSaver.from_conn_string(path) as saver:
            await run_assistant(make_assistant(saver), "t", text_of("M17"))

    async def second():
        async with AsyncSqliteSaver.from_conn_string(path) as saver:
            return await answer_assistant(make_assistant(saver), "t", "1")

    asyncio.run(first())
    out = asyncio.run(second())
    assert (out["status"], out["proposal"]["hairdresser_id"]) == ("ok", "jelena")



# --- potvrda ---------------------------------------------------------------
def test_confirmed():
    out = talk("M01", "da")
    assert (out["status"], out["proposal"]["hairdresser_id"]) == ("confirmed", "marko")
    assert question_for_customer(out) is None


def test_choice_then_confirmation():
    assert talk("M17", "2", "da")["status"] == "confirmed"


def test_rejected():
    out = talk("M01", "ne")
    assert (out["status"], out["proposal"]) == ("declined", None)


def test_question_is_repeated_until_answer_is_clear():
    out = talk("M01", "hm", "25:00")
    assert "Potvrđujete?" in question_for_customer(out)["question"]
    assert talk("M01", "hm", "da")["status"] == "confirmed"


def test_customer_corrects_common_mistake():
    """M09: sve tri verzije "pola šest" shvate kao 18:30, a klijent ispravi."""
    wrong = [(f"v{i}", MockExtractor(p_half=1)) for i in range(3)]
    assert talk("M09", versions=wrong)["proposal"]["start"] == "2026-12-15T18:30"
    out = talk("M09", "17:30", "da", versions=wrong)
    assert (out["status"], out["proposal"]["start"]) == ("confirmed", "2026-12-15T17:30")


def test_changed_time_outside_hours_has_no_slots():
    out = talk("M15", "20:45")                            # Jelena tada više ne radi
    assert (out["status"], question_for_customer(out)) == ("no_slots", None)


# --- rok za odgovor --------------------------------------------------------
def wait(message_id, hours, answer=None):
    """Pošalje poruku, pa posle toliko sati proveri rok ili stigne odgovor."""
    async def run():
        assistant = make_assistant()
        await run_assistant(assistant, "t", text_of(message_id))
        now = datetime.now(timezone.utc) + timedelta(hours=hours)
        if answer:
            return await answer_assistant(assistant, "t", answer, now)
        return await close_if_expired(assistant, "t", now)
    return asyncio.run(run())


@pytest.mark.parametrize("message_id", ["M17", "M01"])    # M17 čeka izbor, M01 potvrdu
def test_no_answer_closes_conversation(message_id):
    out = wait(message_id, hours=25)
    assert (out["status"], out["proposal"]) == ("expired", None)
    assert question_for_customer(out) is None


def test_conversation_stays_open_before_deadline():
    assert wait("M01", hours=23) is None
    assert wait("M01", hours=23, answer="da")["status"] == "confirmed"


def test_late_yes_is_not_accepted():
    assert wait("M01", hours=25, answer="da")["status"] == "expired"


def test_nothing_to_close_without_question():
    assert wait("M06", hours=25) is None