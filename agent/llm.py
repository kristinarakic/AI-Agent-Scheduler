"""Modeli koje planer može da koristi. Svi imaju istu metodu:

    complete(request, history) -> Step

MockLLM  - simulirani model: bez API ključa, sa namernim greškama
RealLLM  - pravi model preko LangChain-a
"""
import json
import asyncio
import random
from dataclasses import dataclass, field

from langchain.chat_models import init_chat_model
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

import config
from domain.tools import ALL_TOOLS


class LLMError(Exception):
    """Model je vratio grešku (npr. preopterećen je)."""


@dataclass(frozen=True)
class Step:
    """Jedan korak modela: ILI poziv alata ILI konačan odgovor."""
    tool: str | None = None
    args: dict = field(default_factory=dict)
    answer: str | None = None
    tokens: int = 0

# ---------------------------------------------------------------------------
# Simulirani model
# ---------------------------------------------------------------------------
class MockLLM:
    def __init__(self, seed=0, p_timeout=0.0, p_error=0.0, p_loop=0.0, p_wrong_answer=0.0):
        self.rng = random.Random(seed)      # isto seme -> iste greške
        self.p_timeout = p_timeout
        self.p_error = p_error
        self.p_loop = p_loop
        self.p_wrong_answer = p_wrong_answer

    async def complete(self, request: dict, history: list) -> Step:
        if self.rng.random() < self.p_timeout:
            await asyncio.Event().wait()  # visi zauvek; prekida ga planer
        if self.rng.random() < self.p_error:
            raise LLMError("model je preopterećen")

        done = [h for h in history if h["ok"]]
        if done and self.rng.random() < self.p_loop:      # ponavlja prethodni poziv
            return Step(tool=done[-1]["tool"], args=done[-1]["args"], tokens=120)
        return self._next_step(request, done)

    def _next_step(self, request, done) -> Step:
        results = {h["tool"]: h["result"] for h in done}
        day, time = request["start"].split("T")

        # 1. korak: potraži slobodne termine od traženog vremena
        if "free_slots" not in results:
            return Step(tool="free_slots", tokens=120,
                        args={"service": request["service"], "day": day, "after": time,
                              "hairdresser_id": request.get("hairdresser_id")})

        slots = results["free_slots"]
        match = next((s for s in slots if s["start"] == request["start"]), None)
        if match is None:                                  # traženo vreme nije slobodno
            options = [{"hairdresser_id": s["hairdresser_id"], "start": s["start"]}
                       for s in slots[:3]]
            return self._answer({"status": "unavailable", "alternatives": options})

        # 2. korak: potvrdi termin
        if "check_slot" not in results:
            return Step(tool="check_slot", tokens=120,
                        args={"hairdresser_id": match["hairdresser_id"],
                              "start": request["start"], "service": request["service"]})

        # 3. korak: odgovor
        start = request["start"]
        if self.rng.random() < self.p_wrong_answer:        # TIHA greška: pogrešan sat
            start = day + "T19:45"
        return self._answer({"status": "available", "start": start,
                             "hairdresser_id": match["hairdresser_id"]})

    @staticmethod
    def _answer(proposal: dict) -> Step:
        return Step(answer=json.dumps(proposal), tokens=190)


# ---------------------------------------------------------------------------
# Pravi model
# ---------------------------------------------------------------------------
SYSTEM = """You plan appointments for a hair salon.
You get a request with a service and an exact start time.
If hairdresser_id is not null, the customer wants that hairdresser: propose only them.
Use the tools to find a hairdresser who is free at that time. Never guess:
confirm the slot with check_slot before you answer. Call one tool at a time.
Your final answer is ONLY a JSON object, in one of these two forms:
{"status": "available", "hairdresser_id": "ana", "start": "2026-12-15T17:30"}
{"status": "unavailable", "alternatives": [{"hairdresser_id": "ana", "start": "2026-12-15T18:00"}]}
Give at most 3 alternatives, taken from free_slots."""


class RealLLM:
    def __init__(self, model: str, limits: config.Limits):
        # max_retries=0: o ponavljanju odlučuje naš guard, a ne biblioteka
        chat = init_chat_model(model, timeout=limits.call_timeout_s, max_retries=0)
        self.chat = chat.bind_tools(ALL_TOOLS)

    async def complete(self, request: dict, history: list) -> Step:
        reply = await self.chat.ainvoke(self._messages(request, history))
        tokens = (reply.usage_metadata or {}).get("total_tokens", 0)
        if reply.tool_calls:
            call = reply.tool_calls[0]          # jedan alat po koraku
            return Step(tool=call["name"], args=call["args"], tokens=tokens)
        return Step(answer=reply.text, tokens=tokens)

    @staticmethod
    def _messages(request, history):
        """Od istorije pravi poruke: model ne pamti ništa, sve mu šaljemo svaki put."""
        messages = [SystemMessage(SYSTEM), HumanMessage(json.dumps(request))]
        for i, h in enumerate(history):
            call = {"name": h["tool"], "args": h["args"], "id": f"call_{i}"}
            messages.append(AIMessage("", tool_calls=[call]))
            messages.append(ToolMessage(json.dumps(h["result"], ensure_ascii=False),
                                        tool_call_id=call["id"]))
        return messages