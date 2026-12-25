"""Merenje: da li glasanje smanjuje broj tihih grešaka?

    py measure.py --runs 30

Poredi jednu verziju, tri iste (TMR) i tri različite (N-version).
Radi nad privremenom bazom, tvoja domain.db se ne menja.

tačno       - tačni podaci, ili pitanje kod nejasne poruke
tiha        - sistem misli da je sve u redu, a podaci su pogrešni
bez potrebe - pita ili staje, a poruka je bila jasna
"""
import argparse
import asyncio
import tempfile
from collections import Counter
from contextlib import closing
from pathlib import Path

import config
from agent.extraction import FIELDS
from agent.versions import mock_versions, same_versions
from agent.voting import missing_fields, run_voting
from domain import db, seed
from messages import MESSAGES

LIMITS = config.VoteLimits(call_timeout_s=0.05)


def outcome(message, answer) -> str:
    """answer: torka ako sistem prihvata podatke, None ako pita ili staje."""
    if answer == message.expected:          # None == None: nejasna poruka, sistem pita
        return "tačno"
    return "bez potrebe" if answer is None else "tiha"


def single(answer):
    """Šta bi sistem uradio da ima samo ovu jednu verziju."""
    if answer is None or missing_fields(dict(zip(FIELDS, answer)), []):
        return None
    return answer


async def measure(make_versions, runs):
    one, voted = Counter(), Counter()
    for run in range(runs):
        for i, m in enumerate(MESSAGES):
            versions = make_versions(1000 * run + 10 * i)
            out = await run_voting(versions, m.id, m.text, LIMITS)
            first = versions[0][0]
            one[outcome(m, single(out["answers"][first]))] += 1
            voted[outcome(m, tuple(out["vote"].values()) if out["status"] == "ok" else None)] += 1
    return one, voted


def show(name, counts):
    total = sum(counts.values())
    print(f"{name:24}" + "".join(f"{counts[k] / total:>13.1%}" for k in ("tačno", "tiha", "bez potrebe")))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=30)
    runs = parser.parse_args().runs

    config.DOMAIN_DB = Path(tempfile.mkdtemp()) / "measure.db"
    seed.populate()

    _, tmr = asyncio.run(measure(same_versions, runs))
    with closing(db.connect()) as con:      # evidenciju grešaka brojimo samo za N-version
        con.execute("DELETE FROM errors")
        con.commit()
    one, nvp = asyncio.run(measure(mock_versions, runs))

    print(f"{runs} x {len(MESSAGES)} poruka\n")
    print(f"{'':24}{'tačno':>13}{'tiha':>13}{'bez potrebe':>13}")
    show("jedna verzija", one)
    show("tri iste (TMR)", tmr)
    show("tri različite (N-v.)", nvp)

    print("\nEvidencija grešaka (N-version):")
    with closing(db.connect()) as con:
        for r in con.execute("SELECT kind, COUNT(*) n FROM errors GROUP BY kind ORDER BY n DESC"):
            print(f"   {r['kind']:16}{r['n']:>5}")


if __name__ == "__main__":
    main()