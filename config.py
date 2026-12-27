"""Zajednička podešavanja projekta.

U koraku 0 ovde su samo putanje do baze i "današnji" datum.
U koraku 1 ovde dodajemo klasu Limits (granice za guard).
"""
from dataclasses import dataclass
from pathlib import Path

# Folder u kome je ovaj fajl = koren projekta
ROOT = Path(__file__).resolve().parent

# Baza domena: frizeri, usluge, kupci, termini. To je "spoljni svet" agenta.
DOMAIN_DB = ROOT / "domain.db"
# Sačuvana stanja razgovora (checkpointi)
CHECKPOINT_DB = ROOT / "checkpoints.db"

# Koliko sati čekamo odgovor klijenta pre nego što zatvorimo razgovor
ANSWER_HOURS = 24

# "Današnji" datum za ceo sistem.
# Fiksiramo ga da bi testovi bili ponovljivi: "sutra" je uvek 2026-12-15,
# bez obzira na dan kada pokrećeš program. Za pravi rad stavi None,
# pa se koristi stvarni datum.
TODAY = "2026-12-14"   # ponedeljak

# Termini počinju na svakih 15 minuta (09:00, 09:15, 09:30 ...)
SLOT_MINUTES = 15

@dataclass(frozen=True)
class Limits:
    """Granice koje proverava guard"""
    max_steps: int = 8            # najviše poziva modela
    time_budget_s: float = 60.0   # ukupno vreme rada na jednom zahtevu
    call_timeout_s: float = 20.0  # vreme za jedan poziv modela
    token_budget: int = 15_000    # najviše potrošenih tokena
    max_repeats: int = 2          # isti uspešan poziv alata najviše 2 puta
    max_failures: int = 3         # neuspeha zaredom


@dataclass(frozen=True)
class VoteLimits:
    """Granice za glasanje tri verzije."""
    call_timeout_s: float = 20.0  # vreme za odgovor jedne verzije
    token_budget: int = 10_000    # tokeni svih verzija zajedno
    quorum: int = 2               # najmanje toliko verzija mora da odgovori