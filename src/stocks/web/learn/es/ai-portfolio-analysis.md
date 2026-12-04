---
id: ai-portfolio-analysis
path: start
title: IA para analizar tu cartera: qué hace bien y qué no
minutes: 5
as_of: 2026-12-03
published: 2026-12-03
terms: diversification, cost_basis, fifo, investment_thesis
app: profile?tab=mcp
slug: ia-para-analizar-tu-cartera
description: Qué puede hacer ChatGPT o Claude con tu cartera, dónde se equivoca si solo le pegas tus posiciones y cómo conectarlo a tus datos reales con MCP.
---
Pegar tu cartera en ChatGPT o en Claude y pedirle una opinión es tentador. A veces sale bien y a veces sale una respuesta convincente con números inventados. La diferencia está en de dónde saca las cifras.

## Lo que hace bien
- **Explicar.** Qué es el TWR, por qué tu ETF cobra comisión, qué cambia la regla de los dos meses.
- **Resumir.** Unos resultados trimestrales, una noticia, lo que dijo una empresa en su presentación.
- **Discutir una idea.** Darle tu tesis sobre una acción y pedirle que busque los puntos débiles.
- **Ordenar.** Si le das los datos completos, ver qué pesa demasiado o qué sector se repite.

## Dónde se equivoca
- **Precios.** Sin una fuente en vivo usa los que recuerda, que pueden tener meses. Con cantidades y sin precios no puede calcular cuánto pesa cada posición.
- **Tu coste real.** No sabe en qué orden compraste, así que no puede hacer **FIFO**, y sin FIFO no hay ganancia fiscal correcta.
- **Divisas.** Mezcla dólares y euros si no le dices el cambio de cada fecha.
- **Aplomo.** Un tono seguro no significa que la cifra esté bien. Si te dice adónde va a ir una acción, desconfía.

## La solución: que lea tus datos
La IA acierta cuando no tiene que recordar ni estimar, sino preguntar a una herramienta que calcula. Para eso existe **MCP** (Model Context Protocol), un estándar abierto para conectar un asistente a una fuente de datos. El asistente hace la pregunta, la herramienta devuelve la cifra calculada y la IA la explica.

Así, "¿cuánto pagaría si vendo la mitad de mis Apple?" no se responde de memoria: se calcula con tus compras reales, en euros y por FIFO.

## Cómo conectarlo
En MyBrainStock, ve a **Perfil → MCP**, elige tu app y copia la dirección del conector.
- **Claude** (web o escritorio): Personalizar → Conectores → + Añadir → Añadir conector personalizado, y pega ahí la dirección (no en un chat). Vale cualquier plan, también el gratuito.
- **ChatGPT:** solo en Business, Enterprise o Edu, desde la web: Complementos → + → Añadir servidor MCP personalizado.
- **Codex, Cursor, VS Code o Gemini CLI:** la pestaña te da la línea o el bloque exacto que pegar.

Al conectar ves qué datos pide. Por defecto solo puede **leer**. Para que pueda registrar operaciones tienes que marcar la casilla de escritura, y aun así te enseña cada cambio antes de hacerlo. Puedes desconectarlo cuando quieras.

## Preguntas que funcionan
- ¿Qué posición pesa más y cuánto ha aportado este año?
- Si vendo hoy las acciones que más han perdido, ¿cuánto compenso en la renta?
- ¿Cuánto de mi cartera depende del dólar?
- Revisa mi tesis sobre esta acción con sus últimos resultados.

## El límite
Ni una IA conectada a tus datos es un asesor. Te da cifras correctas y argumentos para pensar; la decisión de comprar o vender es tuya.

MyBrainStock trae este asistente dentro de la app, con tu cartera ya leída, y lo ofrece también como conector MCP para usarlo desde tu IA de siempre.
