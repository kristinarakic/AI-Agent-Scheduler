"""Testovi domena. Pokretanje: py -m pytest -q

Svaki test pravi svoju privremenu bazu (tmp_path), pa testovi
ne diraju tvoju domain.db i ne zavise jedan od drugog.
"""
from datetime import date

import pytest

import config
from domain import db, seed, tools

@pytest.fixture
def con(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    monkeypatch.setattr(config, "DOMAIN_DB", path)
    seed.populate(path)
    c = db.connect(path)
    yield c
    c.close()


def test_busy_slot(con):
    assert db.check_slot(con, "ana", "2026-12-15T17:00", "haircut")["status"] == "busy"


def test_long_service_overlap(con):
    # Jelena ima farbanje 10:00-12:00; šišanje u 11:45 se preklapa
    assert db.check_slot(con, "jelena", "2026-12-15T11:45", "haircut")["status"] == "busy"
    # a u 12:00 je slobodno (interval je [start, end))
    assert db.check_slot(con, "jelena", "2026-12-15T12:00", "haircut")["status"] == "free"


def test_service_must_fit_working_hours(con):
    assert db.check_slot(con, "ana", "2026-12-15T19:00", "coloring")["status"] == "outside_hours"


def test_day_off_and_service_not_offered(con):
    assert db.check_slot(con, "marko", "2026-12-19T10:00", "beard")["status"] == "day_off"
    assert db.check_slot(con, "marko", "2026-12-15T10:00", "coloring")["status"] == "service_not_offered"


def test_no_booking_today_or_in_past(con):
    assert db.check_slot(con, "ana", "2026-12-14T15:00", "haircut")["status"] == "in_past"


def test_free_slots_after(con):
    slots = db.free_slots(con, "haircut", date(2026, 12, 15), after="17:00")
    assert slots and all(s["start"] >= "2026-12-15T17:00" for s in slots)
    assert {"hairdresser_id": "ana", "hairdresser": "Ana", "start": "2026-12-15T17:00"} not in slots

    
def test_bad_time_formats(con):
    ask = {"hairdresser_id": "ana", "service": "haircut"}
    assert tools.check_slot.invoke({**ask, "start": "2026-12-16T12:00+01:00"})["status"] == "bad_format"
    assert tools.check_slot.invoke({**ask, "start": "2026-12-15T18:07"})["status"] == "not_on_grid"


def test_free_slots_accepts_short_time(con):
    ask = {"service": "haircut", "day": "2026-12-16"}
    short = tools.free_slots.invoke({**ask, "after": "9:00"})
    assert short and short == tools.free_slots.invoke({**ask, "after": "09:00"})
