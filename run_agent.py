"""Ceo sistem na testnim porukama: poruka -> glasanje -> planer -> predlog.

    py run_agent.py             simulirani modeli, bez grešaka
    py run_agent.py --faults    simulirani modeli sa greškama
    py run_agent.py --real      pravi modeli (potreban GROQ_API_KEY)
"""
import argparse
import asyncio

import config
from agent.assistant import build_assistant, run_assistant
from agent.llm import MockLLM, RealLLM
from agent.versions import REAL_MODELS, mock_versions, real_versions
from domain import db
from messages import MESSAGES

parser = argparse.ArgumentParser()
parser.add_argument("--faults", action="store_true")
parser.add_argument("--real", action="store_true")
parser.add_argument("--seed", type=int, default=1)
options = parser.parse_args()

if not config.DOMAIN_DB.exists():
    raise SystemExit("Nema baze. Prvo pokreni: py -m domain.seed")


def make_assistant(i):
    """Novi modeli za svaku poruku, da greška u jednoj ne utiče na ostale."""
    if options.real:
        limits = config.Limits()
        return build_assistant(real_versions(), RealLLM(REAL_MODELS[0], limits),
                               planner_limits=limits)
    seed = options.seed + 10 * i
    faults = dict(p_timeout=0.1, p_error=0.1, p_loop=0.1, p_wrong_answer=0.1) if options.faults else {}
    # Mock odgovara odmah, pa ne čekamo 20 s da istekne vreme
    return build_assistant(mock_versions(seed, options.faults), MockLLM(seed, **faults),
                           config.VoteLimits(call_timeout_s=0.5), config.Limits(call_timeout_s=0.5))


async def main():
    for i, m in enumerate(MESSAGES):
        out = await run_assistant(make_assistant(i), m.id, m.text)
        print(f"\n{m.id} {m.text}")
        print(f"   podaci:  {tuple(out['fields'].values())}")
        print(f"   status:  {out['status']}", end="")
        if out["disputed"] or out["missing"]:
            print(f"   sporno: {out['disputed']}   nedostaje: {out['missing']}", end="")
        print()
        if out["proposal"]:
            print(f"   predlog: {out['proposal']}")
        for option in out["options"]:
            print(f"   nudimo:  {db.display_time(option['start'])} - {option['hairdresser']}")


asyncio.run(main())