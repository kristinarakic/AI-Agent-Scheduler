"""Glavni graf: ceo put jedne poruke.

    START -> extract -> plan -> END          (vreme se ne zna ili nakon plan -> termin je zauzet)
                |        |  ^
                |        v  |
                +---->  offer -> choose     (choose čeka odgovor klijenta)
                |
                +----> END                 (poruka nije jasna ili je otkazivanje)

extract - tri verzije čitaju poruku i glasaju (voting.py)
plan    - planer traži slobodnog frizera (planner.py)
offer   - pronalazi slobodne termine (options.py)
choose  - pauza: klijent bira jedan od njih
"""
from contextlib import closing
from typing import TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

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


def build_assistant(versions, planner_llm, vote_limits=None, planner_limits=None, checkpointer=None):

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

    def choose(state):
        """Pita klijenta i čeka da izabere jedan od ponuđenih termina."""
        # Posle odgovora se funkcija izvršava ispočetka, a interrupt tada vrati odgovor.
        # Zato pre njega ne sme da stoji ništa što ne sme da se ponovi.
        answer = interrupt({"question": "Koji termin vam odgovara?", "options": state["options"]})

        if str(answer).strip() == "0":
            return {"status": "declined"}
        choices = {str(i): o for i, o in enumerate(state["options"], start=1)}
        option = choices.get(str(answer).strip())
        if option is None:
            return {"status": "offer"}      # nerazumljiv odgovor: pitamo ponovo
        fields = {**state["fields"], "start": option["start"],
                  "hairdresser_id": option["hairdresser_id"], "after": None}
        return {"fields": fields, "missing": [], "options": [], "proposal": None, "status": "ok"}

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

    def after_offer(state):
        return "choose" if state["options"] else END

    def after_choose(state):
        return {"ok": "plan", "offer": "choose", "declined": END}[state["status"]]

    graph = StateGraph(AssistantState)
    graph.add_node("extract", extract)
    graph.add_node("plan", plan)
    graph.add_node("offer", offer)
    graph.add_node("choose", choose)
    graph.add_edge(START, "extract")
    # posle koje metode se odlučuje, ko odlučuje, koji ishodi mogu da budu
    graph.add_conditional_edges("extract", after_extract, ["plan", "offer", END])
    graph.add_conditional_edges("plan", after_plan, ["offer", END])
    graph.add_conditional_edges("offer", after_offer, ["choose", END])
    graph.add_conditional_edges("choose", after_choose, ["plan", "choose", END])
    return graph.compile(checkpointer=checkpointer or InMemorySaver())


def thread_config(thread_id: str) -> dict:
    """Po ovoj oznaci LangGraph zna čije stanje čuva i nastavlja."""
    return {"configurable": {"thread_id": thread_id}}


async def run_assistant(assistant, thread_id: str, text: str) -> AssistantState:
    """Nova poruka: kreće od početka."""
    return await assistant.ainvoke({
        "thread_id": thread_id, "text": text, "fields": {}, "disputed": [],
        "missing": [], "proposal": None, "options": [], "status": "running"},
        thread_config(thread_id))


async def answer_assistant(assistant, thread_id: str, answer: str) -> AssistantState:
    """Odgovor klijenta: nastavlja tamo gde je graf stao."""
    saved = await assistant.aget_state(thread_config(thread_id))
    if not saved.interrupts:
        raise ValueError(f"razgovor {thread_id} ne čeka odgovor")
    return await assistant.ainvoke(Command(resume=answer), thread_config(thread_id))


def question_for_customer(out: dict) -> dict | None:
    """Pitanje na koje se čeka odgovor, ili None ako je graf završio."""
    waiting = out.get("__interrupt__")
    return waiting[0].value if waiting else None