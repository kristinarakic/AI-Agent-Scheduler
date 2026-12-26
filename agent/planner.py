"""Planer: agentska petlja u LangGraph-u sa guard-om (V02, V03).

    START -> guard -> model -> guard -> tools -> guard -> ... -> END

model i tools samo rade i beleže. Jedino guard odlučuje da li se nastavlja.
Model odlučuje koji alat mu treba, a naš kod ga izvršava i rezultat dodaje u istoriju.
Posle svakog koraka guard proverava granice: neuspehe, vreme, tokene, ponavljanje i broj koraka.
Greška ne ruši program, nego se zapiše, a model dobija priliku da pokuša ponovo.
"""
import asyncio
import time
from typing import Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel

import config
from domain import db
from domain.tools import ALL_TOOLS

TOOLS = {t.name: t for t in ALL_TOOLS}


# ---------------------------------------------------------------------------
# Oblik odgovora
# ---------------------------------------------------------------------------
class Slot(BaseModel):
    hairdresser_id: str
    start: str


class Proposal(BaseModel):
    status: Literal["available", "unavailable"]
    hairdresser_id: str | None = None
    start: str | None = None
    alternatives: list[Slot] = []


def parse_proposal(text: str) -> dict:
    """Tekst modela -> rečnik. Baca ValueError ako oblik nije dobar."""
    # model ponekad oko JSON-a doda tekst, pa uzimamo deo od prve { do poslednje }
    proposal = Proposal.model_validate_json(text[text.find("{"): text.rfind("}") + 1])
    if proposal.status == "available" and not (proposal.hairdresser_id and proposal.start):
        raise ValueError("available bez frizera ili vremena")
    return proposal.model_dump()


# ---------------------------------------------------------------------------
# Stanje
# ---------------------------------------------------------------------------
class PlannerState(TypedDict):
    thread_id: str
    request: dict            # {"action", "service", "start"}
    history: list            # izvršeni alati: {"tool", "args", "ok", "result"}
    decision: dict | None    # alat koji čeka izvršenje
    answer: dict | None      # konačan predlog
    status: str              # running, ok ili razlog zaustavljanja
    steps: int               # broj poziva modela
    tokens: int
    failures: int            # neuspeha od poslednjeg uspešnog alata
    detected_errors: int     # sve uhvaćene greške (za merenje)
    elapsed_s: float         # utrošeno vreme


def initial_state(thread_id: str, request: dict) -> PlannerState:
    return {"thread_id": thread_id, "request": request, "history": [], "decision": None,
            "answer": None, "status": "running", "steps": 0, "tokens": 0,
            "failures": 0, "detected_errors": 0, "elapsed_s": 0.0}


# ---------------------------------------------------------------------------
# Graf
# ---------------------------------------------------------------------------
def build_planner(llm, limits=None):
    limits = limits or config.Limits()

    def failed(state, node, kind, detail) -> dict:
        """Zajedničko za svaku uhvaćenu grešku: upiši je i povećaj brojače."""
        db.log_error(state["thread_id"], node, kind, str(detail))
        return {"failures": state["failures"] + 1,
                "detected_errors": state["detected_errors"] + 1}

    def call_timeout(state) -> float:
        """Jedan poziv ne sme da traje duže od preostalog vremena za ceo zahtev."""
        return min(limits.call_timeout_s, limits.time_budget_s - state["elapsed_s"])

    def guard(state):
        decision = state["decision"]
        repeats = 0
        if decision:  # ako model traži neki alat
            for h in state["history"]:  # prođi kroz sve ranije pozive
                if (h["ok"]  # poziv je uspeo
                        and h["tool"] == decision["tool"]  # isti alat
                        and h["args"] == decision["args"]):  # isti podaci
                    repeats = repeats + 1  # nađen je još jedan isti

        if state["answer"] is not None:
            status = "ok"
        elif state["failures"] >= limits.max_failures:
            status = "too_many_failures"
        elif state["elapsed_s"] >= limits.time_budget_s:
            status = "time_budget"
        elif state["tokens"] >= limits.token_budget:
            status = "token_budget"
        elif repeats >= limits.max_repeats:
            status = "loop"
        elif decision is None and state["steps"] >= limits.max_steps:
            status = "max_steps"
        else:
            status = "running"

        if status not in ("ok", "running"):
            db.log_error(state["thread_id"], "guard", status, f"koraka: {state['steps']}")
        return {"status": status}

    async def model(state):
        begin = time.monotonic()
        update = {"steps": state["steps"] + 1}
        try:
            step = await asyncio.wait_for(llm.complete(state["request"], state["history"]), call_timeout(state))
            update["tokens"] = state["tokens"] + step.tokens
            if step.tool:
                update["decision"] = {"tool": step.tool, "args": step.args}
            else:
                update["answer"] = parse_proposal(step.answer or "")
        except ValueError as e:                 # odgovor nije u traženom obliku
            update |= failed(state, "model", "bad_answer", e)
        except Exception as e:                  # timeout, mreža, preopterećenje...
            update |= failed(state, "model", type(e).__name__, e)
        update["elapsed_s"] = state["elapsed_s"] + time.monotonic() - begin
        return update

    async def tools(state):
        begin = time.monotonic()
        name, args = state["decision"]["tool"], state["decision"]["args"]
        update = {"decision": None}
        try:
            if name not in TOOLS:
                raise ValueError(f"Unknown tool '{name}'")
            result = await asyncio.wait_for(TOOLS[name].ainvoke(args), call_timeout(state))
            if isinstance(result, dict) and "error" in result:
                raise ValueError(result["error"])
            ok = True
            update["failures"] = 0              # napredak: brojač ide na nulu
        except Exception as e:                  # greška ne ruši graf, model je vidi
            ok, result = False, {"error": str(e) or "call timeout"}
            update |= failed(state, "tools", type(e).__name__, f"{name}: {e}")
        update["history"] = state["history"] + [
            {"tool": name, "args": args, "ok": ok, "result": result}]
        update["elapsed_s"] = state["elapsed_s"] + time.monotonic() - begin
        return update

    def route(state) -> Literal["model", "tools", "__end__"]:
        if state["status"] != "running":
            return END
        return "tools" if state["decision"] else "model"

    graph = StateGraph(PlannerState)
    graph.add_node("guard", guard)
    graph.add_node("model", model)
    graph.add_node("tools", tools)
    graph.add_edge(START, "guard")
    graph.add_conditional_edges("guard", route, ["model", "tools", END])
    graph.add_edge("model", "guard")
    graph.add_edge("tools", "guard")    
    return graph.compile()


async def run_planner(llm, thread_id: str, request: dict, limits=None) -> PlannerState:
    limits = limits or config.Limits()
    # recursion_limit je samo rezerva: naš guard mora da stane pre njega
    return await build_planner(llm, limits).ainvoke(initial_state(thread_id, request), {"recursion_limit": 4 * limits.max_steps + 10})