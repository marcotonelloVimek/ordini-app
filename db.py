"""Database e logica per l'app Ordini Materiale (nessuna dipendenza da Streamlit).

L'archivio è su Turso (come Collaudi) oppure, in locale, in un file SQLite: vedi archivio.py.
Tutte le funzioni ricevono come primo argomento l'oggetto Archivio restituito da apri_archivio().
"""
from __future__ import annotations

import csv
import io
import json
import os
import sqlite3
import tempfile
import threading
from datetime import datetime
from pathlib import Path

import pandas as pd

from archivio import DBError, _Locale, _Turso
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
        taglia_min REAL, taglia_max REAL, taglia_unita TEXT)""",
    """CREATE TABLE IF NOT EXISTS impostazioni (chiave TEXT PRIMARY KEY, valore TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS ordini (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        commessa TEXT NOT NULL, impianto TEXT DEFAULT '', richiedente TEXT DEFAULT '', note TEXT DEFAULT '',
        stato TEXT NOT NULL DEFAULT 'Bozza', creato_il TEXT NOT NULL, modificato_il TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS righe_ordine (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ordine_id INTEGER NOT NULL, sezione TEXT DEFAULT '', categoria TEXT DEFAULT '', famiglia TEXT DEFAULT '',
        modello TEXT DEFAULT '', codice TEXT NOT NULL, quantita INTEGER NOT NULL, note TEXT DEFAULT '')""",
    "CREATE INDEX IF NOT EXISTS ix_righe_ordine ON righe_ordine(ordine_id)",
]
COLONNE = {
    "articoli": ["id", "sezione", "categoria", "famiglia", "modello", "codice", "attivo", "taglia_min", "taglia_max",
                 "taglia_unita"],
    "impostazioni": ["chiave", "valore"],
    "ordini": ["id", "commessa", "impianto", "richiedente", "note", "stato", "creato_il", "modificato_il"],
    "righe_ordine": ["id", "ordine_id", "sezione", "categoria", "famiglia", "modello", "codice", "quantita", "note"],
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


def init_db(c: Archivio) -> None:
    c.b.run([(s, ()) for s in SCHEMA])
    # aggiornamento di archivi creati con la prima versione (senza taglie)
    colonne = {r["name"] for r in c.q("PRAGMA table_info(articoli)")}
    for col, tipo in (("taglia_min", "REAL"), ("taglia_max", "REAL"), ("taglia_unita", "TEXT")):
        if col not in colonne:
            c.q(f"ALTER TABLE articoli ADD COLUMN {col} {tipo}")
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
    cat, fam = pulisci(r.get("categoria")), pulisci(r.get("famiglia"))
    tmin, tmax, u = taglia if taglia else calcola_taglia(cat, fam, modello)
    return ("INSERT INTO articoli (sezione, categoria, famiglia, modello, codice, attivo, taglia_min, taglia_max,"
            " taglia_unita) VALUES (?,?,?,?,?,?,?,?,?)",
            (pulisci(r.get("sezione")), cat, fam, modello, codice, attivo, tmin, tmax, u))


def _inserisci_articoli(c: Archivio, righe: list[dict]) -> int:
    stmts = [s for s in (_stmt_articolo(r) for r in righe) if s]
    if stmts:
        c.tx(stmts)
    return len(stmts)


# ---------------------------------------------------------------- catalogo
def catalogo(c: Archivio, solo_attivi: bool = True) -> pd.DataFrame:
    q = ("SELECT id, sezione, categoria, famiglia, modello, codice, taglia_min, taglia_max, taglia_unita, attivo"
         " FROM articoli")
    if solo_attivi:
        q += " WHERE attivo = 1"
    q += " ORDER BY sezione, categoria, famiglia, taglia_unita, taglia_min, taglia_max, modello"
    df = pd.DataFrame(c.q(q), columns=["id", "sezione", "categoria", "famiglia", "modello", "codice",
                                        "taglia_min", "taglia_max", "taglia_unita", "attivo"])
    for col in ("sezione", "categoria", "famiglia", "modello", "codice"):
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
    return [("INSERT INTO righe_ordine (ordine_id, sezione, categoria, famiglia, modello, codice, quantita, note)"
             " VALUES (?,?,?,?,?,?,?,?)",
             (ordine_id, r.get("sezione", "") or "", r.get("categoria", "") or "", r.get("famiglia", "") or "",
              r.get("modello", "") or "", r["codice"], int(r["quantita"]), r.get("note", "") or ""))
            for r in righe]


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
    c.tx([("UPDATE ordini SET commessa=?, impianto=?, richiedente=?, note=?, stato=?, modificato_il=? WHERE id=?",
           t + (_ora(), ordine_id)),
          ("DELETE FROM righe_ordine WHERE ordine_id=?", (ordine_id,))] + _stmt_righe(ordine_id, righe))
    return ordine_id


def trova_ordine(c: Archivio, commessa: str, note: str) -> int | None:
    r = c.q("SELECT id FROM ordini WHERE commessa=? AND note=? ORDER BY id DESC LIMIT 1", (commessa, note))
    return int(r[0]["id"]) if r else None


def elenco_ordini(c: Archivio) -> pd.DataFrame:
    rows = c.q("""SELECT o.id, o.commessa, o.impianto, o.richiedente, o.stato, o.creato_il, o.modificato_il,
                         COUNT(r.id) AS articoli, COALESCE(SUM(r.quantita),0) AS pezzi
                  FROM ordini o LEFT JOIN righe_ordine r ON r.ordine_id = o.id
                  GROUP BY o.id ORDER BY o.id DESC""")
    df = pd.DataFrame(rows, columns=["id", "commessa", "impianto", "richiedente", "stato", "creato_il",
                                     "modificato_il", "articoli", "pezzi"])
    for col in ("commessa", "impianto", "richiedente", "stato"):
        df[col] = df[col].fillna("").astype(str)
    return df


def leggi_ordine(c: Archivio, ordine_id: int) -> tuple[dict, list[dict]]:
    t = c.q("SELECT * FROM ordini WHERE id=?", (ordine_id,))
    righe = c.q("SELECT sezione, categoria, famiglia, modello, codice, quantita, note FROM righe_ordine"
                " WHERE ordine_id=? ORDER BY id", (ordine_id,))
    if not t:
        raise DBError(f"Ordine #{ordine_id} non trovato.")
    return t[0], righe


def cambia_stato(c: Archivio, ordine_id: int, stato: str) -> None:
    c.tx([("UPDATE ordini SET stato=?, modificato_il=? WHERE id=?", (stato, _ora(), ordine_id))])


def elimina_ordine(c: Archivio, ordine_id: int) -> None:
    c.tx([("DELETE FROM righe_ordine WHERE ordine_id=?", (ordine_id,)), ("DELETE FROM ordini WHERE id=?", (ordine_id,))])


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
    stmts = [(f"DELETE FROM {t}", ()) for t in ("righe_ordine", "ordini", "articoli", "impostazioni")] if svuota else []
    for t in ("articoli", "impostazioni", "ordini", "righe_ordine"):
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
