"""Dati tecnici di una commessa calcolati dalla lista utenze, salvati per l'app Collaudi.

Ordini li salva nell'archivio (tabella dati_tecnici, uno per ordine creato da lista utenze); Collaudi li legge
per compilare da sola la scheda di collaudo: PLC/HMI, driver con IP e motori, schede I/O, lista I/O, sicurezze.
Il formato è neutro (non dipende dalle colonne della scheda di collaudo): la conversione la fa Collaudi.
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import datetime

VERSIONE = 1

# tipo di scheda di Ordini -> tipologia della scheda di collaudo e prefisso dell'indirizzo
_TIPI = {"DI": "DI", "DQ": "DO", "AI": "AnaIn", "RTD": "AnaIn", "AQ": "AnaOut"}


def _testo(v) -> str:
    return "" if v is None else re.sub(r"\s+", " ", str(v)).strip()


def _kw(v) -> float | None:
    r = re.search(r"(\d+(?:[.,]\d+)?)", str(v or ""))
    return float(r.group(1).replace(",", ".")) if r else None


def _sigla_descr(nome: str) -> tuple[str, str]:
    """'A001 - Ovens Unloading Conveyor' -> ('A001', 'Ovens Unloading Conveyor')."""
    a, sep, b = str(nome or "").partition(" - ")
    return (a.strip(), b.strip()) if sep else ("", str(nome or "").strip())


def _cerca(righe: list[dict], gruppo: str, *parole: str, escludi: tuple = ()) -> dict:
    for r in righe:
        t = f"{r.get('modello', '')} {r.get('famiglia', '')} {r.get('categoria', '')}".lower()
        if r.get("gruppo") == gruppo and all(p in t for p in parole) and not any(e in t for e in escludi):
            return {"modello": _testo(r.get("modello")), "codice": _testo(r.get("codice")), "marca": "Siemens"
                    if "siemens" in t or str(r.get("codice", "")).replace(" ", "").startswith(("6ES", "6AV", "6GK"))
                    else ""}
    return {}


def prepara(testata: dict, righe: list[dict], info: dict, utenze: dict, macchine: list[str] | None = None,
            impostazioni: dict | None = None, lista: str = "") -> dict:
    """Tutto quello che serve a Collaudi, da ciò che Ordini ha già calcolato per l'ordine e i documenti."""
    impostazioni = impostazioni or {}
    utenze = utenze or {}

    # --- PLC, HMI, rete (dalle righe dell'ordine)
    plc = _cerca(righe, "PLC", "cpu")
    hmi = _cerca(righe, "Pannello operatore", "", escludi=("sd", "scheda", "memory", "card"))

    # --- tensione e frequenza di rete (le più frequenti fra le utenze motore)
    motori = [u for k in ("inverter", "brushless") for u in utenze.get(k, [])]
    tens = Counter(_kw(u.get("tensione")) for u in motori if _kw(u.get("tensione")))
    freq = Counter(_kw(u.get("frequenza")) for u in motori if _kw(u.get("frequenza")))
    rete = {"v_tri": tens.most_common(1)[0][0] if tens else None,
            "freq": freq.most_common(1)[0][0] if freq else None,
            "ip_base": impostazioni.get("ip_base", "")}

    # --- driver (inverter e brushless) con IP, motore e componente scelto
    per_codice = {u.get("codice"): (k, u) for k in ("inverter", "brushless") for u in utenze.get(k, [])}
    driver = []
    for d in info.get("driver", []):
        sigla, descr = _sigla_descr(d.get("nome"))
        tipo, u = per_codice.get(sigla.split("_")[0], ("", {}))
        comp = d.get("componente") or {}
        driver.append({
            "sigla": sigla, "descrizione": descr, "tipo": tipo or ("brushless" if "_" in sigla else "inverter"),
            "ip": _testo(d.get("ip")), "safety": _testo(d.get("safety")), "motore": _testo(d.get("motore")).strip("/"),
            "potenza_kw": _kw(d.get("potenza")), "modello": _testo(comp.get("modello")),
            "codice": _testo(comp.get("codice")), "taglia_kw": comp.get("taglia_max"),
            "tensione": _kw(u.get("tensione")), "frequenza": _kw(u.get("frequenza")),
            "posizione": _testo(d.get("posizione") or u.get("posizione")),
        })

    # --- schede I/O e lista I/O (con l'indirizzo di ogni canale)
    schede, io = [], []
    moduli = info.get("io_moduli", {}) or {}
    for tipo in ("DI", "DQ", "AI", "RTD", "AQ"):
        for n, canali in enumerate(info.get("io", {}).get(tipo, {}).get("schede", []), start=1):
            ind = [c.get("indirizzo", "") for c in canali if c.get("indirizzo")]
            m = moduli.get(tipo) or {}
            schede.append({"tipo": tipo, "tipologia": _TIPI[tipo], "n": n, "sigla": f"{tipo} {n}",
                           "modello": _testo(m.get("modello")), "codice": _testo(m.get("codice")),
                           "marca": "Siemens" if m else "", "canali": len(canali),
                           "da": ind[0] if ind else "", "a": ind[-1] if ind else "", "nuovo_gruppo": n == 1})
            for c in canali:
                io.append({"tipo": tipo, "scheda": f"{tipo} {n}", "indirizzo": _testo(c.get("indirizzo")),
                           "nome": _testo(c.get("nome")), "tipologica": _testo(c.get("tipologica")),
                           "note": _testo(c.get("note")), "gruppo": _testo(c.get("gruppo")),
                           "safety": _testo(c.get("safety")), "fusibile": _testo(c.get("fusibile"))})

    # --- utenze (per descrizioni, posizioni e circuiti di sicurezza)
    campi = ("codice", "descrizione", "potenza", "cod_motore", "cod_azionamento", "tensione", "frequenza",
             "posizione", "tipologia", "n_coll", "cavo", "note")
    ut = {k: [{c: _testo(u.get(c)) for c in campi if _testo(u.get(c))} for u in v if u.get("ordina", True)]
          for k, v in utenze.items()}

    return {
        "versione": VERSIONE, "creato_il": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "commessa": _testo(testata.get("commessa")), "impianto": _testo(testata.get("impianto")),
        "macchine": list(macchine or []), "lista": lista, "plc": plc, "hmi": hmi, "rete": rete,
        "driver": driver, "schede": schede, "io": io, "utenze": ut,
    }
