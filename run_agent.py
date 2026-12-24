"""Pokretanje planera na testnim porukama.

    py run_agent.py                                     simulirani model
    py run_agent.py --faults                            sa ubačenim greškama
    py run_agent.py --model groq:openai/gpt-oss-120b    pravi model

Izdvajanje iz teksta poruke dolazi u koraku 2, pa ovde zahtev pravimo
od očekivanog odgovora iz messages.py.
"""
import argparse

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
    llm = RealLLM(options.model, config.Limits())
elif options.faults:
    llm = MockLLM(options.seed, p_timeout=0.15, p_error=0.15, p_loop=0.15, p_wrong_answer=0.1)
else:
    llm = MockLLM()

for m in MESSAGES:
    if m.expected is None or m.expected[1] == "cancel":   # otkazivanje ne traži termin
        continue
    _, action, service, start, _ = m.expected
    out = run_planner(llm, m.id, {"action": action, "service": service, "start": start})

    print(f"\n{m.id} {service} {start}")
    for h in out["history"]:
        print(f"   {'ok    ' if h['ok'] else 'GREŠKA'} {h['tool']}({h['args']})")
    print(f"   status={out['status']} koraka={out['steps']} tokena={out['tokens']} "
          f"grešaka={out['detected_errors']}")
    print(f"   odgovor: {out['answer']}")