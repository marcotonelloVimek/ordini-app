"""Lettura della Lista Utenze (PDF stampato da Excel oppure il file Excel originale)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# Sezioni della lista utenze: chiave interna, titolo nel documento, lettera del codice
SEZIONI = {
    "inverter": ("INVERTER", "A"),
    "brushless": ("BRUSHLESS", "B"),
    "comandi": ("COMANDI", "C"),
    "ingressi": ("DIGITAL IN", "D"),
    "uscite": ("DIGITAL OUT", "E"),
    "emergenze": ("EMERGENZE", "F"),
}
NOMI_SEZIONI = {
    "inverter": "Motori con inverter",
    "brushless": "Motori brushless",
    "comandi": "Motori a comando diretto",
    "ingressi": "Ingressi (sensori, segnali)",
    "uscite": "Uscite (valvole, segnali)",
    "emergenze": "Emergenze",
}
LETTERA_SEZIONE = {v[1]: k for k, v in SEZIONI.items()}

COLONNE = [  # (parola cercata nell'intestazione, chiave)
    ("AZIONAMENTO", "cod_azionamento"),
    ("MOTORE", "cod_motore"),
    ("CODICE", "codice"),
    ("MACCHINA", "descrizione"),
    ("CAV", "cavo"),
    ("COLL", "n_coll"),
    ("POTENZA", "potenza"),
    ("TENSIONE", "tensione"),
    ("FREQ", "frequenza"),
    ("TIPOLOGIA", "tipologia"),
    ("LUMINOSA", "luminosa"),
    ("POSIZIONE", "posizione"),
    ("NOTE", "note"),
]
RE_CODICE = re.compile(r"^[A-F]\d{3}[A-Z0-9_]*$")


@dataclass
class ListaUtenze:
    cliente: str = ""
    commessa: str = ""
    data: str = ""
    utenze: dict[str, list[dict]] = field(default_factory=lambda: {k: [] for k in SEZIONI})
    varie: dict[str, str] = field(default_factory=dict)
    note: list[str] = field(default_factory=list)

    def vuota(self) -> bool:
        return not any(self.utenze.values())


def _txt(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return " ".join(str(v).split())


def numero(v, default: float | None = None) -> float | None:
    """'0.25 Kw' -> 0.25, '3,50 Kw' -> 3.5, '0,55' -> 0.55, '//' -> default"""
    r = re.search(r"\d+(?:[.,]\d+)?", _txt(v))
    return float(r.group(0).replace(",", ".")) if r else default


def _sezione_da_titolo(t: str) -> str | None:
    t = t.upper()
    if t == "VARIE":
        return "varie"
    for k, (titolo, _) in SEZIONI.items():
        if t == titolo or t.endswith(titolo):
            return k
    return None


def _mappa_intestazione(riga: list[str]) -> dict[int, str]:
    mappa = {}
    for i, cella in enumerate(riga):
        c = cella.upper()
        for parola, chiave in COLONNE:
            if parola in c and chiave not in mappa.values():
                mappa[i] = chiave
                break
    return mappa


def leggi_griglie(griglie: list[list[list]]) -> ListaUtenze:
    """Interpreta una lista di tabelle (righe x celle) in una ListaUtenze."""
    lu = ListaUtenze()
    for griglia in griglie:
        sezione, mappa = None, {}
        for riga_raw in griglia:
            riga = [_txt(c) for c in riga_raw]
            piene = [c for c in riga if c]
            if not piene:
                continue
            primo = piene[0]

            # testata documento
            r = re.search(r"\"?([^\"]+?)\"?\s+Comm\.?\s*([A-Za-z0-9/._-]+)", primo)
            if r and not lu.commessa:
                lu.cliente, lu.commessa = r.group(1).strip('" '), r.group(2)
                continue
            if re.fullmatch(r"\d{1,2}/\d{1,2}/\d{2,4}", primo) and not lu.data:
                lu.data = primo
                continue
            if len(piene) == 1:
                s = _sezione_da_titolo(primo)
                if s:
                    sezione, mappa = s, {}
                    continue
            if "CODICE" in (c.upper() for c in riga):
                mappa = _mappa_intestazione(riga)
                continue

            if sezione == "varie" or (sezione is None and len(piene) == 2 and not RE_CODICE.match(primo)):
                if len(piene) >= 2:
                    lu.varie[piene[0].rstrip(":")] = piene[1]
                elif not primo.upper().startswith("NOTE") and not primo.upper().startswith("NB"):
                    lu.note.append(primo)
                continue

            codice = riga[next((i for i, k in mappa.items() if k == "codice"), 0)] if mappa else primo
            if not RE_CODICE.match(codice):
                continue
            sez = sezione or LETTERA_SEZIONE.get(codice[0])
            if sez not in lu.utenze:
                sez = LETTERA_SEZIONE.get(codice[0])
            if not sez:
                continue
            u = {k: riga[i] if i < len(riga) else "" for i, k in mappa.items()}
            u["codice"] = codice
            lu.utenze[sez].append(u)
    return lu


def leggi_pdf(file) -> ListaUtenze:
    import pdfplumber

    griglie = []
    with pdfplumber.open(file) as pdf:
        for p in pdf.pages:
            tabelle = p.extract_tables()
            if tabelle:
                griglie.extend(tabelle)
            else:  # pagina senza tabella riconosciuta: una riga per linea di testo
                griglie.append([[l] for l in (p.extract_text() or "").splitlines()])
    return leggi_griglie(griglie)


def leggi_excel(file) -> ListaUtenze:
    from openpyxl import load_workbook

    wb = load_workbook(file, read_only=True, data_only=True)
    griglie = [[list(r) for r in ws.iter_rows(values_only=True)] for ws in wb.worksheets]
    wb.close()
    return leggi_griglie(griglie)


def leggi(file, nome: str) -> ListaUtenze:
    return leggi_pdf(file) if nome.lower().endswith(".pdf") else leggi_excel(file)


def da_non_ordinare(u: dict) -> bool:
    """Motori «Spare» che di norma non si ordinano. I «Predisposto» invece si ordinano (come nella matrice)."""
    return u.get("descrizione", "").strip().lower().startswith("spare")


_TIPI_CAVO = {"potenza": "Cavo potenza", "power": "Cavo potenza", "encoder": "Cavo encoder",
              "segnale": "Cavo encoder", "signal": "Cavo encoder", "freno": "Cavo freno", "brake": "Cavo freno"}
_RE_CAVO = re.compile(r"\b(potenza|power|encoder|segnale|signal|freno|brake)\b\s*:?\s*"
                      r"([0-9A-Z][0-9A-Z.\-]{5,})?\s*(?:\(?\s*L?\s*=?\s*(\d+(?:[.,]\d+)?)\s*m\b\s*\)?)?", re.I)


def cavi(testo) -> tuple[dict[str, dict], float | None]:
    """Colonna «Cavo» dei brushless: 'Potenza: 6FX3502-5CL12-1DA0 (30m) Encoder: … Freno: …'.
    Ritorna ({"Cavo potenza": {"codice": …, "m": 30.0}, …}, lunghezza generale o None)."""
    t = _txt(testo)
    out: dict[str, dict] = {}
    for tipo, cod, m in _RE_CAVO.findall(t):
        comp = _TIPI_CAVO[tipo.lower()]
        cod = cod if re.search(r"\d", cod or "") and re.search(r"[A-Z]", cod or "", re.I) else ""
        out.setdefault(comp, {"codice": cod, "m": float(m.replace(",", ".")) if m else None})
    lung = [v["m"] for v in out.values() if v["m"]]
    if not lung:  # solo la lunghezza: "30 m", "L=25m"
        r = re.search(r"(\d+(?:[.,]\d+)?)\s*(?:m|metri)\b", t, re.I)
        lung = [float(r.group(1).replace(",", "."))] if r else []
    return out, (max(lung) if lung else None)
