"""Razgovor u više pokretanja: sistem pita, a klijent odgovara kasnije.

    py chat.py M17               pošalji poruku; sistem ponudi termine i stane
    py chat.py M17 --answer 2    nastavi istu poruku: klijent bira drugi termin
    py chat.py M17 --answer da   klijent potvrđuje
    py chat.py M09 --mistake     sve verzije pogrešno razumeju "pola šest"

Između pokretanja program ne radi, a stanje čeka u checkpoints.db.
"""
import argparse
import asyncio
import os
from contextlib import closing
from datetime import datetime, timedelta, timezone

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

import config
from agent.assistant import (answer_assistant, build_assistant, close_if_expired,
                             question_for_customer, run_assistant, resume_assistant)
from agent.extraction import MockExtractor
from agent.llm import MockLLM
from agent.versions import mock_versions
from domain import db
from messages import MESSAGES

parser = argparse.ArgumentParser()
parser.add_argument("message_id", choices=[m.id for m in MESSAGES])
parser.add_argument("--answer")
parser.add_argument("--mistake", action="store_true")
parser.add_argument("--check", action="store_true", help="zatvori razgovor ako je rok prošao")
parser.add_argument("--later", type=float, default=0, help="pravimo se da je prošlo ovoliko sati")
parser.add_argument("--crash", action="store_true", help="ugasi program odmah posle upisa")
parser.add_argument("--resume", action="store_true", help="nastavi posle pada")
options = parser.parse_args()

def crash():
    print("*** program je pao posle upisa u bazu ***", flush=True)
    os._exit(1)                             # kao nestanak struje: ništa se ne završava uredno


def print_appointments(customer_id):
    """Šta stvarno piše u bazi salona."""
    with closing(db.connect()) as con:
        for a in db.customer_appointments(con, customer_id):
            print(f"U bazi:  #{a['id']} {a['service']}, {db.display_time(a['start_at'])} - {a['hairdresser_id']}")

async def main():
    now = datetime.now(timezone.utc) + timedelta(hours=options.later)

    message = next(m for m in MESSAGES if m.id == options.message_id)
    async with AsyncSqliteSaver.from_conn_string(str(config.CHECKPOINT_DB)) as checkpointer:
        versions = mock_versions(faults=False)
        if options.mistake:                 # ista greška u sve tri: glasanje je ne hvata
            versions = [(name, MockExtractor(p_half=1)) for name, _ in versions]
        assistant = build_assistant(versions, MockLLM(), checkpointer=checkpointer, after_write=crash if options.crash else None)
        if options.check:
            out = await close_if_expired(assistant, message.id, now)
            if out is None:
                print("Nema šta da se zatvori.")
                return
        elif options.resume:
            out = await resume_assistant(assistant, message.id)
        elif options.answer is None:
            print(f"Klijent: {message.text}")
            out = await run_assistant(assistant, message.id, message.text)
        else:
            print(f"Klijent: {options.answer}")
            out = await answer_assistant(assistant, message.id, options.answer, now)

    question = question_for_customer(out)
    if question:
        print(f"Sistem:  {question['question']}")
        for i, o in enumerate(question["options"], start=1):
            print(f"         {i}. {db.display_time(o['start'])} - {o['hairdresser']}")
        print(f"         ({question['help']})")
    else:
        print(f"Status:  {out['status']}\nPredlog: {out['proposal']}")
        if out["fields"]["customer_id"]:
            print_appointments(out["fields"]["customer_id"])


asyncio.run(main())