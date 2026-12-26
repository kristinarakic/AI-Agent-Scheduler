"""Testovi izdvajanja podataka iz poruke. Bez API ključa."""
import asyncio
import json

import pytest

import config
from agent.extraction import FIELDS, MockExtractor, parse_extraction
from domain import seed
from messages import MESSAGES

M01 = MESSAGES[0]
M09 = next(m for m in MESSAGES if m.id == "M09")      # "pola šest popodne"
M11 = next(m for m in MESSAGES if m.id == "M11")      # "posle 5"


@pytest.fixture(autouse=True)
def database(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    monkeypatch.setattr(config, "DOMAIN_DB", path)
    seed.populate(path)


def extract(extractor, message):
    text, _ = asyncio.run(extractor.extract(message.text))
    return parse_extraction(text)


def as_text(**changes):
    return json.dumps({**dict(zip(FIELDS, M01.expected)), **changes})


# --- provera odgovora ------------------------------------------------------
def test_same_answer_in_different_form():
    text = "<think>hm {x}</think>Evo: ```json\n" + as_text(customer_id=" k006 ") + "\n```"
    assert parse_extraction(text) == M01.expected


@pytest.mark.parametrize("bad", [
    "ne znam",
    as_text(service="masaza"),
    as_text(action="kupi"),
    as_text(start="sutra u 11"),
])
def test_bad_answer_is_rejected(bad):
    with pytest.raises(ValueError):
        parse_extraction(bad)


# --- simulirana verzija ----------------------------------------------------
def test_mock_without_faults_is_correct():
    for m in MESSAGES:
        assert extract(MockExtractor(), m) == (m.expected or m.partial), m.id

def test_after_is_dropped_when_time_is_exact():
    assert parse_extraction(as_text(after="2026-12-15T10:00")) == M01.expected

def test_mock_faults():
    assert extract(MockExtractor(p_half=1), M09)[3] == "2026-12-15T18:30"    # tačno je 17:30
    assert extract(MockExtractor(), M11)[3] is None                          # "posle 5"
    assert extract(MockExtractor(p_guess=1), M11)[3] is not None             # izmislio je vreme