# Suite LLM Local

Questo repository raccoglie l'analisi di prodotto e uno snapshot selezionato del codice di orchestrazione della suite locale Windows. Il codice in `legacy-windows/agent-stack-core` proviene dall'installazione operativa del 9 dicembre 2026; contiene ancora percorsi e convenzioni Windows specifici. Non è un installer e non è pronto per l'uso su altre macchine.

## Documenti

- [Generalizzazione](docs/01-generalizzazione.md)
- [Portabilità Windows, macOS e Linux](docs/02-portabilita.md)
- [Qualità e affidabilità](docs/03-qualita-enterprise.md)

## Codice incluso

Lo snapshot comprende gateway, router, RAG, adattatori MCP, specialisti, supervisione, controlli di sicurezza, workflow LangGraph e i relativi test. È una base per inventario, revisione e porting. Prima di distribuire il prodotto vanno estratti i percorsi locali, aggiunte configurazioni di esempio validate e verificate le dipendenze su ciascun sistema operativo.

Non sono inclusi modelli, binari, ambienti Python, configurazioni attive, policy workspace, credenziali, database, log, backup o dati dell'utente. Alcuni test e script dello snapshot dipendono da file esclusi e non sono una suite CI completa. La pubblicazione del codice non equivale a una release installabile.

## Prossimi passi

1. Completare l'inventario dei componenti e la verifica delle licenze.
2. Separare codice, configurazione utente, segreti e stato.
3. Rendere il gateway e il supervisore portabili senza cambiare la semantica della coda GPU.
4. Preparare setup e test da clone pulita su Windows, macOS e Linux.

La licenza del codice del progetto deve essere scelta dal proprietario prima di consentirne il riuso da parte di terzi. Le licenze dei modelli e delle dipendenze sono separate.
