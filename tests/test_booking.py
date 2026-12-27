"""Testovi upisa: termin se upiše tačno jednom, i posle pada programa. Bez API ključa."""
import asyncio

import pytest
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

import config
from agent.assistant import (answer_assistant, build_assistant, question_for_customer,
                             resume_assistant, run_assistant)
from agent.llm import MockLLM
from agent.versions import mock_versions
from domain import db, seed
from messages import MESSAGES


class Crash(Exception):
    """Simulirani pad programa."""


def crash():
    raise Crash


@pytest.fixture(autouse=True)
def database(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    monkeypatch.setattr(config, "DOMAIN_DB", path)
    seed.populate(path)


def text_of(message_id):
    return next(m.text for m in MESSAGES if m.id == message_id)


def make_assistant(checkpointer=None, after_write=None):
    return build_assistant(mock_versions(faults=False), MockLLM(), checkpointer=checkpointer,
                           after_write=after_write)


def appointments(customer_id):
    con = db.connect()
    rows = db.customer_appointments(con, customer_id)
    con.close()
    return rows


def test_yes_writes_appointment():
    async def run():
        assistant = make_assistant()
        await run_assistant(assistant, "M01", text_of("M01"))
        assert appointments("K006") == []                 # pre potvrde ništa nije upisano
        return await answer_assistant(assistant, "M01", "da")
    assert asyncio.run(run())["status"] == "booked"
    [a] = appointments("K006")
    assert (a["hairdresser_id"], a["start_at"]) == ("marko", "2026-12-15T11:00")


def test_no_writes_nothing():
    async def run():
        assistant = make_assistant()
        await run_assistant(assistant, "M01", text_of("M01"))
        await answer_assistant(assistant, "M01", "ne")
    asyncio.run(run())
    assert appointments("K006") == []


def test_crash_after_write_does_not_book_twice(tmp_path):
    """Termin je upisan, ali program padne pre nego što to zapamti."""
    path = str(tmp_path / "checkpoints.db")

    async def first():
        async with AsyncSqliteSaver.from_conn_string(path) as saver:
            assistant = make_assistant(saver, after_write=crash)
            await run_assistant(assistant, "M01", text_of("M01"))
            await answer_assistant(assistant, "M01", "da")

    async def second():
        async with AsyncSqliteSaver.from_conn_string(path) as saver:
            return await resume_assistant(make_assistant(saver), "M01")

    with pytest.raises(Crash):
        asyncio.run(first())
    assert len(appointments("K006")) == 1
    assert asyncio.run(second())["status"] == "booked"
    assert len(appointments("K006")) == 1


def test_same_request_from_other_channel():
    """M14 je isti zahtev kao M01, samo mejlom."""
    async def run():
        assistant = make_assistant()
        await run_assistant(assistant, "M01", text_of("M01"))
        await answer_assistant(assistant, "M01", "da")
        return await run_assistant(assistant, "M14", text_of("M14"))
    assert asyncio.run(run())["status"] == "already_booked"
    assert len(appointments("K006")) == 1


def test_both_channels_wait_and_both_confirm():
    async def run():
        assistant = make_assistant()
        await run_assistant(assistant, "M01", text_of("M01"))
        await run_assistant(assistant, "M14", text_of("M14"))
        await answer_assistant(assistant, "M01", "da")
        return await answer_assistant(assistant, "M14", "da")
    assert asyncio.run(run())["status"] == "booked"
    assert len(appointments("K006")) == 1


def test_slot_taken_before_yes_leads_to_offer():
    """Dok je klijent razmišljao o potvrdi, neko drugi je zauzeo termin."""
    async def run():
        assistant = make_assistant()
        await run_assistant(assistant, "M01", text_of("M01"))
        con = db.connect()
        db.book_appointment(con, {"op_key": "drugi", "customer_id": "K001", "hairdresser_id": "marko",
                                  "service": "haircut", "start": "2026-12-15T11:00"})
        con.close()
        return await answer_assistant(assistant, "M01", "da")
    out = asyncio.run(run())
    assert question_for_customer(out)["options"]
    assert appointments("K006") == []


def test_resume_needs_interrupted_conversation():
    async def run():
        assistant = make_assistant()
        await run_assistant(assistant, "M01", text_of("M01"))
        await resume_assistant(assistant, "M01")          # čeka odgovor, nije pao
    with pytest.raises(ValueError):
        asyncio.run(run())


# --- otkazivanje -----------------------------------------------------------
def conversation(*steps):
    """steps: ("M06", None) šalje poruku, ("M06", "da") šalje odgovor."""
    async def run():
        assistant = make_assistant()
        for message_id, answer in steps:
            if answer is None:
                out = await run_assistant(assistant, message_id, text_of(message_id))
            else:
                out = await answer_assistant(assistant, message_id, answer)
        return out
    return asyncio.run(run())


def test_cancel_asks_first():
    out = conversation(("M06", None))
    assert "Otkazivanje termina" in question_for_customer(out)["question"]
    assert len(appointments("K001")) == 1


def test_cancel_after_yes_frees_slot():
    assert conversation(("M06", None), ("M06", "da"))["status"] == "cancelled"
    assert appointments("K001") == []
    con = db.connect()
    assert db.check_slot(con, "ana", "2026-12-15T17:00", "haircut")["status"] == "free"
    con.close()


@pytest.mark.parametrize("answer", ["ne", "18:00"])       # vreme ovde nije jasan odgovor
def test_cancel_without_yes_changes_nothing(answer):
    conversation(("M06", None), ("M06", answer))
    assert len(appointments("K001")) == 1


def test_cancel_again_finds_nothing():
    out = conversation(("M06", None), ("M06", "da"), ("M06", None))
    assert (out["status"], question_for_customer(out)) == ("no_appointment", None)


def test_crash_during_cancel(tmp_path):
    path = str(tmp_path / "checkpoints.db")

    async def first():
        async with AsyncSqliteSaver.from_conn_string(path) as saver:
            assistant = make_assistant(saver, after_write=crash)
            await run_assistant(assistant, "M06", text_of("M06"))
            await answer_assistant(assistant, "M06", "da")

    async def second():
        async with AsyncSqliteSaver.from_conn_string(path) as saver:
            return await resume_assistant(make_assistant(saver), "M06")

    with pytest.raises(Crash):
        asyncio.run(first())
    assert asyncio.run(second())["status"] == "cancelled"
    assert appointments("K001") == []


def test_cancelled_time_can_be_booked_again():
    """Posle otkazivanja isti zahtev mora ponovo da prođe."""
    conversation(("M01", None), ("M01", "da"))
    con = db.connect()
    db.cancel_appointment(con, {"appointment_id": appointments("K006")[0]["id"]})
    con.close()
    assert conversation(("M01", None), ("M01", "da"))["status"] == "booked"
    assert len(appointments("K006")) == 1