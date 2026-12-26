"""Testovi pauze: sistem ponudi termine, klijent izabere. Bez API ključa."""
import asyncio

import pytest
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

import config
from agent.assistant import answer_assistant, build_assistant, question_for_customer, run_assistant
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


def make_assistant(checkpointer=None):
    return build_assistant(mock_versions(faults=False), MockLLM(), checkpointer=checkpointer)


def talk(message_id, *answers):
    """Pošalje poruku, pa redom odgovore. Vraća poslednje stanje."""
    async def run():
        assistant = make_assistant()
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
    assert (out["status"], question_for_customer(out)) == ("ok", None)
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
        talk("M01", "1")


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