"""Alati koje agent (planer) sme da poziva.

Svaki alat je obična Python funkcija sa dekoratorom @tool.
@tool od imena, docstring-a i tipova parametara pravi JSON opis
koji se šalje modelu (V00, slajd 11). Model iz tog opisa zna:
  - kako se alat zove,
  - čemu služi (docstring!),
  - koje parametre prima.
Zato je docstring pisan za MODEL, kratko i precizno (na engleskom,
kao i ostali nazivi u kodu).

VAŽNO: svi alati ovde samo ČITAJU. Nijedan ne upisuje termin.
Upis je spoljni efekat i radi ga običan kod u čvoru 'book' (korak 6),
iza ključa operacije. Tako agentska petlja može da ponovi poziv bez rizika
da napravi dupli termin.
"""
from contextlib import closing
from datetime import date, datetime
from langchain_core.tools import tool

from domain import db


@tool
def find_customer(customer_id: str) -> dict:
    """Return customer data (name, phone) and their upcoming booked appointments.
    customer_id is a code like 'K001'."""
    with closing(db.connect()) as con:      # closing: veza se uvek zatvori
        c = db.get_customer(con, customer_id)
        if c is None:
            return {"error": f"Customer {customer_id} does not exist."}
        c["appointments"] = db.customer_appointments(con, customer_id)
        return c


@tool
def list_services() -> list[dict]:
    """Return all salon services: code, name, duration in minutes and price in RSD.
    Other tools expect the service CODE (e.g. 'haircut', 'coloring')."""
    with closing(db.connect()) as con:
        return db.all_services(con)


@tool
def free_slots(service: str, day: str, hairdresser_id: str | None = None,
               after: str | None = None) -> list[dict] | dict:
    """Return up to 8 free start times for a service on a given day.
    service: service code (e.g. 'haircut').
    day: 'YYYY-MM-DD'.
    hairdresser_id: optional, only this hairdresser ('ana', 'marko', 'jelena').
    after: optional, only slots starting at or after this time, 'HH:MM'."""
    with closing(db.connect()) as con:
        if db.get_service(con, service) is None:
            return {"error": f"Unknown service '{service}'. Call list_services."}
        try:
            d = date.fromisoformat(day)
        except ValueError:
            return {"error": f"Day '{day}' is not in YYYY-MM-DD format."}
        if after:
            try:
                after = datetime.strptime(after, "%H:%M").strftime("%H:%M")   # '9:00' -> '09:00'
            except ValueError:
                return {"error": f"Time '{after}' is not in HH:MM format."}
        return db.free_slots(con, service, d, hairdresser_id, after)


@tool
def check_slot(hairdresser_id: str, start: str, service: str) -> dict:
    """Check whether a hairdresser can take a service starting at 'start'.
    start: 'YYYY-MM-DDTHH:MM', e.g. '2026-12-15T17:30'.
    Returns status: free, busy, outside_hours, day_off, service_not_offered,
    in_past, not_on_grid (starts must be on a 15 min step), unknown_hairdresser
    or unknown_service."""
    with closing(db.connect()) as con:
        try:
            return db.check_slot(con, hairdresser_id, start, service)
        except ValueError:
            return {"status": "bad_format", "error": f"'{start}' is not YYYY-MM-DDTHH:MM."}


# Lista koju u koraku 1 dajemo modelu (bind_tools) i ToolNode-u
ALL_TOOLS = [find_customer, list_services, free_slots, check_slot]
