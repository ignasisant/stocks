# Ganchos: fórmulas para los primeros 2-3 s

Origen: la fórmula del canal de curiosidades (gancho de 0-3 s como pregunta o situación absurda,
título que dice lo mismo, frases cortas), reescrita para producto y finanzas. Son plantillas, no
frases hechas: se copia la estructura, no la frase. El gancho es la escena 1 y lo aprueba el usuario
como cualquier locución (`guion.md`). Registrar el que retuvo en `formato.md` ("Gancho que ganó").

## Reglas (se saltan cuando haya duda, ganan estas)
- Cabe en ≤2 s de voz (≈6-8 palabras) y el primer fotograma ya tiene contenido, nunca una tarjeta en
  blanco: en una historia, los personajes en situación (sin marca: va solo en el cierre, `formato.md`);
  en la variante de grabación, la app.
- El gancho promete algo que el vídeo cumple en la escena 2-3. Si no se cumple, se cambia el gancho.
- Nunca prometer rentabilidad, nunca decir qué comprar o vender, nunca "gana más", "bate al mercado".
- Cada cifra del gancho lleva claim `alta` en `claims.md`. Sin cifra comprobable, gancho de pregunta.
- Miedo a perder y urgencia se permiten (usuario, 2026-12-15) cuando la pérdida es una cifra real o el
  plazo es una fecha real, con claim `alta`: «Estás perdiendo dinero sin darte cuenta» con la inflación
  medida, el 31 de diciembre como plazo fiscal. Sin cifra ni fecha, no.
- Sin "IA" en la locución: "asistente". Sin referencias a otros vídeos: cada vídeo se entiende solo.
- Sin titular arriba de la pantalla (formato.md): el gancho se oye y se ve en la app, no se rotula.

## Fórmulas
1. **Pregunta que el espectador no sabe contestar.** "¿Sabes cuánto rinde de verdad tu cartera?"
   Funciona con conceptos que se creen sabidos (rentabilidad, comisiones, dividendos netos).
2. **Situación reconocible, giro.** "Compraste en tres brokers. ¿Y ahora cuánto tienes?"
   Si [situación]… [pregunta]. La situación es del usuario, no un personaje.
3. **Error común.** "La mayoría mira el precio. Mira esto primero." Solo si el error es verificable
   y no humilla ("la mayoría" sin cifra se queda en pregunta, no se inventa el porcentaje).
4. **Cifra de la propia app.** "Tus comisiones del año, en un número." Cifra que la pantalla muestra
   en vivo con la cuenta de demostración; la cifra de la escena es la de la pantalla, no una inventada.
5. **Antes y después en una frase.** "Un Excel de tres horas. Ahora, un clic." Solo si el antes es
   algo que el producto de verdad evita y se enseña.
6. **Lo que no podías hacer.** "Por fin: tu cartera frente al S&P 500, con tu dinero." Para
   capacidades nuevas (coincide con la barra de las tarjetas de novedades).

## Evitar
- Urgencia falsa ("antes de que sea tarde", sin fecha real), miedo a perder sin cifra, comparativas sin base.
- Jerga en los 2 primeros segundos (TWR, XIRR): la pregunta va en palabras de la calle, el término llega
  en la escena 2.
- Gancho largo con saludo ("Hola, hoy vamos a ver…").
- Repetir tema o gancho de los últimos 10 vídeos: se comprueba en `calendario.md`.

## Tres candidatos, un panel (usuario aprueba el elegido)
- Cada vídeo lleva tres ganchos de fórmulas distintas en `guion.md` («## Ganchos»): la frase dicha y el
  texto en pantalla se escriben por separado (pantalla: 6 palabras o menos, y no repite la frase).
- Los tres pasan por el panel de críticos (espectador, estratega, escéptico; nota de cada uno). Se
  produce la última versión que pasó por el panel: un cambio posterior vuelve al panel.
- `check` avisa si faltan candidatos, si dos comparten fórmula o si no hay línea «Panel:».

## Primer segundo (se comprueba en `check` y `qa`)
- Fotograma 0 completo: personajes en situación, nada entrando en fundido (`intro: false`).
- Voz desde 0,1 s (`lead: 0.1`).
- Un solo texto escrito en pantalla durante el primer segundo, subtítulos aparte, y no contradice la voz.
- La tensión, antes de 2 s.

## Validación del tema
Antes del guion: `validacion_tema.md` en la carpeta del vídeo (plantilla en `assets/templates/`). Varias
cuentas, múltiplo de cada vídeo sobre la mediana de su cuenta, más de 3 veces en 2 cuentas o más. La tabla
se enseña al usuario y se queda en la carpeta: el siguiente vídeo parte de ella.

## Lo que no se usa
`hookscore.py` (skill ig-reel) solo cuenta palabras ASCII y vocabulario inglés: puntuó 30–62 ganchos ya
publicados, y su autor dice que no predice vistas. No decide nada aquí.

## Variante B (reel de prueba)
Mismo vídeo, otra fórmula de esta lista para la primera frase (`publicacion.md`). A y B usan fórmulas
distintas para que la comparación diga algo sobre la fórmula, no solo sobre las palabras.
