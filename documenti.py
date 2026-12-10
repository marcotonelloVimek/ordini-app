"""Documenti di commessa in Excel, nello stile della matrice: Ordini, Hardware, Driver, I/O.

Ogni foglio è impaginato A4 verticale; intestazione (commessa, foglio, data, relatore) e numero di
pagina sono nell'intestazione/piè di pagina di stampa, il logo è in cima a ogni pagina.
"""
from __future__ import annotations

import io
from datetime import date
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.worksheet.pagebreak import Break

LOGO = Path(__file__).parent / "logo.png"

BLU = PatternFill("solid", fgColor="052341")        # blu Vimek RGB 5;35;65
BLU_CHIARO = PatternFill("solid", fgColor="D6DEE8")
GRIGIO = BLU          # intestazioni delle tabelle
GRIGIO_SCURO = BLU_CHIARO
VERDE = PatternFill("solid", fgColor="92D050")
SOTTILE = Side(style="thin", color="000000")
BORDO = Border(left=SOTTILE, right=SOTTILE, top=SOTTILE, bottom=SOTTILE)
CENTRO = Alignment(horizontal="center", vertical="center", wrap_text=True)
NOMI_TIPO = {"DI": "Ingressi digitali", "DQ": "Uscite digitali", "AI": "Ingressi analogici",
             "RTD": "Ingressi temperatura", "AQ": "Uscite analogiche"}


# --------------------------------------------------------------------------- utilità
def _prepara(ws, titolo: str, foglio: str, relatore: str, larghezze: dict[str, float]):
    for col, w in larghezze.items():
        ws.column_dimensions[col].width = w
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.orientation = "portrait"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_margins.left = ws.page_margins.right = 0.4
    ws.page_margins.top, ws.page_margins.bottom = 0.8, 0.6
    ws.page_margins.header, ws.page_margins.footer = 0.3, 0.3
    ws.oddHeader.left.text = f"{titolo} – {foglio}".replace("&", "&&")
    ws.oddHeader.left.size = 10
    oggi = f"{date.today():%d/%m/%Y}"
    ws.oddHeader.right.text = (f"{oggi}   Relatore : {relatore}" if relatore else oggi).replace("&", "&&")
    ws.oddHeader.right.size = 10
    ws.oddFooter.right.text = "Pagina &P di &N"
    ws.oddFooter.right.size = 10
    ws.sheet_view.showGridLines = False


def _logo(ws, riga: int, colonna: str):
    """Logo in cima alla pagina (righe riga..riga+1)."""
    ws.row_dimensions[riga].height = 22
    ws.row_dimensions[riga + 1].height = 22
    if not LOGO.exists():
        return
    try:
        from openpyxl.drawing.image import Image
        img = Image(str(LOGO))
        from PIL import Image as _P
        with _P.open(LOGO) as _i:
            img.width, img.height = 230, round(230 * _i.height / _i.width)
        ws.add_image(img, f"{colonna}{riga}")
    except Exception:  # Pillow mancante: niente logo, il resto va
        pass


def _cella(ws, r, c, v, *, grassetto=False, riempi=None, dim=9, allinea=CENTRO):
    cell = ws.cell(r, c, v)
    cell.border = BORDO
    cell.alignment = allinea
    bianco = riempi is BLU
    cell.font = Font(bold=grassetto, size=dim, color="FFFFFF" if bianco else "052341" if riempi is BLU_CHIARO else None)
    if riempi:
        cell.fill = riempi
    return cell


def _intestazioni(ws, r, c0, titoli, riempi=GRIGIO, altezza=20):
    for j, t in enumerate(titoli):
        _cella(ws, r, c0 + j, t, grassetto=True, riempi=riempi, dim=11)
    ws.row_dimensions[r].height = altezza


def _riga_articolo(ws, r, c0, art: dict | None, altezza=32):
    valori = [art.get("categoria", ""), art.get("famiglia", ""), art.get("modello", ""), art.get("codice", "")] \
        if art else ["", "", "", ""]
    for j, v in enumerate(valori):
        _cella(ws, r, c0 + j, v, dim=8)
    ws.row_dimensions[r].height = altezza


def _interruzione(ws, riga: int):
    ws.row_breaks.append(Break(id=riga))


# --------------------------------------------------------------------------- fogli
def _foglio_ordini(wb, titolo, relatore, righe):
    ws = wb.create_sheet("Ordini")
    _prepara(ws, titolo, "Ordini", relatore, {"A": 2, "B": 24, "C": 30, "D": 34, "E": 22, "F": 10})
    _logo(ws, 1, "C")
    r = 4
    _intestazioni(ws, r, 2, ["Categoria", "Famiglia", "Modello", "Codice", "quantità"])
    for x in righe:
        r += 1
        _riga_articolo(ws, r, 2, x, altezza=30)
        _cella(ws, r, 6, int(x.get("quantita", 0)), dim=9)
    ws.print_title_rows = "4:4"
    return ws


def _foglio_hardware(wb, titolo, relatore, righe):
    ws = wb.create_sheet("Hardware")
    _prepara(ws, titolo, "Hardware", relatore, {"A": 2, "B": 24, "C": 32, "D": 34, "E": 24})
    _logo(ws, 1, "C")
    r = 4
    _intestazioni(ws, r, 2, ["Categoria", "Famiglia", "Modello", "Codice"])
    for x in righe:
        for _ in range(int(x.get("quantita", 1) or 1)):  # come nella matrice: una riga per pezzo
            r += 1
            _riga_articolo(ws, r, 2, x, altezza=34)
    return ws


def _blocco_driver(ws, r, dr, n_accessori=5):
    """Scheda di un driver (13 righe). Ritorna la riga dopo il blocco."""
    _intestazioni(ws, r, 2, ["Nome Driver", "Note", "Potenza", "Motore"])
    for j, v in enumerate([dr["nome"], dr.get("note", ""), dr.get("potenza", ""), dr.get("motore") or "/"]):
        _cella(ws, r + 1, 2 + j, v, dim=8)
    ws.row_dimensions[r + 1].height = 22
    _intestazioni(ws, r + 2, 2, ["Indirizzo ip", "Safety", "Fusibile", "Posizione"])
    for j, v in enumerate([dr.get("ip", ""), dr.get("safety", ""), dr.get("fusibile", ""), dr.get("posizione", "")]):
        _cella(ws, r + 3, 2 + j, v, dim=8)
    ws.row_dimensions[r + 3].height = 22
    _intestazioni(ws, r + 4, 2, ["Categoria", "Famiglia", "Modello", "Codice"])
    _riga_articolo(ws, r + 5, 2, dr.get("componente") if dr.get("ordinato", True) else None)
    ws.merge_cells(start_row=r + 6, start_column=2, end_row=r + 6, end_column=5)
    _cella(ws, r + 6, 2, "Accessori", grassetto=True, riempi=GRIGIO_SCURO, dim=11)
    for j in range(3, 6):
        ws.cell(r + 6, j).border = BORDO
    ws.row_dimensions[r + 6].height = 20
    _intestazioni(ws, r + 7, 2, ["Categoria", "Famiglia", "Modello", "Codice"])
    acc = dr.get("accessori", []) if dr.get("ordinato", True) else []
    for k in range(max(n_accessori, len(acc))):
        _riga_articolo(ws, r + 8 + k, 2, acc[k] if k < len(acc) else None, altezza=30)
    return r + 8 + max(n_accessori, len(acc))


def _foglio_driver(wb, titolo, relatore, driver):
    ws = wb.create_sheet("Driver")
    _prepara(ws, titolo, "Driver", relatore, {"A": 2, "B": 27, "C": 27, "D": 27, "E": 27})
    r = 1
    for i, dr in enumerate(driver):
        if i % 2 == 0:
            if i:
                _interruzione(ws, r - 1)
            _logo(ws, r, "C")
            r += 3
        r = _blocco_driver(ws, r, dr) + 2
    return ws


def _foglio_io(wb, titolo, relatore, io, moduli, bu, nome_foglio):
    ws = wb.create_sheet(nome_foglio[:31])
    _prepara(ws, titolo, nome_foglio, relatore,
             {"A": 9, "B": 30, "C": 22, "D": 22, "E": 24, "F": 18})
    r = 1
    prima_pagina = True
    for tipo in ("DI", "DQ", "AI", "RTD", "AQ"):
        if tipo not in io:
            continue
        for k, canali in enumerate(io[tipo]["schede"]):
            if not prima_pagina:
                _interruzione(ws, r - 1)
            prima_pagina = False
            _logo(ws, r, "C")
            r += 3
            # scheda e base unit
            _intestazioni(ws, r, 2, ["Categoria", "Famiglia", "Modello", "Codice", "rack"], altezza=26)
            _riga_articolo(ws, r + 1, 2, moduli.get(tipo), altezza=26)
            _cella(ws, r + 1, 6, f"{NOMI_TIPO[tipo]} {k + 1}", dim=8)
            base = bu.get("bianca") if k == 0 else bu.get("nera")
            if base:
                _riga_articolo(ws, r + 2, 2, base, altezza=26)
                _cella(ws, r + 2, 6, "", dim=8)
                r += 1
            r += 2
            _intestazioni(ws, r, 1, ["Ind.", "Nome", "Tipologica", "Note", "Fusibile", "Safety"], altezza=26)
            for ch in canali:
                r += 1
                libero = ch.get("gruppo") == "libero"
                valori = [ch.get("indirizzo", ""), ch.get("nome", ""), ch.get("tipologica", ""),
                          ch.get("note", ""), ch.get("fusibile", ""), ch.get("safety", "")]
                for j, v in enumerate(valori):
                    _cella(ws, r, 1 + j, v, dim=8, riempi=VERDE if (libero and j == 2) else None)
                ws.row_dimensions[r].height = 26
            r += 2
    return ws


# --------------------------------------------------------------------------- entry point
TUTTI = ("Ordini", "Hardware", "Driver", "IO")


def crea_documenti(testata: dict, righe_ordine: list[dict], info: dict, relatore: str = "",
                   macchine: list[str] | tuple = (), fogli: tuple = TUTTI) -> bytes:
    """Workbook con i fogli richiesti (Ordini, Hardware, Driver, IO). Ritorna i byte del file .xlsx."""
    titolo = " ".join(x for x in (testata.get("commessa", ""), testata.get("impianto", "")) if x).strip()
    titolo = titolo or "Commessa"
    wb = Workbook()
    wb.remove(wb.active)

    if "Ordini" in fogli:
        _foglio_ordini(wb, titolo, relatore, righe_ordine)
    if "Hardware" in fogli:
        hw = [x for x in righe_ordine if x.get("gruppo") in ("PLC", "Pannello operatore", "Rete")]
        _foglio_hardware(wb, titolo, relatore, hw)
    if "Driver" in fogli and info.get("driver"):
        _foglio_driver(wb, titolo, relatore, info["driver"])
    if "IO" in fogli and info.get("io"):
        nome = "IO_" + "_".join(macchine) if macchine else "IO"
        _foglio_io(wb, titolo, relatore, info["io"], info.get("io_moduli", {}), info.get("bu", {}), nome)

    wb.properties.title = f"Documenti {titolo}"
    wb.properties.creator = relatore or "Ordini Materiale"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def nome_file(testata: dict, prefisso: str = "Documenti") -> str:
    base = "_".join(x for x in (testata.get("impianto", ""), testata.get("commessa", "")) if x) or "commessa"
    return f"{prefisso}_{base}_{date.today():%Y%m%d}.xlsx".replace(" ", "_")


def tabella_io(info: dict) -> list[dict]:
    """Lista I/O piatta, per mostrarla nella pagina."""
    out = []
    for tipo in ("DI", "DQ", "AI", "RTD", "AQ"):
        for k, canali in enumerate(info.get("io", {}).get(tipo, {}).get("schede", []), start=1):
            for ch in canali:
                out.append({"Scheda": f"{NOMI_TIPO[tipo]} {k}", "Ind.": ch.get("indirizzo", ""),
                            "Nome": ch.get("nome", ""), "Tipologica": ch.get("tipologica", ""),
                            "Note": ch.get("note", ""), "Fusibile": ch.get("fusibile", ""),
                            "Safety": ch.get("safety", "")})
    return out
