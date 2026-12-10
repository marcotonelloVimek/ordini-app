"""Database e logica per l'app Ordini Materiale (nessuna dipendenza da Streamlit)."""
from __future__ import annotations

import csv
import io
import sqlite3
from datetime import datetime
from pathlib import Path

import json

import pandas as pd

from taglie import calcola_taglia, etichetta

BASE_DIR = Path(__file__).parent
DB_PATH = BASE_DIR / "ordini.db"
CATALOGO_CSV = BASE_DIR / "catalogo_iniziale.csv"

STATI = ["Bozza", "Inviato", "Ricevuto parziale", "Ricevuto", "Annullato"]

# Fogli "database" della vecchia matrice Excel -> sezione dell'app
FOGLI_MATRICE = {
    "Database_hardware": "Hardware",
    "Database_driver": "Driver",
    "Database_schede_siemens": "Schede I/O",
}


def pulisci(v) -> str:
    """Toglie tab, doppi spazi e spazi iniziali/finali (nella matrice ce ne sono molti)."""
    if v is None or (isinstance(v, float) and v != v):  # None o NaN
        return ""
    return " ".join(str(v).split())


# ---------------------------------------------------------------- connessione
def conn(path: Path | str = DB_PATH) -> sqlite3.Connection:
    c = sqlite3.connect(path, check_same_thread=False)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys = ON")
    return c


def init_db(c: sqlite3.Connection) -> None:
    c.executescript(
        """
        CREATE TABLE IF NOT EXISTS articoli (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sezione TEXT NOT NULL DEFAULT '',
            categoria TEXT NOT NULL DEFAULT '',
            famiglia TEXT NOT NULL DEFAULT '',
            modello TEXT NOT NULL,
            codice TEXT NOT NULL,
            attivo INTEGER NOT NULL DEFAULT 1,
            taglia_min REAL,
            taglia_max REAL,
            taglia_unita TEXT
        );
        CREATE TABLE IF NOT EXISTS impostazioni (
            chiave TEXT PRIMARY KEY,
            valore TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS ordini (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            commessa TEXT NOT NULL,
            impianto TEXT DEFAULT '',
            richiedente TEXT DEFAULT '',
            note TEXT DEFAULT '',
            stato TEXT NOT NULL DEFAULT 'Bozza',
            creato_il TEXT NOT NULL,
            modificato_il TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS righe_ordine (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ordine_id INTEGER NOT NULL REFERENCES ordini(id) ON DELETE CASCADE,
            sezione TEXT DEFAULT '',
            categoria TEXT DEFAULT '',
            famiglia TEXT DEFAULT '',
            modello TEXT DEFAULT '',
            codice TEXT NOT NULL,
            quantita INTEGER NOT NULL,
            note TEXT DEFAULT ''
        );
        """
    )
    # aggiornamento di database creati con la prima versione (senza taglie)
    colonne = {r[1] for r in c.execute("PRAGMA table_info(articoli)")}
    for col, tipo in (("taglia_min", "REAL"), ("taglia_max", "REAL"), ("taglia_unita", "TEXT")):
        if col not in colonne:
            c.execute(f"ALTER TABLE articoli ADD COLUMN {col} {tipo}")
    if c.execute("SELECT COUNT(*) FROM articoli").fetchone()[0] == 0 and CATALOGO_CSV.exists():
        with open(CATALOGO_CSV, encoding="utf-8") as f:
            righe = list(csv.DictReader(f, delimiter=";"))
        _inserisci_articoli(c, righe)
    ricalcola_taglie(c, solo_mancanti=True)
    c.commit()


def ricalcola_taglie(c: sqlite3.Connection, solo_mancanti: bool = False) -> None:
    q = "SELECT id, categoria, famiglia, modello FROM articoli"
    if solo_mancanti:
        q += " WHERE taglia_unita IS NULL"
    for r in c.execute(q).fetchall():
        tmin, tmax, u = calcola_taglia(r["categoria"], r["famiglia"], r["modello"])
        c.execute("UPDATE articoli SET taglia_min=?, taglia_max=?, taglia_unita=? WHERE id=?",
                  (tmin, tmax, u, r["id"]))
    c.commit()


def _inserisci_articoli(c: sqlite3.Connection, righe: list[dict]) -> int:
    n = 0
    for r in righe:
        modello, codice = pulisci(r.get("modello")), pulisci(r.get("codice"))
        if not modello or not codice:
            continue
        cat, fam = pulisci(r.get("categoria")), pulisci(r.get("famiglia"))
        tmin, tmax, u = calcola_taglia(cat, fam, modello)
        c.execute(
            "INSERT INTO articoli (sezione, categoria, famiglia, modello, codice, taglia_min, taglia_max, taglia_unita)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (pulisci(r.get("sezione")), cat, fam, modello, codice, tmin, tmax, u),
        )
        n += 1
    return n


# ---------------------------------------------------------------- catalogo
def catalogo(c: sqlite3.Connection, solo_attivi: bool = True) -> pd.DataFrame:
    q = ("SELECT id, sezione, categoria, famiglia, modello, codice, taglia_min, taglia_max, taglia_unita, attivo"
         " FROM articoli")
    if solo_attivi:
        q += " WHERE attivo = 1"
    q += " ORDER BY sezione, categoria, famiglia, taglia_unita, taglia_min, taglia_max, modello"
    df = pd.read_sql_query(q, c)
    df["attivo"] = df["attivo"].astype(bool)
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


def salva_catalogo(c: sqlite3.Connection, df: pd.DataFrame) -> None:
    """Sostituisce il catalogo con il contenuto della tabella modificata."""
    with c:
        c.execute("DELETE FROM articoli")
        for r in df.to_dict("records"):
            modello, codice = pulisci(r.get("modello")), pulisci(r.get("codice"))
            if not modello or not codice:
                continue
            attivo = r.get("attivo")
            attivo = 1 if (attivo is None or pd.isna(attivo) or bool(attivo)) else 0
            cat, fam = pulisci(r.get("categoria")), pulisci(r.get("famiglia"))
            tmin, tmax, u = _num(r.get("taglia_min")), _num(r.get("taglia_max")), pulisci(r.get("taglia_unita"))
            if not u or tmin is None:  # taglia non indicata: la ricavo dal nome
                tmin, tmax, u = calcola_taglia(cat, fam, modello)
            if tmax is None:
                tmax = tmin
            c.execute(
                "INSERT INTO articoli (sezione, categoria, famiglia, modello, codice, attivo, taglia_min, taglia_max,"
                " taglia_unita) VALUES (?,?,?,?,?,?,?,?,?)",
                (pulisci(r.get("sezione")), cat, fam, modello, codice, attivo, tmin, tmax, u),
            )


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


def aggiorna_catalogo_da_matrice(c: sqlite3.Connection, file) -> tuple[int, int]:
    """Aggiunge gli articoli della matrice che non sono già a catalogo. Ritorna (nuovi, letti)."""
    righe = leggi_catalogo_da_matrice(file)
    esistenti = {
        (r["categoria"], r["famiglia"], r["modello"], r["codice"])
        for r in c.execute("SELECT categoria, famiglia, modello, codice FROM articoli")
    }
    nuovi = [r for r in righe if (r["categoria"], r["famiglia"], r["modello"], r["codice"]) not in esistenti]
    with c:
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
def leggi_impostazioni(c: sqlite3.Connection, default: dict) -> dict:
    out = dict(default)
    for r in c.execute("SELECT chiave, valore FROM impostazioni"):
        if r["chiave"] in out:
            out[r["chiave"]] = json.loads(r["valore"])
    return out


def salva_impostazioni(c: sqlite3.Connection, valori: dict) -> None:
    with c:
        for k, v in valori.items():
            c.execute("INSERT OR REPLACE INTO impostazioni (chiave, valore) VALUES (?, ?)", (k, json.dumps(v)))


# ---------------------------------------------------------------- ordini
def _ora() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def salva_ordine(c: sqlite3.Connection, testata: dict, righe: list[dict], ordine_id: int | None = None) -> int:
    with c:
        if ordine_id is None:
            cur = c.execute(
                "INSERT INTO ordini (commessa, impianto, richiedente, note, stato, creato_il, modificato_il)"
                " VALUES (?,?,?,?,?,?,?)",
                (testata["commessa"], testata.get("impianto", ""), testata.get("richiedente", ""),
                 testata.get("note", ""), testata.get("stato", "Bozza"), _ora(), _ora()),
            )
            ordine_id = cur.lastrowid
        else:
            c.execute(
                "UPDATE ordini SET commessa=?, impianto=?, richiedente=?, note=?, stato=?, modificato_il=? WHERE id=?",
                (testata["commessa"], testata.get("impianto", ""), testata.get("richiedente", ""),
                 testata.get("note", ""), testata.get("stato", "Bozza"), _ora(), ordine_id),
            )
            c.execute("DELETE FROM righe_ordine WHERE ordine_id=?", (ordine_id,))
        for r in righe:
            c.execute(
                "INSERT INTO righe_ordine (ordine_id, sezione, categoria, famiglia, modello, codice, quantita, note)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (ordine_id, r.get("sezione", ""), r.get("categoria", ""), r.get("famiglia", ""),
                 r.get("modello", ""), r["codice"], int(r["quantita"]), r.get("note", "") or ""),
            )
    return ordine_id


def trova_ordine(c: sqlite3.Connection, commessa: str, note: str) -> int | None:
    r = c.execute("SELECT id FROM ordini WHERE commessa=? AND note=? ORDER BY id DESC LIMIT 1",
                  (commessa, note)).fetchone()
    return r["id"] if r else None


def elenco_ordini(c: sqlite3.Connection) -> pd.DataFrame:
    return pd.read_sql_query(
        """SELECT o.id, o.commessa, o.impianto, o.richiedente, o.stato, o.creato_il, o.modificato_il,
                  COUNT(r.id) AS articoli, COALESCE(SUM(r.quantita),0) AS pezzi
           FROM ordini o LEFT JOIN righe_ordine r ON r.ordine_id = o.id
           GROUP BY o.id ORDER BY o.id DESC""",
        c,
    )


def leggi_ordine(c: sqlite3.Connection, ordine_id: int) -> tuple[dict, list[dict]]:
    t = c.execute("SELECT * FROM ordini WHERE id=?", (ordine_id,)).fetchone()
    righe = c.execute(
        "SELECT sezione, categoria, famiglia, modello, codice, quantita, note FROM righe_ordine"
        " WHERE ordine_id=? ORDER BY id", (ordine_id,)
    ).fetchall()
    return dict(t), [dict(r) for r in righe]


def cambia_stato(c: sqlite3.Connection, ordine_id: int, stato: str) -> None:
    with c:
        c.execute("UPDATE ordini SET stato=?, modificato_il=? WHERE id=?", (stato, _ora(), ordine_id))


def elimina_ordine(c: sqlite3.Connection, ordine_id: int) -> None:
    with c:
        c.execute("DELETE FROM ordini WHERE id=?", (ordine_id,))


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
