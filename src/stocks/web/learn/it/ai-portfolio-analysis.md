---
id: ai-portfolio-analysis
path: start
title: IA per analizzare il portafoglio: cosa fa bene e cosa no
minutes: 5
as_of: 2026-12-03
published: 2026-12-03
terms: diversification, cost_basis, fifo, investment_thesis
app: profile?tab=mcp
slug: ia-per-analizzare-il-portafoglio
description: Cosa può fare ChatGPT o Claude con il tuo portafoglio, dove sbaglia se incolli solo le posizioni e come collegarlo ai tuoi dati reali con MCP.
---
Incollare il portafoglio in ChatGPT o in Claude e chiedere un parere è allettante. A volte funziona, a volte arriva una risposta convincente costruita su numeri inventati. La differenza sta nel da dove prende le cifre.

## Cosa fa bene
- **Spiegare.** Cos'è il TWR, perché il tuo ETF ha una commissione, cosa cambia la regola dei due mesi.
- **Riassumere.** Una trimestrale, una notizia, quello che ha detto un'azienda nella sua presentazione.
- **Discutere un'idea.** Dagli la tua tesi su un titolo e chiedigli di trovarne i punti deboli.
- **Mettere in ordine.** Con dati completi, vedere cosa pesa troppo o quale settore si ripete.

## Dove sbaglia
- **Prezzi.** Senza una fonte in tempo reale usa quelli che ricorda, che possono avere mesi. Con le quantità e senza prezzi non può calcolare quanto pesa ogni posizione.
- **Il tuo costo reale.** Non sa in che ordine hai comprato, quindi non può fare il **FIFO**, e senza FIFO non c'è una plusvalenza fiscale corretta.
- **Valute.** Mescola dollari ed euro se non gli dai il cambio di ogni data.
- **Sicurezza.** Un tono sicuro non rende giusta una cifra. Se ti dice dove andrà un titolo, diffida.

## La soluzione: fargli leggere i tuoi dati
L'IA ci azzecca quando non deve ricordare né stimare, ma chiedere a uno strumento che calcola. A questo serve **MCP** (Model Context Protocol), uno standard aperto per collegare un assistente a una fonte di dati. L'assistente fa la domanda, lo strumento restituisce la cifra calcolata e l'IA la spiega.

Così "quanto pagherei se vendo metà delle mie Apple?" non si risponde a memoria: si calcola con i tuoi acquisti reali, in euro e con il FIFO.

## Come collegarlo
In MyBrainStock vai su **Profilo → MCP**, scegli la tua app e copia l'indirizzo del connettore.
- **Claude** (web o desktop): Personalizza → Connettori → + Aggiungi → Aggiungi connettore personalizzato, e incolla lì l'indirizzo (non in una chat). Va bene qualsiasi piano, anche gratuito.
- **ChatGPT:** solo su Business, Enterprise o Edu, dal web: Plugin → + → Aggiungi server MCP personalizzato.
- **Codex, Cursor, VS Code o Gemini CLI:** la scheda ti dà la riga o il blocco esatto da incollare.

Quando colleghi vedi quali dati chiede. Di base può solo **leggere**. Per fargli registrare operazioni devi spuntare la casella di scrittura, e anche allora ti mostra ogni modifica prima di farla. Puoi scollegarlo quando vuoi.

## Domande che funzionano
- Quale posizione pesa di più e quanto ha reso quest'anno?
- Se vendo oggi i titoli in perdita maggiore, quanto compenso in dichiarazione?
- Quanto del mio portafoglio dipende dal dollaro?
- Rivedi la mia tesi su questo titolo con gli ultimi risultati.

## Il limite
Nemmeno un'IA collegata ai tuoi dati è un consulente. Ti dà cifre corrette e argomenti per ragionare; la decisione di comprare o vendere è tua.

MyBrainStock ha questo assistente dentro l'app, con il portafoglio già letto, e lo offre anche come connettore MCP da usare dalla tua IA di sempre.
