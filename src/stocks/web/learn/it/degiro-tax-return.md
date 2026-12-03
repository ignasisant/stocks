---
id: degiro-tax-return
path: tax-es
title: Azioni DEGIRO e dichiarazione spagnola 2026
minutes: 5
as_of: 2026-12-03
published: 2026-12-03
terms: tax_return, withholding_tax, form_720, fifo
app: import
slug: dichiarare-degiro-spagna
description: Cosa scaricare da DEGIRO, perché la bozza non riporta le tue operazioni, in quali caselle va ogni voce e quando serve il Modelo 720. Per residenti in Spagna.
---
DEGIRO opera in Spagna tramite flatexDEGIRO, una banca tedesca. La conseguenza è diretta: **le tue operazioni non compaiono nella bozza** (borrador) della dichiarazione. Vendite e dividendi li inserisci tu. Questa lezione riguarda la **Spagna**: vale per chi è fiscalmente residente lì.

## Cosa scaricare
- **Il CSV delle transazioni**, in Attività → Transazioni → Esporta. Chiedi il periodo completo, dal primo acquisto: per sapere quali azioni hai venduto, il **FIFO** ha bisogno del prezzo di ogni acquisto, anche di anni fa.
- **Il report annuale**, in Casella → Documenti. Di solito esce tra fine febbraio e inizio marzo. Usalo per far quadrare dividendi e ritenute, non come cifra finale delle plusvalenze: verificala con un calcolo FIFO in euro.
- **L'estratto conto**, per vedere ogni dividendo e la sua ritenuta su righe separate.

## Cosa devi controllare tu
- **Le commissioni contano.** Quello che hai pagato per comprare si somma al costo; quello che hai pagato per vendere si sottrae dall'incasso. Il CSV le riporta in una colonna a parte.
- **Il cambio, operazione per operazione.** DEGIRO converte al momento (AutoFX) e il CSV riporta il tasso applicato e il valore in euro di ogni operazione. Usa quel valore alla sua data, mai il cambio del 31 dicembre.
- **I dividendi, al lordo.** In dichiarazione va l'importo prima delle ritenute. Quanto trattenuto dal paese d'origine (il 15 % negli Stati Uniti con il W-8BEN) si recupera con la **deduzione per doppia imposizione**. Se incassi dividendi di società spagnole, controlla nel report se è stato trattenuto il 19 %: in tal caso, anche quella ritenuta si sottrae.

## Un esempio
Compri 20 azioni a 100 $ (2.000 $) con l'euro a 1,08 $: sono 1.851,85 €, più 2 € di commissione, **1.853,85 €** di costo. Le vendi a 110 $ (2.200 $) con l'euro a 1,10 $: 2.000,00 €, meno 2 € di commissione, **1.998,00 €**.

In dollari hai guadagnato il 10 %. La plusvalenza che dichiari è di **144,15 €**, il 7,8 %: il dollaro si è deprezzato mentre avevi le azioni, e anche le commissioni sottraggono.

## Dove va in dichiarazione
Le caselle sono quelle del modello della Renta 2025; controlla la numerazione quando esce quello del 2026.
- **Vendite:** plusvalenze e minusvalenze da cessione di azioni quotate. Una riga per titolo, con incasso e costo, in euro.
- **Dividendi:** casella **0029**, al **lordo**.
- **Ritenute estere:** casella **0588**, deduzione per doppia imposizione internazionale, fino al limite della convenzione.

## Il Modelo 720
I tuoi titoli sono custoditi fuori dalla Spagna e DEGIRO non presenta il 720 al posto tuo. Se il tuo **blocco di titoli** all'estero, sommando tutti i broker, supera i **50.000 €** al 31 dicembre, presentalo entro il **31 marzo**.

## L'errore tipico
Copiare il risultato che mostra il portafoglio di DEGIRO. Quella cifra non segue l'ordine FIFO lotto per lotto richiesto dal fisco spagnolo, e mescola quello che hai venduto con quello che hai ancora.

MyBrainStock importa il CSV delle transazioni di DEGIRO e fa questi calcoli: FIFO, euro al cambio di ogni operazione, commissioni dentro il costo, la regola dei due mesi e il lordo di ogni dividendo con la sua ritenuta. È un aiuto per preparare la dichiarazione, non consulenza fiscale: se il tuo caso è complesso, rivolgiti a un consulente.
