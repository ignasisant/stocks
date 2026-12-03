---
id: degiro-tax-return
path: tax-es
title: Cómo declarar DEGIRO en la Renta 2026
minutes: 5
as_of: 2026-12-03
published: 2026-12-03
terms: tax_return, withholding_tax, form_720, fifo
app: import
slug: declarar-degiro-renta
description: Qué descargar de DEGIRO, por qué el borrador no trae tus operaciones, en qué casillas va cada cosa y cuándo toca el modelo 720. Con ejemplo.
---
DEGIRO opera en España a través de flatexDEGIRO, un banco alemán. Eso tiene una consecuencia directa: **tus operaciones no aparecen en el borrador** de la renta. Ventas y dividendos los metes tú. Estos son los pasos.

## Qué descargar
- **El CSV de transacciones**, en Actividad → Transacciones → Exportar. Pide el periodo completo, desde tu primera compra: para saber qué acciones vendiste, **FIFO** necesita el precio de cada compra, aunque sea de hace años.
- **El informe anual**, en Buzón → Documentos. Suele publicarse entre finales de febrero y principios de marzo. Úsalo para cuadrar dividendos y retenciones, no como cifra final de ganancias: compruébala con un cálculo FIFO en euros.
- **El estado de cuenta**, para ver cada dividendo y su retención por separado.

## Lo que tienes que mirar tú
- **Las comisiones cuentan.** Lo que pagaste al comprar suma al coste; lo que pagaste al vender resta de lo que recibiste. El CSV las trae en su propia columna.
- **El cambio de divisa, por operación.** DEGIRO convierte al momento (AutoFX) y el CSV apunta el tipo aplicado y el valor en euros de cada operación. Usa ese valor de cada fecha, nunca el cambio del 31 de diciembre.
- **Los dividendos, en bruto.** En la renta va el importe antes de retenciones. Lo que retuvo el país de origen (el 15 % en EE. UU. con el W-8BEN) se recupera con la **deducción por doble imposición**. Si cobras dividendos de empresas españolas, mira en el informe si se retuvo el 19 %: si es así, esa retención también se resta.

## Un ejemplo
Compras 20 acciones a 100 $ (2.000 $) con el euro a 1,08 $: son 1.851,85 €, más 2 € de comisión, **1.853,85 €** de coste. Las vendes a 110 $ (2.200 $) con el euro a 1,10 $: 2.000,00 €, menos 2 € de comisión, **1.998,00 €**.

En dólares ganaste un 10 %. La ganancia que declaras es de **144,15 €**, un 7,8 %: el dólar se abarató mientras tenías las acciones, y las comisiones también restan.

## Dónde va en la renta
Las casillas son las del modelo de la Renta 2025; comprueba la numeración cuando salga el de 2026.
- **Ventas:** ganancias y pérdidas patrimoniales por transmisión de acciones admitidas a negociación. Una línea por valor, con lo que recibiste y lo que pagaste, en euros.
- **Dividendos:** casilla **0029**, por el **bruto**.
- **Lo retenido fuera:** casilla **0588**, deducción por doble imposición internacional, hasta el límite del convenio.

## El modelo 720
Tus valores están custodiados fuera de España y DEGIRO no presenta el 720 por ti. Si tu **bloque de valores** en el extranjero, sumando todos tus brókers, supera los **50.000 €** a 31 de diciembre, preséntalo antes del **31 de marzo**.

## El error típico
Copiar el resultado que enseña la cartera de DEGIRO. Esa cifra no sigue el orden FIFO lote a lote que pide Hacienda, y mezcla lo que vendiste con lo que todavía tienes.

MyBrainStock importa el CSV de transacciones de DEGIRO y hace estos cálculos: FIFO, euros al cambio de cada operación, comisiones dentro del coste, la regla de los dos meses y el bruto de cada dividendo con su retención. Es una ayuda para preparar la declaración, no asesoramiento fiscal: si tu caso es complejo, consulta a un asesor.
