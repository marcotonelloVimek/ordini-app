"""Ricava la "taglia" di un articolo dal suo nome (kW, pollici, canali, porte, MB, metri)."""
from __future__ import annotations

import re

NUM = r"(\d+(?:[.,]\d+)?)"
SEP = r"\s*(?:--|–|—|-|…|\.\.\.|÷)\s*"


def _f(x: str) -> float:
    return float(x.replace(",", "."))


def calcola_taglia(categoria: str, famiglia: str, modello: str) -> tuple[float | None, float | None, str]:
    """Ritorna (minimo, massimo, unità). Unità vuota = articolo senza taglia."""
    m = modello or ""
    testo = f"{categoria} {famiglia} {m}".lower()

    # Potenza in kW: "0.37--0.55 kW", "18.5 kW -- 22 kW", "Power 3.5Kw", "FSA (0.2 kW. 0.4 kW)"
    r = re.search(NUM + r"\s*(?:kw)?" + SEP + NUM + r"\s*kw\b", m, re.I)
    if r:
        a, b = _f(r.group(1)), _f(r.group(2))
        return min(a, b), max(a, b), "kW"
    kw = [_f(x) for x in re.findall(NUM + r"\s*kw\b", m, re.I)]
    if kw and "picco" not in m.lower():
        return min(kw), max(kw), "kW"
    if kw:  # "picco:100Kw rated 1.5Kw" -> conta la nominale
        r = re.search(r"rated\s*" + NUM + r"\s*kw", m, re.I)
        v = _f(r.group(1)) if r else min(kw)
        return v, v, "kW"

    # Pannelli HMI: KTP700 / TP1200 / MTP1000 -> pollici
    if "hmi" in testo:
        r = re.search(r"\b(?:K?TP|MTP)(\d{3,4})\b", m, re.I)
        if r:
            v = int(r.group(1)) / 100
            return v, v, '"'

    # Switch: "5 porte", "X208"
    if "switch" in testo or "scalance" in testo:
        r = re.search(r"(\d+)\s*porte", m, re.I) or re.search(r"\bX[BC]?\d(\d\d)\b", m, re.I)
        if r:
            v = float(int(r.group(1)))
            return v, v, "porte"

    # Memorie: "12 Mbyte", "32 Gb", "512Mbyte"
    r = re.search(r"(\d+)\s*(mbyte|mb|gb|gbyte)\b", m, re.I)
    if r:
        v = float(r.group(1)) * (1024 if r.group(2).lower().startswith("g") else 1)
        return v, v, "MB"

    # Cavi: "3 metri", e per i cavi motore anche "30m", "(30 m)", "L=30 m"
    r = re.search(NUM + r"\s*metri\b", m, re.I)
    if not r and re.search(r"cavo|cable|motion.?connect", testo):
        r = re.search(NUM + r"\s*m\b", m, re.I)
    if r:
        v = _f(r.group(1))
        return v, v, "m"

    # Schede I/O: "DI16", "DQ 8", "AI4", "DI\DQ_16", "AI 4 CHs", "4 canali"
    r = re.search(r"\b(?:F-)?(?:DI|DQ|DO|AI|AQ|AO)(?:\\DQ)?\s*_?\s*(\d+)", m, re.I)
    if r:
        v = float(int(r.group(1)))
        return v, v, "canali"
    r = re.search(r"\b(\d+)\s*(?:canali|chs)\b", m, re.I)
    if r:
        v = float(int(r.group(1)))
        return v, v, "canali"

    return None, None, ""


def etichetta(tmin, tmax, unita) -> str:
    if not unita or tmin is None or tmin != tmin:  # None / NaN
        return ""

    def fmt(v: float) -> str:
        if unita == "MB" and v >= 1024:
            return f"{v / 1024:g} GB"
        return f"{v:g}"

    if unita == "MB" and tmin >= 1024:
        return fmt(tmin)
    if tmax is not None and tmax == tmax and tmax != tmin:
        return f"{fmt(tmin)}–{fmt(tmax)} {unita}"
    return f"{fmt(tmin)}{unita}" if unita == '"' else f"{fmt(tmin)} {unita}"


def scegli_per_taglia(articoli: list[dict], valore: float) -> dict | None:
    """L'articolo più piccolo adatto a 'valore'.
    Fasce che si toccano (0.37–0.55, 0.55–0.75…): il valore di confine va nella fascia superiore,
    come nella matrice (motore 0,55 kW → G120C 0,55–0,75). Fasce separate (filtri S200 1.75–2.5) e
    taglie singole (S200 3,5 kW): basta che arrivino al valore."""
    minimi = {round(a["taglia_min"], 6) for a in articoli
              if a.get("taglia_min") is not None and a["taglia_min"] == a["taglia_min"]}

    def ok(a):
        tmin, tmax = a.get("taglia_min"), a.get("taglia_max")
        if tmax is None or tmax != tmax:
            return False
        if tmin is not None and tmin == tmin and tmin < tmax and round(tmax, 6) in minimi:
            return valore < tmax - 1e-9
        return tmax + 1e-9 >= valore

    adatti = [a for a in articoli if ok(a)]
    if not adatti:  # oltre l'ultima fascia: va bene la fascia che arriva esattamente al valore
        adatti = [a for a in articoli if a.get("taglia_max") is not None and a["taglia_max"] == a["taglia_max"]
                  and abs(a["taglia_max"] - valore) < 1e-9]
    if not adatti:
        return None
    return min(adatti, key=lambda a: (a["taglia_max"], a["taglia_min"] or 0))
