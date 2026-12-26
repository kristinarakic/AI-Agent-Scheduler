"""Slobodni termini koje nudimo klijentu. Bez LLM-a."""
from contextlib import closing

from domain import db

MAX_OPTIONS = 3


def find_options(fields: dict) -> list:
    """Traži termine od željenog vremena do kraja tog dana.

    Prvo kod željenog frizera, a ako on nema mesta, kod ostalih.
    """
    begin = db.parse_time(fields["start"] or fields["after"])
    day, time = begin.date(), begin.strftime("%H:%M")
    wanted = fields["hairdresser_id"]

    with closing(db.connect()) as con:
        options = db.free_slots(con, fields["service"], day, wanted, time, MAX_OPTIONS)
        if not options and wanted:
            options = db.free_slots(con, fields["service"], day, None, time, MAX_OPTIONS)
    return options