"""Struttura del catalogo: gruppi (Inverter, Azionamenti, …, Quadro elettrico) e tipi di componente.

Ogni articolo del catalogo appartiene a un gruppo e a un tipo di componente. Gli articoli già presenti
vengono assegnati in automatico (classifica); quelli nuovi si assegnano dal Catalogo.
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
    "Altro": ["Altro"],
}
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
         "Pannello operatore": "🖥️", "Rete": "🌐", "Quadro elettrico": "🗄️", "Altro": "📦"}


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
    return base + [c for c in (extra or []) if c and c not in base]
