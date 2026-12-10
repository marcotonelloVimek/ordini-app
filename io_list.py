"""Lista ingressi/uscite: abbina lista utenze e segnali standard, assegna canali e indirizzi.

Regole (ricavate dalla matrice spirale v74 / commessa Orwashers):
- prima i segnali standard della macchina; un'utenza che corrisponde a uno standard (es. "Status FROM
  Upstream TO Vimek" ↔ "stato da linea monte a vimek 1-2") usa quei canali, gli eventuali canali in più
  vengono messi subito dopo (stato … 3, 4);
- poi le utenze della lista: un gruppo di 2 o più segnali parte da un byte nuovo;
- le emergenze partono da una scheda nuova;
- le righe "Spare" della lista non diventano segnali ma canali liberi da garantire;
- in fondo almeno N canali liberi per tipo.
"""
from __future__ import annotations

import math
import re

from lista_utenze import numero

DIGITALI = ("DI", "DQ")
PREFISSO = {"DI": "%E", "DQ": "%A", "AI": "%EW", "RTD": "%EW", "AQ": "%AW"}
RE_RTD = re.compile(r"PT ?100|PT ?1000|RTD|TERMOCOPP|TERMORESIST|\bTC\b|SONDA", re.I)
RE_ANALOG = re.compile(r"4[-÷ ]?20|0[-÷ ]?10 ?V|ANALOG|TRASDUTT|TRASMETT|CELLA|POTENZIOM|PROPORZ", re.I)
RE_SPARE = re.compile(r"^\s*spare\b|riserva", re.I)


def n_coll(u) -> int:
    return int(numero(u.get("n_coll"), 1) or 1)


def _nome_n(descr: str, i: int, n: int) -> str:
    return descr if n == 1 else f"{descr} {i}"


def costruisci(utenze: dict[str, list[dict]], standard: dict[str, list[dict]], macchine, s: dict) -> dict:
    """Ritorna {tipo: {"slot": [canali…], "liberi_richiesti": int}} prima dell'allocazione in schede."""
    tipi = ("DI", "DQ", "AI", "RTD", "AQ")
    std = {t: [] for t in tipi}
    for m in macchine:
        for sig in standard.get(m, []):
            if sig.get("tipo") in std and sig.get("nome"):
                std[sig["tipo"]].append({**sig, "note": f"standard {m.lower()} (tutte le commesse)", "gruppo": "standard"})
    ute = {t: [] for t in tipi}   # gruppi di canali delle utenze
    eme = []                      # canali emergenze
    liberi_rich = {t: 0 for t in tipi}

    def abbina(tipo, u, n, descr_extra=None) -> int:
        """Usa i segnali standard con chiave corrispondente. Ritorna i canali NON coperti."""
        testo = f"{u.get('descrizione', '')} {u.get('tipologia', '')}"
        cand = [i for i, x in enumerate(std[tipo]) if x.get("chiave") and not x.get("utenza")
                and x["gruppo"] == "standard" and re.search(x["chiave"], testo, re.I)]
        presi = cand[:n]
        for i in presi:
            std[tipo][i]["utenza"] = u["codice"]
            std[tipo][i]["note"] = f"{std[tipo][i]['note']} · {u['codice']}"
        resto = n - len(presi)
        if presi and resto > 0:  # canali in più subito dopo l'ultimo standard abbinato, numerazione continua
            ultimo = std[tipo][presi[-1]]
            base = re.sub(r"\s*\d+\s*$", "", ultimo["nome"])
            k0 = sum(1 for x in std[tipo] if re.sub(r"\s*\d+\s*$", "", x["nome"]) == base)
            nuovi = [{**ultimo, "nome": f"{base} {k0 + j}", "note": u["codice"], "utenza": u["codice"],
                      "gruppo": u["codice"], "safety": ""} for j in range(1, resto + 1)]
            std[tipo][presi[-1] + 1:presi[-1] + 1] = nuovi
            return 0
        return resto if not presi else 0

    def gruppo(tipo, u, n, tipologica):
        ute[tipo].append([{"nome": _nome_n(u.get("descrizione", "") or u["codice"], i, n), "tipologica": tipologica,
                           "note": u["codice"], "fusibile": "", "safety": "", "gruppo": u["codice"]}
                          for i in range(1, n + 1)])

    att = lambda sez: [u for u in utenze.get(sez, []) if u.get("ordina", True)]  # noqa: E731

    for u in att("ingressi"):
        n = n_coll(u)
        t = f"{u.get('tipologia', '')} {u.get('descrizione', '')}"
        tipo = "RTD" if RE_RTD.search(t) else "AI" if RE_ANALOG.search(t) else "DI"
        if RE_SPARE.search(u.get("descrizione", "")):
            liberi_rich[tipo] += n
            continue
        resto = abbina(tipo, u, n)
        if resto:
            gruppo(tipo, u, resto, (u.get("tipologia", "") or "").lower() + (" contatto NO" if tipo == "DI" else ""))

    for u in att("uscite"):
        n = n_coll(u)
        t = f"{u.get('tipologia', '')} {u.get('descrizione', '')}"
        tipo = "AQ" if RE_ANALOG.search(t) else "DQ"
        if RE_SPARE.search(u.get("descrizione", "")):
            liberi_rich[tipo] += n
            continue
        resto = abbina(tipo, u, n)
        if resto:
            tip = (u.get("tipologia", "") or "").lower()
            gruppo(tipo, u, resto, "relè contatti No puliti in morsettiera" if tip.startswith("contatto") else tip)

    for u in att("comandi"):
        n = n_coll(u)
        for tipo, quanti, tip in (("DQ", int(s.get("comandi_uscite") or 0), "teleruttore"),
                                  ("DI", int(s.get("comandi_ingressi") or 0), "termica + teleruttore contatti NO")):
            if not quanti:
                continue
            resto = abbina(tipo, u, n * quanti)
            if resto:
                gruppo(tipo, u, resto, tip)

    if s.get("emergenze_ingressi", True):
        for u in att("emergenze"):
            n = n_coll(u)
            descr = u.get("descrizione", "") or u["codice"]
            for i in range(1, n + 1):
                eme.append({"nome": f"{_nome_n(descr, i, n)} - {u['codice']}" + (f"_{i}" if n > 1 else ""),
                            "tipologica": "contatto NC", "note": u["codice"], "fusibile": "", "safety": "",
                            "gruppo": u["codice"]})

    return {"std": std, "ute": ute, "eme": eme, "liberi_rich": liberi_rich}


def alloca(dati: dict, per_scheda: dict[str, int], s: dict, macchine) -> dict:
    """Mette i canali nelle schede. Ritorna {tipo: {"schede": [[canale…]…], "usati", "liberi"}}."""
    from standard_io import INDIRIZZI

    prima = next((m for m in macchine if m in INDIRIZZI), None)
    byte0 = int(s.get("io_byte_inizio", {}).get(prima, INDIRIZZI.get(prima, {}).get("byte", 0))) if prima else 0
    word0 = int(s.get("io_word_inizio", {}).get(prima, INDIRIZZI.get(prima, {}).get("word", 100))) if prima else 100
    liberi_min = s.get("liberi_min") or {}
    perc = float(s.get("riserva_perc") or 0)
    out = {}
    scheda_analog_in = 0  # AI e RTD condividono l'area %EW

    for tipo in ("DI", "DQ", "AI", "RTD", "AQ"):
        per = per_scheda.get(tipo, 16)
        slot: list[dict | None] = []

        def allinea(passo):
            while len(slot) % passo:
                slot.append(None)

        slot.extend(dati["std"][tipo])
        if tipo in DIGITALI and slot:
            allinea(8)
        for g in dati["ute"][tipo]:
            if tipo in DIGITALI and len(g) >= 2:
                allinea(8)
            slot.extend(g)
        if tipo == "DI" and dati["eme"]:
            allinea(per)
            slot.extend(dati["eme"])
        usati = sum(1 for x in slot if x)
        if not usati:
            continue
        serve_liberi = max(int(liberi_min.get(tipo, 0)), dati["liberi_rich"][tipo], math.ceil(usati * perc / 100))
        n_schede = max(1, math.ceil(len(slot) / per))
        while n_schede * per - usati < serve_liberi:
            n_schede += 1
        slot += [None] * (n_schede * per - len(slot))

        schede = []
        for k in range(n_schede):
            canali = []
            for j in range(per):
                pos = k * per + j
                if tipo in DIGITALI:
                    byte, bit = byte0 + pos // 8, pos % 8
                    ind = f"{PREFISSO[tipo]}{byte}.{bit}"
                    libero = f"Free_{PREFISSO[tipo][1]}_{byte}_{bit}"
                else:
                    kk = (scheda_analog_in + k) if tipo in ("AI", "RTD") else k
                    passo = 10 if per * 2 <= 10 else per * 2
                    ind = f"{PREFISSO[tipo]}{word0 + kk * passo + j * 2}"
                    libero = "libero"
                x = slot[pos]
                canali.append({**(x or {"nome": libero, "tipologica": "libero", "note": "", "fusibile": "",
                                         "safety": "", "gruppo": "libero"}), "indirizzo": ind})
            schede.append(canali)
        if tipo in ("AI", "RTD"):
            scheda_analog_in += n_schede
        out[tipo] = {"schede": schede, "usati": usati, "liberi": n_schede * per - usati}
    return out


def riassunto_scheda(canali: list[dict]) -> str:
    """Testo breve del contenuto di una scheda: «standard (16) · D003 (22) · libero (2)»."""
    parti = []
    for c in canali:
        g = c.get("gruppo") or "libero"
        if parti and parti[-1][0] == g:
            parti[-1][1] += 1
        else:
            parti.append([g, 1])
    return " · ".join(f"{g} ({n})" for g, n in parti)
