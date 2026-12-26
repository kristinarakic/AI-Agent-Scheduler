"""Glavni graf: ceo put jedne poruke.

    START -> extract -> plan -> END
                 |
                 +-> END   (poruka nije jasna ili ne treba tražiti termin)

extract - tri verzije čitaju poruku i glasaju (voting.py)
plan    - planer traži slobodnog frizera (planner.py)
"""
from contextlib import closing
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from agent.options import find_options
from agent.planner import run_planner
from agent.voting import run_voting
from domain import db


class AssistantState(TypedDict):
    thread_id: str          # oznaka razgovora
    text: str               # tekst poruke
    fields: dict            # izglasani podaci iz poruke
    disputed: list          # oko čega se verzije nisu složile
    missing: list           # šta u poruci nedostaje
    proposal: dict | None   # predlog planera
    options: list           # termini koje nudimo klijentu
    status: str             # ok ili razlog zašto smo stali


def check_proposal(fields: dict, proposal: dict) -> str | None:
    """Proverava predlog planera običnim kodom. Vraća opis greške ili None.

    Planer može da vrati ispravan oblik sa pogrešnim vremenom (tiha greška),
    a njegov guard to ne vidi.
    """
    if proposal["status"] != "available":
        return None
    if proposal["start"] != fields["start"]:
        return f"traženo {fields['start']}, predloženo {proposal['start']}"
    wanted = fields["hairdresser_id"]
    if wanted and proposal["hairdresser_id"].lower() != wanted:
        return f"tražen frizer {wanted}, predložen {proposal['hairdresser_id']}"
    with closing(db.connect()) as con:
        slot = db.check_slot(con, proposal["hairdresser_id"], proposal["start"], fields["service"])
    return None if slot["status"] == "free" else f"termin nije slobodan: {slot['status']}"


def build_assistant(versions, planner_llm, vote_limits=None, planner_limits=None):

    async def extract(state):
        """Čita poruku i izvlači podatke iz nje.

             Tri verzije pročitaju tekst i glasaju o svakom podatku.
             Ako je glasanje uspelo, proveravamo da li klijent postoji u bazi.
             Vraća izglasane podatke, sporna i nedostajuća polja i status.
       """
        out = await run_voting(versions, state["thread_id"], state["text"], vote_limits)
        status = out["status"]
        if status in ("ok", "incomplete"):
            customer, wanted = out["vote"]["customer_id"], out["vote"]["hairdresser_id"]
            with closing(db.connect()) as con:
                if customer and db.get_customer(con, customer) is None:
                    status = "unknown_customer"
                elif wanted and db.get_hairdresser(con, wanted) is None:
                    status = "unknown_hairdresser"
        return {"fields": out["vote"], "disputed": out["disputed"],
                "missing": out["missing"], "status": status}

    async def plan(state):
        """ Čita extractovane podatke, pokreće planner i proverava da li je dao ispravan odgovor

            Uzimamo iz podataka šta treba uraditi, koju uslugu i početak
            Planner daje konkretan predlog
            Vraća predlog ako je ispravan, a inače status sa razlogom greške.
        """
        fields = state["fields"]
        request = {k: fields[k] for k in ("action", "service", "start", "hairdresser_id")}
        out = await run_planner(planner_llm, state["thread_id"], request, planner_limits)
        if out["status"] != "ok":
            return {"status": f"planner_{out['status']}"}

        problem = check_proposal(fields, out["answer"])
        if problem:
            db.log_error(state["thread_id"], "plan", "bad_proposal", problem)
            return {"status": "bad_proposal"}
        return {"proposal": out["answer"]}

    def offer(state):
        """Nema tačnog vremena ili je zauzeto: nudimo slobodne termine."""
        options = find_options(state["fields"])
        return {"options": options, "status": "offer" if options else "no_slots"}

    def after_extract(state):
        fields = state["fields"]
        if state["status"] == "ok" and fields["action"] != "cancel":
            return "plan"
        if (state["status"] == "incomplete" and state["missing"] == ["start"]
                and fields["after"] and fields["action"] != "cancel"):
            return "offer"                  # fali samo tačno vreme, npr. "posle 5"
        return END

    def after_plan(state):
        if state["status"] == "ok" and state["proposal"]["status"] == "unavailable":
            return "offer"                  # traženi termin je zauzet
        return END

    graph = StateGraph(AssistantState)
    graph.add_node("extract", extract)
    graph.add_node("plan", plan)
    graph.add_node("offer", offer)
    graph.add_edge(START, "extract")
    # posle koje metode se odlučuje, ko odlučuje, koji ishodi mogu da budu
    graph.add_conditional_edges("extract", after_extract, ["plan", "offer", END])
    graph.add_conditional_edges("plan", after_plan, ["offer", END])
    graph.add_edge("offer", END)
    return graph.compile()


async def run_assistant(assistant, thread_id: str, text: str) -> AssistantState:
    return await assistant.ainvoke({
        "thread_id": thread_id, "text": text, "fields": {}, "disputed": [],
        "missing": [], "proposal": None, "status": "running",
        "missing": [], "proposal": None, "options": [], "status": "running"})