"""Database e logica per l'app Ordini Materiale (nessuna dipendenza da Streamlit).

L'archivio è su Turso (come Collaudi) oppure, in locale, in un file SQLite: vedi archivio.py.
Tutte le funzioni ricevono come primo argomento l'oggetto Archivio restituito da apri_archivio().
"""
from __future__ import annotations

import csv
import io
import re
import json
import os
import sqlite3
import tempfile
import threading
from datetime import datetime
from pathlib import Path

import pandas as pd

from archivio import DBError, _Locale, _Turso
import struttura
from struttura import classifica
from taglie import calcola_taglia, etichetta

BASE_DIR = Path(__file__).parent
DB_PATH = BASE_DIR / "dati" / "ordini.db"
CATALOGO_CSV = BASE_DIR / "catalogo_iniziale.csv"

STATI = ["Bozza", "Inviato", "Ricevuto parziale", "Ricevuto", "Annullato"]

# Fogli "database" della vecchia matrice Excel -> sezione dell'app
FOGLI_MATRICE = {
    "Database_hardware": "Hardware",
    "Database_driver": "Driver",
    "Database_schede_siemens": "Schede I/O",
}

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS articoli (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        sezione TEXT NOT NULL DEFAULT '', categoria TEXT NOT NULL DEFAULT '', famiglia TEXT NOT NULL DEFAULT '',
        modello TEXT NOT NULL, codice TEXT NOT NULL, attivo INTEGER NOT NULL DEFAULT 1,
        taglia_min REAL, taglia_max REAL, taglia_unita TEXT, gruppo TEXT, componente TEXT,
        macro TEXT DEFAULT '', destinazione TEXT DEFAULT '', produttore TEXT DEFAULT '', fornitore TEXT DEFAULT '',
        codice_fornitore TEXT DEFAULT '', um TEXT DEFAULT 'pz', prezzo REAL, consegna_gg INTEGER,
        stato_articolo TEXT DEFAULT 'Attivo', sostituito_da TEXT DEFAULT '', aggiornato_il TEXT DEFAULT '',
        aggiornato_da TEXT DEFAULT '')""",
    """CREATE TABLE IF NOT EXISTS impostazioni (chiave TEXT PRIMARY KEY, valore TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS ordini (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        commessa TEXT NOT NULL, impianto TEXT DEFAULT '', richiedente TEXT DEFAULT '', note TEXT DEFAULT '',
        stato TEXT NOT NULL DEFAULT 'Bozza', creato_il TEXT NOT NULL, modificato_il TEXT NOT NULL,
        arrivato_il TEXT DEFAULT '', nota_arrivo TEXT DEFAULT '')""",
    """CREATE TABLE IF NOT EXISTS righe_ordine (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ordine_id INTEGER NOT NULL, sezione TEXT DEFAULT '', categoria TEXT DEFAULT '', famiglia TEXT DEFAULT '',
        modello TEXT DEFAULT '', codice TEXT NOT NULL, quantita INTEGER NOT NULL, note TEXT DEFAULT '',
        gruppo TEXT DEFAULT '', qta_arrivata INTEGER DEFAULT 0, arrivato_il TEXT DEFAULT '',
        nota_arrivo TEXT DEFAULT '')""",
    "CREATE INDEX IF NOT EXISTS ix_righe_ordine ON righe_ordine(ordine_id)",
    """CREATE TABLE IF NOT EXISTS storia_stati (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ordine_id INTEGER NOT NULL, stato TEXT NOT NULL, data TEXT DEFAULT '', nota TEXT DEFAULT '',
        utente TEXT DEFAULT '', area TEXT DEFAULT '', registrato_il TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS ix_storia_stati ON storia_stati(ordine_id)",
    # dati tecnici calcolati dalla lista utenze (I/O, driver, schede, PLC/HMI): li legge l'app Collaudi
    """CREATE TABLE IF NOT EXISTS dati_tecnici (
        ordine_id INTEGER PRIMARY KEY, commessa TEXT NOT NULL, impianto TEXT DEFAULT '', macchine TEXT DEFAULT '',
        lista TEXT DEFAULT '', dati_json TEXT NOT NULL, aggiornato_il TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS ix_dati_tecnici ON dati_tecnici(commessa)",
]
# Stati scelti da chi fa gli ordini. Dopo «Inviato» lo stato lo decidono gli arrivi che il magazzino segna
# riga per riga: niente arrivato = Inviato, qualcosa = Ricevuto parziale, tutto = Ricevuto.
STATI_ORDINE = ["Bozza", "Inviato", "Annullato"]
AZIENDA = "Azienda"  # «commessa» degli ordini per l'azienda (utensili, consumabili, licenze d'ufficio…)
STATI_IN_ARRIVO = ["Inviato", "Ricevuto parziale", "Ricevuto"]  # ordini di cui il magazzino segna gli arrivi
STATI_MAGAZZINO = STATI_IN_ARRIVO
STATI_ARRIVO = ("Ricevuto parziale", "Ricevuto")
COLONNE = {
    "articoli": ["id", "sezione", "categoria", "famiglia", "modello", "codice", "attivo", "taglia_min", "taglia_max",
                 "taglia_unita", "gruppo", "componente", "macro", "destinazione", "produttore", "fornitore",
                 "codice_fornitore", "um", "prezzo", "consegna_gg", "stato_articolo", "sostituito_da",
                 "aggiornato_il", "aggiornato_da"],
    "impostazioni": ["chiave", "valore"],
    "ordini": ["id", "commessa", "impianto", "richiedente", "note", "stato", "creato_il", "modificato_il",
               "arrivato_il", "nota_arrivo"],
    "righe_ordine": ["id", "ordine_id", "sezione", "categoria", "famiglia", "modello", "codice", "quantita", "note",
                     "gruppo", "qta_arrivata", "arrivato_il", "nota_arrivo"],
    "storia_stati": ["id", "ordine_id", "stato", "data", "nota", "utente", "area", "registrato_il"],
    "dati_tecnici": ["ordine_id", "commessa", "impianto", "macchine", "lista", "dati_json", "aggiornato_il"],
}


def pulisci(v) -> str:
    """Toglie tab, doppi spazi e spazi iniziali/finali (nella matrice ce ne sono molti)."""
    if v is None or (isinstance(v, float) and v != v):  # None o NaN
        return ""
    return " ".join(str(v).split())


# ---------------------------------------------------------------- archivio
class Archivio:
    """Turso (se ci sono url e token) oppure file SQLite locale. Stessa interfaccia per entrambi."""

    def __init__(self, path: str | Path | None = None, turso_url: str | None = None, turso_token: str | None = None):
        if turso_url:
            if not turso_token:
                raise DBError("Manca il token di Turso.")
            self.b = _Turso(turso_url, turso_token)
        else:
            self.b = _Locale(path or DB_PATH)
        self.kind, self.descr = self.b.kind, self.b.descr
        self._lock = threading.RLock()

    def q(self, sql: str, p=()) -> list[dict]:
        return self.b.run([(sql, p)])[0]

    def tx(self, stmts: list) -> list[list[dict]]:
        out = []
        with self._lock:
            for i in range(0, len(stmts), 400):  # a blocchi, per non mandare a Turso richieste troppo grandi
                out += self.b.run(stmts[i:i + 400], tx=True)
        return out


def apri_archivio(path=None, turso_url: str | None = None, turso_token: str | None = None) -> Archivio:
    a = Archivio(path, turso_url, turso_token)
    init_db(a)
    return a


# Da aumentare a ogni modifica dello schema: l'app rifà l'aggiornamento dell'archivio anche se il collegamento
# era già aperto (Streamlit Cloud tiene in memoria quello della versione precedente).
VERSIONE_SCHEMA = 7


def init_db(c: Archivio) -> None:
    c.b.run([(s, ()) for s in SCHEMA])
    # aggiornamento di archivi creati con la prima versione (senza taglie)
    colonne = {r["name"] for r in c.q("PRAGMA table_info(articoli)")}
    for col, tipo in (("taglia_min", "REAL"), ("taglia_max", "REAL"), ("taglia_unita", "TEXT"),
                      ("gruppo", "TEXT"), ("componente", "TEXT"), ("macro", "TEXT DEFAULT ''"),
                      ("destinazione", "TEXT DEFAULT ''"), ("produttore", "TEXT DEFAULT ''"),
                      ("fornitore", "TEXT DEFAULT ''"), ("codice_fornitore", "TEXT DEFAULT ''"), ("um", "TEXT DEFAULT 'pz'"),
                      ("prezzo", "REAL"), ("consegna_gg", "INTEGER"), ("stato_articolo", "TEXT DEFAULT 'Attivo'"),
                      ("sostituito_da", "TEXT DEFAULT ''"), ("aggiornato_il", "TEXT DEFAULT ''"),
                      ("aggiornato_da", "TEXT DEFAULT ''")):
        if col not in colonne:
            c.q(f"ALTER TABLE articoli ADD COLUMN {col} {tipo}")
    col_righe = {r["name"] for r in c.q("PRAGMA table_info(righe_ordine)")}
    if "gruppo" not in col_righe:
        c.q("ALTER TABLE righe_ordine ADD COLUMN gruppo TEXT DEFAULT ''")  # per il riepilogo in Timbra
    for col, tipo in (("qta_arrivata", "INTEGER DEFAULT 0"), ("arrivato_il", "TEXT DEFAULT ''"),
                      ("nota_arrivo", "TEXT DEFAULT ''")):  # arrivi segnati riga per riga dal magazzino
        if col not in col_righe:
            c.q(f"ALTER TABLE righe_ordine ADD COLUMN {col} {tipo}")
    col_ordini = {r["name"] for r in c.q("PRAGMA table_info(ordini)")}
    for col in ("arrivato_il", "nota_arrivo"):  # arrivo del materiale in sede (lo segna anche il magazzino)
        if col not in col_ordini:
            c.q(f"ALTER TABLE ordini ADD COLUMN {col} TEXT DEFAULT ''")
    # articoli senza gruppo/componente (archivi creati prima della divisione per componenti): li assegno io
    da_fare = c.q("SELECT id, sezione, categoria, famiglia, modello FROM articoli WHERE gruppo IS NULL OR gruppo = ''")
    if da_fare:
        c.tx([("UPDATE articoli SET gruppo=?, componente=? WHERE id=?",
               classifica(r["sezione"], r["categoria"], r["famiglia"], r["modello"]) + (r["id"],)) for r in da_fare])
    # macro sezione e destinazione per gli articoli che non le hanno (archivi precedenti): dal gruppo
    senza = c.q("SELECT DISTINCT gruppo FROM articoli WHERE macro IS NULL OR macro = '' OR destinazione IS NULL "
                "OR destinazione = ''")
    if senza:
        stmts = []
        for r in senza:
            g = r["gruppo"] or ""
            stmts += [("UPDATE articoli SET macro=? WHERE gruppo=? AND (macro IS NULL OR macro='')",
                       (struttura.macro_di(g), g)),
                      ("UPDATE articoli SET destinazione=? WHERE gruppo=? AND (destinazione IS NULL OR destinazione='')",
                       (struttura.destinazione_di(g), g))]
        stmts += [("UPDATE articoli SET stato_articolo='Fuori produzione' WHERE attivo=0 AND "
                   "(stato_articolo IS NULL OR stato_articolo='' OR stato_articolo='Attivo')", ()),
                  ("UPDATE articoli SET stato_articolo='Attivo' WHERE stato_articolo IS NULL OR stato_articolo=''", ()),
                  ("UPDATE articoli SET um = CASE WHEN taglia_unita='m' THEN 'm' ELSE 'pz' END "
                   "WHERE um IS NULL OR um=''", ())]
        c.tx(stmts)
    if c.q("SELECT COUNT(*) AS n FROM articoli")[0]["n"] == 0 and CATALOGO_CSV.exists():
        with open(CATALOGO_CSV, encoding="utf-8") as f:
            _inserisci_articoli(c, list(csv.DictReader(f, delimiter=";")))


def ricalcola_taglie(c: Archivio, solo_mancanti: bool = False) -> None:
    q = "SELECT id, categoria, famiglia, modello FROM articoli"
    if solo_mancanti:
        q += " WHERE taglia_unita IS NULL"
    stmts = []
    for r in c.q(q):
        tmin, tmax, u = calcola_taglia(r["categoria"], r["famiglia"], r["modello"])
        stmts.append(("UPDATE articoli SET taglia_min=?, taglia_max=?, taglia_unita=? WHERE id=?",
                      (tmin, tmax, u, r["id"])))
    if stmts:
        c.tx(stmts)


ACQUISTI = ["macro", "destinazione", "produttore", "fornitore", "codice_fornitore", "um", "prezzo", "consegna_gg",
            "stato_articolo", "sostituito_da"]  # dati gestiti dall'ufficio acquisti
CAMPI_ARTICOLO = ["sezione", "categoria", "famiglia", "modello", "codice", "attivo", "taglia_min", "taglia_max",
                  "taglia_unita", "gruppo", "componente"] + ACQUISTI


def _int(v):
    n = _num(v)
    return None if n is None else int(round(n))


def _valori_articolo(r: dict, attivo: int = 1, taglia: tuple | None = None, utente: dict | None = None) -> dict | None:
    """Valori da scrivere per un articolo (con i default ricavati da gruppo e nome). None se manca modello/codice."""
    modello, codice = pulisci(r.get("modello")), pulisci(r.get("codice"))
    if not modello or not codice:
        return None
    cat, fam, sez = pulisci(r.get("categoria")), pulisci(r.get("famiglia")), pulisci(r.get("sezione"))
    tmin, tmax, u = taglia if taglia else calcola_taglia(cat, fam, modello)
    gruppo, comp = pulisci(r.get("gruppo")), pulisci(r.get("componente"))
    if not gruppo or not comp:  # non indicati: li ricavo da categoria/famiglia/modello
        g2, c2 = classifica(sez, cat, fam, modello)
        gruppo, comp = gruppo or g2, comp or c2
    macro = pulisci(r.get("macro"))
    if gruppo in struttura.tutti_i_gruppi():  # gruppo conosciuto: la macro sezione è la sua
        macro = struttura.macro_di(gruppo)
    macro = next((m for m in struttura.MACRO if m.lower() == macro.lower()), "") or struttura.macro_di(gruppo)
    dest = pulisci(r.get("destinazione"))
    dest = next((d for d in struttura.DESTINAZIONI if d.lower() == dest.lower()), "") or struttura.destinazione_di(gruppo)
    stato = pulisci(r.get("stato_articolo"))
    stato = next((s for s in struttura.STATI_ARTICOLO if s.lower() == stato.lower()), "") or \
        ("Attivo" if attivo else "Fuori produzione")
    u_m = pulisci(r.get("um")) or ("m" if u == "m" else "pz")
    out = {"sezione": sez or gruppo, "categoria": cat, "famiglia": fam, "modello": modello, "codice": codice,
           "attivo": 0 if stato == "Fuori produzione" else 1,  # lo stato decide se l'articolo si può ordinare
           "taglia_min": tmin, "taglia_max": tmax, "taglia_unita": u, "gruppo": gruppo, "componente": comp,
           "macro": macro, "destinazione": dest, "produttore": pulisci(r.get("produttore")),
           "fornitore": pulisci(r.get("fornitore")), "codice_fornitore": pulisci(r.get("codice_fornitore")),
           "um": u_m, "prezzo": _num(r.get("prezzo")), "consegna_gg": _int(r.get("consegna_gg")),
           "stato_articolo": stato, "sostituito_da": pulisci(r.get("sostituito_da"))}
    if utente is not None:
        out["aggiornato_il"] = _ora()
        out["aggiornato_da"] = utente.get("name") or utente.get("username") or ""
    return out


def _stmt_articolo(r: dict, attivo: int = 1, taglia: tuple | None = None, utente: dict | None = None):
    v = _valori_articolo(r, attivo, taglia, utente)
    if not v:
        return None
    return (f"INSERT INTO articoli ({', '.join(v)}) VALUES ({','.join('?' * len(v))})", tuple(v.values()))


def _taglia_da_riga(r: dict):
    """Taglia scritta a mano nella tabella (None: la ricavo dal nome)."""
    tmin, tmax, u = _num(r.get("taglia_min")), _num(r.get("taglia_max")), pulisci(r.get("taglia_unita"))
    if tmin is None and tmax is not None:
        tmin = tmax
    if tmin is None:
        return None
    if not u:
        cavo = re.search(r"cavo|cable|motion.?connect", f"{r.get('componente', '')} {r.get('famiglia', '')} "
                                                         f"{r.get('modello', '')}", re.I)
        u = "m" if cavo else "kW"
    return tmin, tmax if tmax is not None else tmin, u


def _inserisci_articoli(c: Archivio, righe: list[dict]) -> int:
    stmts = [s for s in (_stmt_articolo(r) for r in righe) if s]
    if stmts:
        c.tx(stmts)
    return len(stmts)


# ---------------------------------------------------------------- catalogo
def catalogo(c: Archivio, solo_attivi: bool = True) -> pd.DataFrame:
    colonne = ["id", "gruppo", "componente", "sezione", "categoria", "famiglia", "modello", "codice", "taglia_min",
               "taglia_max", "taglia_unita", "attivo"] + ACQUISTI + ["aggiornato_il", "aggiornato_da"]
    q = f"SELECT {', '.join(colonne)} FROM articoli"
    if solo_attivi:
        q += " WHERE attivo = 1 AND COALESCE(stato_articolo, 'Attivo') <> 'Fuori produzione'"
    q += " ORDER BY gruppo, componente, categoria, famiglia, taglia_unita, taglia_min, taglia_max, modello"
    df = pd.DataFrame(c.q(q), columns=colonne)
    for col in ("gruppo", "componente", "sezione", "categoria", "famiglia", "modello", "codice", "macro",
                "destinazione", "produttore", "fornitore", "codice_fornitore", "um", "stato_articolo", "sostituito_da",
                "aggiornato_il", "aggiornato_da"):
        df[col] = df[col].fillna("").astype(str)
    df["stato_articolo"] = df["stato_articolo"].replace("", "Attivo")
    df["um"] = df["um"].replace("", "pz")
    df["prezzo"] = pd.to_numeric(df["prezzo"], errors="coerce")
    df["consegna_gg"] = pd.to_numeric(df["consegna_gg"], errors="coerce").astype("Int64")
    df["taglia_min"] = pd.to_numeric(df["taglia_min"], errors="coerce")
    df["taglia_max"] = pd.to_numeric(df["taglia_max"], errors="coerce")
    df["attivo"] = df["attivo"].fillna(1).astype(int).astype(bool)
    df["taglia_unita"] = df["taglia_unita"].fillna("")
    df.insert(df.columns.get_loc("taglia_min"), "taglia",
              [etichetta(a, b, u) for a, b, u in zip(df["taglia_min"], df["taglia_max"], df["taglia_unita"])])
    return df


def _num(v):
    if isinstance(v, str):  # "1.234,50 €", "0,12", "12.5"
        t = v.replace("€", "").replace(" ", "").strip()
        if "," in t:
            t = t.replace(".", "").replace(",", ".")
        v = t
    try:
        v = float(v)
        return None if v != v else v
    except (TypeError, ValueError):
        return None


def _uguale(a, b) -> bool:
    na, nb = _num(a), _num(b)
    if na is not None or nb is not None:
        return na == nb
    return pulisci(a) == pulisci(b)


def salva_articoli(c: Archivio, prima: pd.DataFrame, dopo: pd.DataFrame, utente: dict | None = None,
                   default: dict | None = None) -> dict:
    """Salva le modifiche di una parte del catalogo: aggiorna le righe cambiate (con chi e quando), aggiunge le
    nuove (senza id) e cancella quelle tolte dalla tabella. default: valori per le righe nuove (gruppo…)."""
    default = default or {}
    vecchi = {int(r["id"]): r for r in prima.to_dict("records") if r.get("id") is not None and not pd.isna(r["id"])}
    stmts, conta, visti = [], {"aggiornati": 0, "nuovi": 0, "eliminati": 0}, set()
    for r in dopo.to_dict("records"):
        r = {k: (None if not isinstance(v, (list, dict)) and pd.isna(v) else v) for k, v in r.items()}
        rid = r.get("id")
        rid = int(rid) if rid is not None else None
        if rid not in vecchi:  # riga nuova: gruppo, tipo… quelli che sto guardando
            for k, v in default.items():
                if not pulisci(r.get(k)):
                    r[k] = v
        if rid in vecchi:
            visti.add(rid)
            v0 = vecchi[rid]
            if all(_uguale(r.get(k), v0.get(k)) for k in CAMPI_ARTICOLO if k in r and k in v0):
                continue
            attivo = 0 if r.get("attivo") is False else 1
            v = _valori_articolo({**v0, **r}, attivo, _taglia_da_riga({**v0, **r}), utente or {})
            if not v:
                continue
            stmts.append((f"UPDATE articoli SET {', '.join(k + '=?' for k in v)} WHERE id=?", tuple(v.values()) + (rid,)))
            conta["aggiornati"] += 1
        else:
            s = _stmt_articolo(r, 1, _taglia_da_riga(r), utente or {})
            if s:
                stmts.append(s)
                conta["nuovi"] += 1
    for rid in set(vecchi) - visti:
        stmts.append(("DELETE FROM articoli WHERE id=?", (rid,)))
        conta["eliminati"] += 1
    if stmts:
        c.tx(stmts)
    return conta


def leggi_catalogo_da_matrice(file) -> list[dict]:
    """Legge i fogli Database_* di una matrice .xlsm/.xlsx."""
    from openpyxl import load_workbook

    wb = load_workbook(file, read_only=True, data_only=True)
    righe, visti = [], set()
    for foglio, sezione in FOGLI_MATRICE.items():
        if foglio not in wb.sheetnames:
            continue
        for r in wb[foglio].iter_rows(min_row=2, max_col=4, values_only=True):
            cat, fam, mod, cod = (pulisci(x) for x in (list(r) + [None] * 4)[:4])
            if not mod or not cod or (cat, fam, mod, cod) in visti:
                continue
            visti.add((cat, fam, mod, cod))
            righe.append({"sezione": sezione, "categoria": cat, "famiglia": fam, "modello": mod, "codice": cod})
    wb.close()
    return righe


_SINONIMI = {"macro": "macro", "macro sezione": "macro", "macrosezione": "macro", "destinazione": "destinazione",
             "per": "destinazione", "produttore": "produttore", "marca": "produttore", "fornitore": "fornitore",
             "codice fornitore": "codice_fornitore", "cod. fornitore": "codice_fornitore", "um": "um", "u.m.": "um",
             "unità di misura": "um", "prezzo": "prezzo", "prezzo unitario": "prezzo", "prezzo €": "prezzo",
             "prezzo (€)": "prezzo", "consegna (gg)": "consegna_gg", "consegna gg": "consegna_gg",
             "consegna": "consegna_gg", "tempo di consegna": "consegna_gg", "lead time": "consegna_gg",
             "stato": "stato_articolo", "stato articolo": "stato_articolo", "sostituito da": "sostituito_da",
             "sostitutivo": "sostituito_da", "taglia da": "taglia_min", "taglia a": "taglia_max",
             "unità taglia": "taglia_unita", "aggiornato il": None, "aggiornato da": None,
             "gruppo": "gruppo", "componente": "componente", "tipo componente": "componente", "tipo": "componente",
             "sezione": "sezione", "categoria": "categoria", "famiglia": "famiglia", "serie": "famiglia",
             "modello": "modello", "descrizione": "modello", "articolo": "modello", "codice": "codice",
             "codice articolo": "codice", "mlfb": "codice", "taglia_min": "taglia_min", "taglia_max": "taglia_max",
             "taglia_unita": "taglia_unita", "potenza": "taglia_max", "lunghezza": "lunghezza",
             "lunghezza (m)": "lunghezza", "lunghezza m": "lunghezza", "metri": "lunghezza"}


def leggi_articoli_da_tabella(file, nome: str, solo_codice: bool = False) -> list[dict]:
    """Excel o CSV con una riga di intestazione (Gruppo, Componente, Famiglia, Modello, Codice, …).
    solo_codice: basta il codice (per aggiornare prezzi, fornitori… degli articoli già presenti)."""
    if nome.lower().endswith(".csv"):
        raw = file.getvalue() if hasattr(file, "getvalue") else open(file, "rb").read()
        testo = raw.decode("utf-8-sig", errors="replace")
        sep = ";" if testo.count(";") >= testo.count(",") else ","
        df = pd.read_csv(io.StringIO(testo), sep=sep, dtype=str)
    else:
        df = pd.read_excel(file, dtype=str)
    mappa = {col: _SINONIMI.get(" ".join(str(col).lower().split())) for col in df.columns}
    df = df.rename(columns={k: v for k, v in mappa.items() if v}).loc[:, [v for v in mappa.values() if v]]
    if "codice" not in df or ("modello" not in df and not solo_codice):
        raise DBError("Nel file servono almeno le colonne «Modello» (o «Descrizione») e «Codice».")
    out = []
    for r in df.fillna("").to_dict("records"):
        if (pulisci(r.get("modello")) or solo_codice) and pulisci(r.get("codice")):
            if pulisci(r.get("lunghezza")) and not pulisci(r.get("taglia_max")):  # cavi: taglia in metri
                r["taglia_max"], r["taglia_unita"] = r["lunghezza"], "m"
            r.pop("lunghezza", None)
            if "taglia_max" in r and not r.get("taglia_min"):
                r["taglia_min"] = r["taglia_max"]
            out.append(r)
    return out


def aggiorna_catalogo_da_file(c: Archivio, file, nome: str, aggiorna: bool = False,
                              utente: dict | None = None) -> tuple[int, int] | tuple[int, int, int]:
    """Matrice (fogli Database_…) oppure tabella generica. Aggiunge gli articoli nuovi; con aggiorna=True cambia
    anche quelli già presenti con lo stesso codice (solo le colonne scritte nel file). Ritorna (nuovi, letti) o,
    con aggiorna, (nuovi, letti, aggiornati)."""
    if aggiorna:
        return _importa_e_aggiorna(c, file, nome, utente)
    righe = []
    if not nome.lower().endswith(".csv"):
        righe = leggi_catalogo_da_matrice(file)
        if hasattr(file, "seek"):
            file.seek(0)
    if not righe:
        righe = leggi_articoli_da_tabella(file, nome)
    esistenti = {(pulisci(r["modello"]), pulisci(r["codice"])) for r in c.q("SELECT modello, codice FROM articoli")}
    nuovi = [r for r in righe if (pulisci(r["modello"]), pulisci(r["codice"])) not in esistenti]
    stmts = []
    for r in nuovi:
        tmin, tmax = _num(r.get("taglia_min")), _num(r.get("taglia_max"))
        cavo = re.search(r"cavo|cable|motion.?connect", f"{r.get('componente', '')} {r.get('famiglia', '')} "
                                                         f"{r.get('modello', '')}", re.I)
        u = pulisci(r.get("taglia_unita")) or (("m" if cavo else "kW") if tmin is not None else "")
        stmt = _stmt_articolo(r, 1, (tmin, tmax if tmax is not None else tmin, u) if tmin is not None else None)
        if stmt:
            stmts.append(stmt)
    if stmts:
        c.tx(stmts)
    return len(stmts), len(righe)


def aggiungi_articolo(c: Archivio, r: dict, utente: dict | None = None) -> None:
    """Un articolo nuovo dalla maschera «Nuovo articolo». Errore se lo stesso codice c'è già nello stesso gruppo."""
    if not pulisci(r.get("codice")) or not pulisci(r.get("modello")):
        raise DBError("Servono codice e descrizione.")
    doppio = c.q("SELECT id FROM articoli WHERE REPLACE(UPPER(codice), ' ', '')=? AND gruppo=?",
                 (_cod(r["codice"]), pulisci(r.get("gruppo"))))
    if doppio:
        raise DBError(f"Il codice {r['codice']} c'è già nel gruppo {r.get('gruppo')}.")
    c.tx([_stmt_articolo(r, 1, _taglia_da_riga(r), utente or {})])


def _importa_e_aggiorna(c: Archivio, file, nome: str, utente: dict | None) -> tuple[int, int, int]:
    righe = leggi_articoli_da_tabella(file, nome, solo_codice=True)
    esistenti: dict[str, list] = {}
    for r in c.q("SELECT * FROM articoli"):  # lo stesso codice può stare in più gruppi: li aggiorno tutti
        esistenti.setdefault(_cod(r["codice"]), []).append(r)
    stmts, nuovi, agg = [], 0, 0
    for r in righe:
        r = {k: v for k, v in r.items() if pulisci(v)}  # solo le colonne compilate
        vecchi = esistenti.get(_cod(r.get("codice")))
        if vecchi:
            cambiato = False
            for vecchio in vecchi:
                unito = {**vecchio, **r}
                if all(_uguale(unito.get(k), vecchio.get(k)) for k in CAMPI_ARTICOLO):
                    continue
                tag = _taglia_da_riga(r) or ((vecchio["taglia_min"], vecchio["taglia_max"], vecchio["taglia_unita"])
                                             if vecchio.get("taglia_unita") else None)
                v = _valori_articolo(unito, vecchio.get("attivo", 1), tag, utente or {})
                if v:
                    stmts.append((f"UPDATE articoli SET {', '.join(k + '=?' for k in v)} WHERE id=?",
                                  tuple(v.values()) + (vecchio["id"],)))
                    cambiato = True
            agg += cambiato
        else:
            s = _stmt_articolo(r, 1, _taglia_da_riga(r), utente or {})
            if s:
                stmts.append(s)
                nuovi += 1
                esistenti[_cod(r.get("codice"))] = [r]
    if stmts:
        c.tx(stmts)
    return nuovi, len(righe), agg


COLONNE_EXCEL = {"macro": "Macro", "gruppo": "Gruppo", "componente": "Componente", "famiglia": "Famiglia",
                 "modello": "Modello", "codice": "Codice", "produttore": "Produttore", "fornitore": "Fornitore",
                 "codice_fornitore": "Codice fornitore", "um": "UM", "prezzo": "Prezzo", "consegna_gg": "Consegna (gg)",
                 "stato_articolo": "Stato", "sostituito_da": "Sostituito da", "destinazione": "Destinazione",
                 "taglia_min": "Taglia da", "taglia_max": "Taglia a", "taglia_unita": "Unità taglia",
                 "aggiornato_il": "Aggiornato il", "aggiornato_da": "Aggiornato da"}


def catalogo_excel(df: pd.DataFrame) -> bytes:
    """Catalogo (o una parte) in Excel, con le stesse colonne che si possono reimportare per aggiornarlo."""
    from openpyxl.styles import Font, PatternFill
    out = df[[k for k in COLONNE_EXCEL if k in df.columns]].rename(columns=COLONNE_EXCEL)
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        out.to_excel(xw, sheet_name="Catalogo", index=False)
        ws = xw.book["Catalogo"]
        for cell in ws[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="052341")
        larg = {"Modello": 48, "Famiglia": 34, "Gruppo": 22, "Componente": 24, "Codice": 22, "Fornitore": 20,
                "Produttore": 16, "Codice fornitore": 18}
        for i, col in enumerate(out.columns, start=1):
            ws.column_dimensions[ws.cell(1, i).column_letter].width = larg.get(col, 13)
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
    return buf.getvalue()


def aggiorna_catalogo_da_matrice(c: Archivio, file) -> tuple[int, int]:
    """Aggiunge gli articoli della matrice che non sono già a catalogo. Ritorna (nuovi, letti)."""
    righe = leggi_catalogo_da_matrice(file)
    esistenti = {(r["categoria"], r["famiglia"], r["modello"], r["codice"])
                 for r in c.q("SELECT categoria, famiglia, modello, codice FROM articoli")}
    nuovi = [r for r in righe if (r["categoria"], r["famiglia"], r["modello"], r["codice"]) not in esistenti]
    _inserisci_articoli(c, nuovi)
    return len(nuovi), len(righe)


def leggi_ordini_da_matrice(file) -> list[dict]:
    """Legge il foglio 'Ordini' di una matrice: Categoria | Famiglia | Modello | Codice | quantità."""
    from openpyxl import load_workbook

    wb = load_workbook(file, read_only=True, data_only=True)
    if "Ordini" not in wb.sheetnames:
        wb.close()
        return []
    out = []
    for r in wb["Ordini"].iter_rows(min_row=2, max_col=5, values_only=True):
        cat, fam, mod, cod = (pulisci(x) for x in (list(r) + [None] * 5)[:4])
        qta = (list(r) + [None] * 5)[4]
        if not cod or cod.lower() == "codice":
            continue
        try:
            qta = int(float(qta))
        except (TypeError, ValueError):
            qta = 1
        if qta > 0:
            out.append({"sezione": "", "categoria": cat, "famiglia": fam, "modello": mod, "codice": cod, "quantita": qta})
    wb.close()
    return out


# ---------------------------------------------------------------- impostazioni
def leggi_impostazioni(c: Archivio, default: dict) -> dict:
    out = dict(default)
    for r in c.q("SELECT chiave, valore FROM impostazioni"):
        if r["chiave"] in out:
            out[r["chiave"]] = json.loads(r["valore"])
    return out


def salva_impostazioni(c: Archivio, valori: dict) -> None:
    c.tx([("INSERT OR REPLACE INTO impostazioni (chiave, valore) VALUES (?, ?)", (k, json.dumps(v)))
          for k, v in valori.items()])


# ---------------------------------------------------------------- ordini
def _ora() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def _stmt_righe(ordine_id: int, righe: list[dict]) -> list:
    return [("INSERT INTO righe_ordine (ordine_id, sezione, categoria, famiglia, modello, codice, quantita, note,"
             " gruppo, qta_arrivata, arrivato_il, nota_arrivo) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
             (ordine_id, r.get("sezione", "") or "", r.get("categoria", "") or "", r.get("famiglia", "") or "",
              r.get("modello", "") or "", r["codice"], int(r["quantita"]), r.get("note", "") or "",
              r.get("gruppo", "") or r.get("sezione", "") or "", int(r.get("qta_arrivata") or 0),
              r.get("arrivato_il") or "", r.get("nota_arrivo") or ""))
            for r in righe]


def _cod(c) -> str:
    return "".join(str(c or "").split()).upper()


def stato_da_righe(righe: list[dict]) -> str:
    """Inviato / Ricevuto parziale / Ricevuto in base a quanto è arrivato."""
    ordinati = sum(int(r.get("quantita") or 0) for r in righe)
    arrivati = sum(min(int(r.get("qta_arrivata") or 0), int(r.get("quantita") or 0)) for r in righe)
    if not arrivati:
        return "Inviato"
    return "Ricevuto" if arrivati >= ordinati else "Ricevuto parziale"


def _data_arrivo(righe: list[dict]) -> str:
    """Ultimo giorno di arrivo (gg/mm/aaaa) fra le righe."""
    def chiave(d):
        try:
            return datetime.strptime(d, "%d/%m/%Y")
        except (TypeError, ValueError):
            return datetime.min
    date = [r.get("arrivato_il") for r in righe if r.get("arrivato_il") and int(r.get("qta_arrivata") or 0) > 0]
    return max(date, key=chiave) if date else ""


def _riporta_arrivi(vecchie: list[dict], nuove: list[dict]) -> list[dict]:
    """Un ordine modificato dopo l'invio non perde gli arrivi già segnati: li riporto per codice."""
    resto: dict[str, list] = {}
    for r in vecchie:
        if int(r.get("qta_arrivata") or 0) > 0:
            resto.setdefault(_cod(r["codice"]), []).append(
                [int(r["qta_arrivata"]), r.get("arrivato_il") or "", r.get("nota_arrivo") or ""])
    out = []
    for r in nuove:
        r = dict(r)
        coda = resto.get(_cod(r["codice"]), [])
        if coda and "qta_arrivata" not in r:
            q = min(coda[0][0], int(r["quantita"]))
            r["qta_arrivata"], r["arrivato_il"], r["nota_arrivo"] = q, coda[0][1], coda[0][2]
            coda[0][0] -= q
            if coda[0][0] <= 0:
                coda.pop(0)
        out.append(r)
    return out


def salva_ordine(c: Archivio, testata: dict, righe: list[dict], ordine_id: int | None = None) -> int:
    t = (testata["commessa"], testata.get("impianto", "") or "", testata.get("richiedente", "") or "",
         testata.get("note", "") or "", testata.get("stato", "Bozza") or "Bozza")
    if ordine_id is None:
        r = c.tx([("INSERT INTO ordini (commessa, impianto, richiedente, note, stato, creato_il, modificato_il)"
                   " VALUES (?,?,?,?,?,?,?) RETURNING id", t + (_ora(), _ora()))])
        ordine_id = int(r[0][0]["id"])
        if righe:
            c.tx(_stmt_righe(ordine_id, righe))
        return ordine_id
    vecchie = c.q("SELECT codice, quantita, qta_arrivata, arrivato_il, nota_arrivo FROM righe_ordine "
                  "WHERE ordine_id=? ORDER BY id", (ordine_id,))
    righe = _riporta_arrivi(vecchie, righe)
    stato = t[4]
    if stato in STATI_IN_ARRIVO:  # dopo l'invio lo stato lo decidono gli arrivi
        stato = stato_da_righe(righe)
    c.tx([("UPDATE ordini SET commessa=?, impianto=?, richiedente=?, note=?, stato=?, modificato_il=?, arrivato_il=? "
           "WHERE id=?", t[:4] + (stato, _ora(), _data_arrivo(righe) if stato == "Ricevuto" else "", ordine_id)),
          ("DELETE FROM righe_ordine WHERE ordine_id=?", (ordine_id,))] + _stmt_righe(ordine_id, righe))
    return ordine_id


def trova_ordine(c: Archivio, commessa: str, note: str) -> int | None:
    r = c.q("SELECT id FROM ordini WHERE commessa=? AND note=? ORDER BY id DESC LIMIT 1", (commessa, note))
    return int(r[0]["id"]) if r else None


def elenco_ordini(c: Archivio) -> pd.DataFrame:
    rows = c.q("""SELECT o.id, o.commessa, o.impianto, o.richiedente, o.stato, o.arrivato_il, o.creato_il,
                         o.modificato_il, COUNT(r.id) AS articoli, COALESCE(SUM(r.quantita),0) AS pezzi,
                         COALESCE(SUM(MIN(COALESCE(r.qta_arrivata,0), r.quantita)),0) AS arrivati
                  FROM ordini o LEFT JOIN righe_ordine r ON r.ordine_id = o.id
                  GROUP BY o.id ORDER BY o.id DESC""")
    df = pd.DataFrame(rows, columns=["id", "commessa", "impianto", "richiedente", "stato", "arrivato_il",
                                     "creato_il", "modificato_il", "articoli", "pezzi", "arrivati"])
    for col in ("commessa", "impianto", "richiedente", "stato", "arrivato_il"):
        df[col] = df[col].fillna("").astype(str)
    return df


def leggi_ordine(c: Archivio, ordine_id: int) -> tuple[dict, list[dict]]:
    t = c.q("SELECT * FROM ordini WHERE id=?", (ordine_id,))
    righe = c.q("SELECT id, sezione, categoria, famiglia, modello, codice, quantita, note, gruppo, qta_arrivata,"
                " arrivato_il, nota_arrivo FROM righe_ordine WHERE ordine_id=? ORDER BY id", (ordine_id,))
    for r in righe:
        r["qta_arrivata"] = int(r.get("qta_arrivata") or 0)
        r["arrivato_il"], r["nota_arrivo"] = r.get("arrivato_il") or "", r.get("nota_arrivo") or ""
    if not t:
        raise DBError(f"Ordine #{ordine_id} non trovato.")
    return t[0], righe


def cambia_stato(c: Archivio, ordine_id: int, stato: str, data: str = "", nota: str = "",
                 utente: dict | None = None) -> None:
    """Cambia lo stato e lo registra nella storia (chi, quando). data = giorno di arrivo in sede (gg/mm/aaaa)
    per «Ricevuto» e «Ricevuto parziale»; tornando a uno stato senza arrivo, la data si toglie."""
    if stato not in STATI:
        raise DBError(f"Stato «{stato}» non valido.")
    if stato in STATI_IN_ARRIVO:  # «Inviato»: se qualcosa è già arrivato, lo stato giusto lo dicono le righe
        righe = c.q("SELECT quantita, qta_arrivata, arrivato_il FROM righe_ordine WHERE ordine_id=?", (ordine_id,))
        stato = stato_da_righe(righe)
        data = _data_arrivo(righe) if stato == "Ricevuto" else ""
    u = utente or {}
    arrivo = stato in STATI_ARRIVO
    c.tx([("UPDATE ordini SET stato=?, modificato_il=?, arrivato_il=?, nota_arrivo=? WHERE id=?",
           (stato, _ora(), data if arrivo else "", nota if arrivo else "", ordine_id)),
          ("INSERT INTO storia_stati (ordine_id, stato, data, nota, utente, area, registrato_il) VALUES (?,?,?,?,?,?,?)",
           (ordine_id, stato, data if arrivo else "", nota, u.get("name") or u.get("username") or "",
            u.get("area") or "", _ora()))])


def registra_arrivi(c: Archivio, ordine_id: int, arrivi: list[dict], utente: dict | None = None) -> str:
    """Il magazzino segna, riga per riga, quanti pezzi sono arrivati, quando e una nota.
    arrivi: [{"id": id riga, "qta_arrivata": n, "arrivato_il": "gg/mm/aaaa", "nota_arrivo": …}]. Lo stato
    dell'ordine si ricalcola (Inviato / Ricevuto parziale / Ricevuto). Ritorna il nuovo stato."""
    t = c.q("SELECT stato FROM ordini WHERE id=?", (ordine_id,))
    if not t:
        raise DBError(f"Ordine #{ordine_id} non trovato.")
    if t[0]["stato"] not in STATI_IN_ARRIVO:
        raise DBError(f"L'ordine è «{t[0]['stato']}»: gli arrivi si segnano solo sugli ordini inviati.")
    righe = {int(r["id"]): r for r in c.q("SELECT id, codice, quantita, qta_arrivata, arrivato_il, nota_arrivo "
                                          "FROM righe_ordine WHERE ordine_id=?", (ordine_id,))}
    stmts, cambiate = [], []
    for a in arrivi:
        r = righe.get(int(a["id"]))
        if not r:
            continue
        q = max(0, min(int(a.get("qta_arrivata") or 0), int(r["quantita"])))
        data = (a.get("arrivato_il") or "") if q else ""
        nota = (a.get("nota_arrivo") or "").strip()
        if (q, data, nota) != (int(r.get("qta_arrivata") or 0), r.get("arrivato_il") or "", r.get("nota_arrivo") or ""):
            stmts.append(("UPDATE righe_ordine SET qta_arrivata=?, arrivato_il=?, nota_arrivo=? WHERE id=?",
                          (q, data, nota, r["id"])))
            r.update(qta_arrivata=q, arrivato_il=data, nota_arrivo=nota)
            cambiate.append(f"{r['codice']} {q}/{r['quantita']}")
    if not stmts:
        return t[0]["stato"]
    tutte = list(righe.values())
    stato = stato_da_righe(tutte)
    data = _data_arrivo(tutte)
    u = utente or {}
    nota = f"{len(cambiate)} righe: " + ", ".join(cambiate[:8]) + (" …" if len(cambiate) > 8 else "")
    stmts += [("UPDATE ordini SET stato=?, modificato_il=?, arrivato_il=? WHERE id=?",
               (stato, _ora(), data if stato == "Ricevuto" else "", ordine_id)),
              ("INSERT INTO storia_stati (ordine_id, stato, data, nota, utente, area, registrato_il) VALUES (?,?,?,?,?,?,?)",
               (ordine_id, stato, data, nota, u.get("name") or u.get("username") or "", u.get("area") or "", _ora()))]
    c.tx(stmts)
    return stato


def salva_dati_tecnici(c: Archivio, ordine_id: int, dati: dict) -> None:
    """Dati tecnici della lista utenze di un ordine (per la scheda di collaudo in Collaudi)."""
    c.tx([("INSERT OR REPLACE INTO dati_tecnici (ordine_id, commessa, impianto, macchine, lista, dati_json, "
           "aggiornato_il) VALUES (?,?,?,?,?,?,?)",
           (ordine_id, dati.get("commessa", ""), dati.get("impianto", ""), ", ".join(dati.get("macchine") or []),
            dati.get("lista", ""), json.dumps(dati, ensure_ascii=False, default=str), _ora()))])


def storia_stati(c: Archivio, ordine_id: int) -> list[dict]:
    return c.q("SELECT stato, data, nota, utente, area, registrato_il FROM storia_stati WHERE ordine_id=? "
               "ORDER BY id DESC", (ordine_id,))


def elimina_ordine(c: Archivio, ordine_id: int) -> None:
    c.tx([("DELETE FROM righe_ordine WHERE ordine_id=?", (ordine_id,)), ("DELETE FROM storia_stati WHERE ordine_id=?",
                                                                          (ordine_id,)),
          ("DELETE FROM dati_tecnici WHERE ordine_id=?", (ordine_id,)),
          ("DELETE FROM ordini WHERE id=?", (ordine_id,))])


# ---------------------------------------------------------------- backup e ripristino (come Collaudi)
def backup_bytes(c: Archivio) -> bytes:
    """Copia completa dell'archivio come file SQLite (.db), da Turso o dal file locale."""
    dati = {t: c.q(f"SELECT {', '.join(cols)} FROM {t}") for t, cols in COLONNE.items()}
    fd, tmp = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        x = sqlite3.connect(tmp)
        for s in SCHEMA:
            x.execute(s)
        for t, rows in dati.items():
            cols = COLONNE[t]
            x.executemany(f"INSERT INTO {t}({','.join(cols)}) VALUES({','.join('?' * len(cols))})",
                          [tuple(r.get(k) for k in cols) for r in rows])
        x.commit()
        x.close()
        return Path(tmp).read_bytes()
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


def ripristina(c: Archivio, data: bytes, svuota: bool = False) -> dict:
    """Carica un backup .db. Con svuota=False aggiunge e aggiorna per id; con svuota=True sostituisce tutto."""
    fd, tmp = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        Path(tmp).write_bytes(data)
        src = sqlite3.connect(tmp)
        dati = {}
        try:
            for t, cols in COLONNE.items():
                have = {r[1] for r in src.execute(f"PRAGMA table_info({t})")}
                use = [k for k in cols if k in have]
                dati[t] = (use, [tuple(r) for r in src.execute(f"SELECT {', '.join(use)} FROM {t}")]) if use else ([], [])
        except sqlite3.DatabaseError as e:
            raise DBError(f"Il file non è un backup valido: {e}") from e
        finally:
            src.close()
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    if not dati["ordini"][1] and not dati["articoli"][1]:
        raise DBError("Il backup non contiene né ordini né articoli.")
    stmts = [(f"DELETE FROM {t}", ()) for t in ("dati_tecnici", "storia_stati", "righe_ordine", "ordini", "articoli",
                                               "impostazioni")] if svuota else []
    for t in ("articoli", "impostazioni", "ordini", "righe_ordine", "storia_stati", "dati_tecnici"):
        use, rows = dati[t]
        if use:
            sql = f"INSERT OR REPLACE INTO {t}({','.join(use)}) VALUES({','.join('?' * len(use))})"
            stmts += [(sql, r) for r in rows]
    c.tx(stmts)
    return {t: len(v[1]) for t, v in dati.items()}


# ---------------------------------------------------------------- carrello
def aggiungi_al_carrello(carrello: dict, articolo: dict, quantita: int) -> None:
    """Il carrello è un dict codice -> riga. Stesso codice = somma quantità (come le macro della matrice)."""
    cod = pulisci(articolo["codice"])
    if cod in carrello:
        carrello[cod]["quantita"] += int(quantita)
    else:
        carrello[cod] = {
            "sezione": articolo.get("sezione", ""), "categoria": articolo.get("categoria", ""),
            "gruppo": articolo.get("gruppo", "") or articolo.get("sezione", ""),
            "famiglia": articolo.get("famiglia", ""), "modello": articolo.get("modello", ""),
            "codice": cod, "quantita": int(quantita), "note": articolo.get("note", "") or "",
        }


# ---------------------------------------------------------------- export
def ordine_excel(testata: dict, righe: list[dict], catalogo: pd.DataFrame | None = None) -> bytes:
    """Excel dell'ordine. Con il catalogo aggiunge fornitore, codice fornitore, UM, prezzo e importo."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    wb = Workbook()
    ws = wb.active
    ws.title = "Ordine"
    navy = PatternFill("solid", fgColor="052341")  # blu Vimek RGB 5;35;65
    bordo = Border(*(Side(style="thin", color="BFC5D2"),) * 4)

    ws["A1"] = ("Ordine materiale – Azienda (senza commessa)" if testata.get("commessa") == AZIENDA
                else f"Ordine materiale – Commessa {testata.get('commessa', '')}")
    acq: dict[str, dict] = {}
    if catalogo is not None and not catalogo.empty:
        for a in catalogo.to_dict("records"):
            acq.setdefault(_cod(a.get("codice")), a)
    ws["A1"].font = Font(size=14, bold=True)
    info = [
        ("Impianto", testata.get("impianto", "")),
        ("Richiedente", testata.get("richiedente", "")),
        ("Data", testata.get("creato_il") or _ora()),
        ("Stato", testata.get("stato", "")),
        ("Note", testata.get("note", "")),
    ]
    for i, (k, v) in enumerate(info, start=2):
        ws.cell(i, 1, k).font = Font(bold=True)
        ws.cell(i, 2, v)

    intest = ["Categoria", "Famiglia", "Modello", "Codice", "Quantità", "Note"]
    if acq:
        intest += ["Fornitore", "Cod. fornitore", "UM", "Prezzo €", "Importo €"]
    r0 = len(info) + 3
    for j, h in enumerate(intest, start=1):
        cell = ws.cell(r0, j, h)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = navy
        cell.border = bordo
        cell.alignment = Alignment(vertical="center")
    for i, r in enumerate(righe, start=r0 + 1):
        valori = [r.get("categoria"), r.get("famiglia"), r.get("modello"), r.get("codice"), int(r.get("quantita", 0)), r.get("note")]
        if acq:
            a = acq.get(_cod(r.get("codice")), {})
            prezzo = _num(a.get("prezzo"))
            valori += [a.get("fornitore") or "", a.get("codice_fornitore") or "", a.get("um") or "pz", prezzo,
                       round(prezzo * int(r.get("quantita", 0)), 2) if prezzo is not None else None]
        for j, v in enumerate(valori, start=1):
            cell = ws.cell(i, j, v)
            cell.border = bordo
            cell.alignment = Alignment(wrap_text=True, vertical="center")
            if j >= 10:
                cell.number_format = "#,##0.00"
    tot = r0 + len(righe) + 1
    ws.cell(tot, 4, "Totale pezzi").font = Font(bold=True)
    ws.cell(tot, 5, sum(int(r.get("quantita", 0)) for r in righe)).font = Font(bold=True)
    if acq:
        importi = [ws.cell(i, 11).value for i in range(r0 + 1, tot) if ws.cell(i, 11).value is not None]
        ws.cell(tot, 10, "Totale €").font = Font(bold=True)
        c_tot = ws.cell(tot, 11, round(sum(importi), 2) if importi else None)
        c_tot.font = Font(bold=True)
        c_tot.number_format = "#,##0.00"
        if len(importi) < len(righe):
            ws.cell(tot + 1, 10, f"{len(righe) - len(importi)} righe senza prezzo").font = Font(italic=True)
        for col, w in zip("GHIJK", (20, 18, 6, 11, 12)):
            ws.column_dimensions[col].width = w

    for col, w in zip("ABCDEF", (28, 38, 48, 24, 10, 30)):
        ws.column_dimensions[col].width = w
    ws.freeze_panes = ws.cell(r0 + 1, 1)
    ws.print_options.gridLines = False
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToHeight = 0

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
