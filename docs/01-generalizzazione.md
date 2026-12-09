# Piano di generalizzazione della suite Local LLM

Stato dell'analisi: 9 dicembre 2026. Fonte: copia operativa locale di `agent-stack-core` su F:, non un audit dell'intero prodotto. Il repository GitHub indicato era vuoto al momento dell'analisi. Questo documento propone come trasformare una installazione personale funzionante in un prodotto installabile; non dichiara che tale trasformazione sia già avvenuta.

## Prodotto da offrire

La promessa utile è: installare un orchestratore locale, collegare uno o più modelli e usare chat, agenti e strumenti attraverso un gateway unico, con limiti di risorse chiari. L'utente deve poter partire con il solo gateway e un modello testuale. OpenClaw, ACPX, RAG, specialisti audio/visione e workflow LangGraph diventano moduli opzionali. Questa scelta deriva dalla struttura attuale: il gateway serializza già la GPU e gestisce i profili, ma l'installazione richiede percorsi assoluti, venv e configurazioni di più client.

Definire tre percorsi d'uso: **base** (gateway + runtime + un modello), **agentico** (OpenClaw + un worker ACP + policy workspace), **completo** (RAG, MCP e specialisti). Ogni percorso deve dichiarare RAM, VRAM, spazio disco e download prima di iniziare. Non scaricare automaticamente pesi molto grandi. Nessun preset deve promettere che un modello da 35B gira bene su qualunque computer.

## Configurazione e primo avvio

Sostituire gli indirizzi personali in `gateway/config/models.windows.json`, `ops/stack_runtime.py`, `agents/registry.json` e negli script MCP con riferimenti risolti da una configurazione utente. Separare: (1) profili e routing versionati; (2) percorsi locali e capacità hardware; (3) segreti in un archivio protetto o variabili d'ambiente; (4) stato, log e indici fuori dal repository. Fornire schema JSON e migrazione di versione, con errore preciso per ogni campo invalido. La configurazione di esempio deve contenere solo valori fittizi.

Un comando `suite doctor` dovrebbe rilevare OS, architettura, memoria, GPU e runtime disponibili, mostrare porte occupate e verificare accesso ai modelli. `suite init` dovrebbe chiedere dove conservare dati e modelli, scegliere un preset e mostrare un riepilogo prima di scrivere. `suite up/status/down` dovrebbe usare sempre lo stesso supervisore. Un test iniziale dovrebbe inviare una richiesta breve e verificare che esista un solo backend. La UI è facoltativa; il percorso CLI deve essere completo e automatizzabile.

Proporre un catalogo modelli dichiarativo con capacità (`text`, `vision`, `tools`), formato, runtime, impronta stimata e argomenti validati. L'utente può importare un GGUF locale o scegliere un modello da un catalogo curato. Ogni download deve avere fonte, revisione, licenza, dimensione e verifica hash; un fallimento riprende nella stessa destinazione. Gli argomenti di llama.cpp avanzati restano disponibili, ma un preset sicuro deve partire con context e slot prudenti.

## Confini del prodotto

Il gateway è il nucleo stabile: endpoint OpenAI compatibile, coda, gestione del backend, timeout, cancellazione e telemetria. OpenClaw, Hermes, OpenCode e Qwen Code sono integrazioni opzionali, soggette alle loro versioni e licenze. Gli MCP vanno dichiarati come adattatori con capacità e permessi richiesti. La policy workspace va creata per l'utente durante il setup, mai pubblicata con le root personali. RAG e specialisti devono poter restare spenti senza causare un fallimento dell'intero prodotto.

L'attuale workflow LangGraph ha una pausa umana esplicita prima di scrivere codice. Conservare questa proprietà, ma presentarla come funzione avanzata e non come prerequisito dell'installazione. I suoi test con gateway simulato non sono una certificazione della qualità del codice generato: la documentazione pubblica deve distinguere prove simulate e prove reali.

## Distribuzione pubblica

Prima di importare il codice su GitHub: inventario di segreti, token, endpoint privati, path personali, log, database, modelli, archivi, backup e documenti dell'utente; conferma delle licenze del codice proprio e delle dipendenze; `.gitignore` e controllo secret scan. Non fare un push integrale della cartella F:. Pubblicare codice e template ripuliti, manifest di dipendenze bloccate, istruzioni di contribuzione e una matrice delle funzioni supportate. Tenere pesi e installer fuori da Git.

La prima release pubblica dovrebbe contenere un quickstart provato su macchina pulita, configurazione di esempio, un profilo piccolo, `doctor`, installazione e rimozione reversibili, e documenti di diagnosi. Evitare di chiamarla versione 1.0 finché un utente esterno non riesce a completare il percorso senza interventi manuali.

## Criteri di accettazione

1. Un nuovo utente installa il percorso base da una clone pulita seguendo un solo quickstart, senza modificare il sorgente.
2. Il setup non contiene alcun percorso, token o dato dell'installazione originale.
3. Il prodotto parte senza OpenClaw, RAG o specialisti; i moduli opzionali si attivano separatamente.
4. Un modello viene caricato, risponde, si scarica per inattività e lascia log utili senza salvare prompt per impostazione predefinita.
5. Errori di download, porta occupata, memoria insufficiente e configurazione invalida indicano una correzione concreta.
6. La disinstallazione non elimina modelli o dati dell'utente senza una scelta esplicita.

Ordine consigliato: inventario e pulizia pubblicabile → separazione configurazione/stato → CLI doctor/init → percorso base → moduli opzionali → prova su macchina pulita. La generalizzazione è completata solo quando questi criteri passano, non quando il repository contiene i file.