---
id: twr-vs-irr
path: returns
title: TWR e IRR: due rendimenti, due domande
minutes: 4
as_of: 2026-10-25
published: 2026-10-25
slug: twr-vs-irr-rendimento-portafoglio
description: Perché il portafoglio può salire dell'8 % e farti perdere soldi: rendimento ponderato per il tempo (TWR) contro IRR, con un esempio.
terms: twr, irr, benchmark, cash_flow
app: portfolio?tab=risk
try: Apri il tuo rendimento: TWR e IRR si somigliano? => portfolio?tab=risk | Se no, cerca il mese in cui hai versato di più. => portfolio?tab=risk
---
Il tuo portafoglio può essere in rialzo dell'8 % e averti comunque fatto perdere soldi. Non è una contraddizione: ci sono due modi di misurare un rendimento, e ognuno risponde a una domanda diversa.

## L'idea
Il **rendimento ponderato per il tempo (TWR)** misura quanto sono andati bene i tuoi investimenti, indipendentemente da quando hai versato o prelevato denaro. Concatena il rendimento di ogni periodo come se il capitale non fosse mai cambiato. Risponde a "ho scelto bene?" ed è quello da confrontare con un indice.

Il **tasso interno di rendimento (IRR)** misura quanto ha reso *il tuo denaro*, tenendo conto di quanto era investito in ogni momento. Un euro che arriva poco prima di un calo pesa più di uno che c'era per il rialzo. Risponde a "quanto ho guadagnato?".

## Un esempio
Ana investe 1.000 €. Nel primo anno il portafoglio sale del 20 % fino a 1.200 €. Incoraggiata, aggiunge altri 10.000 €. Nel secondo anno scende del 10 % e chiude a 10.080 €.

- **TWR**: 1,20 × 0,90 − 1 = **+8 %** in due anni. I suoi titoli sono andati bene nel complesso.
- **IRR**: ha versato 11.000 € e ne ha 10.080. Il suo denaro ha perso circa il **−7,7 % l'anno**, perché quasi tutto è arrivato poco prima del calo.

Entrambi i dati sono corretti. La differenza tra i due è l'effetto di *quando* ha mosso il denaro.

## L'errore comune
Confrontare l'IRR con un indice. Un indice non fa versamenti né prelievi, quindi il confronto corretto è il TWR contro l'indice. L'IRR serve ad altro: capire se le tue decisioni di aggiungere o prelevare hanno aiutato o danneggiato.

Un'altra trappola: annualizzare periodi molto brevi. Un mese a +5 % "annualizzato" è quasi +80 %, un dato che non dice nulla di utile.
