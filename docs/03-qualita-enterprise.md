# Piano di qualità per un prodotto affidabile

Stato: revisione architetturale e campionamento dei file attivi al 9 dicembre 2026. Non è un audit riga per riga né una certificazione di sicurezza. “Enterprise” qui significa comportamento prevedibile, verificabile e mantenibile, con limiti pubblicati; non una promessa commerciale priva di prove.

## Rilievi verificati

Il gateway è concentrato in un singolo `gateway/src/gateway.ts`: API HTTP, autenticazione, coda, ownership del modello, routing `auto`, telemetria e gestione degli errori convivono nello stesso modulo. Esiste anche un pacchetto `router/` con logica di decisione e test. Va accertato quale sia la fonte canonica prima di eliminare codice: oggi una semplificazione cieca rischia di cambiare il routing. Il supervisore gestisce riavvii e Windows Job, ma usa percorsi e ruoli fissi. La policy workspace contiene root duplicate; documenti operativi riportano scelte di default non sempre coincidenti con la configurazione osservata. Durante uno smoke test del 9 dicembre il RAG non è ripartito per un errore di parsing JSON della policy; in una successiva lettura il file risultava parsabile. Serve una prova ripetibile che impedisca di avviare lo stack con una policy malformata e una diagnosi che identifichi il file prima dei restart ripetuti.

La telemetria è già redatta e non registra prompt; il gateway ha test con backend finto, e il workflow LangGraph testa pause e checkpoint. Sono basi valide. Restano da verificare con un inventario completo copertura, gestione di guasti reali, dipendenze, supply chain e qualità degli output degli agenti. “Test verde” e “task riuscito” devono restare due misure distinte.

## Architettura e affidabilità

Separare il gateway in moduli con confini misurabili: configurazione/schema, API e autenticazione, coda, process manager, proxy/streaming, router, telemetria. Mantenere un solo owner della GPU e un solo punto di decisione `auto`. La coda deve avere limite, timeout, cancellazione e ordine documentati. Ogni percorso di errore deve garantire che un backend morto o orfano non venga sostituito da un secondo processo sullo stesso hardware. Definire stati espliciti (`idle`, `loading`, `ready`, `draining`, `stopping`, `failed`) e transizioni testate.

Validare configurazione, policy, path e permessi prima di avviare qualsiasi servizio. Un file malformato deve bloccare l'avvio con un messaggio preciso, non innescare un ciclo di restart. Scrivere stato e checkpoint atomicamente, includendo versione dello schema e procedura di migrazione/rollback. Distinguere liveness da readiness: un gateway vivo con RAG fermo non è una suite pienamente pronta. Esportare uno stato per componente con motivazione, ultimo successo e versione.

Il workflow software richiede revisione umana prima delle scritture: preservarla. Le verifiche degli agenti devono includere diff, test realmente eseguiti e limiti della verifica. Valutare un revisore indipendente per task rischiosi; non certificare un progetto con la sola auto-valutazione dello stesso modello.

## Sicurezza e distribuzione

Threat model pratico: prompt injection via web/RAG/MCP, scritture fuori root, symlink/junction e TOCTOU, SSRF, token locali, esposizione accidentale delle porte, processi figli, dipendenze e file di modello non fidati. Documentare quali vincoli sono policy applicative e quali sono sandbox OS. Testare i dinieghi come parte della CI. Token e chiavi non vanno nei file versionati, nei log o nella command line persistente; usare permessi del filesystem e rotazione. Eseguire scansioni segreti, analisi dipendenze, SBOM, pin delle release e verifica checksum/firma per binari e pesi.

Il repository pubblico deve avere licenza scelta consapevolmente, policy di sicurezza, processo di disclosure, changelog, versionamento semantico, release riproducibili e dipendenze bloccate. Non importare backup, log, profili locali, database, modelli o Excel master. Valutare le licenze dei componenti terzi per ogni preset; il fatto che il codice proprio sia pubblico non concede diritti sui modelli.

## Qualità misurata

Stabilire una baseline prima del refactor: startup, cambio modello, tempo al primo token, prefill/decode, RAM/VRAM, accessi disco, risposta utile, cancellazione, streaming, tool calling, RAG e stabilità dopo crash. Conservare hardware, OS, driver, versione del runtime, quantizzazione, prompt e numero di ripetizioni. Confrontare mediana e dispersione, non un singolo smoke test di quattro token.

Suite di test: unit per router/policy/config; integrazione con backend finto per coda e API; fault injection per processi e timeout; end-to-end con modelli reali e tool; test di migrazione; test di installazione pulita; soak test con carichi alternati. Una matrice di capability permette di distinguere funzione assente, funzione non provata e funzione guasta. CI obbligatoria per il software, laboratorio GPU separato per prestazioni.

## Piano di lavoro e gate

**Fase 0 — inventario.** Classificare ogni file attivo come codice, config, test, documentazione, generato, storico o dato privato. Mappare dipendenze e duplicazioni. Nessuna cancellazione prima di test che preservino il comportamento.

**Fase 1 — sicurezza e integrità.** Rendere impossibile l'avvio con policy invalida, introdurre schema e secret scan, verificare ownership del backend e ripristino dopo crash. Gate: nessun processo orfano, nessuna scrittura fuori root, diagnosi precisa.

**Fase 2 — confini e portabilità.** Isolare moduli del gateway e adattatori OS dietro test di contratto. Gate: parità funzionale Windows e smoke su macOS/Linux senza cambiare routing esistente.

**Fase 3 — esperienza e release.** Installer, doctor, esempi, documentazione coerente, CI multipiattaforma, release firmate e matrice supporto. Gate: installazione da clone pulita e rollback riusciti.

**Fase 4 — qualità operativa.** SLO definiti per disponibilità locale e completamento dei task, dashboard diagnostica senza contenuti sensibili, benchmark ripetibili, prova di durata e revisione esterna. Gate: risultati pubblicati con limiti e regressioni bloccate automaticamente.

L'ordine evita di “ripulire” codice che oggi contiene una regola utile o un controllo di sicurezza. La qualità enterprise arriva quando questi gate sono dimostrati su installazioni indipendenti.