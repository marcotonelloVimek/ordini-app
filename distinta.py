"""Dalla lista utenze alla distinta materiale: regole di scelta dei componenti."""
from __future__ import annotations

import math
import re
from collections import OrderedDict

import composizioni
import lista_utenze as LU
from lista_utenze import numero
from taglie import etichetta, scegli_per_taglia

TIPI_CANALE = ["DI", "DQ", "AI", "RTD", "AQ"]
NOMI_CANALE = {"DI": "ingressi digitali", "DQ": "uscite digitali", "AI": "ingressi analogici",
               "RTD": "ingressi temperatura (PT100)", "AQ": "uscite analogiche"}

from standard_io import STANDARD_IO  # noqa: E402

# Scelte predefinite (modificabili dall'app e salvate nel database)
DEFAULT = {
    # Inverter
    "inv_famiglia": "G120C PN IP20 FA (con filtro rete) Voltage range: 380-480 V",
    "inv_accessori": [],                         # famiglie scelte per taglia, una per inverter
    "inv_cu_codice": "",                         # control unit (serve solo con i power module PM240-2)
    "inv_display_codice": "6SL3255-0AA00-4CA1",  # BOP2
    "inv_display_ogni": 5,                       # 1 display ogni N inverter
    # Brushless
    "bl_famiglia": "S200 3AC 380--480V",
    "bl_accessori": ["S200 filtro di rete 380--480V"],
    # PLC
    "cpu_codice": "6ES7 510-1DK03-0AB0",
    "cpu_extra": [["6ES7 193-6AR00-0AA0", 1], ["6ES7954-8LE03-0AA0", 1]],  # bus adapter, SD card
    # Schede I/O
    "di_codice": "6ES7 131-6BH01-0BA0",
    "dq_codice": "6ES7 132-6BH01-0BA0",
    "ai_codice": "6ES7 134-6HD01-0BA1",
    "rtd_codice": "6ES7 134-6JD00-0CA1",
    "aq_codice": "6ES7 135-6HD00-0BA1",
    "liberi_min": {"DI": 8, "DQ": 4, "AI": 0, "RTD": 0, "AQ": 0},  # canali liberi minimi in fondo
    "riserva_perc": 0,
    "comandi_uscite": 1,         # uscite (teleruttore) per ogni motore a comando diretto
    "comandi_ingressi": 0,       # ingressi (feedback termica) per ogni motore a comando diretto
    "emergenze_ingressi": True,  # le emergenze della lista utenze occupano ingressi
    "standard_io": STANDARD_IO,  # segnali standard nominativi per macchina
    "composizioni": composizioni.KIT_DEFAULT,  # di quali pezzi sono fatti inverter e azionamenti (Configuratore)
    "io_byte_inizio": {"Spirale": 50, "Forno": 0},
    "io_word_inizio": {"Spirale": 500, "Forno": 100},
    "bu_bianca_codice": "6ES7193-6BP00-0DA0",
    "bu_nera_codice": "6ES7193-6BP00-0BA0",
    # Pannello operatore
    "hmi_famiglia": "Siemens Hmi unified comfort panel",
    "hmi_pollici_default": 12,
    "hmi_sd_codice": "6AV6881-0AP40-0AA0",
    # Rete
    "switch_famiglia": "Siemens Scalance base Unmanaged XB",
    "switch_in_linea": True,     # inverter e brushless collegati in catena: 1 porta per catena
    "switch_porte_riserva": 0,
    # Documenti
    "ip_base": "192.168.20.10",  # gli inverter partono da .11, i brushless dalla decina successiva
    "driver_safety": "Cablata",
    "relatore": "",
}

RE_RTD = re.compile(r"PT ?100|PT ?1000|RTD|TERMOCOPP|TERMORESIST|\bTC\b|SONDA", re.I)
RE_ANALOG = re.compile(r"4[-÷ ]?20|0[-÷ ]?10 ?V|ANALOG|TRASDUTT|TRASMETT|CELLA|POTENZIOM|PROPORZ", re.I)
RE_SPARE = re.compile(r"\bspare\b|riserva|predispost|libero", re.I)


def _val(v):
    """None anche per NaN (le taglie mancanti arrivano da pandas come NaN)."""
    return None if v is None or v != v else v


def norm_codice(c: str) -> str:
    return re.sub(r"\s+", "", str(c or "")).upper()


def indovina_macchine(utenze: dict[str, list[dict]]) -> list[str]:
    """Spirale e/o forno, guardando le descrizioni della lista utenze."""
    testo = " ".join(u.get("descrizione", "") for righe in utenze.values() for u in righe).lower()
    out = []
    if re.search(r"spiral", testo):
        out.append("Spirale")
    if re.search(r"bruciator|burner|forno\b|oven\b(?!s unloading)", testo):
        out.append("Forno")
    return out or ["Spirale"]


class Distinta:
    def __init__(self, catalogo: list[dict]):
        self.catalogo = catalogo
        self.per_codice = {}
        for a in catalogo:
            self.per_codice.setdefault(norm_codice(a["codice"]), a)
        self.righe: "OrderedDict[str, dict]" = OrderedDict()
        self.avvisi: list[str] = []

    def articolo(self, codice: str) -> dict | None:
        return self.per_codice.get(norm_codice(codice))

    def famiglia(self, nome: str) -> list[dict]:
        return [a for a in self.catalogo if a["famiglia"] == nome]

    def aggiungi(self, art: dict, qta: int, gruppo: str, perche: str):
        if qta <= 0:
            return
        k = norm_codice(art["codice"])
        if k not in self.righe:
            self.righe[k] = {
                "gruppo": gruppo, "sezione": art.get("sezione", ""), "categoria": art.get("categoria", ""),
                "famiglia": art.get("famiglia", ""), "modello": art["modello"], "codice": art["codice"],
                "taglia": etichetta(art.get("taglia_min"), art.get("taglia_max"), art.get("taglia_unita")),
                "quantita": 0, "perche": [],
            }
        self.righe[k]["quantita"] += int(qta)
        if perche not in self.righe[k]["perche"]:
            self.righe[k]["perche"].append(perche)

    def aggiungi_codice(self, codice: str, qta: int, gruppo: str, perche: str):
        if not codice or qta <= 0:
            return
        art = self.articolo(codice)
        if art:
            self.aggiungi(art, qta, gruppo, perche)
        else:
            self.avvisi.append(f"Il codice **{codice}** ({perche}) non è nel catalogo: aggiungilo o cambia la scelta.")

    def risultato(self) -> list[dict]:
        out = []
        for r in self.righe.values():
            r = dict(r)
            r["perche"] = ", ".join(r["perche"])
            out.append(r)
        return out


def _elenco_codici(codici: list[str], massimo: int = 6) -> str:
    return ", ".join(codici) if len(codici) <= massimo else ", ".join(codici[:massimo]) + f" e altri {len(codici) - massimo}"


def calcola(utenze: dict[str, list[dict]], varie: dict, catalogo: list[dict], s: dict,
            macchine: list[str] | tuple = ()) -> tuple[list[dict], list[str], dict]:
    """utenze: sezione -> righe della lista utenze + 'ordina' (bool); macchine: standard da aggiungere.
    Ritorna (righe distinta, avvisi, info) — info contiene canali, piano schede e porte switch."""
    s = {**DEFAULT, **(s or {})}
    d = Distinta(catalogo)
    info: dict = {"canali": {}, "piano": {}, "porte": None, "io": {}, "driver": []}

    def attive(sez):
        return [u for u in utenze.get(sez, []) if u.get("ordina", True)]

    def n_coll(u):
        return int(numero(u.get("n_coll"), 1) or 1)

    # ------------------------------------------------ IP dei driver
    ip_parti = str(s.get("ip_base") or "192.168.20.10").split(".")
    try:
        ip_pref, ip_host = ".".join(ip_parti[:3]), int(ip_parti[3])
    except (IndexError, ValueError):
        ip_pref, ip_host = "192.168.20", 10
    driver: list[dict] = []
    info["driver"] = driver

    def nuovo_driver(nome, u, kw, art, ordinato, nota=""):
        nonlocal ip_host
        ip_host += 1
        dr = {"nome": nome, "note": nota, "potenza": u.get("potenza", ""), "motore": u.get("cod_motore", ""),
              "ip": f"{ip_pref}.{ip_host}", "safety": s.get("driver_safety", ""), "fusibile": "",
              "posizione": "", "componente": art, "accessori": [], "ordinato": ordinato}
        driver.append(dr)
        return dr

    # ------------------------------------------------ inverter e brushless: stesse composizioni del Configuratore
    kits = composizioni.normalizza(s.get("composizioni"))
    mancanti: dict[str, dict] = {}  # pezzi senza articoli a catalogo: un solo avviso per tipo, con i codici

    senza_lunghezza: list[str] = []  # brushless senza lunghezza dei cavi: un solo avviso

    def componi_utenza(kit, u, kw, n, cod_driver="", cavi=None):
        cavi, metri = LU.cavi(u.get("cavo", "")) if cavi else ({}, None)
        righe, avv = composizioni.componi(kit, catalogo, kw, n, cod_driver=cod_driver,
                                          cod_motore=u.get("cod_motore", ""), ogni_a_parte=True,
                                          lunghezza=metri, cavi=cavi)
        for a in avv:
            comp = a.split(":", 1)[0]
            if "nessun articolo a catalogo" in a:
                m = mancanti.setdefault(f"{kit['gruppo']} → {comp}", {"utenze": [], "codici": []})
                m["utenze"].append(u["codice"])
                cod = u.get("cod_motore") if comp in composizioni.MOTORI else (cavi.get(comp) or {}).get("codice")
                if re.search(r"[A-Za-z0-9]{4}", cod or "") and cod not in m["codici"]:
                    m["codici"].append(cod)
            elif "lunghezza dei cavi non indicata" in a:
                if u["codice"] not in senza_lunghezza:
                    senza_lunghezza.append(u["codice"])
            elif u.get("ordina", True):
                d.avvisi.append(f"{u['codice']}: {a}")
        return righe

    def accessori_e_conteggi(righe, gruppo_dist, u, kw, drs, ogni_pezzi):
        for r in righe:
            if r["regola"] == "ogni":
                ogni_pezzi.setdefault(r["componente"], {"pezzo": r["pezzo"], "dr": []})["dr"].extend(drs)
                continue
            art = r["articolo"]
            if r["componente"] == "Driver":
                continue  # già aggiunto
            d.aggiungi(art, r["quantita"], gruppo_dist, f"{u['codice']} ({kw:g} kW)")
            if r["componente"] in composizioni.MOTORI:
                for dr in drs:
                    dr["motore"] = art["codice"]
            else:
                for dr in drs:
                    dr["accessori"].append(art)

    def pezzi_ogni(ogni_pezzi, kit, gruppo_dist, nome_unita):
        for comp, x in ogni_pezzi.items():
            p, drs = x["pezzo"], x["dr"]
            ogni = max(1, int(p.get("ogni") or 1))
            cand = composizioni.candidati(catalogo, kit["gruppo"], comp, p.get("famiglia", "")) or \
                composizioni.candidati(catalogo, kit["gruppo"], comp)
            art = d.articolo(p.get("articolo", "")) if p.get("articolo") else None
            art = art or (cand[0] if cand else None)
            if not art or not drs:
                if drs:
                    d.avvisi.append(f"{comp}: nessun articolo a catalogo ({kit['gruppo']} → {comp}).")
                continue
            d.aggiungi(art, math.ceil(len(drs) / ogni), gruppo_dist,
                       f"1 {comp.lower()} ogni {ogni} {nome_unita} ({len(drs)} {nome_unita})")
            for dr in drs[::ogni]:
                dr["accessori"].insert(0, art)

    # ------------------------------------------------ inverter
    kit_inv = kits["Inverter"]
    ogni_inv: dict = {}
    n_inverter = 0
    for u in utenze.get("inverter", []):
        ordina = u.get("ordina", True)
        kw = numero(u.get("potenza"))
        n = n_coll(u)
        righe = componi_utenza(kit_inv, u, kw, n) if kw is not None else []
        art = next((r["articolo"] for r in righe if r["componente"] == "Driver"), None)
        drs = []
        for i in range(1, n + 1):
            nome = f"{u['codice']}{'_' + str(i) if n > 1 else ''} - {u.get('descrizione', '')}"
            dr = nuovo_driver(nome, u, kw, art, ordina,
                              "" if ordina else "Predisposto / solo spazio: non ordinato")
            drs.append(dr)
        if not ordina:
            continue
        if kw is None:
            d.avvisi.append(f"{u['codice']} {u.get('descrizione', '')}: potenza mancante, inverter non scelto.")
            continue
        if not art:
            d.avvisi.append(f"{u['codice']}: nessun inverter della famiglia scelta arriva a {kw:g} kW.")
            continue
        d.aggiungi(art, n, "Inverter", f"{u['codice']} ({kw:g} kW)" + (f" ×{n}" if n > 1 else ""))
        n_inverter += n
        accessori_e_conteggi(righe, "Inverter", u, kw, drs, ogni_inv)
    pezzi_ogni(ogni_inv, kit_inv, "Inverter", "inverter")

    # ------------------------------------------------ brushless (IP dalla decina successiva)
    if utenze.get("brushless"):
        ip_host = (ip_host // 10 + 1) * 10 - 1
    kit_bl = kits["Azionamento brushless"]
    ogni_bl: dict = {}
    n_assi = 0
    for u in utenze.get("brushless", []):
        ordina = u.get("ordina", True)
        kw = numero(u.get("potenza"))
        n = n_coll(u)
        righe = componi_utenza(kit_bl, u, kw, n, cod_driver=u.get("cod_azionamento", ""), cavi=True)
        drv = next((r for r in righe if r["componente"] == "Driver"), None)
        art = drv["articolo"] if drv else None
        perche = f"{u['codice']} codice azionamento indicato in lista utenze" if drv and drv.get("nota", "").startswith(
            "codice") else f"{u['codice']} ({kw:g} kW)" if kw is not None else u["codice"]
        nomi_assi = ["Master", "Slave"] if n == 2 else [str(i) for i in range(1, n + 1)]
        drs = []
        for i in range(1, n + 1):
            nome = f"{u['codice']}{'_' + str(i) if n > 1 else ''} - {u.get('descrizione', '')}" + \
                   (f" {nomi_assi[i - 1]}" if n > 1 else "")
            drs.append(nuovo_driver(nome, u, kw, art, ordina, "" if ordina else "Non ordinato"))
        if not ordina:
            continue
        if not art:
            d.avvisi.append(f"{u['codice']} {u.get('descrizione', '')}: azionamento brushless non trovato a catalogo.")
            continue
        d.aggiungi(art, n, "Brushless", perche + (f" × {n} assi" if n > 1 else ""))
        n_assi += n
        accessori_e_conteggi(righe, "Brushless", u, kw or (_val(art.get("taglia_max")) or 0), drs, ogni_bl)
    pezzi_ogni(ogni_bl, kit_bl, "Brushless", "assi")

    if senza_lunghezza:
        d.avvisi.append(f"**Cavi brushless**: lunghezza non indicata per {_elenco_codici(senza_lunghezza)}, quindi "
                        "i cavi non sono nell'ordine. Scrivila nella colonna «Cavi» (es. «30 m») in *Vuoi controllare "
                        "o cambiare qualcosa?*.")
    for dove, m in mancanti.items():
        comp = dove.split(" → ")[-1]
        d.avvisi.append(f"**{comp}**: nessun articolo a catalogo ({dove}), quindi non è nell'ordine per "
                        f"{_elenco_codici(m['utenze'])}." + (f" Codici della lista utenze da aggiungere al catalogo: "
                                                             f"{', '.join(m['codici'])}." if m["codici"] else
                                                             " Aggiungili al catalogo oppure togli il pezzo dalla "
                                                             "composizione (Configuratore → Regole)."))

    # ------------------------------------------------ comandi diretti / emergenze (non a catalogo)
    com = attive("comandi")
    if com:
        d.avvisi.append(
            f"{len(com)} motori a comando diretto ({_elenco_codici([u['codice'] for u in com])}): "
            "salvamotori e teleruttori non sono nel catalogo, vanno ordinati a parte.")
    em = attive("emergenze")
    if em:
        tipo = varie.get("TIPOLOGIA EMERGENZA", "")
        d.avvisi.append(f"{len(em)} emergenze{' (' + tipo + ')' if tipo else ''}: "
                        "i componenti di sicurezza non sono nel catalogo, vanno ordinati a parte.")

    # ------------------------------------------------ lista I/O e schede
    import io_list

    chiavi = {"DI": "di_codice", "DQ": "dq_codice", "AI": "ai_codice", "RTD": "rtd_codice", "AQ": "aq_codice"}
    art_io, per_scheda = {}, {}
    for tipo, chiave in chiavi.items():
        art = d.articolo(s[chiave])
        art_io[tipo] = art
        per_scheda[tipo] = int(_val(art.get("taglia_max")) or 0) or 16 if art else 16
    dati_io = io_list.costruisci(utenze, s["standard_io"], macchine, s)
    io = io_list.alloca(dati_io, per_scheda, s, macchine)
    info["io"] = io
    info["io_moduli"] = art_io
    moduli_tot, gruppi_attivi = 0, 0
    for tipo, r in io.items():
        info["canali"][tipo] = {"usati": r["usati"], "liberi": r["liberi"], "schede": len(r["schede"]),
                                "per_scheda": per_scheda[tipo]}
        info["piano"][tipo] = [io_list.riassunto_scheda(c) for c in r["schede"]]
        if not art_io[tipo]:
            d.avvisi.append(f"Scheda per {NOMI_CANALE[tipo]} ({s[chiavi[tipo]]}) non trovata nel catalogo.")
            continue
        d.aggiungi(art_io[tipo], len(r["schede"]), "Schede I/O",
                   f"{r['usati']} {NOMI_CANALE[tipo]} + {r['liberi']} liberi → {len(r['schede'])} schede "
                   f"da {per_scheda[tipo]}")
        moduli_tot += len(r["schede"])
        gruppi_attivi += 1

    info["bu"] = {"bianca": d.articolo(s.get("bu_bianca_codice", "")), "nera": d.articolo(s.get("bu_nera_codice", ""))}
    if moduli_tot and s.get("bu_bianca_codice"):
        d.aggiungi_codice(s["bu_bianca_codice"], gruppi_attivi, "Schede I/O",
                          f"1 base unit chiara per ogni gruppo di schede diverso ({gruppi_attivi} gruppi)")
        if s.get("bu_nera_codice"):
            d.aggiungi_codice(s["bu_nera_codice"], moduli_tot - gruppi_attivi, "Schede I/O",
                              f"base unit scure per le altre {moduli_tot - gruppi_attivi} schede")

    # ------------------------------------------------ PLC
    if s.get("cpu_codice"):
        d.aggiungi_codice(s["cpu_codice"], 1, "PLC", "1 PLC per quadro")
        for cod, q in s.get("cpu_extra", []):
            d.aggiungi_codice(cod, int(q), "PLC", "accessorio del PLC")

    # ------------------------------------------------ HMI
    touch = varie.get("TOUCH A BORDO", "SI").upper() != "NO"
    n_hmi = int(numero(varie.get("N°TOTALE TOUCHSCREEN"), 1) or 0) if touch else 0
    if n_hmi:
        pollici = numero(varie.get("DIMENSIONE TOUCHSCREEN"), s["hmi_pollici_default"])
        fam = d.famiglia(s["hmi_famiglia"])
        esatto = [a for a in fam if a.get("taglia_min") == pollici]
        art = esatto[0] if esatto else scegli_per_taglia(fam, pollici)
        if art:
            d.aggiungi(art, n_hmi, "Pannello operatore", f'touchscreen {pollici:g}" da lista utenze')
            d.aggiungi_codice(s.get("hmi_sd_codice"), n_hmi, "Pannello operatore", "1 scheda SD per pannello")
        else:
            d.avvisi.append(f'Nessun pannello da {pollici:g}" nella famiglia «{s["hmi_famiglia"]}».')

    # ------------------------------------------------ teleassistenza
    tele = varie.get("TELEASSISTENZA", "")
    ha_tele = bool(tele) and tele.upper() not in ("NO", "//", "-")
    if ha_tele:
        trov = [a for a in catalogo if tele.lower() in a["modello"].lower()]
        if trov:
            d.aggiungi(trov[0], 1, "Rete", f"teleassistenza {tele}")
        else:
            d.avvisi.append(f"Teleassistenza **{tele}**: non è nel catalogo, va ordinata a parte.")

    # ------------------------------------------------ switch: taglia in base alle porte necessarie
    if s.get("switch_famiglia"):
        linea = bool(s.get("switch_in_linea", True))
        voci = [("PLC", 1 if s.get("cpu_codice") else 0), ("pannelli", n_hmi), ("teleassistenza", int(ha_tele)),
                ("inverter" + (" in linea" if linea else ""), (1 if n_inverter else 0) if linea else n_inverter),
                ("brushless" + (" in linea" if linea else ""), (1 if n_assi else 0) if linea else n_assi),
                ("riserva", int(s.get("switch_porte_riserva") or 0))]
        porte = sum(n for _, n in voci)
        info["porte"] = porte
        dett = ", ".join(f"{nome} {n}" for nome, n in voci if n)
        fam = [a for a in d.famiglia(s["switch_famiglia"]) if a.get("taglia_unita") == "porte"]
        if porte >= 2 and fam:
            art = scegli_per_taglia(fam, porte)
            qta = 1
            if not art:  # servono più switch: ognuno perde una porta per il collegamento
                art = max(fam, key=lambda a: a["taglia_max"])
                p = int(art["taglia_max"])
                qta = math.ceil((porte - 2) / (p - 2)) if p > 2 else 1
            d.aggiungi(art, qta, "Rete", f"{porte} porte necessarie ({dett})")
        elif porte >= 2:
            d.avvisi.append(f"Nessuno switch con numero di porte nella famiglia «{s['switch_famiglia']}».")

    return d.risultato(), d.avvisi, info
