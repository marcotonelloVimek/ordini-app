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
        taglia_min REAL, taglia_max REAL, taglia_unita TEXT, gruppo TEXT, componente TEXT)""",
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
]
# Stati scelti da chi fa gli ordini. Dopo «Inviato» lo stato lo decidono gli arrivi che il magazzino segna
# riga per riga: niente arrivato = Inviato, qualcosa = Ricevuto parziale, tutto = Ricevuto.
STATI_ORDINE = ["Bozza", "Inviato", "Annullato"]
STATI_IN_ARRIVO = ["Inviato", "Ricevuto parziale", "Ricevuto"]  # ordini di cui il magazzino segna gli arrivi
STATI_MAGAZZINO = STATI_IN_ARRIVO
STATI_ARRIVO = ("Ricevuto parziale", "Ricevuto")
COLONNE = {
    "articoli": ["id", "sezione", "categoria", "famiglia", "modello", "codice", "attivo", "taglia_min", "taglia_max",
                 "taglia_unita", "gruppo", "componente"],
    "impostazioni": ["chiave", "valore"],
    "ordini": ["id", "commessa", "impianto", "richiedente", "note", "stato", "creato_il", "modificato_il",
               "arrivato_il", "nota_arrivo"],
    "righe_ordine": ["id", "ordine_id", "sezione", "categoria", "famiglia", "modello", "codice", "quantita", "note",
                     "gruppo", "qta_arrivata", "arrivato_il", "nota_arrivo"],
    "storia_stati": ["id", "ordine_id", "stato", "data", "nota", "utente", "area", "registrato_il"],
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
VERSIONE_SCHEMA = 5


def init_db(c: Archivio) -> None:
    c.b.run([(s, ()) for s in SCHEMA])
    # aggiornamento di archivi creati con la prima versione (senza taglie)
    colonne = {r["name"] for r in c.q("PRAGMA table_info(articoli)")}
    for col, tipo in (("taglia_min", "REAL"), ("taglia_max", "REAL"), ("taglia_unita", "TEXT"),
                      ("gruppo", "TEXT"), ("componente", "TEXT")):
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


def _stmt_articolo(r: dict, attivo: int = 1, taglia: tuple | None = None):
    modello, codice = pulisci(r.get("modello")), pulisci(r.get("codice"))
    if not modello or not codice:
        return None
    cat, fam, sez = pulisci(r.get("categoria")), pulisci(r.get("famiglia")), pulisci(r.get("sezione"))
    tmin, tmax, u = taglia if taglia else calcola_taglia(cat, fam, modello)
    gruppo, comp = pulisci(r.get("gruppo")), pulisci(r.get("componente"))
    if not gruppo or not comp:  # non indicati: li ricavo da categoria/famiglia/modello
        g2, c2 = classifica(sez, cat, fam, modello)
        gruppo, comp = gruppo or g2, comp or c2
    if not sez:
        sez = gruppo
    return ("INSERT INTO articoli (sezione, categoria, famiglia, modello, codice, attivo, taglia_min, taglia_max,"
            " taglia_unita, gruppo, componente) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (sez, cat, fam, modello, codice, attivo, tmin, tmax, u, gruppo, comp))


def _inserisci_articoli(c: Archivio, righe: list[dict]) -> int:
    stmts = [s for s in (_stmt_articolo(r) for r in righe) if s]
    if stmts:
        c.tx(stmts)
    return len(stmts)


# ---------------------------------------------------------------- catalogo
def catalogo(c: Archivio, solo_attivi: bool = True) -> pd.DataFrame:
    q = ("SELECT id, gruppo, componente, sezione, categoria, famiglia, modello, codice, taglia_min, taglia_max,"
         " taglia_unita, attivo FROM articoli")
    if solo_attivi:
        q += " WHERE attivo = 1"
    q += " ORDER BY gruppo, componente, categoria, famiglia, taglia_unita, taglia_min, taglia_max, modello"
    df = pd.DataFrame(c.q(q), columns=["id", "gruppo", "componente", "sezione", "categoria", "famiglia", "modello",
                                        "codice", "taglia_min", "taglia_max", "taglia_unita", "attivo"])
    for col in ("gruppo", "componente", "sezione", "categoria", "famiglia", "modello", "codice"):
        df[col] = df[col].fillna("").astype(str)
    df["taglia_min"] = pd.to_numeric(df["taglia_min"], errors="coerce")
    df["taglia_max"] = pd.to_numeric(df["taglia_max"], errors="coerce")
    df["attivo"] = df["attivo"].fillna(1).astype(int).astype(bool)
    df["taglia_unita"] = df["taglia_unita"].fillna("")
    df.insert(df.columns.get_loc("taglia_min"), "taglia",
              [etichetta(a, b, u) for a, b, u in zip(df["taglia_min"], df["taglia_max"], df["taglia_unita"])])
    return df


def _num(v):
    try:
        v = float(v)
        return None if v != v else v
    except (TypeError, ValueError):
        return None


def salva_catalogo(c: Archivio, df: pd.DataFrame) -> None:
    """Sostituisce il catalogo con il contenuto della tabella modificata (in un'unica transazione)."""
    stmts = [("DELETE FROM articoli", ())]
    for r in df.to_dict("records"):
        attivo = r.get("attivo")
        attivo = 1 if (attivo is None or pd.isna(attivo) or bool(attivo)) else 0
        tmin, tmax, u = _num(r.get("taglia_min")), _num(r.get("taglia_max")), pulisci(r.get("taglia_unita"))
        taglia = None if (not u or tmin is None) else (tmin, tmax if tmax is not None else tmin, u)
        s = _stmt_articolo(r, attivo, taglia)  # taglia non indicata: la ricavo dal nome
        if s:
            stmts.append(s)
    c.tx(stmts)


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


_SINONIMI = {"gruppo": "gruppo", "componente": "componente", "tipo componente": "componente", "tipo": "componente",
             "sezione": "sezione", "categoria": "categoria", "famiglia": "famiglia", "serie": "famiglia",
             "modello": "modello", "descrizione": "modello", "articolo": "modello", "codice": "codice",
             "codice articolo": "codice", "mlfb": "codice", "taglia_min": "taglia_min", "taglia_max": "taglia_max",
             "taglia_unita": "taglia_unita", "potenza": "taglia_max", "lunghezza": "lunghezza",
             "lunghezza (m)": "lunghezza", "lunghezza m": "lunghezza", "metri": "lunghezza"}


def leggi_articoli_da_tabella(file, nome: str) -> list[dict]:
    """Excel o CSV con una riga di intestazione (Gruppo, Componente, Famiglia, Modello, Codice, …)."""
    if nome.lower().endswith(".csv"):
        raw = file.getvalue() if hasattr(file, "getvalue") else open(file, "rb").read()
        testo = raw.decode("utf-8-sig", errors="replace")
        sep = ";" if testo.count(";") >= testo.count(",") else ","
        df = pd.read_csv(io.StringIO(testo), sep=sep, dtype=str)
    else:
        df = pd.read_excel(file, dtype=str)
    mappa = {col: _SINONIMI.get(" ".join(str(col).lower().split())) for col in df.columns}
    df = df.rename(columns={k: v for k, v in mappa.items() if v}).loc[:, [v for v in mappa.values() if v]]
    if "modello" not in df or "codice" not in df:
        raise DBError("Nel file servono almeno le colonne «Modello» (o «Descrizione») e «Codice».")
    out = []
    for r in df.fillna("").to_dict("records"):
        if pulisci(r.get("modello")) and pulisci(r.get("codice")):
            if pulisci(r.get("lunghezza")) and not pulisci(r.get("taglia_max")):  # cavi: taglia in metri
                r["taglia_max"], r["taglia_unita"] = r["lunghezza"], "m"
            r.pop("lunghezza", None)
            if "taglia_max" in r and not r.get("taglia_min"):
                r["taglia_min"] = r["taglia_max"]
            out.append(r)
    return out


def aggiorna_catalogo_da_file(c: Archivio, file, nome: str) -> tuple[int, int]:
    """Matrice (fogli Database_…) oppure tabella generica. Aggiunge solo gli articoli nuovi. Ritorna (nuovi, letti)."""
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


def storia_stati(c: Archivio, ordine_id: int) -> list[dict]:
    return c.q("SELECT stato, data, nota, utente, area, registrato_il FROM storia_stati WHERE ordine_id=? "
               "ORDER BY id DESC", (ordine_id,))


def elimina_ordine(c: Archivio, ordine_id: int) -> None:
    c.tx([("DELETE FROM righe_ordine WHERE ordine_id=?", (ordine_id,)), ("DELETE FROM storia_stati WHERE ordine_id=?",
                                                                          (ordine_id,)),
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
    stmts = [(f"DELETE FROM {t}", ()) for t in ("storia_stati", "righe_ordine", "ordini", "articoli",
                                               "impostazioni")] if svuota else []
    for t in ("articoli", "impostazioni", "ordini", "righe_ordine", "storia_stati"):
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
def ordine_excel(testata: dict, righe: list[dict]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    wb = Workbook()
    ws = wb.active
    ws.title = "Ordine"
    navy = PatternFill("solid", fgColor="052341")  # blu Vimek RGB 5;35;65
    bordo = Border(*(Side(style="thin", color="BFC5D2"),) * 4)

    ws["A1"] = f"Ordine materiale – Commessa {testata.get('commessa', '')}"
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
    r0 = len(info) + 3
    for j, h in enumerate(intest, start=1):
        cell = ws.cell(r0, j, h)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = navy
        cell.border = bordo
        cell.alignment = Alignment(vertical="center")
    for i, r in enumerate(righe, start=r0 + 1):
        valori = [r.get("categoria"), r.get("famiglia"), r.get("modello"), r.get("codice"), int(r.get("quantita", 0)), r.get("note")]
        for j, v in enumerate(valori, start=1):
            cell = ws.cell(i, j, v)
            cell.border = bordo
            cell.alignment = Alignment(wrap_text=True, vertical="center")
    tot = r0 + len(righe) + 1
    ws.cell(tot, 4, "Totale pezzi").font = Font(bold=True)
    ws.cell(tot, 5, sum(int(r.get("quantita", 0)) for r in righe)).font = Font(bold=True)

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
