"""Ordini Materiale – app Streamlit che sostituisce il foglio "Ordini" della matrice Excel.

Avvio:  streamlit run ordini-app.py
"""
from __future__ import annotations

import html
import json
from datetime import date, datetime
import os
import re
from pathlib import Path

import pandas as pd
import streamlit as st

import accesso as A
import db
import distinta
import dati_tecnici
import documenti
import lista_utenze as LU
import composizioni
import stile as S
import struttura
import taglie
from archivio import DBError


def _moduli_aggiornati():
    """Streamlit Cloud, dopo un aggiornamento da GitHub, può tenere in memoria la versione vecchia dei moduli:
    se manca qualcosa di nuovo li ricarico (prima quelli usati dagli altri)."""
    import importlib
    if all(hasattr(struttura, x) for x in ("imposta_extra", "MACRO", "tutti_i_gruppi")) and all(
            hasattr(db, x) for x in ("salva_dati_tecnici", "VERSIONE_SCHEMA", "salva_articoli", "AZIENDA")) \
            and hasattr(dati_tecnici, "prepara") and hasattr(composizioni, "serie"):
        return
    for m in (taglie, struttura, composizioni, LU, db, distinta, documenti, dati_tecnici):
        importlib.reload(m)


_moduli_aggiornati()

st.set_page_config(page_title="Ordini Materiale - Vimek", page_icon="📦", layout="wide",
                   initial_sidebar_state="expanded")
S.inject_stile()
st.markdown("""<style>
  /* Aggiunte per Ordini Materiale (stessa palette di Timbra e Collaudi) */
  .tag {display:inline-block; padding:4px 10px; border-radius:999px; background:#eef3f8; color:#052341;
        font-weight:600; font-size:14px; margin-right:6px;}

  /* Schede dei numeri (metriche): sfondo bianco, quindi testo sempre blu scuro,
     anche se il browser o Streamlit sono in tema scuro. */
  div[data-testid="stMetric"], div[data-testid="stMetric"] * {color: #052341 !important;}
  div[data-testid="stMetric"] [data-testid="stMetricLabel"] * {color: #5a6b7d !important;}
  div[data-testid="stMetricDelta"] {background: #eef3f8 !important; border-radius: 999px; padding: 0 8px;}
  div[data-testid="stMetricDelta"] svg {display: none;}

  /* Nel menu blu la scheda del carrello è trasparente con testo chiaro (non bianca su bianco). */
  section[data-testid="stSidebar"] div[data-testid="stMetric"] {
      background: rgba(255,255,255,.08) !important; border: 1px solid rgba(255,255,255,.25) !important;
      box-shadow: none !important;}
  section[data-testid="stSidebar"] div[data-testid="stMetric"] * {color: #ffffff !important;}
  section[data-testid="stSidebar"] div[data-testid="stMetric"] [data-testid="stMetricLabel"] * {color: #8fa8c8 !important;}
  section[data-testid="stSidebar"] div[data-testid="stMetricDelta"] {background: rgba(255,255,255,.15) !important;}

  /* Riquadri informativi nel menu blu: leggibili */
  section[data-testid="stSidebar"] div[data-testid="stAlert"] {background: rgba(255,255,255,.12) !important;}
</style>""", unsafe_allow_html=True)


def targa(campi: list[tuple[str, object]], grande: int = 0):
    """Fascia blu con i dati principali, come l'intestazione dei collaudi."""
    parti = []
    for i, (etichetta, valore) in enumerate(campi):
        v = html.escape(str(valore if valore not in (None, "") else "—"))
        parti.append(f'<div><small>{html.escape(etichetta)}</small>'
                     + (f'<div class="big">{v}</div>' if i == grande else f"<b>{v}</b>") + "</div>")
    st.markdown(f'<div class="plate">{"".join(parti)}</div>', unsafe_allow_html=True)


# =================================================================== infrastruttura (come Collaudi)
def _secret(sezione: str, chiave: str, env: str) -> str:
    """Legge un valore da .streamlit/secrets.toml (o dai Secrets di Streamlit Cloud), poi dalle variabili d'ambiente."""
    try:
        v = st.secrets[sezione][chiave]
        if v:
            return str(v)
    except Exception:  # noqa: BLE001 - nessun file secrets o chiave mancante
        pass
    return os.environ.get(env, "")


@st.cache_resource(show_spinner="Collegamento all'archivio…")
def get_db(url: str, token: str, path: str) -> db.Archivio:
    return db.apri_archivio(path, url or None, token or None)


@st.cache_resource(show_spinner="Aggiornamento dell'archivio…")
def _schema_aggiornato(_c: db.Archivio, versione: int, chiave: str) -> bool:
    """Nuove tabelle/colonne una sola volta per ogni versione dello schema, anche con il collegamento già aperto."""
    db.init_db(_c)
    return True


@st.cache_resource(show_spinner=False)
def get_timbra(url: str, token: str):
    return A.Timbra(url, token) if url and token else None


@st.cache_data(ttl=300, show_spinner=False)
def commesse_timbra(url: str, token: str) -> list[dict]:
    t = get_timbra(url, token)
    return t.commesse() if t else []


TIMBRA_DB = (_secret("timbra", "url", "TIMBRA_DATABASE_URL"), _secret("timbra", "token", "TIMBRA_AUTH_TOKEN"))
TIMBRA_APP = _secret("timbra", "app_url", "TIMBRA_APP_URL")
CHIAVE = _secret("collegamento", "chiave", "COLLEGAMENTO_CHIAVE")
COLLAUDI_APP = _secret("collaudi", "app_url", "COLLAUDI_APP_URL")  # facoltativo: pulsante «Apri in Collaudi»
# Chi può fare ordini (oltre all'admin): diverso da Collaudi. Si può cambiare nei Secrets con [permessi] aree_scrittura.
AREE_ORDINI_DEFAULT = ["Ufficio Tecnico", "Automazione", "Acquisti"]
AREE_SCRITTURA = [a.strip() for a in _secret("permessi", "aree_scrittura", "ORDINI_AREE_SCRITTURA").split(",")
                  if a.strip()] or AREE_ORDINI_DEFAULT
# Chi può solo segnare l'arrivo del materiale (stato, data, nota) senza fare ordini: [permessi] aree_stato.
AREE_STATO_DEFAULT = ["Magazzino"]
AREE_STATO = [a.strip() for a in _secret("permessi", "aree_stato", "ORDINI_AREE_STATO").split(",")
              if a.strip()] or AREE_STATO_DEFAULT
# Chi crea, aggiorna e mantiene il catalogo (oltre all'admin): [permessi] aree_catalogo.
AREE_CATALOGO_DEFAULT = ["Acquisti"]
AREE_CATALOGO = [a.strip() for a in _secret("permessi", "aree_catalogo", "ORDINI_AREE_CATALOGO").split(",")
                 if a.strip()] or AREE_CATALOGO_DEFAULT


def _form_login(titolo_campo_utente: bool):
    _, col_login, _ = st.columns([1, 1.1, 1])
    with col_login:
        S.logo_header(centrato=True)
        with st.container(border=True):
            st.subheader("🔐 Accedi a Ordini materiale")
            if st.session_state.pop("_sso_ko", False):
                st.warning("Il collegamento da Timbra è scaduto o non valido: accedi con le tue credenziali.")
            with st.form("login", border=False):
                u = st.text_input("Nome utente", placeholder="lo stesso di Timbra") if titolo_campo_utente else ""
                p = st.text_input("Password", type="password")
                ok = st.form_submit_button("Accedi", use_container_width=True)
            if titolo_campo_utente:
                st.caption("Usa le stesse credenziali di Timbra.")
    return ok, u, p


def controllo_accesso():
    """Login con gli utenti di Timbra (o accesso diretto da Timbra con collegamento firmato).
    Senza database di Timbra configurato: password unica facoltativa, come in Collaudi."""
    import hmac
    sst = st.session_state
    try:
        timbra = get_timbra(*TIMBRA_DB)
        tok = st.query_params.get("sso")
        if tok:
            del st.query_params["sso"]
            un = A.verifica_accesso(CHIAVE, tok) if (timbra and CHIAVE) else None
            u = timbra.utente(un) if un else None
            if u:
                sst["utente"] = A.utente_pubblico(u)
            elif not sst.get("utente"):
                sst["_sso_ko"] = True
        if sst.get("utente"):
            return
        if timbra:
            ok, un, pw = _form_login(True)
            if ok:
                u = timbra.login(un, pw)
                if u:
                    sst["utente"] = A.utente_pubblico(u)
                    st.rerun()
                st.error("Nome utente o password errati.")
            st.stop()
    except DBError as e:
        st.error(f"Non riesco a leggere gli utenti di Timbra. {e}")
        st.stop()
    pw_unica = _secret("accesso", "password", "ORDINI_PASSWORD")
    if not pw_unica:
        sst["utente"] = {"username": "", "name": "", "role": "admin", "area": ""}
        return
    ok, _, x = _form_login(False)
    if ok:
        if hmac.compare_digest(x.encode(), pw_unica.encode()):
            sst["utente"] = {"username": "", "name": "", "role": "admin", "area": ""}
            st.rerun()
        st.error("Password non corretta.")
    st.stop()


def esci():
    for k in ("utente", "_auth_ok"):
        st.session_state.pop(k, None)


def link_timbra() -> str:
    return TIMBRA_APP.rstrip("/") if TIMBRA_APP else ""


class _SolaLettura:
    """Archivio in sola lettura per chi non può modificare: ogni scrittura viene rifiutata."""

    def __init__(self, a):
        self._a = a

    def tx(self, *_a, **_k):
        raise DBError("Hai accesso in sola lettura: ordini e catalogo li modificano le aree "
                      + ", ".join(AREE_SCRITTURA) + ".")

    def __getattr__(self, k):
        return getattr(self._a, k)


controllo_accesso()
UTENTE = st.session_state["utente"]
RO = not A.puo_scrivere(UTENTE, AREE_SCRITTURA)
MAG = RO and A.puo_scrivere(UTENTE, AREE_STATO)  # magazzino: niente ordini, ma può segnare gli arrivi
PUO_ARRIVI = MAG or str((UTENTE or {}).get("role", "")).lower() == "admin"  # arrivi riga per riga
CAT_RW = A.puo_scrivere(UTENTE, AREE_CATALOGO)  # catalogo: solo acquisti (e admin)
try:
    C = get_db(_secret("turso", "url", "TURSO_DATABASE_URL"), _secret("turso", "token", "TURSO_AUTH_TOKEN"),
               os.environ.get("ORDINI_DB") or str(Path(__file__).with_name("dati") / "ordini.db"))
    _schema_aggiornato(C, db.VERSIONE_SCHEMA, f"{C.kind}:{_secret('turso', 'url', 'TURSO_DATABASE_URL')}")
except DBError as e:
    st.error(f"Non riesco ad aprire l'archivio. {e}")
    st.stop()
C_STATO = C  # archivio usato SOLO per registrare stato/arrivo (anche dal magazzino)
C_CAT = C  # archivio usato SOLO per il catalogo (ufficio acquisti)
try:  # gruppi e tipi di componente aggiunti dagli acquisti
    struttura.imposta_extra(db.leggi_impostazioni(C, {"struttura_extra": {}})["struttura_extra"])
except DBError:
    pass
if RO:
    C = _SolaLettura(C)
    if not MAG:
        C_STATO = C
    if not CAT_RW:
        C_CAT = C


# ------------------------------------------------------------------ commesse di Timbra
def _cifre(s) -> str:
    """'Comm 079626' -> '79626': per riconoscere la stessa commessa scritta in modi diversi."""
    d = re.sub(r"\D", "", str(s or ""))
    return d.lstrip("0") or d


def elenco_commesse() -> list[dict]:
    try:
        return commesse_timbra(*TIMBRA_DB)
    except DBError as e:
        st.warning(f"Non riesco a leggere le commesse di Timbra: {e}")
        return []


def trova_commessa(testo: str) -> dict | None:
    """La commessa di Timbra che corrisponde al numero scritto nella lista utenze (o nel link da Timbra)."""
    if not testo:
        return None
    t = " ".join(str(testo).lower().split())
    cif = _cifre(testo)
    for c in elenco_commesse():
        if " ".join(c["nome"].lower().split()) == t:
            return c
    if len(cif) >= 3:
        for c in elenco_commesse():
            if _cifre(c["nome"]) == cif:
                return c
    return None


def scegli_commessa(label: str, attuale: str, cliente: str, key: str) -> tuple[str, str]:
    """Commessa scelta dall'elenco di Timbra (o scritta a mano se non c'è). Ritorna (commessa, cliente)."""
    ct = elenco_commesse()
    if not ct:
        az = st.checkbox("🏢 Per l'azienda (senza commessa)", value=attuale == db.AZIENDA, key=key + "_az")
        if az:
            return db.AZIENDA, ""
        return st.text_input(label, "" if attuale == db.AZIENDA else attuale, key=key + "_txt"), cliente
    opz = [None, "az"] + list(range(len(ct)))
    trovata = trova_commessa(attuale)
    idx = 1 if attuale == db.AZIENDA else next(
        (i + 2 for i, x in enumerate(ct) if trovata and x["nome"] == trovata["nome"]), 0)
    k = st.selectbox(label, opz, index=idx, key=key,
                     format_func=lambda i: "Altra commessa (scrivila a mano)" if i is None else
                     "🏢 Azienda (senza commessa)" if i == "az" else
                     " · ".join(x for x in [ct[i]["nome"], ct[i]["cliente"], ct[i]["tipologia"]] if x))
    if k == "az":
        return db.AZIENDA, ""
    if k is None:
        return st.text_input("Commessa (a mano)", attuale if not trovata else "", key=key + "_txt"), cliente
    return ct[k]["nome"], ct[k]["cliente"] or cliente


ss = st.session_state
ss.setdefault("carrello", {})        # codice -> riga
ss.setdefault("ordine_id", None)     # None = nuovo ordine, altrimenti in modifica
ss.setdefault("testata", {"commessa": "", "impianto": "", "richiedente": UTENTE.get("name", ""), "note": "",
                         "stato": "Bozza"})
if st.query_params.get("commessa") and not ss.get("_commessa_da_link"):  # aperto da Timbra su una commessa
    ss["_commessa_da_link"] = st.query_params.get("commessa")
    _c = trova_commessa(ss["_commessa_da_link"])
    if _c and not ss.testata.get("commessa"):
        ss.testata.update(commessa=_c["nome"], impianto=_c["cliente"])
ss.setdefault("ver_carrello", 0)     # cambia la key dell'editor quando aggiungo/tolgo righe
ss.setdefault("ver_ricerca", 0)


def reset_ordine():
    ss.carrello = {}
    ss.ordine_id = None
    ss.testata = {"commessa": "", "impianto": "", "richiedente": ss.testata.get("richiedente", ""),
                  "note": "", "stato": "Bozza"}
    for k in ("t_commessa", "t_impianto", "t_note", "t_stato"):
        ss.pop(k, None)
    ss.ver_carrello += 1


def carica_in_carrello(testata: dict, righe: list[dict], ordine_id: int | None):
    ss.carrello = {}
    for r in righe:
        db.aggiungi_al_carrello(ss.carrello, r, r["quantita"])
    ss.ordine_id = ordine_id
    ss.testata = {k: testata.get(k, "") for k in ("commessa", "impianto", "richiedente", "note", "stato")}
    if ordine_id is None:  # duplicato -> nuova bozza
        ss.testata["stato"] = "Bozza"
        ss.testata["commessa"] = ""
    for k in ("t_commessa", "t_impianto", "t_richiedente", "t_note", "t_stato"):
        ss.pop(k, None)
    ss.ver_carrello += 1


PAG_LISTA, PAG_CONFIG, PAG_ORDINE, PAG_STORICO, PAG_CATALOGO, PAG_ARCHIVIO = (
    "📄 Ordine da lista utenze", "🧩 Configuratore", "🛒 Carrello / ordine manuale", "📋 Storico ordini",
    "🗂️ Catalogo", "💾 Archivio e backup")
PAGINE = [PAG_LISTA, PAG_CONFIG, PAG_ORDINE, PAG_STORICO, PAG_CATALOGO, PAG_ARCHIVIO]


def apri_in_carrello(testata: dict, righe: list[dict], ordine_id: int | None):
    """Callback dei pulsanti Modifica/Duplica: carica e passa alla pagina ordine."""
    carica_in_carrello(testata, righe, ordine_id)
    ss.nav = PAG_ORDINE


# ------------------------------------------------------------------ sidebar
_PAG_DA_LINK = {"lista": PAG_LISTA, "configuratore": PAG_CONFIG, "ordine": PAG_ORDINE, "storico": PAG_STORICO}
if st.query_params.get("p") in _PAG_DA_LINK and not ss.get("_pag_da_link"):  # aperto da Timbra su una pagina
    ss["_pag_da_link"] = True
    ss.nav = _PAG_DA_LINK[st.query_params.get("p")]
if ss.get("nav") not in PAGINE:  # prima apertura o pagina di una versione precedente rimasta in memoria
    ss.nav = PAG_STORICO if MAG else PAGINE[0]  # il magazzino parte dallo storico (arrivi da segnare)
pagina = ss.nav
with st.sidebar:
    # Parte alta del menu laterale, come in Timbra e Collaudi: logo, utente, Esci, ritorno a Timbra.
    S.logo_header(container=st.sidebar)
    st.markdown("---")
    _u = st.session_state.get("utente") or {}
    if _u.get("name"):
        _ruolo = {"admin": "Amministratore", "responsabile": "Responsabile"}.get(_u.get("role"), "Operatore")
        _area = f" · {_u['area']}" if _u.get("area") and _u["area"] != "All" else ""
        st.markdown(f"**{_u['name']}**  \n{_ruolo}{_area}  \n"
                    + ("✏️ Può fare ordini" if not RO else "📦 Segna gli arrivi del materiale" if MAG
                       else "👁️ Sola lettura"))
    else:
        st.markdown("**Ordini materiale**  \n" + ("Archivio su Turso" if C.kind == "turso" else "Archivio locale"))
    if _u.get("username") or _secret("accesso", "password", "ORDINI_PASSWORD"):
        st.button("Esci", on_click=esci, key="esci_sb")
    if link_timbra():
        st.link_button("↩ Torna a Timbra", link_timbra(), use_container_width=True)
    for gruppo, voci in (("Ordini", [PAG_LISTA, PAG_CONFIG, PAG_ORDINE, PAG_STORICO]), ("Impostazioni", [PAG_CATALOGO, PAG_ARCHIVIO])):
        S.titolo_menu(st.sidebar, gruppo)
        for voce in voci:
            if S.voce_menu(st.sidebar, voce, voce, voce == pagina) and voce != pagina:
                ss.nav = voce
                st.rerun()
    st.markdown("---")
    n_art = len(ss.carrello)
    n_pz = sum(r["quantita"] for r in ss.carrello.values())
    st.metric("Nel carrello", f"{n_art} articoli", f"{n_pz} pezzi", delta_color="off")
    if ss.ordine_id:
        st.info(f"Stai modificando l'ordine **#{ss.ordine_id}**")


# ================================================================== NUOVO ORDINE
def pagina_ordine():
    titolo = f"Modifica ordine #{ss.ordine_id}" if ss.ordine_id else "Carrello / ordine manuale"
    st.title(titolo)

    # --- testata
    with st.container(border=True):
        c1, c2, c3, c4 = st.columns([1.2, 1.6, 1.2, 1])
        with c1:
            com, cli = scegli_commessa("Commessa *", ss.testata["commessa"], ss.testata["impianto"], "t_commessa")
        if com != ss.testata["commessa"] and cli:  # commessa scelta da Timbra: il cliente viene da lì
            ss.pop("t_impianto", None)
            ss.testata["impianto"] = cli
        ss.testata["commessa"] = com
        ss.testata["impianto"] = c2.text_input("Impianto / cliente", ss.testata["impianto"], key="t_impianto",
                                               placeholder="es. Forno + spirale raffreddamento")
        ss.testata["richiedente"] = c3.text_input("Richiedente", ss.testata["richiedente"], key="t_richiedente")
        if ss.testata["stato"] in db.STATI_ARRIVO:  # dopo l'invio lo stato lo aggiornano gli arrivi del magazzino
            c4.selectbox("Stato", [ss.testata["stato"]], disabled=True, key="t_stato_arrivo",
                         help="Lo aggiorna il magazzino segnando gli arrivi riga per riga")
        else:
            stato_idx = db.STATI_ORDINE.index(ss.testata["stato"]) if ss.testata["stato"] in db.STATI_ORDINE else 0
            ss.testata["stato"] = c4.selectbox("Stato", db.STATI_ORDINE, index=stato_idx, key="t_stato",
                                               help="Dopo «Inviato» lo stato lo aggiorna il magazzino all'arrivo "
                                                    "del materiale")
        ss.testata["note"] = st.text_input("Note", ss.testata["note"], key="t_note")

    sx, dx = st.columns([1.15, 1], gap="large")

    # --- scelta articoli
    with sx:
        st.subheader("1 · Scegli gli articoli")
        cat = db.catalogo(C)
        if cat.empty:
            st.warning("Il catalogo è vuoto: caricalo dalla sezione **Catalogo**.")
            return

        per_azienda = ss.testata["commessa"] == db.AZIENDA
        if not st.toggle("Mostra anche gli articoli " + ("per le commesse" if per_azienda else "per l'azienda"),
                         key="carr_tutti", help="Di norma vedi solo gli articoli adatti a questo ordine"):
            cat = cat[cat["destinazione"] != ("Commesse" if per_azienda else "Azienda")]
        _, gruppo, comp = _scegli_gruppo_componente(cat, "carr")
        cat = cat[cat["gruppo"] == gruppo]
        if comp != "Tutti":
            cat = cat[cat["componente"] == comp]
        sez, categoria = gruppo, comp  # per la chiave della tabella qui sotto
        f3, f4 = st.columns(2)
        famiglie = ["Tutte"] + sorted(cat["famiglia"].unique())
        famiglia = f3.selectbox("Famiglia", famiglie)
        if famiglia != "Tutte":
            cat = cat[cat["famiglia"] == famiglia]
        testo = f4.text_input("🔎 Cerca modello o codice", placeholder="es. G120C, DI16, 6ES7 131")

        # filtro per taglia: mostra solo il componente giusto per kW / pollici / canali...
        unita = [u for u in cat["taglia_unita"].unique() if u]
        if unita:
            NOMI_U = {"kW": "Potenza motore (kW)", '"': "Pollici schermo", "canali": "Numero di canali",
                      "porte": "Numero di porte", "MB": "Memoria (MB)", "m": "Lunghezza (m)"}
            t1, t2 = st.columns([1.3, 1])
            u_sel = t1.selectbox("📏 Scegli per taglia", ["—"] + unita,
                                 format_func=lambda u: "— nessun filtro —" if u == "—" else NOMI_U.get(u, u),
                                 help="Scrivi la taglia che ti serve (es. la potenza del motore dalla lista "
                                      "utenze): per ogni famiglia resta solo il componente giusto.")
            if u_sel != "—":
                valore = t2.number_input(NOMI_U.get(u_sel, u_sel), min_value=0.0, value=0.0, step=0.05,
                                         format="%g")
                cat = cat[cat["taglia_unita"] == u_sel]
                if valore > 0:
                    scelti_idx = []
                    for _, grp in cat.groupby("famiglia"):
                        a = taglie.scegli_per_taglia(grp.to_dict("records"), valore)
                        if a:
                            scelti_idx.append(a["id"])
                    cat = cat[cat["id"].isin(scelti_idx)]
        for parola in testo.lower().split():
            p = parola.replace(" ", "")
            cat = cat[
                cat["modello"].str.lower().str.contains(parola, regex=False)
                | cat["codice"].str.lower().str.replace(" ", "", regex=False).str.contains(p, regex=False)
                | cat["famiglia"].str.lower().str.contains(parola, regex=False)
            ]

        st.caption(f"{len(cat)} articoli trovati · scrivi la quantità nella colonna **Qtà** e premi *Aggiungi*")
        vista = cat[["modello", "taglia", "codice", "componente", "famiglia", "gruppo", "id"]].copy()
        vista.insert(0, "Qtà", 0)
        modificata = st.data_editor(
            vista.reset_index(drop=True),
            key=f"ricerca_{ss.ver_ricerca}_{sez}_{categoria}_{famiglia}_{testo}_{len(cat)}",
            hide_index=True,
            use_container_width=True,
            height=420,
            disabled=["modello", "taglia", "codice", "componente", "famiglia", "gruppo"],
            column_config={
                "Qtà": st.column_config.NumberColumn("Qtà", min_value=0, max_value=9999, step=1, width="small"),
                "modello": st.column_config.TextColumn("Modello", width="large"),
                "taglia": st.column_config.TextColumn("Taglia", width="small"),
                "codice": st.column_config.TextColumn("Codice", width="medium"),
                "famiglia": st.column_config.TextColumn("Famiglia"),
                "componente": st.column_config.TextColumn("Componente"),
                "gruppo": st.column_config.TextColumn("Gruppo", width="small"),
                "id": None,
            },
        )
        scelti = modificata[modificata["Qtà"].fillna(0) > 0]
        if st.button(f"➕ Aggiungi al carrello ({len(scelti)})", type="primary", disabled=scelti.empty,
                     use_container_width=True):
            per_id = cat.set_index("id").to_dict("index")
            for r in scelti.to_dict("records"):
                art = dict(per_id.get(r["id"], r), codice=r["codice"])
                db.aggiungi_al_carrello(ss.carrello, art, int(r["Qtà"]))
            ss.ver_ricerca += 1
            ss.ver_carrello += 1
            st.toast(f"Aggiunti {len(scelti)} articoli", icon="✅")
            st.rerun()

        with st.expander("✍️ Articolo fuori catalogo"):
            m1, m2, m3 = st.columns([2, 1.3, 0.7])
            mod = m1.text_input("Descrizione / modello", key="man_mod")
            cod = m2.text_input("Codice", key="man_cod")
            q = m3.number_input("Qtà", 1, 9999, 1, key="man_q")
            if st.button("Aggiungi", disabled=not (mod and cod)):
                db.aggiungi_al_carrello(ss.carrello, {"sezione": "Fuori catalogo", "categoria": "Fuori catalogo",
                                                      "famiglia": "", "modello": mod, "codice": cod}, q)
                ss.ver_carrello += 1
                st.rerun()

        with st.expander("📥 Importa dal foglio 'Ordini' di una matrice Excel"):
            up = st.file_uploader("Matrice .xlsm / .xlsx", type=["xlsm", "xlsx"], key="up_ordini")
            if up is not None:
                righe = db.leggi_ordini_da_matrice(up)
                if not righe:
                    st.warning("Nel file non ho trovato righe nel foglio 'Ordini'.")
                else:
                    st.dataframe(pd.DataFrame(righe)[["modello", "codice", "quantita"]], hide_index=True,
                                 use_container_width=True)
                    if st.button(f"Aggiungi {len(righe)} righe al carrello"):
                        sez_per_codice = dict(zip(db.catalogo(C)["codice"], db.catalogo(C)["sezione"]))
                        for r in righe:
                            r["sezione"] = sez_per_codice.get(r["codice"], "")
                            db.aggiungi_al_carrello(ss.carrello, r, r["quantita"])
                        ss.ver_carrello += 1
                        st.rerun()

    # --- carrello
    with dx:
        st.subheader("2 · Controlla il carrello")
        if not ss.carrello:
            st.info("Il carrello è vuoto. Scegli gli articoli a sinistra.")
        else:
            df = pd.DataFrame(list(ss.carrello.values()))
            ed = st.data_editor(
                df[["modello", "codice", "quantita", "note", "categoria"]],
                key=f"carrello_{ss.ver_carrello}",
                hide_index=True,
                use_container_width=True,
                height=min(80 + 35 * len(df), 520),
                disabled=["modello", "codice", "categoria"],
                column_config={
                    "modello": st.column_config.TextColumn("Modello", width="large"),
                    "codice": st.column_config.TextColumn("Codice"),
                    "quantita": st.column_config.NumberColumn("Qtà", min_value=0, max_value=9999, step=1,
                                                              width="small", help="Metti 0 per togliere la riga"),
                    "note": st.column_config.TextColumn("Note riga"),
                    "categoria": st.column_config.TextColumn("Categoria"),
                },
            )
            # riporta nel carrello le modifiche fatte nella tabella
            for r in ed.to_dict("records"):
                if r["codice"] in ss.carrello:
                    q = r["quantita"]
                    ss.carrello[r["codice"]]["quantita"] = int(q) if pd.notna(q) else 0
                    ss.carrello[r["codice"]]["note"] = r["note"] if isinstance(r["note"], str) else ""

            zero = [k for k, v in ss.carrello.items() if v["quantita"] <= 0]
            b1, b2 = st.columns(2)
            if zero and b1.button(f"🗑️ Togli righe a 0 ({len(zero)})", use_container_width=True):
                for k in zero:
                    ss.carrello.pop(k)
                ss.ver_carrello += 1
                st.rerun()
            if b2.button("Svuota tutto", use_container_width=True):
                reset_ordine()
                st.rerun()

            righe = [r for r in ss.carrello.values() if r["quantita"] > 0]
            m1, m2 = st.columns(2)
            m1.metric("Articoli", len(righe))
            m2.metric("Pezzi totali", sum(r["quantita"] for r in righe))

            st.subheader("3 · Salva o scarica")
            manca_commessa = not ss.testata["commessa"].strip()
            if manca_commessa:
                st.caption("⚠️ Scegli la commessa (o «Azienda» per il materiale dell'azienda) per poter salvare.")
            s1, s2 = st.columns(2)
            if s1.button("💾 Salva ordine", type="primary", disabled=RO or manca_commessa or not righe,
                         use_container_width=True):
                ss.ordine_id = db.salva_ordine(C, ss.testata, righe, ss.ordine_id)
                st.toast(f"Ordine #{ss.ordine_id} salvato", icon="💾")
                st.rerun()
            nome = f"Ordine_{ss.testata['commessa'] or 'senza_commessa'}.xlsx".replace(" ", "_")
            s2.download_button("⬇️ Scarica Excel", db.ordine_excel(ss.testata, righe, db.catalogo(C, solo_attivi=False)),
                               file_name=nome,
                               mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                               disabled=not righe, use_container_width=True)
            if ss.ordine_id and st.button("➕ Chiudi e inizia un nuovo ordine", use_container_width=True):
                reset_ordine()
                st.rerun()


# ================================================================== DA LISTA UTENZE
COLONNE_SEZ = {
    "inverter": ["codice", "descrizione", "potenza", "n_coll", "cod_motore", "note"],
    "brushless": ["codice", "descrizione", "potenza", "n_coll", "cod_azionamento", "cod_motore", "cavo", "note"],
    "comandi": ["codice", "descrizione", "potenza", "n_coll", "note"],
    "ingressi": ["codice", "descrizione", "tipologia", "n_coll", "note"],
    "uscite": ["codice", "descrizione", "tipologia", "n_coll", "note"],
    "emergenze": ["codice", "descrizione", "n_coll", "note"],
}
SPIEGA_SEZ = {
    "inverter": "Motori che girano a velocità regolabile: per ognuno serve un **inverter** della potenza giusta.",
    "brushless": "Motori di precisione (es. la spirale): per ognuno serve un **azionamento** dedicato. "
                 "«Quanti» = numero di assi.",
    "comandi": "Motori accesi/spenti direttamente (pompe, ventole): non servono inverter.",
    "ingressi": "Segnali che arrivano al PLC (sensori, finecorsa, pressostati). «Quanti» = numero di fili/segnali.",
    "uscite": "Comandi che il PLC manda fuori (elettrovalvole, segnali verso altre macchine).",
    "emergenze": "Pulsanti e funi di emergenza: gestiti dal sistema di sicurezza.",
}
ETICHETTE_COL = {
    "ordina": st.column_config.CheckboxColumn("Ordina", help="Togli la spunta per non ordinare questa utenza",
                                              width="small"),
    "codice": st.column_config.TextColumn("Sigla", width="small"),
    "descrizione": st.column_config.TextColumn("Cosa è", width="large"),
    "potenza": st.column_config.TextColumn("Potenza", width="small"),
    "n_coll": st.column_config.TextColumn("Quanti", width="small"),
    "cod_azionamento": st.column_config.TextColumn("Cod. azionamento"),
    "cod_motore": st.column_config.TextColumn("Cod. motore"),
    "cavo": st.column_config.TextColumn("Cavi", width="large",
                                        help="Codici e lunghezza dei cavi, come nella lista utenze: «Potenza: 6FX… (30m) "
                                             "Encoder: 6FX… (30m)». Basta anche solo la lunghezza, es. «30 m»: i cavi "
                                             "si scelgono per lunghezza e per tipo di azionamento."),
    "tipologia": st.column_config.TextColumn("Tipo"),
    "note": st.column_config.TextColumn("Note"),
}


def _sel_articolo(col, label, df, default, key, nessuno=False, help=None):
    opzioni = df["codice"].tolist()
    nomi = dict(zip(df["codice"], df["modello"] + "  ·  " + df["codice"]))
    if nessuno:
        opzioni = [""] + opzioni
        nomi[""] = "— nessuno —"
    norm = {distinta.norm_codice(o): o for o in opzioni}
    default = norm.get(distinta.norm_codice(default), opzioni[0] if opzioni else "")
    if not opzioni:
        col.caption(f"{label}: nessun articolo a catalogo")
        return ""
    return col.selectbox(label, opzioni, index=opzioni.index(default), format_func=lambda c: nomi.get(c, c),
                         key=key, help=help)


def _sel_famiglia(col, label, famiglie, default, key, help=None):
    if not [f for f in famiglie if f]:
        col.caption(f"{label}: nessuna famiglia a catalogo")
        return default
    idx = famiglie.index(default) if default in famiglie else 0
    return col.selectbox(label, famiglie, index=idx, key=key, help=help,
                         format_func=lambda f: f or "— nessuno —")


def scelte_tecniche(cat: pd.DataFrame) -> dict:
    """Le regole con cui l'app sceglie i componenti. Di default quelle salvate."""
    salvate = db.leggi_impostazioni(C, distinta.DEFAULT)
    s = dict(salvate)
    kw = cat[cat["taglia_unita"] == "kW"]
    can = cat[cat["taglia_unita"] == "canali"]
    fam = lambda df: sorted(df["famiglia"].unique())  # noqa: E731

    st.markdown("**Inverter e azionamenti**")
    st.caption("Di quali pezzi sono fatti (driver, filtro, motore, memoria SD, BOP…) e come si scelgono si decide in "
               "**🧩 Configuratore → Regole delle composizioni**: valgono anche per l'ordine dalla lista utenze.")

    st.markdown("**Schede ingressi/uscite**")
    c1, c2, c3 = st.columns(3)
    m = can["modello"]
    s["di_codice"] = _sel_articolo(c1, "Scheda ingressi digitali", can[m.str.contains(r"\bDI", regex=True)],
                                   s["di_codice"], "imp_di")
    s["dq_codice"] = _sel_articolo(c2, "Scheda uscite digitali", can[m.str.contains(r"\bD[QO]", regex=True)],
                                   s["dq_codice"], "imp_dq")
    s["riserva_perc"] = c3.slider("Riserva extra canali (%)", 0, 50, int(s["riserva_perc"]), 5, key="imp_ris",
                                  help="In aggiunta ai canali liberi qui sotto. Gli 'Spare' della lista sono già "
                                       "contati.")
    c1, c2, c3 = st.columns(3)
    ai = can[m.str.contains(r"\bAI", regex=True)]
    s["ai_codice"] = _sel_articolo(c1, "Scheda ingressi analogici", ai[~ai["modello"].str.contains("RTD|TC")],
                                   s["ai_codice"], "imp_ai")
    s["rtd_codice"] = _sel_articolo(c2, "Scheda temperature (PT100/TC)", ai[ai["modello"].str.contains("RTD|TC")],
                                    s["rtd_codice"], "imp_rtd")
    s["aq_codice"] = _sel_articolo(c3, "Scheda uscite analogiche", can[m.str.contains(r"\bA[QO]", regex=True)],
                                   s["aq_codice"], "imp_aq")
    st.caption("Canali come nelle liste I/O Vimek: prima i segnali standard, i gruppi di 2 o più segnali partono "
               "da un byte nuovo, le emergenze da una scheda nuova, le righe «Spare» restano canali liberi.")
    cols = st.columns(5)
    lm = dict(s["liberi_min"])
    for col, t in zip(cols, distinta.TIPI_CANALE):
        lm[t] = col.number_input(f"Liberi in fondo {t}", 0, 64, int(lm.get(t, 0)), key=f"imp_libmin_{t}",
                                 help=f"Canali liberi minimi sulle schede {distinta.NOMI_CANALE[t]}")
    s["liberi_min"] = lm
    c1, c2, c3 = st.columns(3)
    s["comandi_uscite"] = c1.number_input("Uscite per motore a comando diretto", 0, 4, int(s["comandi_uscite"]),
                                          key="imp_com_out", help="Comando del teleruttore")
    s["comandi_ingressi"] = c2.number_input("Ingressi per motore a comando diretto", 0, 4,
                                            int(s["comandi_ingressi"]), key="imp_com_in",
                                            help="Feedback termica/teleruttore")
    s["emergenze_ingressi"] = c3.checkbox("Le emergenze occupano ingressi del PLC", bool(s["emergenze_ingressi"]),
                                          key="imp_em_in")
    c1, c2 = st.columns(2)
    bu = cat[cat["famiglia"].str.contains("Base Unit", case=False)]
    s["bu_bianca_codice"] = _sel_articolo(c1, "Base unit chiara (prima scheda di ogni gruppo)", bu,
                                          s["bu_bianca_codice"], "imp_bu1", nessuno=True,
                                          help="Solo ET200SP. Metti «nessuno» con altre schede.")
    s["bu_nera_codice"] = _sel_articolo(c2, "Base unit scura (le altre schede)", bu, s["bu_nera_codice"],
                                        "imp_bu2", nessuno=True)

    st.markdown("**PLC, pannello e rete**")
    c1, c2 = st.columns(2)
    cpu = cat[(cat["categoria"] == "Siemens CPU") & cat["modello"].str.startswith("Siemens CPU")]
    s["cpu_codice"] = _sel_articolo(c1, "PLC", cpu, s["cpu_codice"], "imp_cpu", nessuno=True)
    extra = cat[cat["categoria"].isin(["Plc accessori"]) | cat["famiglia"].str.contains("ET200SP Accessori")]
    extra = extra.drop_duplicates("codice")
    nomi_extra = dict(zip(extra["codice"], extra["modello"]))
    ex_def = [c for c, _ in s["cpu_extra"] if c in nomi_extra]
    ex = c2.multiselect("Accessori del PLC (1 pezzo ciascuno)", list(nomi_extra), ex_def,
                        format_func=lambda c: nomi_extra.get(c, c), key="imp_cpu_extra")
    s["cpu_extra"] = [[c, 1] for c in ex]
    c1, c2, c3 = st.columns(3)
    hmi = cat[(cat["categoria"] == "Siemens Hmi") & (cat["taglia_unita"] == '"')]
    s["hmi_famiglia"] = _sel_famiglia(c1, "Tipo di pannello operatore", fam(hmi), s["hmi_famiglia"], "imp_hmi",
                                      help="I pollici si leggono dalla lista utenze (pagina Varie)")
    sd = cat[cat["famiglia"].str.contains("Hmi scheda SD", case=False)]
    s["hmi_sd_codice"] = _sel_articolo(c2, "Scheda SD pannello", sd, s["hmi_sd_codice"], "imp_hmi_sd",
                                       nessuno=True)
    sw = cat[(cat["categoria"] == "Switch profinet") & (cat["taglia_unita"] == "porte")]
    s["switch_famiglia"] = _sel_famiglia(c3, "Tipo di switch", [""] + fam(sw), s["switch_famiglia"], "imp_sw_fam",
                                         help="Il numero di porte (5, 8, 16…) si sceglie in automatico")
    c1, c2, _ = st.columns(3)
    s["switch_in_linea"] = c1.checkbox("Inverter e brushless collegati in linea (1 porta per catena)",
                                       bool(s["switch_in_linea"]), key="imp_sw_linea",
                                       help="Togli la spunta se ogni inverter va collegato direttamente allo switch")
    s["switch_porte_riserva"] = c2.number_input("Porte switch di riserva", 0, 8, int(s["switch_porte_riserva"]),
                                                key="imp_sw_ris")

    st.markdown("**Driver e documenti**")
    c1, c2 = st.columns(2)
    s["ip_base"] = c1.text_input("Indirizzo IP di partenza", s["ip_base"], key="imp_ip",
                                 help="Il primo inverter prende .11, i brushless partono dalla decina successiva")
    s["driver_safety"] = c2.text_input("Safety dei driver", s["driver_safety"], key="imp_dr_safety")

    st.markdown("**Segnali standard della macchina** (non sono nella lista utenze)")
    st.caption("Fusibili, sicurezze, colonna luminosa… che ogni macchina ha sempre. «Chiave» = parole che "
               "abbinano un'utenza della lista a quel segnale (es. «oil pump|pompa olio»).")
    std = {}
    tabs_std = st.tabs(list(s["standard_io"]))
    colonne_std = ["tipo", "nome", "tipologica", "fusibile", "safety", "chiave"]
    for tab, (nome, righe_std) in zip(tabs_std, s["standard_io"].items()):
        with tab:
            df_std = pd.DataFrame(righe_std, columns=colonne_std).fillna("")
            ed_std = st.data_editor(
                df_std, key=f"imp_std_{nome}", num_rows="dynamic", hide_index=True, use_container_width=True,
                column_config={
                    "tipo": st.column_config.SelectboxColumn("Tipo", options=distinta.TIPI_CANALE, required=True,
                                                             width="small"),
                    "nome": st.column_config.TextColumn("Nome", width="large"),
                    "tipologica": st.column_config.TextColumn("Tipologica"),
                    "fusibile": st.column_config.TextColumn("Fusibile"),
                    "safety": st.column_config.TextColumn("Safety", width="small"),
                    "chiave": st.column_config.TextColumn("Chiave"),
                })
            std[nome] = [{k: (r.get(k) or "") for k in colonne_std}
                         for r in ed_std.to_dict("records") if r.get("tipo") and r.get("nome")]
    s["standard_io"] = std

    b1, b2, _ = st.columns([1, 1, 2])
    if b1.button("💾 Usa sempre queste scelte", help="Le salva come predefinite per tutti i prossimi ordini"):
        db.salva_impostazioni(C, s)
        st.toast("Scelte salvate come predefinite", icon="💾")
    if b2.button("↩️ Ripristina scelte iniziali"):
        db.salva_impostazioni(C, distinta.DEFAULT)
        for k in [k for k in ss if str(k).startswith("imp_")]:
            ss.pop(k)
        st.rerun()
    return s


def _testata_lista() -> dict:
    commessa = (ss.get("lu_commessa") or "").strip() or Path(ss.lu_file).stem
    return {"commessa": commessa, "impianto": ss.get("lu_impianto", ""), "richiedente": "",
            "note": f"Creato in automatico dalla lista utenze {ss.lu_file}", "stato": "Bozza"}


def _righe_ordine(righe_distinta: list[dict]) -> list[dict]:
    return [{**r, "quantita": int(r["quantita"]), "note": r.get("perche", "")}
            for r in righe_distinta if int(r.get("quantita") or 0) > 0]


def apri_ordine_lista_nel_carrello():
    testata, righe = db.leggi_ordine(C, ss.lu_ordine_id)
    carica_in_carrello(testata, righe, ss.lu_ordine_id)
    ss.nav = PAG_ORDINE


def pagina_lista():
    st.title("Ordine da lista utenze")
    st.markdown("Carica la **lista utenze** della commessa: **l'ordine si crea e si salva da solo**, "
                "con i componenti della taglia giusta. Poi scarichi l'Excel.")

    up = st.file_uploader("Lista utenze (PDF oppure il file Excel originale)",
                          type=["pdf", "xlsx", "xlsm", "xls"], key="up_lista")
    if up is not None and ss.get("lu_id") != f"{up.name}-{up.size}":
        nome = up.name.lower()
        if nome.endswith(".xls"):
            st.error("Questo è un file Excel vecchio formato (.xls). Aprilo in Excel e fai *Salva con nome* → "
                     "*Cartella di lavoro di Excel (.xlsx)*, poi caricalo di nuovo. Oppure carica il PDF.")
            return
        try:
            lu = LU.leggi(up, up.name)
        except ModuleNotFoundError as e:
            st.error(f"Manca un pacchetto Python ({e.name}). Chiudi la finestra nera dell'app e riavviala con "
                     "**avvia_ordini.bat**: lo installa da solo. Oppure dal prompt: "
                     "`python -m pip install -r requirements.txt`")
            return
        except Exception as e:  # file non leggibile
            st.error(f"Non riesco a leggere il file «{up.name}».")
            st.exception(e)
            return
        if lu.vuota():
            st.error("Nel file non ho trovato utenze (sigle tipo A001, B001, D001… nella colonna CODICE). "
                     "È la lista utenze giusta? Se sì, mandami il file: adatto la lettura.")
            return
        ss.lu, ss.lu_id, ss.lu_file = lu, f"{up.name}-{up.size}", up.name
        ss.lu_commessa, ss.lu_impianto = lu.commessa, lu.cliente
        _ct = trova_commessa(lu.commessa) or trova_commessa(up.name) or trova_commessa(ss.get("_commessa_da_link"))
        if _ct:  # la stessa commessa di Timbra: nome e cliente come in Timbra
            ss.lu_commessa, ss.lu_impianto = _ct["nome"], _ct["cliente"] or lu.cliente
        ss.lu_ordine_id = None
        ss.lu_salvato = None
        ss.lu_df = {}
        for k, righe in lu.utenze.items():
            df = pd.DataFrame(righe, columns=COLONNE_SEZ[k]).fillna("")
            motore = k in ("inverter", "brushless", "comandi")
            df.insert(0, "ordina", [not (motore and LU.da_non_ordinare(u)) for u in righe])
            ss.lu_df[k] = df
    if "lu" not in ss:
        st.info("👆 Trascina qui il file: non devi fare altro. Va bene il PDF della lista utenze così com'è.")
        return
    lu = ss.lu

    esito = st.container()  # in alto: l'ordine pronto. Lo riempio dopo aver calcolato.
    st.divider()

    # ------------------------------------------------- controlli facoltativi (di default chiusi)
    with st.expander("🔍 Vuoi controllare o cambiare qualcosa? Non è necessario"):
        st.caption("Ogni modifica fatta qui aggiorna subito l'ordine salvato.")
        c1, c2, c3 = st.columns([1, 1.5, 1])
        with c1:
            ss.lu_commessa, _cli = scegli_commessa("Commessa", ss.lu_commessa, ss.lu_impianto, f"lu_comm_{ss.lu_id}")
        if _cli and _cli != ss.lu_impianto and not ss.get(f"lu_imp_{ss.lu_id}"):
            ss.lu_impianto = _cli
        ss.lu_impianto = c2.text_input("Cliente / impianto", ss.lu_impianto, key=f"lu_imp_{ss.lu_id}")
        c3.text_input("Data lista utenze", lu.data, disabled=True, key=f"lu_data_{ss.lu_id}")

        st.markdown("**Utenze lette dalla lista**")
        st.caption("Togli la spunta **Ordina** sulle righe da non comprare. Le utenze «Predisposto / Solo spazio» "
                   "e i motori «Spare» sono già senza spunta.")
        sezioni = [k for k in LU.SEZIONI if not ss.lu_df[k].empty]
        tabs = st.tabs([f"{LU.NOMI_SEZIONI[k]} ({len(ss.lu_df[k])})" for k in sezioni] + ["Varie"])
        utenze = {}
        for tab, k in zip(tabs, sezioni):
            with tab:
                st.caption(SPIEGA_SEZ[k])
                ed = st.data_editor(ss.lu_df[k], key=f"lu_{k}_{ss.lu_id}", hide_index=True,
                                    use_container_width=True, disabled=["codice"],
                                    column_config={c: ETICHETTE_COL[c] for c in ss.lu_df[k].columns})
                utenze[k] = ed.to_dict("records")
        with tabs[-1]:
            if lu.varie:
                st.dataframe(pd.DataFrame(list(lu.varie.items()), columns=["Voce", "Valore"]), hide_index=True,
                             use_container_width=True)
            for n in lu.note:
                st.info(n)

        if ss.get("lu_macchine_id") != ss.lu_id:
            ss.lu_macchine_def, ss.lu_macchine_id = distinta.indovina_macchine(utenze), ss.lu_id
        nomi_std = list(db.leggi_impostazioni(C, distinta.DEFAULT)["standard_io"])
        ss.lu_macchine = st.multiselect(
            "Macchina del quadro (aggiunge i segnali standard: sicurezze, fusibili, colonna luminosa…)",
            nomi_std, [x for x in ss.lu_macchine_def if x in nomi_std], key=f"lu_mac_{ss.lu_id}")

        cat = db.catalogo(C)
        if st.toggle("⚙️ Mostra le scelte tecniche (regole usate per tutti gli ordini)", key="lu_mostra_scelte"):
            s = scelte_tecniche(cat)
        else:
            s = db.leggi_impostazioni(C, distinta.DEFAULT)
        righe, avvisi, info = distinta.calcola(utenze, lu.varie, cat.to_dict("records"), s,
                                               ss.get("lu_macchine", []))

        if info["piano"]:
            st.markdown("**Come ho riempito le schede ingressi/uscite**")
            st.caption("Prima i segnali standard della macchina, poi le utenze nell'ordine della lista. "
                       "«libero» = canale lasciato vuoto di proposito.")
            for tipo, piano in info["piano"].items():
                c = info["canali"][tipo]
                st.caption(f"{distinta.NOMI_CANALE[tipo].capitalize()}: {c['usati']} usati, {c['liberi']} liberi, "
                           f"{c['schede']} schede da {c['per_scheda']}")
                st.dataframe(pd.DataFrame({"Scheda": [f"{tipo} {i}" for i in range(1, len(piano) + 1)],
                                           "Contenuto": piano}), hide_index=True, use_container_width=True)

        if righe:
            st.markdown("**Quantità** (puoi correggerle, 0 = non ordinare)")
            df = pd.DataFrame(righe)[["gruppo", "modello", "taglia", "codice", "quantita", "perche",
                                      "sezione", "categoria", "famiglia"]]
            ed = st.data_editor(
                df, key=f"lu_dist_{ss.lu_id}_{hash(str(righe))}", hide_index=True, use_container_width=True,
                disabled=["gruppo", "modello", "taglia", "codice", "perche"],
                column_order=["gruppo", "modello", "taglia", "codice", "quantita", "perche"],
                column_config={
                    "gruppo": st.column_config.TextColumn("Gruppo", width="small"),
                    "modello": st.column_config.TextColumn("Componente", width="large"),
                    "taglia": st.column_config.TextColumn("Taglia", width="small"),
                    "codice": st.column_config.TextColumn("Codice"),
                    "quantita": st.column_config.NumberColumn("Qtà", min_value=0, step=1, width="small"),
                    "perche": st.column_config.TextColumn("Perché", width="large"),
                },
            )
            righe = [{**r, "quantita": int(r["quantita"] or 0)} for r in ed.to_dict("records")]

    # ------------------------------------------------- salvataggio automatico
    testata = _testata_lista()
    righe_ord = _righe_ordine(righe)
    firma = str((testata, [(r["codice"], r["quantita"]) for r in righe_ord]))
    if righe_ord and not RO and ss.get("lu_salvato") != firma:
        if ss.get("lu_ordine_id") is None:  # stessa lista già caricata in passato? aggiorno quell'ordine
            ss.lu_ordine_id = db.trova_ordine(C, testata["commessa"], testata["note"])
        if ss.lu_ordine_id:  # se l'ordine era già stato inviato, non lo riporto in bozza
            testata["stato"] = db.leggi_ordine(C, ss.lu_ordine_id)[0]["stato"]
        ss.lu_ordine_id = db.salva_ordine(C, testata, righe_ord, ss.lu_ordine_id)
        ss.lu_salvato = firma
    if righe_ord and not RO and ss.get("lu_ordine_id"):  # dati tecnici per la scheda di collaudo (app Collaudi)
        orig = {k: {u.get("codice"): u for u in v} for k, v in lu.utenze.items()}  # campi non mostrati nell'editor
        completi = {k: [{**orig.get(k, {}).get(u.get("codice"), {}), **u} for u in v] for k, v in utenze.items()}
        dati = dati_tecnici.prepara(testata, righe_ord, info, completi, ss.get("lu_macchine", []),
                                    db.leggi_impostazioni(C, distinta.DEFAULT), ss.get("lu_file", ""))
        firma_dt = (ss.lu_ordine_id, json.dumps({k: v for k, v in dati.items() if k != "creato_il"},
                                                sort_keys=True, default=str))
        if ss.get("lu_dt_salvati") != firma_dt:
            try:
                db.salva_dati_tecnici(C, ss.lu_ordine_id, dati)
                ss.lu_dt_salvati = firma_dt
            except DBError as e:
                st.warning(f"Ordine salvato, ma non i dati per la scheda di collaudo: {e}")

    # ------------------------------------------------- esito in alto
    with esito:
        if not righe_ord:
            st.warning("Non ho trovato niente da ordinare in questa lista utenze.")
            return
        pezzi = sum(r["quantita"] for r in righe_ord)
        n_sch_t = sum(len(v["schede"]) for v in info.get("io", {}).values())
        targa([("Commessa", testata["commessa"]), ("Cliente", testata["impianto"]),
                 ("Macchina", ", ".join(ss.get("lu_macchine", [])) or "—"),
                 ("Driver", len(info.get("driver", []))), ("Schede I/O", n_sch_t),
                 ("Ordine", (f"#{ss.lu_ordine_id} · " if ss.get("lu_ordine_id") else "")
                  + f"{len(righe_ord)} articoli, {pezzi} pezzi")])
        if RO:
            st.info("👁️ Hai accesso in sola lettura: vedi e scarichi il materiale e i documenti, ma l'ordine non "
                    "viene salvato. Gli ordini li fanno le aree " + ", ".join(AREE_SCRITTURA) + ".")
        else:
            st.success(f"✅ **Ordine #{ss.lu_ordine_id} pronto e salvato** — commessa **{testata['commessa']}**"
                       f"{' · ' + testata['impianto'] if testata['impianto'] else ''} · "
                       f"{len(righe_ord)} articoli, {pezzi} pezzi")
            if ss.get("lu_dt_salvati") and ss.lu_dt_salvati[0] == ss.lu_ordine_id:
                c1, c2 = st.columns([3, 1])
                c1.caption("📋 Salvati anche i dati per la **scheda di collaudo** (I/O, driver, schede, PLC/HMI): "
                           "Collaudi la crea e la compila da sola entro un minuto.")
                if COLLAUDI_APP:
                    import urllib.parse
                    par = {"commessa": testata["commessa"]}
                    if CHIAVE and UTENTE.get("username"):
                        par["sso"] = A.firma_accesso(CHIAVE, UTENTE["username"])
                    c2.link_button("🧪 Apri in Collaudi",
                                   COLLAUDI_APP.rstrip("/") + "/?" + urllib.parse.urlencode(par),
                                   use_container_width=True)
        imp = db.leggi_impostazioni(C, distinta.DEFAULT)
        relatore = st.text_input("Relatore (compare nei documenti)", imp.get("relatore", "") or UTENTE.get("name", ""),
                                 key="lu_relatore",
                                 placeholder="es. Mario Rossi")
        if relatore != imp.get("relatore", "") and not RO:  # lo ricordo per le prossime commesse
            db.salva_impostazioni(C, {"relatore": relatore})
        macchine = ss.get("lu_macchine", [])
        xlsx = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

        def doc(fogli):
            return documenti.crea_documenti(testata, righe_ord, info, relatore, macchine, fogli)

        n_dr = len(info.get("driver", []))
        n_sch = sum(len(v["schede"]) for v in info.get("io", {}).values())
        st.markdown("**Scarica**")
        d1, d2, d3, d4 = st.columns(4)
        d1.download_button("📑 Tutti i documenti", doc(documenti.TUTTI), documenti.nome_file(testata),
                           mime=xlsx, type="primary", use_container_width=True,
                           help="Un Excel con i fogli Ordini, Hardware, Driver e Lista I/O")
        d2.download_button(f"🔌 Lista I/O ({n_sch} schede)", doc(("IO",)),
                           documenti.nome_file(testata, "Lista_IO"), mime=xlsx, use_container_width=True,
                           disabled=not n_sch)
        d3.download_button(f"⚙️ Driver ({n_dr})", doc(("Driver",)), documenti.nome_file(testata, "Driver"),
                           mime=xlsx, use_container_width=True, disabled=not n_dr)
        d4.download_button("📦 Ordine materiale", doc(("Ordini", "Hardware")),
                           documenti.nome_file(testata, "Ordini"), mime=xlsx, use_container_width=True)
        st.button("🛒 Aggiungi altro all'ordine a mano", on_click=apri_ordine_lista_nel_carrello, disabled=RO,
                  help="Apre l'ordine nel carrello per aggiungere articoli fuori dalla lista utenze")
        if not n_sch:
            st.warning("Non ho generato la lista I/O: nella lista utenze non ho trovato ingressi/uscite "
                       "(sezioni ANALOG/DIGITAL IN e OUT, EMERGENZE) e non è selezionata nessuna macchina "
                       "standard. Aprimi «Vuoi controllare…» qui sotto e scegli Spirale o Forno.")

        t_mat, t_io, t_dr = st.tabs([f"📦 Materiale ({len(righe_ord)})", f"🔌 Lista I/O ({n_sch} schede)",
                                     f"⚙️ Driver ({n_dr})"])
        with t_mat:
            st.dataframe(
                pd.DataFrame(righe_ord)[["gruppo", "modello", "taglia", "codice", "quantita"]],
                hide_index=True, use_container_width=True,
                column_config={"gruppo": "Gruppo", "modello": "Componente", "taglia": "Taglia",
                               "codice": "Codice", "quantita": st.column_config.NumberColumn("Qtà", width="small")})
        with t_io:
            tab_io = documenti.tabella_io(info)
            if tab_io:
                st.dataframe(pd.DataFrame(tab_io), hide_index=True, use_container_width=True, height=520)
            else:
                st.info("Nessun ingresso/uscita da assegnare.")
        with t_dr:
            if n_dr:
                st.dataframe(pd.DataFrame([{
                    "Nome driver": d["nome"], "Potenza": d.get("potenza", ""), "Indirizzo IP": d.get("ip", ""),
                    "Safety": d.get("safety", ""),
                    "Componente": (d["componente"] or {}).get("modello", "") if d.get("ordinato", True) else "",
                    "Accessori": ", ".join(a["modello"] for a in d.get("accessori", [])),
                } for d in info["driver"]]), hide_index=True, use_container_width=True)
            else:
                st.info("Nessun inverter o brushless nella lista utenze.")
        if avvisi:
            st.markdown("**Da ordinare a parte / da verificare**")
            for a in avvisi:
                st.warning(a, icon="⚠️")
        st.caption("I dati in rosso della lista utenze sono ancora da confermare: se cambiano, ricarica la lista.")


# ================================================================== STORICO
def pagina_storico():
    st.title("Storico ordini")
    if MAG:
        st.info("📦 **Magazzino**: apri un ordine inviato e segna, riga per riga, quanti pezzi sono arrivati e quando "
                "(con una nota, es. il DDT o cosa manca). Lo stato dell'ordine si aggiorna da solo. Gli ordini li fanno "
                "le aree " + ", ".join(AREE_SCRITTURA) + ".")
    elenco = db.elenco_ordini(C)
    if elenco.empty:
        st.info("Nessun ordine salvato.")
        return

    f1, f2, f3 = st.columns([2, 1, 0.9])
    per = f3.selectbox("Per", ["Tutti", "Commesse", "Azienda"], key="sto_per")
    if per != "Tutti":
        elenco = elenco[(elenco["commessa"] == db.AZIENDA) == (per == "Azienda")]
    cerca = f1.text_input("🔎 Cerca commessa / impianto", ss.get("_commessa_da_link", "") or "")
    stati = f2.multiselect("Stato", db.STATI, default=["Inviato", "Ricevuto parziale"] if MAG else None,
                           help="Al magazzino mostro di partenza gli ordini in attesa di arrivo")
    vis = elenco
    if cerca:
        m = cerca.lower()
        vis = vis[vis["commessa"].str.lower().str.contains(m, regex=False)
                  | vis["impianto"].fillna("").str.lower().str.contains(m, regex=False)]
    if stati:
        vis = vis[vis["stato"].isin(stati)]

    st.dataframe(
        vis, hide_index=True, use_container_width=True,
        column_config={"id": st.column_config.NumberColumn("#", width="small"),
                       "arrivato_il": "Arrivato tutto il", "creato_il": "Creato", "modificato_il": "Modificato",
                       "arrivati": st.column_config.NumberColumn("Pezzi arrivati")},
    )
    if vis.empty:
        return

    nomi = {int(r.id): f"#{r.id} · {r.commessa} · {r.impianto or ''} ({r.stato})" for r in vis.itertuples()}
    oid = st.selectbox("Apri ordine", list(nomi), format_func=lambda i: nomi.get(i, f"#{i}"), key="storico_ordine")
    testata, righe = db.leggi_ordine(C, oid)

    with st.container(border=True):
        st.markdown(
            f"### Ordine #{oid} – {html.escape(testata['commessa'])}\n"
            + "".join(f"<span class='tag'>{html.escape(str(v or '—'))}</span>"
                      for v in (testata["stato"], testata["impianto"], testata["richiedente"],
                                "creato " + testata["creato_il"])
                      + ((f"arrivato tutto il {testata['arrivato_il']}",) if testata.get("arrivato_il") else ())),
            unsafe_allow_html=True,
        )
        if testata["note"]:
            st.caption(testata["note"])
        in_arrivo = testata["stato"] in db.STATI_IN_ARRIVO
        if not (in_arrivo and PUO_ARRIVI):  # chi segna gli arrivi vede la tabella da compilare più sotto
            vista = pd.DataFrame(righe)
            colonne = ["categoria", "modello", "codice", "quantita", "note"] + (
                ["qta_arrivata", "arrivato_il", "nota_arrivo"] if in_arrivo else [])
            st.dataframe(vista[colonne], hide_index=True, use_container_width=True,
                         column_config={"quantita": "Ordinati", "qta_arrivata": "Arrivati",
                                        "arrivato_il": "Arrivato il", "nota_arrivo": "Nota arrivo"})

        a1, a2, a3, a4 = st.columns(4)
        a1.button("✏️ Modifica", use_container_width=True, on_click=apri_in_carrello, args=(testata, righe, oid),
                  disabled=RO)
        a2.button("📄 Duplica come nuovo", use_container_width=True, on_click=apri_in_carrello,
                  args=(testata, righe, None))
        a3.download_button("⬇️ Excel", db.ordine_excel(testata, righe, db.catalogo(C, solo_attivi=False)),
                           file_name=f"Ordine_{oid}_{testata['commessa']}.xlsx".replace(" ", "_"),
                           use_container_width=True)
        with a4.popover("🗑️ Elimina", use_container_width=True, disabled=RO):
            conferma = st.checkbox("Confermo l'eliminazione", key=f"conf_{oid}")
            if st.button("🗑️ Elimina ordine", disabled=not conferma, key=f"del_{oid}"):
                db.elimina_ordine(C, oid)
                if ss.ordine_id == oid:
                    reset_ordine()
                st.rerun()
        _stato_e_arrivo(oid, testata, righe)


def _stato_e_arrivo(oid: int, testata: dict, righe: list[dict]):
    """Chi fa gli ordini sceglie Bozza / Inviato / Annullato. Dopo l'invio il magazzino segna gli arrivi riga per
    riga e lo stato (Inviato → Ricevuto parziale → Ricevuto) si aggiorna da solo."""
    storia = db.storia_stati(C, oid)
    in_arrivo = testata["stato"] in db.STATI_IN_ARRIVO
    with st.container(border=True):
        st.markdown("**🚚 Stato e arrivo del materiale**")
        ordinati = sum(int(r["quantita"] or 0) for r in righe)
        arrivati = sum(min(r["qta_arrivata"], int(r["quantita"] or 0)) for r in righe)
        if in_arrivo:
            st.progress(arrivati / ordinati if ordinati else 0,
                        text=f"Arrivati {arrivati} pezzi su {ordinati}"
                             + (f" · tutto in sede il {testata['arrivato_il']}" if testata.get("arrivato_il") else ""))

        # --- stato scelto da chi fa gli ordini
        if not RO:
            opz = db.STATI_ORDINE
            attuale = "Inviato" if in_arrivo else testata["stato"]
            c1, c2 = st.columns([1.2, 3])
            nuovo = c1.selectbox("Stato dell'ordine", opz, index=opz.index(attuale) if attuale in opz else 0,
                                 key=f"st_stato_{oid}", help="Dopo «Inviato» lo stato lo aggiorna il magazzino "
                                 "all'arrivo del materiale")
            c2.caption("Segna **Inviato** quando l'ordine parte. Gli arrivi li segna poi il magazzino riga per riga: "
                       "lo stato diventa da solo *Ricevuto parziale* e *Ricevuto*.")
            if nuovo != attuale and st.button("✔️ Cambia stato", type="primary", key=f"st_ok_{oid}"):
                db.cambia_stato(C, oid, nuovo, utente=UTENTE)
                st.toast(f"Ordine #{oid}: {nuovo}", icon="✔️")
                st.rerun()

        # --- arrivi riga per riga (magazzino)
        if PUO_ARRIVI and not in_arrivo:
            st.caption(f"Ordine «{testata['stato']}»: gli arrivi si segnano quando l'ordine è stato inviato.")
        elif PUO_ARRIVI:
            st.markdown("**Cosa è arrivato**")
            st.caption("Per ogni riga scrivi quanti pezzi sono arrivati e il giorno. Se manca qualcosa lascia meno pezzi "
                       "e scrivilo nella nota (es. DDT, «in arrivo la settimana prossima»).")
            oggi = date.today()

            def _d(s):
                try:
                    return datetime.strptime(s, "%d/%m/%Y").date()
                except (TypeError, ValueError):
                    return None
            df = pd.DataFrame([{"id": r["id"], "Modello": r["modello"], "Codice": r["codice"],
                                "Ordinati": int(r["quantita"] or 0), "Arrivati": r["qta_arrivata"],
                                "Arrivato il": _d(r["arrivato_il"]), "Nota": r["nota_arrivo"]} for r in righe])
            ver = ss.get(f"ver_arr_{oid}", 0)
            ed = st.data_editor(
                df, key=f"arrivi_{oid}_{ver}", hide_index=True, use_container_width=True, num_rows="fixed",
                disabled=["Modello", "Codice", "Ordinati"],
                column_config={"id": None, "Modello": st.column_config.TextColumn("Modello", width="large"),
                               "Ordinati": st.column_config.NumberColumn("Ordinati", width="small"),
                               "Arrivati": st.column_config.NumberColumn("Arrivati", min_value=0, step=1, width="small"),
                               "Arrivato il": st.column_config.DateColumn("Arrivato il", format="DD/MM/YYYY",
                                                                          max_value=oggi),
                               "Nota": st.column_config.TextColumn("Nota", width="medium")})

            def _arrivi(tab, tutto=False):
                out = []
                for r in tab.to_dict("records"):
                    q = int(r["Ordinati"]) if tutto else int(r.get("Arrivati") or 0)
                    if q > int(r["Ordinati"]):
                        st.warning(f"{r['Codice']}: arrivati {q} ma ordinati {r['Ordinati']}, segno {r['Ordinati']}.")
                        q = int(r["Ordinati"])
                    g = r.get("Arrivato il")
                    g = g if isinstance(g, date) else _d(str(g or "")) if g and not pd.isna(g) else None
                    if q and not g:
                        g = oggi
                    out.append({"id": int(r["id"]), "qta_arrivata": q, "arrivato_il": g.strftime("%d/%m/%Y") if q and g else "",
                                "nota_arrivo": "" if r.get("Nota") is None or pd.isna(r.get("Nota")) else str(r["Nota"])})
                return out
            b1, b2, _ = st.columns([1.2, 1.4, 2])
            salva = b1.button("💾 Salva arrivi", type="primary", key=f"arr_salva_{oid}", use_container_width=True)
            tutto = b2.button("✅ Arrivato tutto oggi", key=f"arr_tutto_{oid}", use_container_width=True,
                              disabled=arrivati >= ordinati, help="Segna come arrivati tutti i pezzi che mancano")
            if salva or tutto:
                stato = db.registra_arrivi(C_STATO, oid, _arrivi(ed, tutto), UTENTE)
                ss[f"ver_arr_{oid}"] = ver + 1
                st.toast(f"Ordine #{oid}: {stato}", icon="📦")
                st.rerun()
        elif in_arrivo and not RO:
            st.caption("📦 Gli arrivi li segna il magazzino.")

        if storia:
            with st.expander(f"Storia dello stato ({len(storia)})"):
                st.dataframe(pd.DataFrame([{
                    "Registrato il": r["registrato_il"], "Stato": r["stato"], "Arrivato il": r["data"],
                    "Dettaglio": r["nota"], "Chi": r["utente"] + (f" ({r['area']})" if r.get("area") else "")}
                    for r in storia]), hide_index=True, use_container_width=True)


# ================================================================== CONFIGURATORE
def vai_al_carrello():
    ss.nav = PAG_ORDINE


def _kits() -> dict:
    return composizioni.normalizza(db.leggi_impostazioni(C, distinta.DEFAULT).get("composizioni"))


def _configura_kit(nome: str, kit: dict, cat: list[dict]):
    st.caption(f"Scegli quanti {nome.lower()} ti servono e la potenza: la composizione si aggiorna da sola. "
               "Togli o metti la spunta sui pezzi e cambia la famiglia se serve.")
    con_cavi = any(p.get("regola") == "lunghezza" for p in kit["pezzi"])
    c1, c2, c3, *c4 = st.columns([1, 1.2, 2, 1.2] if con_cavi else [1, 1.2, 2])
    n = int(c1.number_input("Quanti", 1, 500, 1, key=f"cfg_n_{nome}"))
    kw = c2.number_input("Potenza motore (kW)", 0.0, 2000.0, 0.0, 0.05, format="%g", key=f"cfg_kw_{nome}")
    cod_mot = c3.text_input("Codice motore (facoltativo)", key=f"cfg_mot_{nome}",
                            placeholder="es. 1LE1001-0CB22-2FA4: se è a catalogo si usa quello")
    metri = c4[0].number_input("Lunghezza cavi (m)", 0.0, 500.0, 0.0, 1.0, format="%g", key=f"cfg_m_{nome}",
                               help="I cavi si scelgono della lunghezza subito sopra a questa e della stessa serie "
                                    "dell'azionamento (S200 o S120)") if con_cavi else 0.0

    st.markdown("**Cosa comprende**")
    scelte = {}
    for p in kit["pezzi"]:
        comp = p["componente"]
        r = st.columns([1.5, 2.6, 2.6])
        aiuto = composizioni.REGOLE.get(p.get("regola", "taglia"), "")
        if p.get("regola") == "ogni":
            aiuto = f"1 ogni {int(p.get('ogni') or 1)} unità"
        if p.get("solo_se"):
            aiuto += f" · solo con driver «{p['solo_se']}»"
        if p.get("segue_driver"):
            aiuto += " · stessa serie dell'azionamento"
        on = r[0].checkbox(comp, value=bool(p.get("attivo", True)) or bool(p.get("obbligatorio")),
                           disabled=bool(p.get("obbligatorio")), key=f"cfg_on_{nome}_{comp}", help=aiuto)
        sc = {"attivo": on}
        fams = composizioni.famiglie(cat, kit["gruppo"], comp)
        if not fams:
            r[1].caption(f"⚠️ nessun articolo a catalogo ({kit['gruppo']} → {comp})")
        else:
            opz = [""] + fams
            fam = r[1].selectbox("Famiglia", opz, index=opz.index(p.get("famiglia", "")) if p.get("famiglia", "") in opz
                                 else 0, key=f"cfg_fam_{nome}_{comp}", label_visibility="collapsed",
                                 format_func=lambda f: f or "Qualsiasi famiglia", disabled=not on)
            sc["famiglia"] = fam
            if p.get("regola") in ("uno", "ogni"):
                cand = composizioni.candidati(cat, kit["gruppo"], comp, fam) or composizioni.candidati(
                    cat, kit["gruppo"], comp)
                codici = [a["codice"] for a in cand]
                nomi = {a["codice"]: f"{a['modello']} · {a['codice']}" for a in cand}
                pref = p.get("articolo", "")
                sc["articolo"] = r[2].selectbox("Articolo", codici, index=codici.index(pref) if pref in codici else 0,
                                                key=f"cfg_art_{nome}_{comp}_{fam}", label_visibility="collapsed",
                                                format_func=lambda c: nomi.get(c, c), disabled=not on)
            else:
                r[2].caption(aiuto)
        scelte[comp] = sc

    if not kw:
        st.info("✍️ Scrivi la **potenza del motore** per scegliere driver, motore e accessori della taglia giusta.")
        return
    righe, avvisi = composizioni.componi(kit, cat, kw, n, scelte, cod_motore=cod_mot, lunghezza=metri or None)
    tab = composizioni.tabella(righe)
    st.markdown(f"**Composizione: {n} × {nome.lower()} da {kw:g} kW**")
    if tab:
        st.dataframe(pd.DataFrame(tab), hide_index=True, use_container_width=True,
                     column_config={"Qtà": st.column_config.NumberColumn("Qtà", width="small"),
                                    "Modello": st.column_config.TextColumn("Modello", width="large")})
    for a in avvisi:
        st.warning(a, icon="⚠️")
    b1, b2 = st.columns([1.3, 1])
    if b1.button(f"🛒 Aggiungi al carrello ({sum(r['quantita'] for r in righe if r.get('articolo'))} pezzi)",
                 type="primary", disabled=RO or not tab, key=f"cfg_add_{nome}", use_container_width=True):
        for r in righe:
            if r.get("articolo"):
                db.aggiungi_al_carrello(ss.carrello, {**r["articolo"], "note": f"{nome} {kw:g} kW ×{n}"}, r["quantita"])
        ss.ver_carrello += 1
        st.toast(f"{nome} aggiunto al carrello", icon="🛒")
    b2.button("Vai al carrello →", on_click=vai_al_carrello, key=f"cfg_vai_{nome}", use_container_width=True)


def _configura_quadro(cat_df: pd.DataFrame):
    st.caption("Componenti del quadro elettrico divisi per tipo. Scrivi le quantità nella colonna **Qtà** delle sezioni "
               "che ti servono e premi *Aggiungi*. Le sezioni vuote si riempiono da **Catalogo → Quadro elettrico** "
               "(anche importando un Excel).")
    q = cat_df[cat_df["gruppo"] == "Quadro elettrico"]
    comps = struttura.componenti_di("Quadro elettrico", sorted(q["componente"].unique()))
    scelti = []
    for comp in comps:
        sub = q[q["componente"] == comp]
        with st.expander(f"{comp} ({len(sub)})", expanded=False):
            if sub.empty:
                st.caption("Nessun articolo a catalogo per questa sezione.")
                continue
            v = sub[["modello", "taglia", "codice", "famiglia", "id"]].copy()
            v.insert(0, "Qtà", 0)
            ed = st.data_editor(v.reset_index(drop=True), key=f"quadro_{comp}_{ss.get('ver_quadro', 0)}",
                                hide_index=True, use_container_width=True, disabled=["modello", "taglia", "codice", "famiglia"],
                                column_config={"Qtà": st.column_config.NumberColumn("Qtà", min_value=0, step=1, width="small"),
                                               "modello": st.column_config.TextColumn("Modello", width="large"), "id": None})
            scelti += [r for r in ed.to_dict("records") if (r.get("Qtà") or 0) > 0]
    if q.empty:
        st.info("Il catalogo del quadro elettrico è ancora vuoto: le sezioni sono pronte, aggiungi gli articoli da "
                "**Catalogo → Quadro elettrico**.")
    per_id = cat_df.set_index("id").to_dict("index")
    if st.button(f"🛒 Aggiungi al carrello ({len(scelti)} articoli)", type="primary", disabled=RO or not scelti,
                 key="quadro_add"):
        for r in scelti:
            db.aggiungi_al_carrello(ss.carrello, {**per_id[r["id"]], "note": "Quadro elettrico"}, int(r["Qtà"]))
        ss["ver_quadro"] = ss.get("ver_quadro", 0) + 1
        ss.ver_carrello += 1
        st.toast("Componenti del quadro aggiunti al carrello", icon="🛒")
        st.rerun()


def _regole_composizioni(kits: dict, cat_df: pd.DataFrame):
    st.caption("Qui decidi **di quali pezzi è fatto** ogni tipo di componente e **come si sceglie** ogni pezzo. Valgono sia "
               "per il configuratore sia per l'ordine automatico dalla lista utenze.")
    nome = st.selectbox("Composizione", list(kits), key="reg_kit")
    kit = kits[nome]
    gruppo = kit["gruppo"]
    sub = cat_df[cat_df["gruppo"] == gruppo]
    comps = struttura.componenti_di(gruppo, sorted(sub["componente"].unique()))
    fams = [""] + sorted(set(sub["famiglia"].unique()) | set(struttura.famiglie_previste(gruppo)) - {""})
    df = pd.DataFrame([{"componente": p["componente"], "famiglia": p.get("famiglia", ""),
                        "regola": p.get("regola", "taglia"), "ogni": int(p.get("ogni") or 1),
                        "articolo": p.get("articolo", ""), "attivo": bool(p.get("attivo", True)),
                        "obbligatorio": bool(p.get("obbligatorio")), "solo_se": p.get("solo_se", ""),
                        "segue_driver": bool(p.get("segue_driver"))}
                       for p in kit["pezzi"]])
    ed = st.data_editor(
        df, num_rows="dynamic", hide_index=True, use_container_width=True, key=f"reg_ed_{nome}_{ss.get('ver_reg', 0)}",
        column_config={
            "componente": st.column_config.SelectboxColumn("Pezzo", options=comps, required=True),
            "famiglia": st.column_config.SelectboxColumn("Famiglia", options=fams, width="large",
                                                         help="Vuoto = qualsiasi articolo di quel tipo"),
            "regola": st.column_config.SelectboxColumn("Come si sceglie", options=list(composizioni.REGOLE),
                                                       required=True, help="taglia = per potenza · uno = uno per "
                                                       "unità · ogni = uno ogni N unità · lunghezza = cavi, il più "
                                                       "corto che arriva ai metri richiesti"),
            "ogni": st.column_config.NumberColumn("N (per «ogni»)", min_value=1, step=1, width="small"),
            "articolo": st.column_config.TextColumn("Codice preferito", help="Per «uno» e «ogni»: vuoto = il primo"),
            "attivo": st.column_config.CheckboxColumn("Compreso di serie"),
            "obbligatorio": st.column_config.CheckboxColumn("Obbligatorio"),
            "solo_se": st.column_config.TextColumn("Solo con driver", help="Es. PM240: il pezzo serve solo se la "
                                                   "famiglia del driver contiene questo testo"),
            "segue_driver": st.column_config.CheckboxColumn("Segue l'azionamento",
                                                            help="Si prende dalla stessa serie del driver scelto: "
                                                                 "con S200 i cavi/motori «S200», con S120 quelli «S120»"),
        })
    vuote = sorted({r["famiglia"] for r in ed.to_dict("records") if r.get("famiglia")
                    and r["famiglia"] not in set(sub["famiglia"])})
    if vuote:
        st.info("Famiglie ancora senza articoli nel catalogo: " + ", ".join(f"«{f}»" for f in vuote) + ". Aggiungi "
                "gli articoli in **Catalogo** (o con il modello Excel) scrivendo la famiglia con lo stesso nome.")
    c1, c2, c3 = st.columns([1, 1.2, 2])
    if c1.button("💾 Salva regole", type="primary", key="reg_salva"):
        pezzi = []
        for r in ed.to_dict("records"):
            if not r.get("componente"):
                continue
            p = {"componente": r["componente"], "famiglia": r.get("famiglia") or "",
                 "regola": r.get("regola") or "taglia", "attivo": bool(r.get("attivo")),
                 "obbligatorio": bool(r.get("obbligatorio"))}
            if p["regola"] == "ogni":
                p["ogni"] = int(r.get("ogni") or 1)
            if r.get("articolo"):
                p["articolo"] = str(r["articolo"]).strip()
            if r.get("solo_se"):
                p["solo_se"] = str(r["solo_se"]).strip()
            if r.get("segue_driver"):
                p["segue_driver"] = True
            pezzi.append(p)
        kits[nome] = {"gruppo": gruppo, "pezzi": pezzi}
        db.salva_impostazioni(C, {"composizioni": kits})
        ss["ver_reg"] = ss.get("ver_reg", 0) + 1
        st.toast("Regole salvate", icon="💾")
        st.rerun()
    if nome in composizioni.KIT_DEFAULT and c2.button("↩️ Ripristina standard", key="reg_std"):
        kits[nome] = composizioni.KIT_DEFAULT[nome]
        db.salva_impostazioni(C, {"composizioni": kits})
        ss["ver_reg"] = ss.get("ver_reg", 0) + 1
        st.rerun()
    with c3.popover("➕ Nuova composizione", use_container_width=True):
        nn = st.text_input("Nome", placeholder="es. Inverter G120 con PM240-2, Motoriduttore…", key="reg_nuovo_nome")
        ng = st.selectbox("Gruppo del catalogo", [g for g in struttura.tutti_i_gruppi() if g != "Altro"],
                          key="reg_nuovo_g")
        if st.button("Crea", key="reg_nuovo_ok", disabled=not nn.strip() or nn.strip() in kits):
            kits[nn.strip()] = {"gruppo": ng, "pezzi": [{"componente": (struttura.componenti_di(ng) or ["Altro"])[0],
                                                         "famiglia": "",
                                                         "regola": "taglia", "attivo": True, "obbligatorio": True}]}
            db.salva_impostazioni(C, {"composizioni": kits})
            ss["reg_kit"] = nn.strip()
            st.rerun()


def pagina_configuratore():
    st.title("Configuratore")
    st.caption("Componi inverter, azionamenti e quadro elettrico scegliendo i pezzi: l'app trova i codici della "
               "taglia giusta e li manda nel carrello.")
    kits = _kits()
    cat_df = db.catalogo(C)
    cat = cat_df.to_dict("records")
    etichette = [f"{struttura.icona(k['gruppo'])} {n}" for n, k in kits.items()]
    etichette += ["🗄️ Quadro elettrico"] + ([] if RO else ["🧩 Regole delle composizioni"])
    tabs = st.tabs(etichette)
    for tab, (nome, kit) in zip(tabs, kits.items()):
        with tab:
            _configura_kit(nome, kit, cat)
    with tabs[len(kits)]:
        _configura_quadro(cat_df)
    if not RO:
        with tabs[-1]:
            _regole_composizioni(kits, cat_df)


# ================================================================== CATALOGO
def _scegli_gruppo_componente(cat: pd.DataFrame, chiave: str, con_tutti: bool = True,
                              anche_vuoti: bool = False) -> tuple[str, str, str]:
    """Macro sezione (Elettrico / Meccanico / Software) → gruppo → tipo di componente, con il numero di articoli.
    anche_vuoti: mostra anche i gruppi senza articoli (per il catalogo, dove si aggiungono)."""
    conta_m = cat.groupby("macro").size().to_dict()
    macro = st.radio("Sezione", struttura.MACRO, horizontal=True, key=f"{chiave}_m",
                     format_func=lambda m: f"{struttura.ICONE_MACRO.get(m, '')} {m} ({conta_m.get(m, 0)})")
    sub_m = cat[cat["macro"] == macro]
    conta_g = sub_m.groupby("gruppo").size().to_dict()
    gruppi = [g for g in struttura.gruppi_di(macro) if anche_vuoti or conta_g.get(g)]
    gruppi += [g for g in conta_g if g not in gruppi and g]  # gruppi scritti negli articoli ma non previsti
    if not gruppi:
        st.info(f"Nessun articolo nella sezione **{macro}**.")
        return macro, "", ""
    c1, c2 = st.columns([1.2, 1.5])
    g = c1.selectbox("Gruppo", gruppi, key=f"{chiave}_g_{macro}",
                     format_func=lambda x: f"{struttura.icona(x)} {x} ({conta_g.get(x, 0)})")
    sub = sub_m[sub_m["gruppo"] == g]
    conta_c = sub.groupby("componente").size().to_dict()
    comps = [c for c in struttura.componenti_di(g, sorted(conta_c)) if anche_vuoti or conta_c.get(c)]
    opz = (["Tutti"] if con_tutti else []) + comps
    comp = c2.selectbox("Tipo di componente", opz, key=f"{chiave}_c_{g}",
                        format_func=lambda x: f"Tutti ({len(sub)})" if x == "Tutti" else f"{x} ({conta_c.get(x, 0)})")
    return macro, g, comp


def _modello_import() -> bytes:
    """Excel vuoto per caricare articoli nuovi o aggiornare quelli presenti (stesse colonne dell'esportazione)."""
    import io as _io
    from openpyxl.styles import Font, PatternFill
    buf = _io.BytesIO()
    colonne = [v for k, v in db.COLONNE_EXCEL.items() if k not in ("aggiornato_il", "aggiornato_da")]
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        pd.DataFrame(columns=colonne).to_excel(xw, sheet_name="Articoli", index=False)
        pd.DataFrame([{"Macro": m, "Gruppo": g, "Componente": c,
                       "Famiglie previste": ", ".join(struttura.famiglie_previste(g, c))}
                      for m in struttura.MACRO for g in struttura.gruppi_di(m)
                      for c in struttura.componenti_di(g)]).to_excel(xw, sheet_name="Tipi di componente", index=False)
        pd.DataFrame([{"Colonna": "Macro", "Valori": ", ".join(struttura.MACRO)},
                      {"Colonna": "Destinazione", "Valori": ", ".join(struttura.DESTINAZIONI)},
                      {"Colonna": "Stato", "Valori": ", ".join(struttura.STATI_ARTICOLO)},
                      {"Colonna": "UM", "Valori": ", ".join(struttura.UM)},
                      {"Colonna": "Prezzo", "Valori": "Prezzo unitario in € (es. 125,50)"},
                      {"Colonna": "Consegna (gg)", "Valori": "Giorni lavorativi di consegna"},
                      {"Colonna": "Taglia da / Taglia a / Unità taglia",
                       "Valori": "Per scegliere per taglia: kW (motori, driver), m (cavi), canali, porte…"},
                      {"Colonna": "Per aggiornare",
                       "Valori": "Basta il Codice più le colonne da cambiare (es. Codice + Prezzo)"}]
                     ).to_excel(xw, sheet_name="Istruzioni", index=False)
        for ws in xw.book.worksheets:
            for cell in ws[1]:
                cell.font = Font(bold=True, color="FFFFFF")
                cell.fill = PatternFill("solid", fgColor="052341")
            for i in range(1, ws.max_column + 1):
                ws.column_dimensions[ws.cell(1, i).column_letter].width = 22
    return buf.getvalue()


def _salva_extra(extra: dict):
    db.salva_impostazioni(C_CAT, {"struttura_extra": extra})
    struttura.imposta_extra(extra)


def _gruppi_e_tipi(cat: pd.DataFrame, macro: str, g: str):
    """Gli acquisti aggiungono gruppi e tipi di componente nuovi (salvati nell'archivio, valgono per tutti)."""
    extra = db.leggi_impostazioni(C, {"struttura_extra": {}})["struttura_extra"]
    a, b = st.columns(2)
    with a:
        st.markdown(f"**Nuovo gruppo in {macro}**")
        ng = st.text_input("Nome del gruppo", key="ex_ng", placeholder="es. Oleodinamica, Sensori di processo…")
        nt = st.text_input("Primi tipi di componente (separati da virgola)", key="ex_nt",
                           placeholder="es. Pompe, Valvole, Tubi")
        if st.button("➕ Aggiungi gruppo", key="ex_ng_ok", disabled=not ng.strip()):
            if ng.strip() in struttura.tutti_i_gruppi():
                st.warning(f"Il gruppo «{ng.strip()}» esiste già.")
            else:
                extra.setdefault(macro, {})[ng.strip()] = [t.strip() for t in nt.split(",") if t.strip()] or ["Altro"]
                _salva_extra(extra)
                st.rerun()
    with b:
        st.markdown(f"**Nuovo tipo di componente in {g}**")
        tt = st.text_input("Nome del tipo", key="ex_tt", placeholder="es. Inverter da quadro, Guarnizioni…")
        if st.button("➕ Aggiungi tipo", key="ex_tt_ok", disabled=not tt.strip() or not g):
            if tt.strip() in struttura.componenti_di(g):
                st.warning(f"Il tipo «{tt.strip()}» c'è già in {g}.")
            else:
                extra.setdefault(struttura.macro_di(g), {}).setdefault(g, []).append(tt.strip())
                _salva_extra(extra)
                st.rerun()
    aggiunti = [(m, gg, t) for m, gs in extra.items() for gg, ts in gs.items() for t in ([None] + ts)]
    if aggiunti:
        st.caption("Aggiunti da voi (si possono togliere solo se non hanno articoli):")
        for m, gg, t in aggiunti:
            nuovo_gruppo = gg not in struttura.GRUPPI
            if t is None and not nuovo_gruppo:
                continue
            n = len(cat[(cat["gruppo"] == gg) & ((cat["componente"] == t) if t else True)])
            r1, r2 = st.columns([4, 1])
            r1.markdown(f"{struttura.icona(gg)} {m} → **{gg}**" + (f" → {t}" if t else " (gruppo)") + f" · {n} articoli")
            if r2.button("Togli", key=f"ex_del_{m}_{gg}_{t}", disabled=n > 0):
                if t is None:
                    extra[m].pop(gg, None)
                else:
                    extra[m][gg].remove(t)
                _salva_extra(extra)
                st.rerun()


def _nuovo_articolo(macro: str, g: str, comp: str):
    c1, c2 = st.columns(2)  # fuori dal form: cambiando gruppo, i tipi si aggiornano subito
    gruppi = struttura.gruppi_di(macro)
    gg = c1.selectbox("Gruppo", gruppi, index=gruppi.index(g) if g in gruppi else 0, key=f"na_g_{macro}_{g}")
    tipi = struttura.componenti_di(gg) or ["Altro"]
    tt = c2.selectbox("Tipo di componente", tipi, index=tipi.index(comp) if comp in tipi else 0, key=f"na_t_{gg}")
    with st.form("nuovo_articolo", clear_on_submit=True):
        c1, c2, c3 = st.columns([1.2, 2.4, 1.4])
        codice = c1.text_input("Codice *")
        modello = c2.text_input("Descrizione *")
        famiglia = c3.text_input("Famiglia", help="Articoli della stessa famiglia sono alternative scelte per taglia")
        c1, c2, c3 = st.columns(3)
        produttore = c1.text_input("Produttore")
        fornitore = c2.text_input("Fornitore")
        cod_forn = c3.text_input("Codice fornitore")
        c1, c2, c3, c4, c5 = st.columns([0.8, 1, 1, 1.4, 1.4])
        um = c1.selectbox("UM", struttura.UM)
        prezzo = c2.number_input("Prezzo €", 0.0, 1e7, 0.0, 0.5, format="%.2f")
        consegna = c3.number_input("Consegna (gg)", 0, 365, 0)
        dest = c4.selectbox("Per", struttura.DESTINAZIONI, index=struttura.DESTINAZIONI.index(struttura.destinazione_di(gg)))
        taglia = c5.text_input("Taglia (facoltativa)", placeholder="es. 5,5 kW · 10 m")
        if st.form_submit_button("➕ Aggiungi al catalogo", type="primary"):
            r = {"gruppo": gg, "componente": tt, "codice": codice, "modello": modello, "famiglia": famiglia,
                 "produttore": produttore, "fornitore": fornitore, "codice_fornitore": cod_forn, "um": um,
                 "prezzo": prezzo or None, "consegna_gg": consegna or None, "destinazione": dest, "macro": macro}
            m = re.match(r"\s*(\d+(?:[.,]\d+)?)\s*(kw|m|\"|canali|porte|mb)?\s*$", taglia or "", re.I)
            if m:
                v = float(m.group(1).replace(",", "."))
                u = {"kw": "kW", "m": "m", '"': '"', "canali": "canali", "porte": "porte", "mb": "MB"}.get(
                    (m.group(2) or "").lower(), "kW")
                r.update(taglia_min=v, taglia_max=v, taglia_unita=u)
            try:
                db.aggiungi_articolo(C_CAT, r, UTENTE)
                ss["ver_catalogo"] = ss.get("ver_catalogo", 0) + 1
                st.toast(f"{codice} aggiunto al catalogo", icon="➕")
                st.rerun()
            except DBError as e:
                st.error(str(e))


def pagina_catalogo():
    st.title("Catalogo articoli")
    st.caption("Diviso in **Elettrico**, **Meccanico** e **Software**, poi per gruppo e tipo di componente. Ogni "
               "articolo dice se serve per le **commesse**, per l'**azienda** o per entrambe.")
    if not CAT_RW:
        st.info("👁️ Consultazione: il catalogo lo gestisce l'ufficio " + ", ".join(AREE_CATALOGO)
                + ". Se manca un articolo, chiedi a loro di aggiungerlo.")
    cat = db.catalogo(C, solo_attivi=False)
    macro, g, comp = _scegli_gruppo_componente(cat, "catg", anche_vuoti=True)
    if not g:
        return
    f1, f2, f3 = st.columns([2, 1.3, 1.2])
    cerca = f1.text_input("🔎 Filtra", placeholder="descrizione, codice, famiglia, fornitore…", key="cat_cerca")
    dest = f2.selectbox("Per", ["Tutti"] + struttura.DESTINAZIONI, key="cat_dest")
    vecchi = f3.toggle("Mostra fuori produzione", value=CAT_RW, key="cat_fp")
    sub = cat[cat["gruppo"] == g]
    if comp != "Tutti":
        sub = sub[sub["componente"] == comp]
    if dest != "Tutti":
        sub = sub[sub["destinazione"] == dest]
    if not vecchi:
        sub = sub[sub["stato_articolo"] != "Fuori produzione"]
    for parola in cerca.lower().split():
        sub = sub[sub[["famiglia", "modello", "codice", "produttore", "fornitore", "codice_fornitore"]].apply(
            lambda x: x.str.lower().str.replace(" ", "", regex=False).str.contains(parola.replace(" ", ""),
                                                                                   regex=False)).any(axis=1)]
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Articoli", len(sub))
    m2.metric("Senza prezzo", int(sub["prezzo"].isna().sum()))
    m3.metric("Senza fornitore", int((sub["fornitore"] == "").sum()))
    m4.metric("In esaurimento / fuori prod.", int((sub["stato_articolo"] != "Attivo").sum()))
    previste = struttura.famiglie_previste(g, comp if comp != "Tutti" else None)
    if previste:
        st.caption("Famiglie previste (scrivile uguali nella colonna Famiglia): " + " · ".join(previste))
    if sub.empty:
        st.info(f"Nessun articolo in **{g} → {comp}**." + (" Aggiungilo con **➕ Nuovo articolo** qui sotto o in fondo "
                                                          "alla tabella." if CAT_RW else ""))

    colonne = ["id", "codice", "modello", "famiglia", "produttore", "fornitore", "codice_fornitore", "um", "prezzo",
               "consegna_gg", "stato_articolo", "sostituito_da", "destinazione", "componente", "gruppo",
               "taglia_min", "taglia_max", "taglia_unita", "aggiornato_il", "aggiornato_da"]
    vista = sub[colonne].reset_index(drop=True)
    comps = struttura.componenti_di(g, sorted(cat.loc[cat["gruppo"] == g, "componente"].unique()))
    cfg = {
        "id": None,
        "codice": st.column_config.TextColumn("Codice", required=True),
        "modello": st.column_config.TextColumn("Descrizione", required=True, width="large"),
        "famiglia": st.column_config.TextColumn("Famiglia", help="Articoli della stessa famiglia sono alternative "
                                                "scelte per taglia (es. G120C FA)"),
        "produttore": st.column_config.TextColumn("Produttore"),
        "fornitore": st.column_config.TextColumn("Fornitore"),
        "codice_fornitore": st.column_config.TextColumn("Cod. fornitore"),
        "um": st.column_config.SelectboxColumn("UM", options=struttura.UM, default="pz", width="small"),
        "prezzo": st.column_config.NumberColumn("Prezzo €", min_value=0.0, format="%.2f", width="small"),
        "consegna_gg": st.column_config.NumberColumn("Consegna (gg)", min_value=0, step=1, width="small"),
        "stato_articolo": st.column_config.SelectboxColumn("Stato", options=struttura.STATI_ARTICOLO, default="Attivo",
                                                           help="«Fuori produzione»: non si può più ordinare"),
        "sostituito_da": st.column_config.TextColumn("Sostituito da", help="Codice dell'articolo che lo sostituisce"),
        "destinazione": st.column_config.SelectboxColumn("Per", options=struttura.DESTINAZIONI,
                                                         default=struttura.destinazione_di(g)),
        "componente": st.column_config.SelectboxColumn("Tipo", options=comps, required=True,
                                                       default=comp if comp != "Tutti" else (comps or ["Altro"])[0]),
        "gruppo": st.column_config.SelectboxColumn("Gruppo", options=struttura.tutti_i_gruppi(), default=g,
                                                   help="Cambialo per spostare l'articolo in un altro gruppo"),
        "taglia_min": st.column_config.NumberColumn("Taglia da", format="%g", help="Vuoto: la ricavo dal nome"),
        "taglia_max": st.column_config.NumberColumn("Taglia a", format="%g"),
        "taglia_unita": st.column_config.SelectboxColumn("Unità taglia",
                                                         options=["", "kW", '"', "canali", "porte", "MB", "m"]),
        "aggiornato_il": st.column_config.TextColumn("Aggiornato il", disabled=True),
        "aggiornato_da": st.column_config.TextColumn("Aggiornato da", disabled=True),
    }
    ed = st.data_editor(vista, num_rows="dynamic" if CAT_RW else "fixed", disabled=not CAT_RW, hide_index=True,
                        use_container_width=True, height=min(620, 40 + 35 * (len(vista) + 2)), column_config=cfg,
                        key=f"editor_catalogo_{g}_{comp}_{dest}_{vecchi}_{cerca}_{ss.get('ver_catalogo', 0)}")
    if CAT_RW:
        b1, b2, _ = st.columns([1, 1.6, 2])
        if b1.button("💾 Salva", type="primary", key="cat_salva"):
            default = {"gruppo": g, "macro": macro}
            if comp != "Tutti":
                default["componente"] = comp
            n = db.salva_articoli(C_CAT, vista, ed, UTENTE, default)
            ss["ver_catalogo"] = ss.get("ver_catalogo", 0) + 1
            st.toast(f"Catalogo salvato: {n['aggiornati']} modificati, {n['nuovi']} nuovi, {n['eliminati']} eliminati",
                     icon="💾")
            st.rerun()
        if b2.button("📏 Ricalcola le taglie dai nomi", key="cat_taglie",
                     help="Sovrascrive le taglie inserite a mano con quelle lette dal nome (tutto il catalogo)"):
            db.ricalcola_taglie(C_CAT)
            ss["ver_catalogo"] = ss.get("ver_catalogo", 0) + 1
            st.rerun()
        st.caption("Per eliminare un articolo selezionalo a sinistra e premi il cestino; se è ancora negli ordini "
                   "vecchi meglio metterlo **Fuori produzione**.")
        with st.expander("➕ Nuovo articolo"):
            _nuovo_articolo(macro, g, comp)
        with st.expander("🧱 Gruppi e tipi di componente"):
            _gruppi_e_tipi(cat, macro, g)

    c1, c2 = st.columns(2)
    with c1, st.container(border=True):
        st.markdown("**Esporta in Excel**")
        st.caption("Le stesse colonne si possono reimportare: comodo per aggiornare prezzi e fornitori in Excel.")
        st.download_button("⬇️ Questa vista", db.catalogo_excel(sub), f"catalogo_{g}.xlsx".replace(" ", "_"),
                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key="cat_xl_v")
        st.download_button("⬇️ Tutto il catalogo", db.catalogo_excel(cat), "catalogo.xlsx",
                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key="cat_xl_t")
    if CAT_RW:
        with c2, st.container(border=True):
            st.markdown("**Importa da Excel**")
            st.caption("Un Excel come quello esportato (o il modello vuoto), un CSV o una vecchia matrice. Per "
                       "aggiornare basta il **Codice** più le colonne da cambiare (es. Codice + Prezzo).")
            st.download_button("⬇️ Modello Excel da compilare", _modello_import(), "modello_articoli.xlsx",
                               mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key="cat_mod")
            up = st.file_uploader("File .xlsx / .xlsm / .csv", type=["xlsm", "xlsx", "csv"], key="up_catalogo")
            aggiorna = st.checkbox("Aggiorna anche gli articoli già presenti (stesso codice)", value=True,
                                   key="cat_agg", help="Senza spunta aggiunge solo gli articoli nuovi")
            if up is not None and st.button("Importa", type="primary", key="cat_imp"):
                esito = db.aggiorna_catalogo_da_file(C_CAT, up, up.name, aggiorna=aggiorna, utente=UTENTE)
                ss["ver_catalogo"] = ss.get("ver_catalogo", 0) + 1
                st.success(f"Letti {esito[1]} articoli: {esito[0]} nuovi"
                           + (f", {esito[2]} aggiornati." if len(esito) > 2 else "."))


# ================================================================== ARCHIVIO E BACKUP (come Collaudi)
def pagina_archivio():
    st.title("Archivio e backup")
    if C.kind == "turso":
        st.success(f"Archivio su Turso: `{C.descr}`")
    else:
        st.info(f"Archivio locale: `{C.descr}`. Su Streamlit Cloud questo file si perde a ogni riavvio: "
                "configura [turso] url e token nei Secrets.")
    st.markdown("#### Backup")
    st.caption("Copia completa di ordini, catalogo e impostazioni in un file SQLite (.db), da conservare o da "
               "ricaricare qui.")
    if st.button("Prepara backup"):
        ss["_backup"] = db.backup_bytes(C)
    if ss.get("_backup"):
        st.download_button("Scarica backup", ss["_backup"],
                           file_name=f"ordini_backup_{pd.Timestamp.today():%Y%m%d}.db",
                           mime="application/octet-stream")
    if RO:
        return
    st.markdown("#### Ripristino / importazione")
    st.caption("Carica un backup .db di questa app (per esempio per spostare su Turso gli ordini fatti in locale: "
               "anche il vecchio file ordini.db va bene). I record con lo stesso numero vengono aggiornati, "
               "gli altri aggiunti.")
    up = st.file_uploader("Backup .db", type=["db", "sqlite"], key="restore")
    svuota = st.checkbox("Sostituisci tutto: cancella prima ordini, catalogo e impostazioni presenti nell'archivio")
    conferma = st.checkbox("Confermo il ripristino") if svuota else True
    if up and st.button("Carica backup", type="primary", disabled=not conferma):
        n = db.ripristina(C, up.getvalue(), svuota=svuota)
        st.success(f"Backup caricato: {n['ordini']} ordini, {n['righe_ordine']} righe, {n['articoli']} articoli.")


try:
    {PAG_LISTA: pagina_lista, PAG_CONFIG: pagina_configuratore, PAG_ORDINE: pagina_ordine, PAG_STORICO: pagina_storico,
     PAG_CATALOGO: pagina_catalogo, PAG_ARCHIVIO: pagina_archivio}[pagina]()
except DBError as e:
    st.error(f"Errore dell'archivio: {e}")
    if st.button("Riprova"):
        st.rerun()
