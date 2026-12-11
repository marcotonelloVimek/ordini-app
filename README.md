# Ordini Materiale – app Streamlit

Sostituisce il foglio **Ordini** della matrice Excel (`matrice_spirale_*.xlsm`): niente più tendine a cascata nei fogli e niente macro Esporta/Decrementa.

## Avvio

**Su Streamlit Cloud:** carica questi file in un repository GitHub, poi su share.streamlit.io → *New app* →
scegli il repository e il file `ordini-app.py` (Python 3.12). Nei *Secrets* dell'app copia le voci di
`.streamlit/secrets.toml.example` (le stesse di Collaudi).

**In locale:**
```bash
pip install -r requirements.txt
streamlit run ordini-app.py
```
Senza Secrets l'app parte senza login e salva in `dati/ordini.db`.

## Collegamento con Timbra (come Collaudi)

- **Login** con gli stessi utenti e password di Timbra; da Timbra si entra già autenticati (pagina
  «📦 Ordini materiale» di Timbra, collegamento firmato con la chiave condivisa, valido 10 minuti).
- **Commesse di Timbra**: la commessa della lista utenze viene riconosciuta da sola (anche se scritta
  diversamente, es. 079626 ↔ C079626) e nell'ordine manuale si sceglie dall'elenco.
- **Permessi**: fanno ordini l'admin, Ufficio Tecnico, Automazione e Acquisti (si cambia con
  `[permessi] aree_scrittura`) e scelgono lo stato Bozza / Inviato / Annullato. Il **Magazzino** non fa ordini:
  nello *Storico ordini* segna, **riga per riga**, quanti pezzi sono arrivati in sede, il giorno e una nota; lo
  stato diventa da solo *Ricevuto parziale* o *Ricevuto*. Ogni registrazione resta nella storia dell'ordine con chi
  l'ha fatta (aree del magazzino: `[permessi] aree_stato`). Gli altri consultano.
- **Catalogo** diviso in **Elettrico / Meccanico / Software** → gruppo → tipo di componente. Lo gestisce
  l'**ufficio Acquisti** (e l'admin; si cambia con `[permessi] aree_catalogo`): crea articoli (anche con la maschera
  «➕ Nuovo articolo»), aggiunge gruppi e tipi nuovi, tiene produttore, fornitore, codice fornitore, UM, prezzo,
  tempi di consegna, stato (Attivo / In esaurimento / Fuori produzione) con l'articolo sostitutivo e se l'articolo
  serve per le commesse, per l'azienda o per entrambe. Ogni modifica registra chi e quando. Gli articoli fuori
  produzione non si possono più ordinare. Si esporta in Excel e si reimporta per aggiornare (basta Codice + le
  colonne da cambiare). Gli altri lo consultano.
- **Ordini per l'azienda**: nella commessa si sceglie «🏢 Azienda (senza commessa)»; il carrello propone gli articoli
  per l'azienda e lo storico li filtra a parte. L'Excel dell'ordine riporta fornitore, prezzo e importo.
- **Scheda di collaudo**: caricando la lista utenze, Ordini salva anche i dati tecnici (PLC/HMI, driver con IP,
  schede I/O, lista I/O, emergenze, tensione di rete) nella tabella `dati_tecnici`. L'app **Collaudi** li legge
  (token di sola lettura di questo database, sezione `[ordini]` nei suoi Secrets) e crea la scheda già compilata.
- **Cavi dei brushless**: si prendono i codici scritti nella colonna «Cavo» della lista utenze; se c'è solo la
  lunghezza, il cavo si sceglie per lunghezza (il più corto che basta) e della stessa serie dell'azionamento
  (S200 o S120). Nel catalogo la lunghezza dei cavi va nella taglia con unità «m» (colonna «Lunghezza (m)» del
  modello Excel).
- **Archivio su Turso**: ordini e catalogo non si perdono ai riavvii di Streamlit Cloud.
  Backup e ripristino da «💾 Archivio e backup».

## Come si usa

**🧩 Configuratore** – scegli il tipo (Inverter, Azionamento brushless…), quanti e la potenza del motore,
spunta i pezzi che vuoi (driver, control unit, filtro, reattanza, resistenza, motore, memoria SD, BOP…):
l'app mostra la composizione con i codici della taglia giusta e la manda nel carrello. Nella scheda
**Quadro elettrico** i componenti sono divisi per tipo (sezionatore, magnetotermici, salvamotori,
teleruttori, alimentatori 24V, morsetti…). In **Regole delle composizioni** si decide di quali pezzi è fatto
ogni tipo e come si sceglie ogni pezzo (per taglia, uno per unità, uno ogni N): le stesse regole valgono
per l'ordine dalla lista utenze (es. motore preso dal codice in lista utenze, BOP ogni 5 inverter).

**🗂️ Catalogo** – diviso per gruppo (Inverter, Azionamenti brushless, PLC, Schede I/O, Pannello, Rete,
Quadro elettrico) e per tipo di componente. Motori, servomotori, cavi e componenti del quadro si
caricano anche da Excel con il «Modello Excel da compilare».


**📄 Ordine da lista utenze** (la strada consigliata: non serve fare nulla)

Carica la lista utenze (il PDF così com'è, oppure l'Excel originale): **l'ordine si crea e si salva da solo**
nello storico, con commessa e cliente letti dal file, e compare il bottone *Scarica l'ordine in Excel*.
Se ricarichi la stessa lista, l'app aggiorna lo stesso ordine invece di crearne un altro.

Con *Scarica documenti commessa* ottieni un unico Excel, pronto da stampare in PDF, con i fogli:
- **Ordini** – tutto il materiale con le quantità;
- **Hardware** – pannello, SD, switch, PLC e accessori;
- **Driver** – una scheda per ogni inverter/brushless con indirizzo IP (.11, .12… e i brushless dalla
  decina successiva), safety, componente e accessori (BOP ogni 5 inverter, filtri…);
- **IO_<macchina>** – una pagina per ogni scheda I/O con indirizzi (%E50.0…, %A50.0…), nome, tipologica,
  note, fusibile: prima i segnali standard della macchina (le utenze che corrispondono, es. stato linea,
  pompa olio, usano quei canali), poi le utenze con i gruppi che partono da un byte nuovo, le emergenze
  su una scheda nuova, i canali liberi evidenziati in verde.

Come sceglie i componenti:
   - inverter in base ai kW di ogni motore (es. 0,25 kW → G120C 0,37–0,55 kW), 1 display BOP2 ogni 5 inverter;
   - azionamenti brushless dal codice in lista utenze (o dai kW) + filtro di rete della taglia giusta;
   - schede ingressi/uscite: segnali standard della macchina (spirale/forno) + utenze + emergenze + comandi
     diretti, con 1 canale libero dopo i gruppi grandi e un minimo di canali liberi in fondo (DI 8, DQ 4);
     1 base unit chiara per ogni gruppo di schede;
   - PLC, pannello operatore dai pollici della pagina *Varie*, scheda SD;
   - switch con il numero di porte giusto.
Quello che non è a catalogo (comandi diretti, sicurezza, teleassistenza) compare come avviso.

Se vuoi, sotto c'è *Vuoi controllare o cambiare qualcosa?*: utenze da escludere, quantità, macchina.
Ogni modifica aggiorna subito l'ordine salvato.

Le regole (tipo di inverter, accessori, schede, riserva %, PLC, pannello…) stanno in
*Scelte tecniche*: impostale una volta e premi *Usa sempre queste scelte*.


**🛒 Carrello / ordine manuale**
1. Compila la commessa (obbligatoria), l'impianto e il richiedente.
2. A sinistra filtra per Sezione / Categoria / Famiglia o cerca per modello o codice
   (il codice si trova anche senza spazi: `6ES7131` trova `6ES7 131-...`).
   Con **📏 Scegli per taglia** scrivi la potenza del motore (o i pollici, i canali…) e per ogni famiglia
   resta solo il componente della taglia giusta.
3. Scrivi la quantità nella colonna **Qtà** su tutte le righe che ti servono e premi **Aggiungi al carrello**.
   Se aggiungi un codice già presente, le quantità si sommano (come le macro della matrice).
4. Nel carrello a destra correggi le quantità (0 = togli la riga) e aggiungi note.
5. **Salva ordine** e/o **Scarica Excel**.

Puoi anche inserire un articolo fuori catalogo, oppure importare il foglio *Ordini* di una matrice già compilata.

**📋 Storico ordini**: cerca, apri, cambia stato (Bozza → Inviato → Ricevuto…), modifica, duplica come nuovo ordine, riscarica l'Excel, elimina.

**🗂️ Catalogo**: modifica/aggiungi articoli direttamente in tabella, disattiva quelli da non mostrare più,
controlla/correggi le taglie, importa gli articoli nuovi da una matrice aggiornata, esporta in CSV.

## File

| File | Contenuto |
|---|---|
| `ordini-app.py` | Interfaccia Streamlit |
| `db.py` | Database SQLite, import dalla matrice, export Excel |
| `lista_utenze.py` | Lettura della lista utenze (PDF o Excel) |
| `distinta.py` | Regole di scelta dei componenti dalla lista utenze |
| `io_list.py` | Lista I/O: abbinamento con i segnali standard, canali e indirizzi |
| `standard_io.py` | Segnali standard di spirale e forno (modificabili dall'app) |
| `documenti.py` | Excel dei documenti commessa (Ordini, Hardware, Driver, I/O) |
| `accesso.py` | Login con gli utenti di Timbra, collegamento firmato, permessi (da Collaudi) |
| `archivio.py` | Archivio su Turso o file SQLite locale (da Collaudi) |
| `.streamlit/secrets.toml.example` | Voci da copiare nei Secrets di Streamlit Cloud |
| `stile.py` | Stile grafico Vimek (come Timbra e Collaudi): blu RGB 5;35;65, logo, menu a pulsanti |
| `logo.png` | Logo Vimek orizzontale per i documenti |
| `vimek_logo.png` | Logo Vimek del menu (come Timbra e Collaudi) |
| `struttura.py` | Gruppi e tipi di componente del catalogo (anche Quadro elettrico) |
| `composizioni.py` | Di quali pezzi sono fatti inverter e azionamenti, e come si sceglie ogni pezzo |
| `taglie.py` | Calcolo della taglia (kW, pollici, canali, porte…) dal nome dell'articolo |
| `catalogo_iniziale.csv` | Catalogo di partenza (separatore `;`) |
| `.streamlit/config.toml` | Tema con il blu Vimek |
| `dati/ordini.db` | Solo in locale senza Turso: catalogo e ordini |
