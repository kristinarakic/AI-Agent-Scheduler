"""Izdvajanje podataka iz poruke korisnika.

    "Ovde K006. Može šišanje sutra u 11h?"
        -> ("K006", "book", "haircut", "2026-12-15T11:00", None)

Svaka verzija ima istu metodu:  extract(text) -> (odgovor kao tekst, tokeni)

MockExtractor  - simulirana verzija sa namernim greškama
RealExtractor  - pravi model
"""
import asyncio
import json
import random
from contextlib import closing
from datetime import timedelta
from typing import Literal

from langchain.chat_models import init_chat_model
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel

from agent.llm import LLMError
from domain import db
from messages import MESSAGES

# Isti redosled kao u messages.py
FIELDS = ("customer_id", "action", "service", "start", "old_start", "hairdresser_id", "after")

# ---------------------------------------------------------------------------
# Provera i normalizacija odgovora
# ---------------------------------------------------------------------------
class Extraction(BaseModel):
    """None znači: toga nema u poruci."""
    customer_id: str | None
    action: Literal["book", "cancel", "reschedule"] | None
    service: str | None
    start: str | None
    old_start: str | None = None
    hairdresser_id: str | None = None
    after: str | None = None            # "posle 5": najranije vreme, tačno se ne zna


def parse_extraction(text: str) -> tuple:
    """Tekst modela -> torka. Baca ValueError ako odgovor nije ispravan.

    Svi odgovori se svode na isti oblik, inače 'k006' i 'K006' ne bi bili isti glas.
    """
    text = text.split("</think>")[-1]            # neki modeli prvo ispišu razmišljanje
    e = Extraction.model_validate_json(text[text.find("{"): text.rfind("}") + 1])

    if e.service is not None:
        with closing(db.connect()) as con:
            if db.get_service(con, e.service) is None:
                raise ValueError(f"nepoznata usluga '{e.service}'")
    for value in (e.start, e.old_start, e.after):
        if value is not None:
            db.parse_time(value)                 # ValueError ako format nije dobar

    customer = e.customer_id.strip().upper() if e.customer_id else None
    hairdresser = e.hairdresser_id.strip().lower() if e.hairdresser_id else None
    after = e.after if e.start is None else None  # kad se zna tačno vreme, after ne treba
    return customer, e.action, e.service, e.start, e.old_start, hairdresser, after

# ---------------------------------------------------------------------------
# Simulirana verzija
# ---------------------------------------------------------------------------
class MockExtractor:
    """Zna tačan odgovor za poruke iz messages.py, pa ga ponekad namerno pokvari."""

    def __init__(self, seed=0, p_timeout=0.0, p_error=0.0, p_slip=0.0, p_half=0.0, p_guess=0.0):
        self.rng = random.Random(seed)
        self.p_timeout = p_timeout    # ne odgovara
        self.p_error = p_error        # model je preopterećen
        self.p_slip = p_slip          # slučajna omaška: pogrešna usluga ili sat
        self.p_half = p_half          # "pola šest" shvati kao 18:30 umesto 17:30
        self.p_guess = p_guess        # izmisli vreme kojeg nema u poruci

    async def extract(self, text: str) -> tuple[str, int]:
        chance = self.rng.random
        if chance() < self.p_timeout:
            await asyncio.Event().wait()
        if chance() < self.p_error:
            raise LLMError("model je preopterećen")

        message = next(m for m in MESSAGES if m.text == text)
        answer = dict(zip(FIELDS, message.expected or message.partial))

        if "pola" in text and chance() < self.p_half:
            answer["start"] = self._one_hour_later(answer["start"])
        if chance() < self.p_slip:
            if answer["start"] and chance() < 0.5:
                answer["start"] = self._one_hour_later(answer["start"])
            else:
                answer["service"] = self.rng.choice(["haircut", "beard", "blowdry"])
        if answer["start"] is None and chance() < self.p_guess:
            answer["start"] = f"2026-12-15T{self.rng.randint(12, 18)}:00"

        return json.dumps(answer), 300

    @staticmethod
    def _one_hour_later(start: str) -> str:
        return db.format_time(db.parse_time(start) + timedelta(hours=1))


# ---------------------------------------------------------------------------
# Pravi model
# ---------------------------------------------------------------------------
SYSTEM = """You extract data from a message sent to a hair salon. The message is in Serbian.
Today is {weekday}, {today}. Services (code = name): {services}.
Hairdressers (code = name): {hairdressers}.

Answer with ONLY one JSON object with these keys:
"customer_id": customer code such as "K006"
"action": "book", "cancel" or "reschedule"
"service": service code
"start": "YYYY-MM-DDTHH:MM". The requested time; for cancel, the time of the cancelled appointment
"old_start": "YYYY-MM-DDTHH:MM". Only for reschedule: the current time of the appointment
"hairdresser_id": code of the hairdresser the customer asks for. If that name is not in the list, write the name in the nominative
"after": "YYYY-MM-DDTHH:MM". Only if the message gives a day and an earliest hour instead of an exact time: "tomorrow after 5" means tomorrow at 17:00

Use null for everything the message does not state exactly. NEVER guess.
For example "after 5" or "in the morning" is not an exact time, so "start" is null."""


class RealExtractor:
    def __init__(self, model: str, timeout_s: float = 20.0):
        self.chat = init_chat_model(model, timeout=timeout_s, max_retries=0)

    async def extract(self, text: str) -> tuple[str, int]:
        with closing(db.connect()) as con:
            services = ", ".join(f"{s['code']} = {s['name']}" for s in db.all_services(con))
            hairdressers = ", ".join(f"{h['id']} = {h['name']}" for h in db.all_hairdressers(con))
        system = SYSTEM.format(today=db.today().isoformat(), services=services,
                               hairdressers=hairdressers,
                               weekday=db.today().strftime("%A"))
        reply = await self.chat.ainvoke([SystemMessage(system), HumanMessage(text)])
        return reply.text, (reply.usage_metadata or {}).get("total_tokens", 0)