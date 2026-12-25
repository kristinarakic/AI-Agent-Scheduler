"""Pokretanje planera na testnim porukama.

    py run_agent.py                                     simulirani model
    py run_agent.py --faults                            sa ubačenim greškama
    py run_agent.py --model groq:openai/gpt-oss-120b    pravi model

Izdvajanje iz teksta poruke dolazi u koraku 2, pa ovde zahtev pravimo
od očekivanog odgovora iz messages.py.
"""
import argparse
import asyncio

import config
from agent.llm import MockLLM, RealLLM
from agent.planner import run_planner
from messages import MESSAGES

parser = argparse.ArgumentParser()
parser.add_argument("--model")
parser.add_argument("--faults", action="store_true")
parser.add_argument("--seed", type=int, default=1)
options = parser.parse_args()

if not config.DOMAIN_DB.exists():
    raise SystemExit("Nema baze. Prvo pokreni: py -m domain.seed")

if options.model:
    limits = config.Limits()
else:
    limits = config.Limits(call_timeout_s=0.5)     # Mock odgovara odmah, ne čekamo 20 s


def make_llm(i):
    """Nov model za svaku poruku, da greška u jednoj ne utiče na ostale."""
    if options.model:
        return RealLLM(options.model, limits)
    if options.faults:
        return MockLLM(options.seed + 10 * i, p_timeout=0.15, p_error=0.15,
                       p_loop=0.15, p_wrong_answer=0.1)
    return MockLLM()


for i, m in enumerate(MESSAGES):
    if m.expected is None or m.expected[1] == "cancel":   # otkazivanje ne traži termin
        continue
    _, action, service, start, _ = m.expected
    request = {"action": action, "service": service, "start": start}
    out = asyncio.run(run_planner(make_llm(i), m.id, request, limits))

    print(f"\n{m.id} {service} {start}")
    for h in out["history"]:
        print(f"   {'ok    ' if h['ok'] else 'GREŠKA'} {h['tool']}({h['args']})")
    print(f"   status={out['status']} koraka={out['steps']} tokena={out['tokens']} "
          f"grešaka={out['detected_errors']}")
    print(f"   odgovor: {out['answer']}")