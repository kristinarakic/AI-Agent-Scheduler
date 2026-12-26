"""N-version: tri različite verzije čitaju istu poruku, a voter bira većinu.

    START --> version_0 + version_1 + version_2 --> voter -> guard -> END

voter samo broji glasove. guard odlučuje da li se rezultat prihvata.
Guard prihvata rezultat samo ako je odgovorilo dovoljno modela, ako se slažu i ako ništa ne nedostaje.
"""
import asyncio
import operator
from collections import Counter
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph

import config
from agent.extraction import FIELDS, parse_extraction
from domain import db


# ---------------------------------------------------------------------------
# Stanje
# ---------------------------------------------------------------------------
class VoteState(TypedDict):
    thread_id: str
    text: str
    # Tri verzije pišu u ista polja u istom trenutku, pa LangGraph mora da zna
    # kako da spoji njihove rezultate: rečnike spaja, a brojeve sabira.
    answers: Annotated[dict, operator.or_]          # verzija -> torka ili None
    tokens: Annotated[int, operator.add]
    detected_errors: Annotated[int, operator.add]
    vote: dict               # polje -> izglasana vrednost
    disputed: list           # polja oko kojih se verzije ne slažu
    missing: list            # potrebna polja kojih nema u poruci
    status: str              # ok ili razlog zašto rezultat nije prihvaćen


# ---------------------------------------------------------------------------
# Voter
# ---------------------------------------------------------------------------
def majority(values: list, needed: int):
    """Vraća (vrednost, True) ako ima dovoljno istih glasova, inače (None, False)."""
    if not values:
        return None, False
    value, votes = Counter(values).most_common(1)[0]
    return (value, True) if votes >= needed else (None, False)


def vote_by_field(answers: list, needed: int) -> tuple[dict, list]:
    """Glasa posebno za svako polje, da bismo znali ŠTA je sporno."""
    vote, disputed = {}, []
    for i, field in enumerate(FIELDS):
        vote[field], agreed = majority([a[i] for a in answers], needed)
        if not agreed:
            disputed.append(field)
    return vote, disputed

def missing_fields(vote: dict, disputed: list) -> list:
    """Polja za koja se verzije slažu da ih nema, a bez njih ne možemo dalje."""
    required = ["customer_id", "action", "service", "start"]
    if vote["action"] == "reschedule":
        required.append("old_start")
    return [f for f in required if vote[f] is None and f not in disputed]


# ---------------------------------------------------------------------------
# Graf
# ---------------------------------------------------------------------------
def build_voting(versions: list, limits=None):
    """versions: lista parova (ime, extractor)"""
    limits = limits or config.VoteLimits()
    names = [name for name, _ in versions]
    if len(names) < 3 or len(set(names)) != len(names):
        raise ValueError("N-version traži bar tri različite verzije")
    needed = len(names) // 2 + 1                    # stroga većina: 2 od 3

    def make_version(name, extractor):
        async def version(state):
            tokens = 0
            try:
                text, tokens = await asyncio.wait_for(extractor.extract(state["text"]), limits.call_timeout_s)
                return {"answers": {name: parse_extraction(text)}, "tokens": tokens}
            except Exception as e:                  # verzija nije uspela: gubi se samo njen glas
                kind = "bad_answer" if isinstance(e, ValueError) else type(e).__name__
                db.log_error(state["thread_id"], name, kind, str(e))
                return {"answers": {name: None}, "tokens": tokens, "detected_errors": 1}
        return version

    def voter(state):
        answers = [a for a in state["answers"].values() if a is not None]
        vote, disputed = vote_by_field(answers, needed)
        return {"vote": vote, "disputed": disputed}

    def guard(state):
        vote, disputed = state["vote"], state["disputed"]
        missing = missing_fields(vote, disputed)
        answered = sum(a is not None for a in state["answers"].values())

        if state["tokens"] > limits.token_budget:
            status = "token_budget"
        elif answered < limits.quorum:
            status = "no_quorum"
        elif disputed:
            status = "no_majority"
        elif missing:
            status = "incomplete"
        else:
            status = "ok"

        if status != "ok":
            db.log_error(state["thread_id"], "vote_guard", status,
                         f"sporno: {disputed}, nedostaje: {missing}")
        return {"status": status, "missing": missing}

    graph = StateGraph(VoteState)
    nodes = []
    for i, (name, extractor) in enumerate(versions):
        node = f"version_{i}"
        graph.add_node(node, make_version(name, extractor))
        graph.add_edge(START, node)                 # sve tri kreću istovremeno
        nodes.append(node)
    graph.add_node("voter", voter)
    graph.add_node("guard", guard)
    graph.add_edge(nodes, "voter")                  # voter čeka sve tri
    graph.add_edge("voter", "guard")
    graph.add_edge("guard", END)
    return graph.compile()


async def run_voting(versions: list, thread_id: str, text: str, limits=None) -> VoteState:
    return await build_voting(versions, limits).ainvoke({
        "thread_id": thread_id, "text": text, "answers": {}, "tokens": 0,
        "detected_errors": 0, "vote": {}, "disputed": [], "missing": [], "status": "running"})