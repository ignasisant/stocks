# Script style guide (guion.md)

## Historia en 2D (formato por defecto)
Plantilla: `assets/templates/guion_historia.md` (`init` la copia). Estructura con promesa y pago:
1. **Gancho** (0–2 s): tensión en una frase, personajes en situación. Tres candidatos (`ganchos.md`).
2. **Por qué te afecta** (2–7 s).
3. **Cuerpo**: un punto por escena, un corte o un giro cada 3–5 s (`check` avisa a partir de 5 s).
4. **Pago de la promesa**: lo que el gancho prometió, a la vista.
5. **Cierre**: aquí aparece la marca por primera vez (logo, nombre, CTA «Gratis, en mybrainstock.com.») y
   la última frase es «Síguenos para más.». Una sola petición.

Reglas de escritura que `check` comprueba:
- Cada frase es una entrada de `frases:` con su pausa; la narración y los subtítulos salen de ahí.
- Tras cada cifra, pausa: la frase acaba ahí o lleva coma («cae un 20 %?», «son 12.000 €. Con el…»). La
  unidad cuenta con la cifra («1,8 % al año.», «31 de diciembre,»).
- Sin «IA»: «asistente». Sin enlace ni marca antes del cierre.
- Una frase de dos palabras o menos pasa una toma de cada diez: mejor dentro de una frase más larga, salvo
  que sea el grito de un personaje (`voz:` + `emocion:`).
- Los dos puntos se escriben y se ven; la voz los dice como coma.

Texto de la app en pantalla: una cifra grande por plano. Las tablas reales no se leen en un móvil.

Lo que sigue describe la variante de grabación de la app.

## Structure
1. **Gancho** (3–5 s, `title` card): what changes and for whom. One sentence.
2. **One scene per feature** (3–4 max): what it is → where it is → what it gives the user.
3. **Además** (`card` with items): everything else worth a mention, one line each.
4. **Cierre** (`outro`): where to find it / next step.

## Word budget — the script rules the duration
- Spanish narration ≈ 2.3–2.5 words/s → **60 s ≈ 135–140 words in total**, cards included.
- `release.py check` counts words against `max_duration × words_per_second × 0.92` (room for the lead,
  tail and crossfades). Over budget → cut words, never speed up the voice.
- A feature scene is usually 18–28 words (7–11 s).

## Language
- User language, not developer language: "mi cartera", "la ficha de la acción", not component, library,
  ticket, branch or class names.
- Short sentences, present tense, active voice. One idea per sentence.
- Name the UI exactly as the user sees it ("pestaña Envíos", "botón Exportar").
- Numbers and acronyms are written normally; pronunciation fixes go in `pronunciacion.yaml`, so the
  subtitles keep the written form.
- Audience is always the public: benefit first, no internal names, no backend detail. Never promise returns or tell anyone what to buy.

## Claims — the script says only what `claims.md` says
`gather` writes `claims.md` (`| id | claim | origin | certainty |`). Each narration sentence is backed by
one or more claims, written in the scene's `claims:` list of `escenas.yaml`, one entry per sentence in
order (`claims: ['-', C1, 'C2,C3']`). `-` is for a question or the outro CTA only. The ids are never
spoken: they live beside the narration, so voice and subtitles are untouched. `release.py check` fails
when a sentence has no entry, cites a missing id or a `baja` claim. The `Claims` column of the table
shown for approval lets the user see where each line comes from.

## What goes in
Classify every change from the PRs / feature description:
| class | in the video? |
|---|---|
| funcionalidad visible | own scene (top 3–4 by user impact) |
| mejora visible | own scene if strong, else "además" |
| corrección de error | "además" only if users noticed the bug |
| cambio interno (refactor, deps, tests, infra) | never, unless asked |
A backend change with no UI that users still benefit from → a `diagram` scene (plan B).

## guion.md template (shown to the user for approval)
```markdown
# <title> — guion (<N> palabras ≈ <S> s)

Fuentes: PR <links>. Entorno: <env>.

| # | Escena | Narración | Claims | En pantalla |
|---|---|---|---|---|
| 1 | Gancho | … | - | Tarjeta de título |
| 2 | <feature> | frase 1. frase 2. | C3 · C4,C7 | <page>, clic en …, zoom a … |
…
Claims usados: <ids, certeza `media` marcada: se miran en la app antes de aprobar>.
Fuera del vídeo: <internal changes left out and why>.
```

## notas_release.md template (post copy)
```markdown
# <title> — notas

Instagram / TikTok (≤40 palabras): <hook + benefit>. mybrainstock.com
Hashtags: #inversión #bolsa #cartera #finanzaspersonales
X (≤280): <one line + link>
LinkedIn (≤80 palabras): <what shipped and why it matters>

Calendario: fila añadida en ~/Movies/mybrainstock-videos/calendario.md (plantilla assets/templates/calendario.md; sin repetir tema ni gancho de los últimos 10; fórmulas en references/ganchos.md).
Publicación (references/publicacion.md): gancho A: … · gancho B (reel de prueba): … · estadísticas a las 48 h: <fecha>

PRs: <owner/repo#n>, …
```
