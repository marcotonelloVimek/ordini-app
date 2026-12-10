"""Ordini Materiale – app Streamlit che sostituisce il foglio "Ordini" della matrice Excel.

Avvio:  streamlit run ordini-app.py
"""
from __future__ import annotations

import html
from pathlib import Path

import pandas as pd
import streamlit as st

import db
import distinta
import documenti
import lista_utenze as LU
import stile as S
import taglie

st.set_page_config(page_title="Ordini Materiale - Vimek", page_icon="📦", layout="wide",
                   initial_sidebar_state="expanded")
S.inject_stile()
st.markdown("""<style>
  /* Aggiunte per Ordini Materiale (stessa palette di Timbra e Collaudi) */
  .tag {display:inline-block; padding:4px 10px; border-radius:999px; background:#eef3f8; color:#052341;
        font-weight:600; font-size:14px; margin-right:6px;}
</style>""", unsafe_allow_html=True)


def targa(campi: list[tuple[str, object]], grande: int = 0):
    """Fascia blu con i dati principali, come l'intestazione dei collaudi."""
    parti = []
    for i, (etichetta, valore) in enumerate(campi):
        v = html.escape(str(valore if valore not in (None, "") else "—"))
        parti.append(f'<div><small>{html.escape(etichetta)}</small>'
                     + (f'<div class="big">{v}</div>' if i == grande else f"<b>{v}</b>") + "</div>")
    st.markdown(f'<div class="plate">{"".join(parti)}</div>', unsafe_allow_html=True)


# ------------------------------------------------------------------ stato
@st.cache_resource
def get_conn():
    c = db.conn()
    db.init_db(c)
    return c


C = get_conn()
db.init_db(C)  # anche dopo un aggiornamento dei file con l'app aperta (la connessione resta in cache)
ss = st.session_state
ss.setdefault("carrello", {})        # codice -> riga
ss.setdefault("ordine_id", None)     # None = nuovo ordine, altrimenti in modifica
ss.setdefault("testata", {"commessa": "", "impianto": "", "richiedente": "", "note": "", "stato": "Bozza"})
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


PAG_LISTA, PAG_ORDINE, PAG_STORICO, PAG_CATALOGO = (
    "📄 Ordine da lista utenze", "🛒 Carrello / ordine manuale", "📋 Storico ordini", "🗂️ Catalogo")
PAGINE = [PAG_LISTA, PAG_ORDINE, PAG_STORICO, PAG_CATALOGO]


def apri_in_carrello(testata: dict, righe: list[dict], ordine_id: int | None):
    """Callback dei pulsanti Modifica/Duplica: carica e passa alla pagina ordine."""
    carica_in_carrello(testata, righe, ordine_id)
    ss.nav = PAG_ORDINE


# ------------------------------------------------------------------ sidebar
if ss.get("nav") not in PAGINE:  # prima apertura o pagina di una versione precedente rimasta in memoria
    ss.nav = PAGINE[0]
pagina = ss.nav
with st.sidebar:
    S.logo_header(container=st.sidebar)
    st.markdown("---")
    st.markdown("**Ordini materiale**")
    S.titolo_menu(st.sidebar, "Ordini")
    for voce in PAGINE:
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
        ss.testata["commessa"] = c1.text_input("Commessa *", ss.testata["commessa"], key="t_commessa")
        ss.testata["impianto"] = c2.text_input("Impianto / cliente", ss.testata["impianto"], key="t_impianto",
                                               placeholder="es. Forno + spirale raffreddamento")
        ss.testata["richiedente"] = c3.text_input("Richiedente", ss.testata["richiedente"], key="t_richiedente")
        stato_idx = db.STATI.index(ss.testata["stato"]) if ss.testata["stato"] in db.STATI else 0
        ss.testata["stato"] = c4.selectbox("Stato", db.STATI, index=stato_idx, key="t_stato")
        ss.testata["note"] = st.text_input("Note", ss.testata["note"], key="t_note")

    sx, dx = st.columns([1.15, 1], gap="large")

    # --- scelta articoli
    with sx:
        st.subheader("1 · Scegli gli articoli")
        cat = db.catalogo(C)
        if cat.empty:
            st.warning("Il catalogo è vuoto: caricalo dalla sezione **Catalogo**.")
            return

        f1, f2 = st.columns(2)
        sezioni = ["Tutte"] + sorted(cat["sezione"].unique())
        sez = f1.selectbox("Sezione", sezioni)
        if sez != "Tutte":
            cat = cat[cat["sezione"] == sez]
        categorie = ["Tutte"] + sorted(cat["categoria"].unique())
        categoria = f2.selectbox("Categoria", categorie)
        if categoria != "Tutte":
            cat = cat[cat["categoria"] == categoria]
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
        vista = cat[["modello", "taglia", "codice", "famiglia", "categoria", "sezione"]].copy()
        vista.insert(0, "Qtà", 0)
        modificata = st.data_editor(
            vista.reset_index(drop=True),
            key=f"ricerca_{ss.ver_ricerca}_{sez}_{categoria}_{famiglia}_{testo}_{len(cat)}",
            hide_index=True,
            use_container_width=True,
            height=420,
            disabled=["modello", "taglia", "codice", "famiglia", "categoria", "sezione"],
            column_config={
                "Qtà": st.column_config.NumberColumn("Qtà", min_value=0, max_value=9999, step=1, width="small"),
                "modello": st.column_config.TextColumn("Modello", width="large"),
                "taglia": st.column_config.TextColumn("Taglia", width="small"),
                "codice": st.column_config.TextColumn("Codice", width="medium"),
                "famiglia": st.column_config.TextColumn("Famiglia"),
                "categoria": st.column_config.TextColumn("Categoria"),
                "sezione": st.column_config.TextColumn("Sezione", width="small"),
            },
        )
        scelti = modificata[modificata["Qtà"].fillna(0) > 0]
        if st.button(f"➕ Aggiungi al carrello ({len(scelti)})", type="primary", disabled=scelti.empty,
                     use_container_width=True):
            for r in scelti.to_dict("records"):
                db.aggiungi_al_carrello(ss.carrello, r, int(r["Qtà"]))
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
                st.caption("⚠️ Inserisci la commessa per poter salvare.")
            s1, s2 = st.columns(2)
            if s1.button("💾 Salva ordine", type="primary", disabled=manca_commessa or not righe,
                         use_container_width=True):
                ss.ordine_id = db.salva_ordine(C, ss.testata, righe, ss.ordine_id)
                st.toast(f"Ordine #{ss.ordine_id} salvato", icon="💾")
                st.rerun()
            nome = f"Ordine_{ss.testata['commessa'] or 'senza_commessa'}.xlsx".replace(" ", "_")
            s2.download_button("⬇️ Scarica Excel", db.ordine_excel(ss.testata, righe), file_name=nome,
                               mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                               disabled=not righe, use_container_width=True)
            if ss.ordine_id and st.button("➕ Chiudi e inizia un nuovo ordine", use_container_width=True):
                reset_ordine()
                st.rerun()


# ================================================================== DA LISTA UTENZE
COLONNE_SEZ = {
    "inverter": ["codice", "descrizione", "potenza", "n_coll", "note"],
    "brushless": ["codice", "descrizione", "potenza", "n_coll", "cod_azionamento", "note"],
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

    st.markdown("**Inverter**")
    c1, c2 = st.columns(2)
    inv = kw[(kw["sezione"] == "Driver") & ~kw["categoria"].str.contains("accessori|S200|S120", case=False)]
    s["inv_famiglia"] = _sel_famiglia(c1, "Tipo di inverter", fam(inv), s["inv_famiglia"], "imp_inv_fam",
                                      help="La taglia (kW) viene scelta in automatico per ogni motore")
    acc = kw[kw["categoria"].str.contains("G120 accessori", case=False)]
    s["inv_accessori"] = c2.multiselect("Accessori per ogni inverter (scelti per taglia)", fam(acc),
                                        [f for f in s["inv_accessori"] if f in fam(acc)], key="imp_inv_acc")
    c1, c2, c3 = st.columns([2, 1, 2])
    disp = cat[cat["famiglia"].str.contains("BOP", case=False)]
    s["inv_display_codice"] = _sel_articolo(c1, "Display inverter", disp, s["inv_display_codice"], "imp_disp",
                                            nessuno=True)
    s["inv_display_ogni"] = c2.number_input("1 display ogni … inverter", 0, 50, int(s["inv_display_ogni"]),
                                            key="imp_disp_ogni", help="0 = nessun display")
    cu = cat[cat["famiglia"].str.contains("control unit", case=False) & cat["categoria"].str.contains("G120")]
    s["inv_cu_codice"] = _sel_articolo(c3, "Control unit per ogni inverter", cu, s["inv_cu_codice"], "imp_cu",
                                       nessuno=True, help="Serve solo se usi i power module PM240-2")

    st.markdown("**Brushless**")
    c1, c2 = st.columns(2)
    bl = kw[kw["categoria"].str.contains("S200 driver|S120 driver", case=False)]
    s["bl_famiglia"] = _sel_famiglia(c1, "Tipo di azionamento", fam(bl), s["bl_famiglia"], "imp_bl_fam",
                                     help="Se la lista utenze riporta il codice azionamento, si usa quello")
    blacc = kw[kw["categoria"].str.contains("S200 accessori|S120 accessori", case=False)]
    s["bl_accessori"] = c2.multiselect("Accessori per ogni azionamento (scelti per taglia)", fam(blacc),
                                       [f for f in s["bl_accessori"] if f in fam(blacc)], key="imp_bl_acc")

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
        ss.lu_commessa = c1.text_input("Commessa", ss.lu_commessa, key=f"lu_comm_{ss.lu_id}")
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
    if righe_ord and ss.get("lu_salvato") != firma:
        if ss.get("lu_ordine_id") is None:  # stessa lista già caricata in passato? aggiorno quell'ordine
            ss.lu_ordine_id = db.trova_ordine(C, testata["commessa"], testata["note"])
        if ss.lu_ordine_id:  # se l'ordine era già stato inviato, non lo riporto in bozza
            testata["stato"] = db.leggi_ordine(C, ss.lu_ordine_id)[0]["stato"]
        ss.lu_ordine_id = db.salva_ordine(C, testata, righe_ord, ss.lu_ordine_id)
        ss.lu_salvato = firma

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
                 ("Ordine", f"#{ss.lu_ordine_id} · {len(righe_ord)} articoli, {pezzi} pezzi")])
        st.success(f"✅ **Ordine #{ss.lu_ordine_id} pronto e salvato** — commessa **{testata['commessa']}**"
                   f"{' · ' + testata['impianto'] if testata['impianto'] else ''} · "
                   f"{len(righe_ord)} articoli, {pezzi} pezzi")
        imp = db.leggi_impostazioni(C, distinta.DEFAULT)
        relatore = st.text_input("Relatore (compare nei documenti)", imp.get("relatore", ""), key="lu_relatore",
                                 placeholder="es. Mario Rossi")
        if relatore != imp.get("relatore", ""):  # lo ricordo per le prossime commesse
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
        st.button("🛒 Aggiungi altro all'ordine a mano", on_click=apri_ordine_lista_nel_carrello,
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
    elenco = db.elenco_ordini(C)
    if elenco.empty:
        st.info("Nessun ordine salvato.")
        return

    f1, f2 = st.columns([2, 1])
    cerca = f1.text_input("🔎 Cerca commessa / impianto")
    stati = f2.multiselect("Stato", db.STATI)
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
                       "creato_il": "Creato", "modificato_il": "Modificato"},
    )
    if vis.empty:
        return

    scelte = {f"#{r.id} · {r.commessa} · {r.impianto or ''} ({r.stato})": int(r.id) for r in vis.itertuples()}
    sel = st.selectbox("Apri ordine", list(scelte))
    oid = scelte[sel]
    testata, righe = db.leggi_ordine(C, oid)

    with st.container(border=True):
        st.markdown(
            f"### Ordine #{oid} – {html.escape(testata['commessa'])}\n"
            + "".join(f"<span class='tag'>{html.escape(str(v or '—'))}</span>"
                      for v in (testata["stato"], testata["impianto"], testata["richiedente"],
                                "creato " + testata["creato_il"])),
            unsafe_allow_html=True,
        )
        if testata["note"]:
            st.caption(testata["note"])
        st.dataframe(pd.DataFrame(righe)[["categoria", "modello", "codice", "quantita", "note"]],
                     hide_index=True, use_container_width=True)

        a1, a2, a3, a4 = st.columns(4)
        a1.button("✏️ Modifica", use_container_width=True, on_click=apri_in_carrello, args=(testata, righe, oid))
        a2.button("📄 Duplica come nuovo", use_container_width=True, on_click=apri_in_carrello,
                  args=(testata, righe, None))
        a3.download_button("⬇️ Excel", db.ordine_excel(testata, righe),
                           file_name=f"Ordine_{oid}_{testata['commessa']}.xlsx".replace(" ", "_"),
                           use_container_width=True)
        with a4.popover("⋯ Altro", use_container_width=True):
            nuovo = st.selectbox("Cambia stato", db.STATI, index=db.STATI.index(testata["stato"])
                                 if testata["stato"] in db.STATI else 0, key=f"stato_{oid}")
            if st.button("Aggiorna stato", key=f"agg_{oid}"):
                db.cambia_stato(C, oid, nuovo)
                st.rerun()
            st.divider()
            conferma = st.checkbox("Confermo l'eliminazione", key=f"conf_{oid}")
            if st.button("🗑️ Elimina ordine", disabled=not conferma, key=f"del_{oid}"):
                db.elimina_ordine(C, oid)
                if ss.ordine_id == oid:
                    reset_ordine()
                st.rerun()


# ================================================================== CATALOGO
def pagina_catalogo():
    st.title("Catalogo articoli")
    st.caption("Modifica direttamente nella tabella; aggiungi righe in fondo. Togli la spunta **Attivo** "
               "per nascondere un articolo dagli ordini senza cancellarlo. Poi premi **Salva catalogo**.")
    cat = db.catalogo(C, solo_attivi=False)

    cerca = st.text_input("🔎 Filtra", placeholder="modello, codice, famiglia…")
    if cerca:
        m = cerca.lower()
        mask = cat[["sezione", "categoria", "famiglia", "modello", "codice"]].apply(
            lambda s: s.str.lower().str.contains(m, regex=False)).any(axis=1)
        st.info("Con un filtro attivo la tabella è in sola lettura: toglilo per modificare.")
        st.dataframe(cat[mask].drop(columns=["id", "taglia_min", "taglia_max", "taglia_unita"]),
                     hide_index=True, use_container_width=True)
    else:
        sezioni = sorted(set(cat["sezione"]) | {"Hardware", "Driver", "Schede I/O", "Altro"})
        ed = st.data_editor(
            cat.drop(columns=["id", "taglia"]), num_rows="dynamic", hide_index=True, use_container_width=True, height=560,
            key="editor_catalogo",
            column_config={
                "sezione": st.column_config.SelectboxColumn("Sezione", options=sezioni, required=True),
                "categoria": st.column_config.TextColumn("Categoria"),
                "famiglia": st.column_config.TextColumn("Famiglia"),
                "modello": st.column_config.TextColumn("Modello", required=True, width="large"),
                "codice": st.column_config.TextColumn("Codice", required=True),
                "taglia_min": st.column_config.NumberColumn("Taglia da", format="%g",
                                                            help="Lascia vuoto: la ricavo dal nome"),
                "taglia_max": st.column_config.NumberColumn("Taglia a", format="%g"),
                "taglia_unita": st.column_config.SelectboxColumn(
                    "Unità taglia", options=["", "kW", '"', "canali", "porte", "MB", "m"]),
                "attivo": st.column_config.CheckboxColumn("Attivo", default=True),
            },
        )
        b1, b2 = st.columns([1, 3])
        if b1.button("💾 Salva catalogo", type="primary"):
            db.salva_catalogo(C, ed)
            ss.pop("editor_catalogo", None)
            st.toast("Catalogo salvato", icon="💾")
            st.rerun()
        if b2.button("📏 Ricalcola tutte le taglie dai nomi",
                     help="Sovrascrive le taglie inserite a mano con quelle lette dal nome del modello"):
            db.ricalcola_taglie(C)
            ss.pop("editor_catalogo", None)
            st.rerun()

    c1, c2 = st.columns(2)
    with c1, st.container(border=True):
        st.markdown("**Aggiorna da una matrice Excel**")
        st.caption("Legge i fogli Database_hardware, Database_driver e Database_schede_siemens "
                   "e aggiunge solo gli articoli nuovi.")
        up = st.file_uploader("Matrice .xlsm / .xlsx", type=["xlsm", "xlsx"], key="up_catalogo")
        if up is not None and st.button("Importa articoli nuovi"):
            nuovi, letti = db.aggiorna_catalogo_da_matrice(C, up)
            st.success(f"Letti {letti} articoli, aggiunti {nuovi} nuovi.")
    with c2, st.container(border=True):
        st.markdown("**Esporta catalogo**")
        st.caption("CSV con separatore ; apribile in Excel.")
        st.download_button("⬇️ Scarica CSV", cat.drop(columns="id").to_csv(sep=";", index=False).encode("utf-8-sig"),
                           file_name="catalogo.csv", mime="text/csv")


{PAG_LISTA: lambda: pagina_lista(), PAG_ORDINE: pagina_ordine,
 PAG_STORICO: pagina_storico, PAG_CATALOGO: pagina_catalogo}[pagina]()
