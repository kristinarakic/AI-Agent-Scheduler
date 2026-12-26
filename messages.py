"""Testne poruke sa očekivanim izdvajanjem.

Ovo je za naš projekat isto što je tasks.py na vežbi V02:
skup zadataka za koje UNAPRED znamo tačan odgovor.
Bez toga ne možemo da merimo tačnost ni tihe greške (korak 8).

"Danas" je 2026-12-14 (ponedeljak), vidi config.TODAY.
Sam tekst poruka je na srpskom, jer tako pišu korisnici.
Očekivano izdvajanje je torka:
    (customer_id, action, service, start, old_start, hairdresser_id, after)
action: 'book', 'cancel' ili 'reschedule'.
Za nejasne poruke expected = None: tačno ponašanje je da sistem
NE pogađa, nego traži razjašnjenje od korisnika (korak 3).
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Message:
    id: str
    channel: str
    text: str
    expected: tuple | None
    note: str = ""
    partial: tuple | None = None   # nejasna poruka: ono što se iz nje ipak zna


MESSAGES = [
    # --- jasne poruke --------------------------------------------------------
    Message("M01", "viber",
            "Zdravo, ovde K006. Može šišanje sutra u 11h?",
            ("K006", "book", "haircut", "2026-12-15T11:00", None, None, None)),
    Message("M02", "email",
            "Poštovani, ja sam kupac K003 i želela bih farbanje u sredu 16.12. u 9 ujutru.",
            ("K003", "book", "coloring", "2026-12-16T09:00", None, None, None)),
    Message("M03", "whatsapp",
            "K008 ovde, treba mi brada u četvrtak u 10:30",
            ("K008", "book", "beard", "2026-12-17T10:30", None, None, None)),
    Message("M04", "viber",
            "Ćao! K009, može feniranje prekosutra u 18:00?",
            ("K009", "book", "blowdry", "2026-12-16T18:00", None, None, None),
            "prekosutra = sreda"),
    Message("M05", "email",
            "Dobar dan, K010. Želim pramenove u subotu 19. decembra od 10.",
            ("K010", "book", "highlights", "2026-12-19T10:00", None, None, None)),

    # --- otkazivanje i pomeranje ---------------------------------------------
    Message("M06", "viber",
            "Ovde K001, moram da otkažem šišanje sutra u 17h, izvinite.",
            ("K001", "cancel", "haircut", "2026-12-15T17:00", None, None, None)),
    Message("M07", "whatsapp",
            "K005 ovde. Farbanje u sredu u 14h mi ne odgovara, može li u petak u isto vreme?",
            ("K005", "reschedule", "coloring", "2026-12-18T14:00", "2026-12-16T14:00", None, None)),

    # --- teže, ali ipak jednoznačne ------------------------------------------
    Message("M08", "viber",
            "Pozdrav, k004 je u pitanju, sisanje sutra 15 i 30",
            ("K004", "book", "haircut", "2026-12-15T15:30", None, None, None),
            "malo slovo, bez dijakritika, '15 i 30'"),
    Message("M09", "email",
            "K007: možete li me upisati za feniranje u utorak u pola šest popodne?",
            ("K007", "book", "blowdry", "2026-12-15T17:30", None, None, None),
            "'pola šest popodne' = 17:30; utorak = sutra"),
    Message("M10", "viber",
            "Ja sam K002, šišanje u petak u podne molim",
            ("K002", "book", "haircut", "2026-12-18T12:00", None, None, None)),

    # --- dvosmislene: očekujemo razjašnjenje, a ne pogađanje -----------------
    Message("M11", "viber",
            "K017 ovde, može šišanje sutra posle 5?",
            None, "'posle 5' nije tačno vreme",
            ("K017", "book", "haircut", None, None, None, "2026-12-15T17:00")),
    Message("M12", "whatsapp",
            "Zdravo, treba mi termin za farbanje u petak ujutru",
            None, "nema šifre kupca ni tačnog vremena",
            (None, "book", "coloring", None, None, None, None)),
    Message("M13", "email",
            "K006 - hteo bih da pomerim termin za sledeću nedelju",
            None, "ne zna se koji termin ni na kada",
            ("K006", "reschedule", None, None, None, None, None)),

    # --- duplikat: ista poruka preko drugog kanala ----------------------------
    Message("M14", "email",
            "Zdravo, ovde K006. Može šišanje sutra u 11h?",
            ("K006", "book", "haircut", "2026-12-15T11:00", None, None, None),
            "isti zahtev kao M01, drugi kanal: termin sme da se upiše samo jednom"),

    # --- željeni frizer ------------------------------------------------------
    Message("M15", "viber",
            "K004 ovde, može šišanje kod Jelene u četvrtak u 12h?",
            ("K004", "book", "haircut", "2026-12-17T12:00", None, "jelena", None)),
    Message("M16", "whatsapp",
            "K008 ovde, šišanje kod Milice u petak u 13h molim",
            ("K008", "book", "haircut", "2026-12-18T13:00", None, "milica", None),
            "Milica ne radi u salonu"),
    Message("M17", "viber",
            "K009 ovde, može feniranje kod Jelene sutra posle 5?",
            None, "zna se frizer, ali ne i tačno vreme",
            ("K009", "book", "blowdry", None, None, "jelena", "2026-12-15T17:00")),
]
