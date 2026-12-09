# Piano Windows, macOS e Linux

Stato: analisi del codice attivo su F: al 9 dicembre 2026. Windows è l'unico sistema verificato dall'installazione esaminata. Le indicazioni macOS/Linux sono un progetto tecnico da validare con test reali.

## Confine da portare

Il gateway Node/TypeScript implementa coda seriale, API, profili, streaming e cambio backend. Queste logiche possono rimanere comuni. I punti dipendenti dal sistema sono il supervisore, l'albero dei processi, la scoperta delle GPU, i percorsi, gli eseguibili, gli ambienti degli specialisti e il watcher RAG. `ops/stack_runtime.py` usa Windows Job, `CREATE_NO_WINDOW`, path F:, porte fisse e comandi di avvio Windows; gli script `Start-Stack.ps1` e `Stop-Stack.ps1` dipendono da PowerShell e da strumenti Windows. Il file `models.windows.json` non è una configurazione portabile.

L'obiettivo è una sola semantica di orchestrazione con adattatori di piattaforma. Non duplicare la coda o il router per OS. Definire un'interfaccia `ProcessOwner` con start, stop ordinato, attesa dell'uscita e terminazione dell'intero albero; un'interfaccia `ServiceManager` per autostart e stato; un'interfaccia `FileWatcher`; e un rilevatore di hardware. Le implementazioni saranno Windows Job, macOS process group/launchd e Linux process group/systemd. La scelta deve avvenire all'avvio, con test di contratto condivisi.

## Layout e configurazione

Codice immutabile nella directory dell'applicazione; configurazione, stato, cache, log, workspace e modelli in percorsi utente distinti. Usare convenzioni OS: Windows sotto una directory utente/appdata configurabile, macOS sotto Application Support/Caches/Logs, Linux sotto XDG config/state/cache/data. Evitare assunzioni su lettere di unità, separatore, case sensitivity e path con spazi. I path in JSON vanno normalizzati con le librerie del linguaggio e validati contro symlink/junction prima di applicare le policy.

Un manifest comune definisce servizi, profili e capability. Un overlay per OS risolve binari e percorsi; un overlay utente contiene le scelte locali. Il merge deve essere deterministico e mostrare la configurazione effettiva senza segreti. Mantenere i profili esistenti di Windows durante la migrazione: il porting non deve cambiare `auto` o il modello predefinito.

## Runtime e hardware

Windows/Linux NVIDIA: llama.cpp CUDA quando supportato. macOS Apple Silicon: llama.cpp Metal. Linux senza CUDA e Mac Intel richiedono un profilo CPU dichiaratamente lento o una configurazione alternativa. Non inferire `-ngl`, context o cache dalla sola quantità di RAM: usare preset prudenti, poi benchmark locale. Il catalogo deve registrare architettura del binario e compatibilità GGUF; un modello nuovo può richiedere una build recente lasciando intatta quella dei profili già verificati.

Gli specialisti Python hanno dipendenze diverse (ASR, OCR, TTS, omni). Per ciascuno servono matrice di compatibilità, lock per OS/architettura, probe di import e smoke test. Un modulo non disponibile deve risultare `unsupported` con motivo, senza bloccare chat e gateway. Non promettere parità funzionale prima di aver provato modelli e dipendenze su ciascun sistema.

## Sequenza di porting

1. Estrarre dal supervisore le responsabilità comuni: stato, restart limitato, health, gestione log e blocco delle porte.
2. Implementare ownership dell'albero processi per macOS/Linux e testare crash del padre, cancellazione durante caricamento e stop durante streaming. La regola è sempre un backend GPU alla volta.
3. Rendere configurabili percorsi e porte; introdurre overlay OS e migrazione dai path Windows senza alterare l'installazione corrente.
4. Portare watcher RAG: eventi nativi o libreria verificata; mantenere debounce, indicizzazione per root e nessun lavoro durante inattività.
5. Creare installer o script idempotenti per macOS/Linux e procedure di autostart launchd/systemd. Arresto e aggiornamento devono conservare dati e modelli.
6. Provare gateway base, OpenClaw, ACPX, MCP e specialisti in quest'ordine.

## Matrice minima di verifica

| Prova | Windows | macOS Apple Silicon | Linux x64 |
|---|---|---|---|
| Installazione pulita e `doctor` | da automatizzare | da realizzare | da realizzare |
| Un solo backend, cambio, idle unload | base già osservata | test richiesto | test richiesto |
| Streaming, cancellazione, crash padre | test esistenti da rieseguire | test richiesto | test richiesto |
| Policy path e symlink | test Windows presenti | test richiesto | test richiesto |
| RAG e watcher | servizio presente, stato da verificare | test richiesto | test richiesto |
| ACP/MCP/specialisti | prove locali storiche | per capability | per capability |

CI deve eseguire test puramente software su Windows, macOS e Linux a ogni PR. Le prove GPU sono una suite separata su hardware reale, con versione runtime, driver, RAM/VRAM e risultati archiviati. La parità dichiarata nella documentazione deve seguire questa matrice, non precederla.