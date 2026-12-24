# Hairdresser agent – Projekat 1a (Pouzdani sistemi)

AI agent za zakazivanje termina kod frizera, sa tehnikama pouzdanih sistema.

## Instalacija (Windows, command prompt, iz foldera hairdresser_agent)

    py -m venv .venv
    .venv\Scripts\activate
    pip install -r requirements.txt

## Korak 0: domen

    py -m domain.seed       napravi domain.db od nule
    py try_tools.py         ručna proba svih alata
    py -m pytest -q         testovi domena

## Struktura (raste kroz korake)

    config.py           podešavanja (TODAY, putanje; Limits od koraka 1)
    domain/seed.py      početni podaci
    domain/db.py        šema i logika slobodnih termina
    domain/tools.py     4 alata za planera (samo čitanje)
    messages.py         testne poruke sa očekivanim odgovorom
    try_tools.py        ručna proba alata
    tests/              automatski testovi
