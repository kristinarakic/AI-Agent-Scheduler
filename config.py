"""Zajednička podešavanja projekta.

U koraku 0 ovde su samo putanje do baze i "današnji" datum.
U koraku 1 ovde dodajemo klasu Limits (granice za guard).
"""
from pathlib import Path

# Folder u kome je ovaj fajl = koren projekta
ROOT = Path(__file__).resolve().parent

# Baza domena: frizeri, usluge, kupci, termini. To je "spoljni svet" agenta.
DOMAIN_DB = ROOT / "domain.db"

# "Današnji" datum za ceo sistem.
# Fiksiramo ga da bi testovi bili ponovljivi: "sutra" je uvek 2026-12-15,
# bez obzira na dan kada pokrećeš program. Za pravi rad stavi None,
# pa se koristi stvarni datum.
TODAY = "2026-12-14"   # ponedeljak

# Termini počinju na svakih 15 minuta (09:00, 09:15, 09:30 ...)
SLOT_MINUTES = 15
