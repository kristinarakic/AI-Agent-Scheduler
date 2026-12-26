"""Testovi glasanja: po jedan za svaki status. Bez API ključa."""
import asyncio
import json
import time

import pytest

import config
from agent.extraction import FIELDS
from agent.voting import run_voting
from config import VoteLimits
from domain import db, seed

GOOD = ("K006", "book", "haircut", "2026-12-15T11:00", None, None, None)

@pytest.fixture(autouse=True)
def database(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    monkeypatch.setattr(config, "DOMAIN_DB", path)
    seed.populate(path)


class FixedExtractor:
    """Uvek vraća isti, unapred zadat odgovor (ili baca grešku)."""
    def __init__(self, answer, delay=0.0):
        self.answer, self.delay = answer, delay

    async def extract(self, text):
        await asyncio.sleep(self.delay)
        if isinstance(self.answer, Exception):
            raise self.answer
        return json.dumps(dict(zip(FIELDS, self.answer))), 100


def run(*answers, limits=None, delay=0.0):
    versions = [(f"v{i}", FixedExtractor(a, delay)) for i, a in enumerate(answers)]
    return asyncio.run(run_voting(versions, "t", "poruka", limits))


def changed(**changes):
    return tuple({**dict(zip(FIELDS, GOOD)), **changes}.values())


def error_kinds():
    con = db.connect()
    kinds = [r["kind"] for r in con.execute("SELECT kind FROM errors ORDER BY id")]
    con.close()
    return kinds


# --- većina postoji --------------------------------------------------------
def test_all_agree():
    out = run(GOOD, GOOD, GOOD)
    assert out["status"] == "ok"
    assert tuple(out["vote"].values()) == GOOD
    assert out["tokens"] == 300                          # sabrano iz sve tri verzije


def test_one_wrong_answer_is_masked():
    out = run(GOOD, changed(start="2026-12-15T12:00"), GOOD)
    assert out["status"] == "ok"
    assert tuple(out["vote"].values()) == GOOD


def test_one_failed_version_is_masked():
    out = run(GOOD, TimeoutError("spor"), GOOD)
    assert (out["status"], out["detected_errors"]) == ("ok", 1)
    assert error_kinds() == ["TimeoutError"]


def test_common_mistake_wins():
    """Slabost N-version: ista greška u dve verzije dobija većinu."""
    wrong = changed(start="2026-12-15T12:00")
    out = run(wrong, wrong, GOOD)
    assert (out["status"], out["vote"]["start"]) == ("ok", "2026-12-15T12:00")


# --- rezultat se ne prihvata -----------------------------------------------
def test_no_majority_says_which_field():
    out = run(GOOD, changed(start="2026-12-15T12:00"), changed(start="2026-12-15T13:00"))
    assert (out["status"], out["disputed"]) == ("no_majority", ["start"])
    assert out["vote"]["service"] == "haircut"           # ostala polja su jasna


def test_agreed_that_time_is_missing():
    vague = changed(start=None)
    out = run(vague, vague, vague)
    assert (out["status"], out["missing"]) == ("incomplete", ["start"])


def test_no_quorum():
    out = run(GOOD, TimeoutError("spor"), ConnectionError("nema mreže"))
    assert out["status"] == "no_quorum"


def test_token_budget():
    assert run(GOOD, GOOD, GOOD, limits=VoteLimits(token_budget=299))["status"] == "token_budget"


# --- graf ------------------------------------------------------------------
def test_versions_run_at_the_same_time():
    begin = time.monotonic()
    run(GOOD, GOOD, GOOD, delay=0.5)
    assert time.monotonic() - begin < 1.2                # jedna za drugom bi trajale 1,5 s


def test_needs_three_versions():
    with pytest.raises(ValueError):
        run(GOOD, GOOD)