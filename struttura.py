"""Struttura del catalogo: macro sezione (Elettrico, Meccanico, Software) → gruppo → tipo di componente.

Ogni articolo del catalogo appartiene a un gruppo e a un tipo di componente; il gruppo dice la macro sezione.
Gli articoli già presenti vengono assegnati in automatico (classifica); quelli nuovi si assegnano dal Catalogo.
L'ufficio acquisti può aggiungere gruppi e tipi nuovi dall'app (salvati nelle impostazioni: imposta_extra).
Ogni articolo dice anche se serve per le commesse, per l'azienda o per entrambe (destinazione).
"""
from __future__ import annotations

import re

GRUPPI: dict[str, list[str]] = {
    "Inverter": ["Driver", "Control unit", "Filtro di rete", "Reattanza", "Filtro sinusoidale",
                 "Resistenza di frenatura", "Motore", "Memoria SD", "Tastierino BOP"],
    "Azionamenti brushless": ["Driver", "Alimentatore (line module)", "Control unit", "Filtro di rete",
                              "Resistenza di frenatura", "Servomotore", "Cavo potenza", "Cavo encoder",
                              "Cavo freno"],
    "PLC": ["CPU", "Memoria SD", "Accessori PLC"],
    "Schede I/O": ["Ingressi digitali", "Uscite digitali", "Ingressi analogici", "Uscite analogiche",
                   "Moduli speciali", "Teste di rete / decentrate", "Base unit", "Accessori I/O"],
    "Pannello operatore": ["Pannello", "Memoria SD"],
    "Rete": ["Switch", "Cavi e connettori"],
    "Quadro elettrico": ["Armadio e accessori", "Sezionatore generale", "Interruttori magnetotermici",
                         "Differenziali", "Salvamotori", "Teleruttori", "Relè", "Relè di sicurezza",
                         "Alimentatori 24V", "Trasformatori", "Fusibili e portafusibili", "Morsetti",
                         "Pulsanti e segnalatori", "Ventilazione e condizionamento", "Canaline e cablaggio",
                         "Prese e illuminazione quadro"],
    "Componenti in campo": ["Sensori", "Finecorsa", "Encoder", "Pulsantiere di campo", "Cavi di campo"],
    "Altro": ["Altro"],
    # --- Meccanico
    "Carpenteria e profilati": ["Lamiere", "Profilati e tubolari", "Particolari a disegno",
                                "Trattamenti e verniciatura"],
    "Trasmissione": ["Riduttori", "Catene", "Pignoni e corone", "Cinghie e pulegge", "Giunti",
                     "Cuscinetti e supporti", "Alberi e perni"],
    "Nastri e tappeti": ["Tappeti e reti", "Rulli", "Guide e pattini", "Tendinastri"],
    "Pneumatica": ["Cilindri", "Elettrovalvole", "Gruppi trattamento aria", "Raccordi e tubi"],
    "Viteria e minuteria": ["Viti", "Dadi e rondelle", "Rivetti e inserti", "Minuteria"],
    "Attrezzatura e utensili": ["Utensili", "Attrezzature", "DPI"],
    "Consumabili": ["Lubrificanti", "Materiale di consumo"],
    "Altro meccanico": ["Altro"],
    # --- Software
    "Licenze automazione": ["TIA Portal / STEP 7", "WinCC / HMI", "Licenze runtime", "Safety", "Altre licenze"],
    "Teleassistenza": ["Router", "Abbonamenti"],
    "Software d'ufficio": ["CAD", "Office e posta", "Gestionali", "Altro software"],
}
MACRO = ["Elettrico", "Meccanico", "Software"]
GRUPPI_MACRO: dict[str, list[str]] = {
    "Elettrico": ["Inverter", "Azionamenti brushless", "PLC", "Schede I/O", "Pannello operatore", "Rete",
                  "Quadro elettrico", "Componenti in campo", "Altro"],
    "Meccanico": ["Carpenteria e profilati", "Trasmissione", "Nastri e tappeti", "Pneumatica", "Viteria e minuteria",
                  "Attrezzatura e utensili", "Consumabili", "Altro meccanico"],
    "Software": ["Licenze automazione", "Teleassistenza", "Software d'ufficio"],
}
ICONE_MACRO = {"Elettrico": "⚡", "Meccanico": "🔩", "Software": "💾"}
DESTINAZIONI = ["Commesse", "Azienda", "Commesse e azienda"]
# di norma per l'azienda (il resto per le commesse); ogni articolo può comunque cambiare
_PER_AZIENDA = {"Attrezzatura e utensili", "Consumabili", "Software d'ufficio"}
STATI_ARTICOLO = ["Attivo", "In esaurimento", "Fuori produzione"]
UM = ["pz", "m", "kg", "l", "conf", "kit", "licenza", "anno"]

# gruppi e tipi aggiunti dall'ufficio acquisti: {macro: {gruppo: [tipi]}} (dalle impostazioni)
_EXTRA: dict[str, dict[str, list[str]]] = {}


def imposta_extra(extra: dict | None) -> None:
    """Gruppi/tipi aggiunti dall'app: li unisco a quelli standard (da chiamare a ogni esecuzione)."""
    _EXTRA.clear()
    for m, gruppi in (extra or {}).items():
        if m in MACRO and isinstance(gruppi, dict):
            _EXTRA[m] = {str(g): [str(c) for c in (cs or [])] for g, cs in gruppi.items() if str(g).strip()}


def gruppi_di(macro: str) -> list[str]:
    base = list(GRUPPI_MACRO.get(macro, []))
    return base + [g for g in _EXTRA.get(macro, {}) if g not in base]


def tutti_i_gruppi() -> list[str]:
    return [g for m in MACRO for g in gruppi_di(m)]


def macro_di(gruppo: str) -> str:
    for m in MACRO:
        if gruppo in GRUPPI_MACRO[m] or gruppo in _EXTRA.get(m, {}):
            return m
    return "Elettrico"


def destinazione_di(gruppo: str) -> str:
    return "Azienda" if gruppo in _PER_AZIENDA else "Commesse"


def icona(gruppo: str) -> str:
    return ICONE.get(gruppo) or ICONE_MACRO.get(macro_di(gruppo), "📦")
# Famiglie già previste anche se nel catalogo non ci sono ancora articoli (si possono scegliere nelle regole
# delle composizioni e usare nel catalogo / nel modello Excel). Il nome deve essere scritto uguale negli articoli.
FAMIGLIE_PREVISTE: dict[tuple[str, str], list[str]] = {
    ("Inverter", "Motore"): ["Innomotics 1LE1 IE3 4 poli", "Innomotics 1LE1 IE3 2 poli", "Innomotics 1LE1 IE3 6 poli",
                             "Innomotics 1LE1 IE4 4 poli", "Innomotics motoriduttore"],
    ("Azionamenti brushless", "Servomotore"): ["Siemens 1FL2 (per S200)", "Siemens 1FK2 (per S120)",
                                               "Siemens 1FK7 (per S120)"],
    ("Azionamenti brushless", "Cavo potenza"): ["Siemens MOTION-CONNECT cavo potenza S200",
                                                "Siemens MOTION-CONNECT cavo potenza S120"],
    ("Azionamenti brushless", "Cavo encoder"): ["Siemens MOTION-CONNECT cavo encoder S200",
                                                "Siemens MOTION-CONNECT cavo encoder S120"],
    ("Azionamenti brushless", "Cavo freno"): ["Siemens MOTION-CONNECT cavo freno S200",
                                              "Siemens MOTION-CONNECT cavo freno S120"],
}


def famiglie_previste(gruppo: str, componente: str | None = None) -> list[str]:
    if componente:
        return list(FAMIGLIE_PREVISTE.get((gruppo, componente), []))
    return [f for (g, _), fs in FAMIGLIE_PREVISTE.items() if g == gruppo for f in fs]


ICONE = {"Inverter": "⚡", "Azionamenti brushless": "⚙️", "PLC": "🧠", "Schede I/O": "🔌",
         "Pannello operatore": "🖥️", "Rete": "🌐", "Quadro elettrico": "🗄️", "Componenti in campo": "📡",
         "Altro": "📦", "Carpenteria e profilati": "🏗️", "Trasmissione": "⛓️", "Nastri e tappeti": "🛤️",
         "Pneumatica": "💨", "Viteria e minuteria": "🔩", "Attrezzatura e utensili": "🧰", "Consumabili": "🧴",
         "Altro meccanico": "📦", "Licenze automazione": "🔑", "Teleassistenza": "📶", "Software d'ufficio": "💻"}


def _ha(testo: str, *parole: str) -> bool:
    return any(p in testo for p in parole)


def classifica(sezione: str, categoria: str, famiglia: str, modello: str) -> tuple[str, str]:
    """(gruppo, componente) di un articolo, ricavati da categoria, famiglia e modello della matrice."""
    cat, fam, mod = (str(x or "").lower() for x in (categoria, famiglia, modello))
    tutto = f"{cat} {fam} {mod}"

    # --- Inverter G120
    if _ha(cat + fam, "g120"):
        if _ha(fam, "bop", "display"):
            return "Inverter", "Tastierino BOP"
        if _ha(fam, "memoria", "sceda di memoria", "scheda di memoria"):
            return "Inverter", "Memoria SD"
        if _ha(fam, "control unit"):
            return "Inverter", "Control unit"
        if _ha(fam, "sinusoidale"):
            return "Inverter", "Filtro sinusoidale"
        if _ha(fam, "filtro di rete"):
            return "Inverter", "Filtro di rete"
        if _ha(fam, "reattanza"):
            return "Inverter", "Reattanza"
        if _ha(fam, "resistenza"):
            return "Inverter", "Resistenza di frenatura"
        return "Inverter", "Driver"
    if _ha(tutto, "innomotics", "1le1", "1la", "motore asincrono"):
        return "Inverter", "Motore"

    # --- Azionamenti S200 / S120
    if _ha(cat + fam, "s200", "s120", "sinamics"):
        if _ha(fam, "line module"):
            return "Azionamenti brushless", "Alimentatore (line module)"
        if _ha(fam, "control unit"):
            return "Azionamenti brushless", "Control unit"
        if _ha(fam, "filtro"):
            return "Azionamenti brushless", "Filtro di rete"
        if _ha(fam, "resistenza", "braking"):
            return "Azionamenti brushless", "Resistenza di frenatura"
        if _ha(fam, "cavo potenza", "power cable"):
            return "Azionamenti brushless", "Cavo potenza"
        if _ha(fam, "cavo encoder", "encoder cable", "signal cable"):
            return "Azionamenti brushless", "Cavo encoder"
        if _ha(fam, "cavo freno", "brake cable"):
            return "Azionamenti brushless", "Cavo freno"
        if _ha(fam, "motore", "1fk", "1fl", "servomotore"):
            return "Azionamenti brushless", "Servomotore"
        return "Azionamenti brushless", "Driver"
    if _ha(tutto, "1fk7", "1fk2", "1fl6", "1fl2", "servomotore"):
        return "Azionamenti brushless", "Servomotore"

    # --- Pannello operatore
    if _ha(cat, "hmi"):
        return ("Pannello operatore", "Memoria SD") if _ha(fam, "sd") else ("Pannello operatore", "Pannello")

    # --- Rete
    if _ha(cat, "switch"):
        return "Rete", "Switch"
    if _ha(fam, "patch", "rj45", "connettore"):
        return "Rete", "Cavi e connettori"

    # --- PLC
    if _ha(cat, "cpu") and not _ha(sezione.lower(), "schede"):
        return ("PLC", "Accessori PLC") if _ha(fam, "accessori") else ("PLC", "CPU")
    if _ha(cat, "plc accessori"):
        return ("PLC", "Memoria SD") if _ha(fam, "sd card") else ("PLC", "Accessori PLC")

    # --- Schede I/O
    if _ha(cat + fam, "crevis", "moduli", "et200sp", "base unit", "signal board"):
        if _ha(fam, "base unit"):
            return "Schede I/O", "Base unit"
        if _ha(fam, "decentrata"):
            return "Schede I/O", "Teste di rete / decentrate"
        if _ha(fam, "accessori"):
            return "Schede I/O", "Accessori I/O"
        if _ha(fam, "comunicazione", "conteggio", "signal board", "inputoutput"):
            return "Schede I/O", "Moduli speciali"
        if _ha(fam, "analogiche input", "analogiche input"):
            return "Schede I/O", "Ingressi analogici"
        if _ha(fam, "analogiche output"):
            return "Schede I/O", "Uscite analogiche"
        if re.search(r"\binput\b", fam):
            return "Schede I/O", "Ingressi digitali"
        if re.search(r"\boutput\b", fam):
            return "Schede I/O", "Uscite digitali"
        return "Schede I/O", "Moduli speciali"

    # --- Quadro elettrico (per quando verranno aggiunti articoli con questi nomi)
    regole_quadro = [
        (("sezionatore",), "Sezionatore generale"), (("magnetotermic", "interruttore automatico"), "Interruttori magnetotermici"),
        (("differenzial",), "Differenziali"), (("salvamotore", "3rv"), "Salvamotori"), (("teleruttore", "contattore", "3rt"), "Teleruttori"),
        (("relè di sicurezza", "rele di sicurezza", "pnoz", "pilz"), "Relè di sicurezza"), (("relè", "rele "), "Relè"),
        (("alimentatore", "sitop", "24v"), "Alimentatori 24V"), (("trasformatore",), "Trasformatori"),
        (("fusibil",), "Fusibili e portafusibili"), (("morsett",), "Morsetti"),
        (("pulsante", "selettore", "segnalatore", "spia"), "Pulsanti e segnalatori"),
        (("ventol", "condizionator", "filtro aria"), "Ventilazione e condizionamento"),
        (("canalin", "cablaggio", "guaina"), "Canaline e cablaggio"), (("armadio", "quadro", "zoccolo", "piastra"), "Armadio e accessori"),
        (("presa", "lampada", "illuminazione"), "Prese e illuminazione quadro"),
    ]
    for parole, comp in regole_quadro:
        if _ha(tutto, *parole):
            return "Quadro elettrico", comp
    return "Altro", "Altro"


def componenti_di(gruppo: str, extra: list[str] | None = None) -> list[str]:
    """Tipi di componente di un gruppo (quelli standard più quelli nuovi trovati nel catalogo)."""
    base = list(GRUPPI.get(gruppo, []))
    for m in MACRO:
        base += [c for c in _EXTRA.get(m, {}).get(gruppo, []) if c not in base]
    return base + [c for c in (extra or []) if c and c not in base]
