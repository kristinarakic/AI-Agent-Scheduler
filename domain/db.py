"""Baza domena (domain.db) i funkcije koje rade nad njom.

Ovo je "spoljni svet" za agenta: frizeri, usluge, kupci i termini.
Agent ga ne vidi direktno, nego samo preko alata (tools.py).

Ovde nema LLM-a ni LangGraph-a, samo SQL i obična logika.
Zato sve ovde može da se testira bez API ključa.
"""
import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta

import config

# ---------------------------------------------------------------------------
# Šema
# ---------------------------------------------------------------------------
SCHEMA = """
CREATE TABLE IF NOT EXISTS hairdressers (
    id         TEXT PRIMARY KEY,      -- 'ana', 'marko', 'jelena'
    name       TEXT NOT NULL,
    works_from TEXT NOT NULL,         -- '09:00'
    works_to   TEXT NOT NULL,         -- '17:00'
    work_days  TEXT NOT NULL          -- '0,1,2,3,4,5' (0 = ponedeljak)
);

CREATE TABLE IF NOT EXISTS services (
    code         TEXT PRIMARY KEY,    -- 'haircut', 'coloring' ...
    name         TEXT NOT NULL,       -- naziv za korisnika, na srpskom
    duration_min INTEGER NOT NULL,
    price        INTEGER NOT NULL     -- RSD
);

-- Koji frizer radi koju uslugu (nisu svi isti)
CREATE TABLE IF NOT EXISTS hairdresser_services (
    hairdresser_id TEXT REFERENCES hairdressers(id),
    service        TEXT REFERENCES services(code),
    PRIMARY KEY (hairdresser_id, service)
);

CREATE TABLE IF NOT EXISTS customers (
    id    TEXT PRIMARY KEY,           -- 'K001'
    name  TEXT NOT NULL,
    phone TEXT
);

-- Termini su SPOLJNI EFEKAT agenta.
-- op_key: ključ operacije, UNIQUE -> isti zahtev se ne upiše dvaput (korak 6)
-- crc:    kontrolna suma reda (korak 5); za sada NULL
CREATE TABLE IF NOT EXISTS appointments (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    op_key         TEXT UNIQUE,
    customer_id    TEXT REFERENCES customers(id),
    hairdresser_id TEXT REFERENCES hairdressers(id),
    service        TEXT REFERENCES services(code),
    start_at       TEXT NOT NULL,     -- '2026-12-15T17:00'
    end_at         TEXT NOT NULL,
    status         TEXT NOT NULL DEFAULT 'booked',   -- booked / cancelled
    crc            INTEGER
);

-- Poruke koje sistem šalje korisniku (simulacija Vibera/mejla)
CREATE TABLE IF NOT EXISTS outbox (
    op_key      TEXT UNIQUE,
    customer_id TEXT,
    text        TEXT,
    sent_at     TEXT
);

-- Evidencija grešaka
CREATE TABLE IF NOT EXISTS errors (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    at        TEXT,
    thread_id TEXT,
    node      TEXT,
    kind      TEXT,
    detail    TEXT
);
"""


def connect(path=None):
    """Otvara vezu ka bazi. row_factory -> redovi se čitaju kao rečnici."""
    con = sqlite3.connect(path or config.DOMAIN_DB)
    con.row_factory = sqlite3.Row
    return con


def create_tables(con):
    con.executescript(SCHEMA)


# ---------------------------------------------------------------------------
# Pomoćne funkcije za vreme
# ---------------------------------------------------------------------------
def today() -> date:
    if config.TODAY:
        return date.fromisoformat(config.TODAY)
    return date.today()


def parse_time(s: str) -> datetime:
    """'2026-12-15T17:00' -> datetime"""
    return datetime.strptime(s, "%Y-%m-%dT%H:%M")

def format_time(dt: datetime) -> str:
    """datetime -> '2026-12-15T17:00' (bez sekundi, da bi poređenje bilo prosto)"""
    return dt.strftime("%Y-%m-%dT%H:%M")

DAYS = ("ponedeljak", "utorak", "sreda", "četvrtak", "petak", "subota", "nedelja")

def display_time(s: str) -> str:
    """'2026-12-15T17:30' -> '17:30 (utorak, 15.12.)', za ispis klijentu"""
    t = parse_time(s)
    return f"{t:%H:%M} ({DAYS[t.weekday()]}, {t:%d.%m.})"

def overlaps(a_start, a_end, b_start, b_end) -> bool:
    """Dva intervala [start, end) se preklapaju ako jedan počne pre nego što se drugi završi."""
    return a_start < b_end and b_start < a_end


# ---------------------------------------------------------------------------
# Čitanje podataka
# ---------------------------------------------------------------------------
def get_customer(con, customer_id: str):
    r = con.execute("SELECT * FROM customers WHERE id = ?", (customer_id.upper(),)).fetchone()
    return dict(r) if r else None


def get_service(con, code: str):
    r = con.execute("SELECT * FROM services WHERE code = ?", (code,)).fetchone()
    return dict(r) if r else None


def all_services(con):
    return [dict(r) for r in con.execute("SELECT * FROM services ORDER BY code")]


def get_hairdresser(con, hairdresser_id: str):
    r = con.execute("SELECT * FROM hairdressers WHERE id = ?", (hairdresser_id.lower(),)).fetchone()
    return dict(r) if r else None

def all_hairdressers(con):
    return [dict(r) for r in con.execute("SELECT * FROM hairdressers ORDER BY id")]

def hairdressers_for_service(con, code: str):
    q = """SELECT h.* FROM hairdressers h
           JOIN hairdresser_services hs ON hs.hairdresser_id = h.id
           WHERE hs.service = ? ORDER BY h.id"""
    return [dict(r) for r in con.execute(q, (code,))]


def services_of_hairdresser(con, hairdresser_id: str):
    q = """SELECT s.* FROM services s
           JOIN hairdresser_services hs ON hs.service = s.code
           WHERE hs.hairdresser_id = ?"""
    return [dict(r) for r in con.execute(q, (hairdresser_id,))]


def booked_appointments(con, hairdresser_id: str, day: date):
    q = """SELECT * FROM appointments
           WHERE hairdresser_id = ? AND status = 'booked' AND substr(start_at, 1, 10) = ?
           ORDER BY start_at"""
    return [dict(r) for r in con.execute(q, (hairdresser_id, day.isoformat()))]


def customer_appointments(con, customer_id: str):
    q = """SELECT id, hairdresser_id, service, start_at, end_at, status FROM appointments
           WHERE customer_id = ? AND status = 'booked' AND start_at >= ? ORDER BY start_at"""
    return [dict(r) for r in con.execute(q, (customer_id.upper(), today().isoformat()))]


# ---------------------------------------------------------------------------
# Logika slobodnih termina (najvažniji deo domena)
# ---------------------------------------------------------------------------
def _working_hours(h: dict, day: date) -> tuple[datetime, datetime]:
    start = datetime.combine(day, datetime.strptime(h["works_from"], "%H:%M").time())
    end = datetime.combine(day, datetime.strptime(h["works_to"], "%H:%M").time())
    return start, end


def check_slot(con, hairdresser_id: str, start: str, service_code: str) -> dict:
    """Da li frizer može da primi uslugu koja počinje u 'start'?

    Vraća {"status": ...} sa jednim od:
    free, busy, outside_hours, day_off, service_not_offered,
    in_past, unknown_hairdresser, unknown_service
    """
    h = get_hairdresser(con, hairdresser_id)
    if h is None:
        return {"status": "unknown_hairdresser"}
    s = get_service(con, service_code)
    if s is None:
        return {"status": "unknown_service"}
    if service_code not in {x["code"] for x in services_of_hairdresser(con, h["id"])}:
        return {"status": "service_not_offered"}

    begin = parse_time(start)
    if begin.minute % config.SLOT_MINUTES != 0:
        return {"status": "not_on_grid"}   # npr. 18:07
    end = begin + timedelta(minutes=s["duration_min"])
    if begin.date() <= today():            # zakazujemo najranije za sutra
        return {"status": "in_past"}
    if str(begin.weekday()) not in h["work_days"].split(","):
        return {"status": "day_off"}

    opens, closes = _working_hours(h, begin.date())
    if begin < opens or end > closes:
        return {"status": "outside_hours"}

    for a in booked_appointments(con, h["id"], begin.date()):
        if overlaps(begin, end, parse_time(a["start_at"]), parse_time(a["end_at"])):
            return {"status": "busy", "until": a["end_at"]}

    return {"status": "free", "hairdresser_id": h["id"], "start": format_time(begin),
            "end": format_time(end), "duration_min": s["duration_min"]}


def free_slots(con, service_code: str, day: date, hairdresser_id: str | None = None,
               after: str | None = None, limit: int = 8) -> list[dict]:
    """Lista slobodnih početaka za uslugu tog dana.

    after: '17:00' -> samo termini od 17:00 nadalje (za "posle 5")
    limit: ograničenje dužine liste, da ne trošimo tokene modela
    """
    candidates = hairdressers_for_service(con, service_code)
    if hairdresser_id:
        candidates = [h for h in candidates if h["id"] == hairdresser_id.lower()]

    result = []
    for h in candidates:
        t, closes = _working_hours(h, day)
        while t < closes:
            if after is None or t.strftime("%H:%M") >= after:
                c = check_slot(con, h["id"], format_time(t), service_code)
                if c["status"] == "free":
                    result.append({"hairdresser_id": h["id"], "hairdresser": h["name"],
                                   "start": format_time(t)})
            t += timedelta(minutes=config.SLOT_MINUTES)

    result.sort(key=lambda r: (r["start"], r["hairdresser_id"]))
    return result[:limit]

# ---------------------------------------------------------------------------
# Upis termina
# ---------------------------------------------------------------------------
def find_by_key(con, op_key: str):
    """Termin sa tim ključem operacije, ili None ako još nije upisan."""
    r = con.execute("SELECT * FROM appointments WHERE op_key = ?", (op_key,)).fetchone()
    return dict(r) if r else None


def book_appointment(con, intent: dict) -> dict:
    """Upisuje termin tačno jednom, ma koliko puta bila pozvana sa istim ključem.

    Vraća {"status": "booked", "appointment": ...} ili {"status": "taken"}.
    """
    con.execute("BEGIN IMMEDIATE")          # dok ne završimo, niko drugi ne može da upisuje
    try:
        existing = find_by_key(con, intent["op_key"])
        if existing:
            return {"status": "booked", "appointment": existing}

        slot = check_slot(con, intent["hairdresser_id"], intent["start"], intent["service"])
        if slot["status"] != "free":
            return {"status": "taken"}
        con.execute("""INSERT INTO appointments
                       (op_key, customer_id, hairdresser_id, service, start_at, end_at)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (intent["op_key"], intent["customer_id"], slot["hairdresser_id"],
                     intent["service"], slot["start"], slot["end"]))
        con.commit()
        return {"status": "booked", "appointment": find_by_key(con, intent["op_key"])}
    finally:
        con.rollback()                      # posle commit-a ne radi ništa

def find_appointment(con, customer_id: str, service: str, start: str):
    """Zakazan termin tog klijenta, ili None ako ga nema."""
    r = con.execute("""SELECT * FROM appointments WHERE customer_id = ? AND service = ?
                       AND start_at = ? AND status = 'booked'""",
                    (customer_id, service, start)).fetchone()
    return dict(r) if r else None


def cancel_appointment(con, intent: dict) -> dict:
    """Otkazuje termin. Sme da se ponovi: otkazan termin ostaje otkazan."""
    con.execute("UPDATE appointments SET status = 'cancelled', op_key = NULL WHERE id = ?",
                (intent["appointment_id"],))
    con.commit()
    return {"status": "cancelled"}

# ---------------------------------------------------------------------------
# Evidencija grešaka
# ---------------------------------------------------------------------------
def log_error(thread_id: str, node: str, kind: str, detail: str):
    """Upisuje jednu grešku u tabelu errors."""
    with closing(connect()) as con:
        con.execute(
            "INSERT INTO errors (at, thread_id, node, kind, detail) VALUES (?, ?, ?, ?, ?)",
            (datetime.now().isoformat(timespec="seconds"), thread_id, node, kind, detail),
        )
        con.commit()