"""Ručna proba alata, bez modela.

Pokretanje (iz foldera hairdresser_agent):
    py -m domain.seed
    py try_tools.py

Alate zovemo sa .invoke({...}), tačno onako kako će ih zvati ToolNode
u koraku 1 kada model zatraži poziv. Ako ovde sve radi, svaka kasnija
greška je u modelu ili grafu, a ne u domenu.
"""
import json

from domain.tools import ALL_TOOLS, check_slot, find_customer, free_slots, list_services


def show(title, result):
    print(f"\n== {title}")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    # Šta model vidi kao opis alata (V00, slajd 11)
    print("== Opis alata koji dobija model")
    for t in ALL_TOOLS:
        print(f"- {t.name}({', '.join(t.args)})")

    show("list_services", list_services.invoke({}))
    show("find_customer K001", find_customer.invoke({"customer_id": "K001"}))
    show("find_customer K999 (ne postoji)", find_customer.invoke({"customer_id": "K999"}))

    show("free_slots: šišanje sutra posle 17:00",
         free_slots.invoke({"service": "haircut", "day": "2026-12-15", "after": "17:00"}))
    show("free_slots: farbanje sutra (120 min mora da stane)",
         free_slots.invoke({"service": "coloring", "day": "2026-12-15"}))

    show("check_slot: Ana, sutra 17:00 (zauzeto)",
         check_slot.invoke({"hairdresser_id": "ana", "start": "2026-12-15T17:00", "service": "haircut"}))
    show("check_slot: Ana, sutra 17:30",
         check_slot.invoke({"hairdresser_id": "ana", "start": "2026-12-15T17:30", "service": "haircut"}))
    show("check_slot: Ana, farbanje sutra u 19:00 (ne stane do 20:00)",
         check_slot.invoke({"hairdresser_id": "ana", "start": "2026-12-15T19:00", "service": "coloring"}))
    show("check_slot: Marko, brada u subotu (ne radi subotom)",
         check_slot.invoke({"hairdresser_id": "marko", "start": "2026-12-19T10:00", "service": "beard"}))
    show("check_slot: Marko, farbanje (ne radi tu uslugu)",
         check_slot.invoke({"hairdresser_id": "marko", "start": "2026-12-15T10:00", "service": "coloring"}))
