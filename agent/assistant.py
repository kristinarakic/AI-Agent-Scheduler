"""Glavni graf: ceo put jedne poruke.

    START -> extract -> plan -> confirm -> END
                |       |  ^       |
                |       |  +-------+       (klijent hoće drugo vreme)
                |       v  |
                +---> offer -> choose      (vreme se ne zna ili je zauzeto)
                |
                +---> END                  (poruka nije jasna ili je otkazivanje)

extract - tri verzije čitaju poruku i glasaju (voting.py)
plan    - planer traži slobodnog frizera (planner.py)
offer   - pronalazi slobodne termine (options.py)
choose  - pauza: klijent bira jedan od njih
confirm - pauza: klijent potvrđuje, odbija ili menja vreme
"""
from contextlib import closing
from datetime import datetime, timedelta, timezone
from typing import TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

import config
from agent.options import find_options
from agent.planner import run_planner
from agent.voting import run_voting
from domain import db

NO_ANSWER = "__no_answer__"     # upisujemo umesto odgovora kad rok istekne

class AssistantState(TypedDict):
    thread_id: str              # oznaka razgovora
    text: str                   # tekst poruke
    fields: dict                # izglasani podaci iz poruke
    disputed: list              # oko čega se verzije nisu složile
    missing: list               # šta u poruci nedostaje
    appointment: dict | None    # postojeći termin koji klijent otkazuje
    proposal: dict | None       # predlog planera
    options: list               # termini koje nudimo klijentu
    intent: dict | None         # šta tačno upisujemo u bazu, zapisano pre upisa
    status: str                 # ok ili razlog zašto smo stali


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

TITLES = {"book": "Novi termin", "reschedule": "Pomeranje termina", "cancel": "Otkazivanje termina"}

def confirmation_question(state: AssistantState) -> str:
    """Ponavljamo klijentu sve što smo razumeli, da može da primeti grešku."""
    fields = state["fields"]
    if fields["action"] == "cancel":
        hairdresser_id = state["appointment"]["hairdresser_id"]     # termin već postoji
    else:
        hairdresser_id = state["proposal"]["hairdresser_id"]
    with closing(db.connect()) as con:
        service = db.get_service(con, fields["service"])["name"]
        hairdresser = db.get_hairdresser(con, hairdresser_id)["name"]
    return (f"{TITLES[fields['action']]}: {service}, {db.display_time(fields['start'])}"
            f" - {hairdresser}. Potvrđujete?")


def parse_hour(answer: str) -> str | None:
    """'9:30' -> '09:30'. None ako odgovor nije vreme."""
    try:
        return datetime.strptime(answer, "%H:%M").strftime("%H:%M")
    except ValueError:
        return None

def make_op_key(fields: dict) -> str:
    """Isti zahtev uvek daje isti ključ, bez obzira na kanal i broj pokušaja."""
    return f"book:{fields['customer_id']}:{fields['service']}:{fields['start']}"

def build_assistant(versions, planner_llm, vote_limits=None, planner_limits=None, checkpointer=None, after_write=None):
    """after_write: funkcija koja se pozove odmah posle upisa u bazu (za simulaciju pada)."""

    async def extract(state):
        """Čita poruku i izvlači podatke iz nje.

             Tri verzije pročitaju tekst i glasaju o svakom podatku.
             Ako je glasanje uspelo, proveravamo da li klijent postoji u bazi.
             Vraća izglasane podatke, sporna i nedostajuća polja i status.
       """
        out = await run_voting(versions, state["thread_id"], state["text"], vote_limits)
        status, appointment = out["status"], None
        if status in ("ok", "incomplete"):
            customer, wanted = out["vote"]["customer_id"], out["vote"]["hairdresser_id"]
            with closing(db.connect()) as con:
                if customer and db.get_customer(con, customer) is None:
                    status = "unknown_customer"
                elif wanted and db.get_hairdresser(con, wanted) is None:
                    status = "unknown_hairdresser"
                elif (status == "ok" and out["vote"]["action"] == "book"
                        and db.find_by_key(con, make_op_key(out["vote"]))):
                    status = "already_booked"
                elif status == "ok" and out["vote"]["action"] == "cancel":
                    appointment = db.find_appointment(con, customer, out["vote"]["service"],
                                                      out["vote"]["start"])
                    if appointment is None:
                        status = "no_appointment"

        return {"fields": out["vote"], "disputed": out["disputed"],
                "missing": out["missing"], "appointment": appointment, "status": status}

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
        answer = interrupt({"question": "Koji termin vam odgovara?", "options": state["options"],
                            "help": "broj termina, ili 0 ako vam ništa ne odgovara"})
        if answer == NO_ANSWER:
            return {"status": "expired", "proposal": None}
        if str(answer).strip() == "0":
            return {"status": "declined"}

        choices = {str(i): o for i, o in enumerate(state["options"], start=1)}
        option = choices.get(str(answer).strip())
        if option is None:
            return {"status": "offer"}      # nerazumljiv odgovor: pitamo ponovo
        fields = {**state["fields"], "start": option["start"],
                  "hairdresser_id": option["hairdresser_id"], "after": None}
        return {"fields": fields, "missing": [], "options": [], "proposal": None, "status": "ok"}

    def confirm(state):
        """Pita klijenta da potvrdi: da, ne ili (osim kod otkazivanja) drugo vreme istog dana."""
        fields = state["fields"]
        cancelling = fields["action"] == "cancel"
        answer = interrupt({"question": confirmation_question(state), "options": [],
                            "help": "da ili ne" if cancelling
                            else "da, ne, ili drugo vreme istog dana, npr. 18:00"})
        if answer == NO_ANSWER:
            return {"status": "expired", "proposal": None}

        answer = str(answer).strip().lower()
        if answer == "da":
            return {"status": "confirmed"}
        if answer == "ne":
            return {"status": "declined", "proposal": None}
        hour = parse_hour(answer)
        if hour is None or cancelling:
            return {"status": "confirm"}    # nerazumljiv odgovor: pitamo ponovo
        day = fields["start"].split("T")[0]
        return {"fields": {**fields, "start": f"{day}T{hour}"}, "proposal": None, "status": "ok"}

    def save_intent(state):
        """Zapisuje šta ćemo upisati i pod kojim ključem. U bazi još ništa ne menja."""
        fields, proposal = state["fields"], state["proposal"]
        if fields["action"] == "cancel":
            return {"intent": {"appointment_id": state["appointment"]["id"]}}
        return {"intent": {"op_key": make_op_key(fields), "customer_id": fields["customer_id"],
                           "hairdresser_id": proposal["hairdresser_id"],
                           "service": fields["service"], "start": proposal["start"]}}

    def book(state):
        """Upisuje termin u bazu. Sme da se ponovi: isti ključ ne pravi drugi termin."""
        with closing(db.connect()) as con:
            out = db.book_appointment(con, state["intent"])
        if after_write:
            after_write()
        if out["status"] == "taken":        # neko je bio brži: nudimo druge termine
            return {"status": "taken", "proposal": None, "intent": None}
        return {"status": "booked"}

    def cancel(state):
        """Otkazuje termin u bazi. Sme da se ponovi."""
        with closing(db.connect()) as con:
            out = db.cancel_appointment(con, state["intent"])
        if after_write:
            after_write()
        return {"status": out["status"]}

    def after_extract(state):
        fields = state["fields"]
        if state["status"] == "ok":
            return "confirm" if fields["action"] == "cancel" else "plan"
        if (state["status"] == "incomplete" and state["missing"] == ["start"]
                and fields["after"] and fields["action"] != "cancel"):
            return "offer"                  # fali samo tačno vreme, npr. "posle 5"
        return END

    def after_plan(state):
        if state["status"] != "ok":
            return END                      # planer nije uspeo
        if state["proposal"]["status"] == "unavailable":
            return "offer"                  # traženi termin je zauzet
        return "confirm"

    def after_offer(state):
        return "choose" if state["options"] else END

    def after_choose(state):
        return {"ok": "plan", "offer": "choose", "declined": END, "expired": END}[state["status"]]

    def after_confirm(state):
        if state["status"] == "confirmed" and state["fields"]["action"] in ("book", "cancel"):
            return "save_intent"
        return {"ok": "plan", "confirm": "confirm", "confirmed": END,
                "declined": END, "expired": END}[state["status"]]

    def after_intent(state):
        return "cancel" if state["fields"]["action"] == "cancel" else "book"

    def after_book(state):
        return "offer" if state["status"] == "taken" else END

    graph = StateGraph(AssistantState)
    graph.add_node("extract", extract)
    graph.add_node("plan", plan)
    graph.add_node("offer", offer)
    graph.add_node("choose", choose)
    graph.add_node("confirm", confirm)
    graph.add_node("save_intent", save_intent)
    graph.add_node("book", book)
    graph.add_node("cancel", cancel)
    graph.add_edge(START, "extract")
    # posle koje metode se odlučuje, ko odlučuje, koji ishodi mogu da budu
    graph.add_conditional_edges("extract", after_extract, ["plan", "offer", "confirm", END])
    graph.add_conditional_edges("plan", after_plan, ["offer", "confirm", END])
    graph.add_conditional_edges("offer", after_offer, ["choose", END])
    graph.add_conditional_edges("choose", after_choose, ["plan", "choose", END])
    graph.add_conditional_edges("confirm", after_confirm, ["plan", "confirm", "save_intent", END])
    graph.add_conditional_edges("save_intent", after_intent, ["book", "cancel"])
    graph.add_edge("cancel", END)
    graph.add_conditional_edges("book", after_book, ["offer", END])
    return graph.compile(checkpointer=checkpointer or InMemorySaver())


def thread_config(thread_id: str) -> dict:
    """Po ovoj oznaci LangGraph zna čije stanje čuva i nastavlja."""
    return {"configurable": {"thread_id": thread_id}}


async def run_assistant(assistant, thread_id: str, text: str) -> AssistantState:
    """Nova poruka: kreće od početka."""
    return await assistant.ainvoke({
        "thread_id": thread_id, "text": text, "fields": {}, "disputed": [],
        "missing": [], "proposal": None, "options": [], "intent": None, "appointment": None, "status": "running"},
        thread_config(thread_id), durability="sync")


async def close_if_expired(assistant, thread_id: str, now: datetime | None = None) -> AssistantState | None:
    """Ako je rok za odgovor prošao, zatvara razgovor. Inače ne radi ništa i vraća None."""
    saved = await assistant.aget_state(thread_config(thread_id))
    if not saved.interrupts:
        return None                         # niko ne čeka odgovor
    asked_at = datetime.fromisoformat(saved.created_at)
    now = now or datetime.now(timezone.utc)
    if now - asked_at <= timedelta(hours=config.ANSWER_HOURS):
        return None                         # klijent još ima vremena
    return await assistant.ainvoke(Command(resume=NO_ANSWER), thread_config(thread_id), durability="sync")


async def answer_assistant(assistant, thread_id: str, answer: str,
                           now: datetime | None = None) -> AssistantState:
    """Odgovor klijenta: nastavlja tamo gde je graf stao, osim ako je rok prošao."""
    closed = await close_if_expired(assistant, thread_id, now)
    if closed:
        return closed
    saved = await assistant.aget_state(thread_config(thread_id))
    if not saved.interrupts:
        raise ValueError(f"razgovor {thread_id} ne čeka odgovor")
    return await assistant.ainvoke(Command(resume=answer), thread_config(thread_id), durability="sync")


async def resume_assistant(assistant, thread_id: str) -> AssistantState:
    """Posle pada programa: nastavlja od poslednjeg sačuvanog koraka."""
    saved = await assistant.aget_state(thread_config(thread_id))
    if not saved.next or saved.interrupts:
        raise ValueError(f"razgovor {thread_id} nije prekinut")
    return await assistant.ainvoke(None, thread_config(thread_id), durability="sync")


def question_for_customer(out: dict) -> dict | None:
    """Pitanje na koje se čeka odgovor, ili None ako je graf završio."""
    waiting = out.get("__interrupt__")
    return waiting[0].value if waiting else None