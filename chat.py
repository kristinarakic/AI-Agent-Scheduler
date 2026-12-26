"""Razgovor u dva pokretanja: sistem pita, a klijent odgovara kasnije.

    py chat.py M17               pošalji poruku; sistem ponudi termine i stane
    py chat.py M17 --answer 2    nastavi istu poruku: klijent bira drugi termin

Između ta dva pokretanja program ne radi, a stanje čeka u checkpoints.db.
"""
import argparse
import asyncio

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

import config
from agent.assistant import answer_assistant, build_assistant, question_for_customer, run_assistant
from agent.llm import MockLLM
from agent.versions import mock_versions
from domain import db
from messages import MESSAGES

parser = argparse.ArgumentParser()
parser.add_argument("message_id", choices=[m.id for m in MESSAGES])
parser.add_argument("--answer")
options = parser.parse_args()


async def main():
    message = next(m for m in MESSAGES if m.id == options.message_id)
    async with AsyncSqliteSaver.from_conn_string(str(config.CHECKPOINT_DB)) as checkpointer:
        assistant = build_assistant(mock_versions(faults=False), MockLLM(), checkpointer=checkpointer)
        if options.answer is None:
            print(f"Klijent: {message.text}")
            out = await run_assistant(assistant, message.id, message.text)
        else:
            print(f"Klijent: {options.answer}")
            out = await answer_assistant(assistant, message.id, options.answer)

    question = question_for_customer(out)
    if question:
        print(f"Sistem:  {question['question']}")
        for i, o in enumerate(question["options"], start=1):
            print(f"         {i}. {db.display_time(o['start'])} - {o['hairdresser']}")
        print("         0. ništa od toga")
    else:
        print(f"Status:  {out['status']}\nPredlog: {out['proposal']}")


asyncio.run(main())