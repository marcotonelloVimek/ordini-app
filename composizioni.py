"""Composizioni: di quali pezzi è fatto un inverter o un azionamento, e come si sceglie ogni pezzo.

Ogni pezzo ha una regola:
- "taglia": il più piccolo articolo che copre la potenza (driver e motore sulla potenza del motore,
  filtri/reattanze/resistenze sulla taglia del driver scelto);
- "uno": un articolo per ogni unità (es. memoria SD, cavi), quello indicato o il primo della famiglia;
- "ogni": un articolo ogni N unità (es. 1 tastierino BOP ogni 5 inverter);
- "lunghezza": per i cavi, il più corto che arriva alla lunghezza richiesta (metri).
"segue_driver": il pezzo si prende dalla stessa serie del driver scelto (S200 → cavi e motori «S200»,
S120 → «S120»). Se la lista utenze indica il codice di un cavo, si usa quello.
"attivo" dice se il pezzo è compreso di serie; "solo_se" limita il pezzo ad alcuni driver (es. la control
unit solo con i power module PM240-2). Le composizioni si modificano dall'app (Configuratore → Regole).
"""
from __future__ import annotations

import math
import re

from taglie import etichetta, scegli_per_taglia

REGOLE = {"taglia": "Per taglia", "uno": "Uno per unità", "ogni": "Uno ogni N unità",
          "lunghezza": "Per lunghezza (m)"}
CAVI = ("Cavo potenza", "Cavo encoder", "Cavo freno")

KIT_DEFAULT: dict[str, dict] = {
    "Inverter": {"gruppo": "Inverter", "pezzi": [
        {"componente": "Driver", "famiglia": "G120C PN IP20 FA (con filtro rete) Voltage range: 380-480 V",
         "regola": "taglia", "attivo": True, "obbligatorio": True},
        {"componente": "Control unit", "famiglia": "G120 control unit", "regola": "uno", "attivo": True,
         "solo_se": "PM240"},
        {"componente": "Filtro di rete", "famiglia": "G120 filtro di rete a monte", "regola": "taglia", "attivo": False},
        {"componente": "Reattanza", "famiglia": "G120 reattanza di rete a monte", "regola": "taglia", "attivo": False},
        {"componente": "Resistenza di frenatura", "famiglia": "G120 resistenza frenatura a valle", "regola": "taglia",
         "attivo": False},
        {"componente": "Motore", "famiglia": "Innomotics 1LE1 IE3 4 poli", "regola": "taglia", "attivo": True},
        {"componente": "Memoria SD", "famiglia": "G120 Sceda di memoria", "regola": "uno", "attivo": False},
        {"componente": "Tastierino BOP", "famiglia": "G120 BOP display frontale", "regola": "ogni", "ogni": 5,
         "articolo": "6SL3255-0AA00-4CA1", "attivo": True},
    ]},
    "Azionamento brushless": {"gruppo": "Azionamenti brushless", "pezzi": [
        {"componente": "Driver", "famiglia": "S200 3AC 380--480V", "regola": "taglia", "attivo": True,
         "obbligatorio": True},
        {"componente": "Filtro di rete", "famiglia": "S200 filtro di rete 380--480V", "regola": "taglia", "attivo": True},
        {"componente": "Resistenza di frenatura", "famiglia": "S200 resistenza di frenatura 380--480V",
         "regola": "taglia", "attivo": False},
        {"componente": "Servomotore", "famiglia": "Siemens 1FL2 (per S200)", "regola": "taglia", "attivo": True,
         "segue_driver": True},
        {"componente": "Cavo potenza", "famiglia": "Siemens MOTION-CONNECT cavo potenza S200", "regola": "lunghezza",
         "attivo": True, "segue_driver": True},
        {"componente": "Cavo encoder", "famiglia": "Siemens MOTION-CONNECT cavo encoder S200", "regola": "lunghezza",
         "attivo": True, "segue_driver": True},
        {"componente": "Cavo freno", "famiglia": "Siemens MOTION-CONNECT cavo freno S200", "regola": "lunghezza",
         "attivo": False, "segue_driver": True},
    ]},
}
MOTORI = ("Motore", "Servomotore")


def _norm(c) -> str:
    return re.sub(r"\s+", "", str(c or "")).upper()


def _val(v):
    return None if v is None or v != v else v


def candidati(catalogo: list[dict], gruppo: str, componente: str, famiglia: str = "") -> list[dict]:
    return [a for a in catalogo if a.get("gruppo") == gruppo and a.get("componente") == componente
            and (not famiglia or a.get("famiglia") == famiglia)]


def serie(art: dict | None) -> str:
    """Serie del driver (S200, S120, G120…) letta da famiglia e modello."""
    if not art:
        return ""
    r = re.search(r"\b([SG]\d{3})", f"{art.get('famiglia', '')} {art.get('modello', '')}", re.I)
    return r.group(1).upper() if r else ""


def della_serie(articoli: list[dict], s: str) -> list[dict]:
    return [a for a in articoli if re.search(rf"\b{s}\b", f"{a.get('famiglia', '')} {a.get('modello', '')}", re.I)]


def famiglie(catalogo: list[dict], gruppo: str, componente: str) -> list[str]:
    return sorted({a.get("famiglia", "") for a in candidati(catalogo, gruppo, componente)} - {""})


def componi(kit: dict, catalogo: list[dict], kw: float | None, n: int = 1, scelte: dict | None = None,
            cod_driver: str = "", cod_motore: str = "", ogni_a_parte: bool = False,
            lunghezza: float | None = None, cavi: dict | None = None) -> tuple[list[dict], list[str]]:
    """Composizione di n unità uguali di potenza kw.
    scelte: {componente: {"attivo": bool, "famiglia": str, "articolo": codice}} per cambiare il kit al volo.
    ogni_a_parte: i pezzi "uno ogni N" non vengono calcolati qui (li conta chi somma più utenze).
    lunghezza: metri dei cavi; cavi: {componente: {"codice": …, "m": …}} letti dalla lista utenze
    (un cavo indicato in lista si ordina anche se nella composizione non è compreso di serie).
    Ritorna (righe, avvisi); ogni riga: componente, articolo (dict o None), quantita, regola, nota."""
    scelte = scelte or {}
    gruppo = kit["gruppo"]
    per_codice = {_norm(a["codice"]): a for a in catalogo}
    righe, avvisi = [], []
    driver = None
    cavi = {k: v for k, v in (cavi or {}).items() if v}
    pezzi = list(kit["pezzi"])
    for comp in cavi:  # cavo indicato in lista utenze ma assente dalla composizione salvata
        if not any(p["componente"] == comp for p in pezzi):
            pezzi.append({"componente": comp, "famiglia": "", "regola": "lunghezza", "attivo": False,
                          "segue_driver": True})

    for p in pezzi:
        sc = scelte.get(p["componente"], {})
        cavo = cavi.get(p["componente"]) or {}
        attivo = bool(sc.get("attivo", p.get("attivo", True))) or bool(p.get("obbligatorio")) \
            or bool(cavo.get("codice"))
        if not attivo:
            continue
        if p.get("solo_se") and not (driver and re.search(p["solo_se"], driver.get("famiglia", ""), re.I)):
            continue
        if p.get("regola") == "ogni" and ogni_a_parte:
            righe.append({"componente": p["componente"], "articolo": None, "quantita": 0, "regola": "ogni",
                          "ogni": int(p.get("ogni") or 1), "pezzo": p, "scelta": sc})
            continue
        fam = sc.get("famiglia", p.get("famiglia", "")) or ""
        cand = candidati(catalogo, gruppo, p["componente"], fam) or (
            candidati(catalogo, gruppo, p["componente"]) if fam else [])
        s_drv = serie(driver) if p.get("segue_driver") else ""
        if s_drv:  # stessa serie del driver (S200/S120): la famiglia scelta vale solo se è di quella serie
            stessa = della_serie(candidati(catalogo, gruppo, p["componente"]), s_drv)
            cand = [a for a in stessa if a.get("famiglia") == fam] or stessa
            if not cand and candidati(catalogo, gruppo, p["componente"]):
                avvisi.append(f"{p['componente']}: nessun articolo a catalogo per {s_drv} (Catalogo → {gruppo} → "
                              f"{p['componente']}, famiglia con «{s_drv}» nel nome).")
                continue
        regola = p.get("regola", "taglia")
        art, nota = None, ""

        # codice indicato nella lista utenze (azionamento, motore o cavo): ha la precedenza
        indicato = cod_driver if p["componente"] == "Driver" else cod_motore if p["componente"] in MOTORI \
            else cavo.get("codice", "")
        if indicato:
            art = per_codice.get(_norm(indicato))
            if art:
                nota = "codice indicato in lista utenze"
        metri = cavo.get("m") or lunghezza
        if not art and regola == "lunghezza":
            if not cand:
                pass  # avviso "nessun articolo a catalogo" più sotto
            elif not metri:
                avvisi.append(f"{p['componente']}: lunghezza dei cavi non indicata, non posso scegliere il cavo.")
                continue
            else:
                art = scegli_per_taglia([a for a in cand if a.get("taglia_unita") == "m"], metri)
                if art:
                    nota = f"per {metri:g} m" + (f" · {s_drv}" if s_drv else "")
                else:
                    avvisi.append(f"{p['componente']}: nessun cavo{' ' + s_drv if s_drv else ''} a catalogo arriva "
                                  f"a {metri:g} m (manca la lunghezza negli articoli? Catalogo → Taglia, unità «m»).")
                    continue
        elif not art and regola == "taglia":
            if p["componente"] in MOTORI or p["componente"] == "Driver" or not driver:
                riferimento = kw
            else:  # accessori: sulla taglia del driver scelto
                riferimento = _val(driver.get("taglia_max")) or kw
            if riferimento is None:
                avvisi.append(f"{p['componente']}: potenza non indicata, non posso scegliere la taglia.")
                continue
            art = scegli_per_taglia(cand, riferimento)
            if art:
                nota = f"taglia per {riferimento:g} kW"
            elif cand:
                avvisi.append(f"{p['componente']}: nessun articolo{' «' + fam + '»' if fam else ''} arriva a "
                              f"{riferimento:g} kW.")
        elif not art:
            cod = sc.get("articolo", p.get("articolo", ""))
            art = per_codice.get(_norm(cod)) if cod else None
            if not art and cand:
                art = cand[0]
        if not art:
            if not cand:
                avvisi.append(f"{p['componente']}: nessun articolo a catalogo (Catalogo → {gruppo} → "
                              f"{p['componente']})" + (f", codice in lista utenze {indicato}" if indicato else "") + ".")
            continue
        if p["componente"] == "Driver":
            driver = art
        q = n if regola != "ogni" else math.ceil(n / max(1, int(p.get("ogni") or 1)))
        if regola == "ogni":
            nota = f"1 ogni {int(p.get('ogni') or 1)}"
        righe.append({"componente": p["componente"], "articolo": art, "quantita": q, "regola": regola,
                      "nota": nota, "pezzo": p})
    return righe, avvisi


def tabella(righe: list[dict]) -> list[dict]:
    """Righe della composizione pronte da mostrare."""
    out = []
    for r in righe:
        a = r.get("articolo")
        if not a:
            continue
        out.append({"Componente": r["componente"], "Modello": a.get("modello", ""),
                    "Taglia": etichetta(a.get("taglia_min"), a.get("taglia_max"), a.get("taglia_unita")),
                    "Codice": a.get("codice", ""), "Qtà": r["quantita"], "Note": r.get("nota", "")})
    return out


def normalizza(kits: dict | None) -> dict:
    """Composizioni salvate + quelle standard che mancano (per gli aggiornamenti dell'app)."""
    out = {k: v for k, v in (kits or {}).items() if isinstance(v, dict) and v.get("pezzi")}
    for k, v in KIT_DEFAULT.items():
        out.setdefault(k, v)
    return out
