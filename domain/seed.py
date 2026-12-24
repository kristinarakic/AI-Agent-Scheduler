"""Pravi domain.db od nule i puni je početnim podacima.

Pokretanje (iz foldera hairdresser_agent):
    py -m domain.seed

Svako pokretanje briše staru bazu, pa uvek krećeš od istog stanja.
To je važno za merenje u koraku 8: isti podaci -> uporedivi rezultati.
"""
from datetime import datetime, timedelta

import config
from domain import db

# (id, ime, radi od, radi do, radni dani: 0=pon ... 6=ned)
HAIRDRESSERS = [
    ("ana",    "Ana",    "12:00", "20:00", "0,1,2,3,4,5"),   # popodnevna smena
    ("marko",  "Marko",  "09:00", "17:00", "0,1,2,3,4"),     # ne radi subotom
    ("jelena", "Jelena", "09:00", "20:00", "1,2,3,4,5"),     # ne radi ponedeljkom
]

# (šifra, naziv za korisnika, trajanje u minutima, cena u RSD)
SERVICES = [
    ("haircut",    "Šišanje",           30, 1500),
    ("beard",      "Uređivanje brade",  20,  800),
    ("blowdry",    "Feniranje",         30, 1200),
    ("coloring",   "Farbanje",         120, 4500),
    ("highlights", "Pramenovi",        150, 6000),
]

# Ko šta radi. Namerno nisu svi isti: Marko ne farba, Ana ne radi bradu.
HAIRDRESSER_SERVICES = [
    ("ana", "haircut"), ("ana", "blowdry"), ("ana", "coloring"),
    ("marko", "haircut"), ("marko", "beard"),
    ("jelena", "haircut"), ("jelena", "blowdry"), ("jelena", "coloring"),
    ("jelena", "highlights"),
]

CUSTOMERS = [
    ("K001", "Milica Petrović",    "061 111 2233"),
    ("K002", "Stefan Jovanović",   "062 222 3344"),
    ("K003", "Ivana Nikolić",      "063 333 4455"),
    ("K004", "Nikola Marković",    "064 444 5566"),
    ("K005", "Jovana Ilić",        "065 555 6677"),
    ("K006", "Luka Đorđević",      "066 666 7788"),
    ("K007", "Teodora Stojanović", "060 777 8899"),
    ("K008", "Marko Pavlović",     "061 888 9900"),
    ("K009", "Ana Kostić",         "062 999 0011"),
    ("K010", "Petar Živković",     "063 000 1122"),
    ("K017", "Sara Tomić",         "064 171 7171"),
]

# Postojeći termini, da raspored ne bude prazan. (kupac, frizer, usluga, početak)
EXISTING_APPOINTMENTS = [
    ("K001", "ana",    "haircut",  "2026-12-15T17:00"),
    ("K002", "marko",  "haircut",  "2026-12-15T09:00"),
    ("K003", "jelena", "coloring", "2026-12-15T10:00"),
    ("K004", "jelena", "haircut",  "2026-12-15T17:00"),
    ("K005", "ana",    "coloring", "2026-12-16T14:00"),
]


def populate(path=None):
    path = path or config.DOMAIN_DB
    if path.exists():
        path.unlink()

    con = db.connect(path)
    db.create_tables(con)
    con.executemany("INSERT INTO hairdressers VALUES (?, ?, ?, ?, ?)", HAIRDRESSERS)
    con.executemany("INSERT INTO services VALUES (?, ?, ?, ?)", SERVICES)
    con.executemany("INSERT INTO hairdresser_services VALUES (?, ?)", HAIRDRESSER_SERVICES)
    con.executemany("INSERT INTO customers VALUES (?, ?, ?)", CUSTOMERS)

    duration = {code: minutes for code, _, minutes, _ in SERVICES}
    for customer_id, hairdresser_id, service, start in EXISTING_APPOINTMENTS:
        end = datetime.fromisoformat(start) + timedelta(minutes=duration[service])
        con.execute(
            """INSERT INTO appointments (customer_id, hairdresser_id, service, start_at, end_at)
               VALUES (?, ?, ?, ?, ?)""",
            (customer_id, hairdresser_id, service, start, db.format_time(end)),
        )
    con.commit()
    con.close()
    return path


if __name__ == "__main__":
    p = populate()
    print(f"Napravljena baza: {p}")
    print(f"  frizera: {len(HAIRDRESSERS)}, usluga: {len(SERVICES)}, "
          f"kupaca: {len(CUSTOMERS)}, termina: {len(EXISTING_APPOINTMENTS)}")
