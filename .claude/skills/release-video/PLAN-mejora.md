# Plan de mejora: generación de vídeo y audio (2026-12-14)

Estado: A1–A4 hechos el 2026-12-14 (sección 8); decisiones de la sección 2 tomadas el 2026-12-15; el resto, hecho o descartado el 2026-12-15 (sección 9). Las secciones 3–6 quedan como la propuesta original. Cada punto sale de algo medido en esta máquina o en las cuentas; lo
que es hipótesis externa va marcado como tal.

## 1. Qué se ha medido

| Qué | Dato | Fuente |
|---|---|---|
| Render de vídeo | 77 s para un vídeo de 49 s (0,05 s/frame) | `build.log` de `release_2026-12-analiza-accion` |
| Voz local | ≈6 s por frase de 2,5 s sin carga (RTF 2,5); 32–42 s con la máquina ocupada (RTF 12–16) | benchmark de hoy, load 5,9 |
| Arranque de voz | 17 s por ejecución (imports + modelo) | benchmark |
| Whisper | 1–5 s por pasada; una por toma, otra más si la frase lleva la marca, y una final por frase elegida | benchmark + `phrases.py` |
| Etapa de audio real | ≈13 min de cómputo (14 frases × 4 tomas en 8 min, luego 9 frases más) dentro de una ventana de 35 min: en medio hubo una caída por falta de `num2words` (ya instalado) y otros trabajos | fechas de fichero, `phrases.log` |
| Versiones por vídeo | dinero-trabaja: 15 mp4 en 13,5 h · anime: 12 mp4 en 4 h. Causa de cada versión: sin clasificar | carpetas de release |
| Guion | analiza-accion: 7 versiones en 14 min con el panel de críticos (espectador, estratega, escéptico). Barato. La v7, la que se produjo, no pasó por el panel | `guion_v1…v6.md`, `guion.md` |
| Subtítulos del último vídeo | 3 de 7 escenas con tiempos repartidos por longitud de palabra, no alineados. Una por palabra perdida (rivales); dos porque Whisper escribe «20%» y «MyBrainstock» como una palabra y la voz dice tres (reglas, cierre). Lo segundo pasa en toda cifra y en todo cierre | `timings.json`, `phrases.log` |
| Toma aceptada con palabra perdida | «Tres, ¿y las del mismo sector?» se oyó «y las del mismo sector» y pasó | `phrases.log` |
| Script de audio | `phrases.py` + `detect.py` copiados a mano en 8 carpetas, rutas fijas, texto duplicado (`SCENES` y `NARR`), `/tmp/_take.wav` compartido | carpetas de release |
| Instagram | 12 seguidores. Los cinco reels en 2D desde el 6 de diciembre: 136 · 182 · 176 · 137 · 138 vistas. Los tres anteriores, capturas de la app: 25 · 19 · 22 | perfil público, hoy |
| TikTok | 13 seguidores, 41 «me gusta» | perfil público, hoy |
| Bucle de medida | «resultado a 48 h» vacío en todas las filas; «Gancho que ganó» sin datos | `calendario.md`, `formato.md` |
| Gancho del último vídeo | frame 0 casi vacío; primera palabra a 0,36 s; tres textos a la vez en el primer segundo; la tensión («¿Y si cae?») llega a 2,3 s; la marca a 41 s; tablas de la app con letra ilegible en móvil | frames 0–3 s y hoja del vídeo entero |

Conclusión de la medida: el render no es el cuello (77 s) y el cómputo de audio tampoco es grande
(≈13 min). El tiempo se va en el número de versiones por vídeo, y aún no sé cuántas eran evitables.
Los datos son del build de las 09:20; otra sesión está regenerando ahora el audio de ese vídeo.

## 2. Proceso: lo escrito no es lo que se hace

`SKILL.md`, `formato.md` y `guion.md` describen grabación de la app, voz Edge, 35–45 s y cierre con
móvil. La práctica desde el 6 de diciembre es historia en 2D, voz clonada local, audio por frase y tres
aprobaciones (guion, audio, vídeo). Consecuencias medibles:

- `check` exige `card.phone` en el cierre y `card.shot` en tarjetas: reglas del formato viejo.
- Reglas del formato nuevo que solo viven en notas y nadie comprueba: pausa tras cada cifra, frases de
  4 palabras o más, sin dos puntos, sin «IA», cierre «Síguenos para más», efectos 8 dB bajo la voz,
  enlace solo en el cierre, primer frame con contenido, gancho no repetido en los últimos 10.
- Ninguno de los últimos cinco ganchos usa las seis fórmulas de `ganchos.md`.

**Decisiones del usuario (2026-12-15), ya escritas en `formato.md`, `ganchos.md` y `SKILL.md`:**
1. Formato por defecto: historia 2D + voz local + audio por frase. La grabación de la app queda como
   variante.
2. La marca va en el último fotograma; antes no se ve nada de la marca. «Nombre en los primeros 5 s»
   queda retirada para las historias.
3. Miedo a perder y urgencia en el gancho: permitidos con cifra o plazo real.

Sin hacer todavía: `check` sigue con las reglas del formato viejo y sin las del nuevo (V1, A7); el
cuerpo de `SKILL.md`, `formato.md` y `guion.md` sigue describiendo la grabación (paso 6 del orden).

## 3. Audio: fluido, coherente y fonéticamente correcto

Orden por impacto. Cada paso lleva su comprobación.

**A1. Un solo módulo de audio por frase en la skill** (`release.py audio`), que sustituye a las copias
de `phrases.py`. La frase y su pausa se escriben una vez en `escenas.yaml`
(`frases: [{texto, pausa}]`); de ahí salen el texto hablado, la narración y los subtítulos.
Fichero temporal propio por toma. Comprobación: el último vídeo se regenera sin script en su carpeta.

**A2. Todo texto pasa por el normalizador antes de la voz.** Hoy el camino por frase se salta
`to_spoken`: «20 %» llega crudo a la voz y la marca se sustituye a mano. Comprobación: `check` falla si
queda un dígito o una entrada del léxico sin convertir en el texto hablado.

**A3. Puerta de aceptación de tomas con suelo.** Hoy, si ninguna toma pasa, se elige entre todas.
Nuevo criterio, todos obligatorios: mismas palabras que el texto hablado, sin tartamudeo, sin silencio
interno mayor de 0,17 s, ritmo dentro de rango. La comparación de palabras reutiliza la de
`escuchar.py` (`tokens`, `written_forms`, `wer`): cifras a letra en los dos lados y la forma escrita de
un nombre («MyBrainstock», «S&P») cuenta como acierto. Sin eso, la puerta rechazaría toda toma buena
con una cifra o con la marca. Si ninguna pasa tras N tomas: se para y se informa de la frase, no se
entrega. Comprobación: «Tres, ¿y las del mismo sector?» ya no pasa con una palabra menos, y «Cuatro,
¿qué haré si cae un 20 %?» sigue pasando.

**A4. Tiempos de palabra por alineación forzada con el texto conocido**, no por lo que Whisper
transcribe. Candidato: `stable-ts align()` (MIT, usa Whisper, no puede perder ni corregir palabras);
alternativa: alineador wav2vec2 en español de WhisperX. Los basados en MMS tienen pesos CC-BY-NC: fuera.
Se alinea contra el texto hablado («veinte por ciento», «mái brein stoc») y se vuelve a la palabra
escrita con el `mapping` que ya devuelve `to_spoken`, que es lo que hoy falla en cifras y marca.
Por verificar en local: que `align()` funcione con MLX y su precisión en frases de 1–3 s.
Comprobación: 0 escenas en modo estimado; `qa` falla si alguna cae ahí.

**A5. Coherencia entre frases.** Hoy cada frase se elige sola, por máximo movimiento de tono, sin mirar
a sus vecinas. Dos cambios:
- Medir por frase tono medio, ritmo (caracteres/s) y nivel (LUFS), y rechazar la toma que se sale del
  rango. El rango no se inventa: se calibra midiendo un audio que el usuario ya dio por bueno
  (dinero-trabaja v8, «buen audio»). Nivelar por frase, no solo por escena.
- Semilla fija por toma (`mx.random.seed`), guardada junto a la frase: la misma semilla da el mismo
  audio (probado hoy), así una frase se rehace sin tocar las demás y una toma buena se puede recuperar.
- El modo continuación de VoxCPM2 (`prompt_audio` + `prompt_text` = frase anterior ya aceptada, junto
  a `ref_audio`) existe en la versión instalada (mlx-audio 0.6.10) y funciona, pero en la única
  muestra de hoy no acercó el tono. Queda como experimento con 10 frases y varias tomas, no como
  solución (sección 7).
Comprobación: tabla por frase con tono, ritmo y nivel; ninguna fuera del rango calibrado, salvo las
marcadas como grito o diálogo. El usuario escucha un A/B (con y sin la puerta) antes de adoptarla.

**A6. Fonética: banco de palabras difíciles.** Whisper no detecta una palabra mal dicha pero bien
escrita. Banco fijo (marca, Nvidia, S&P, IBEX, cifras tipo 36.400, porcentajes, «Úsalo») con 5 tomas
por entrada; una grafía entra en `pronunciacion.yaml` solo si sale limpia 5 de 5. Para acento y
vocales: reconocedor de fonemas (`wav2vec2-xlsr-53-espeak-cv-ft`, Apache-2.0) contra la forma
esperada, como aviso, no como veredicto (sin cifras publicadas de precisión en español; no capta bien
el acento tónico). El oído del usuario sigue siendo el juez final.

**A7. Reglas de escritura comprobadas por `check`:** coma o pausa tras cada cifra, frases de 4
palabras o más (las cortas de personaje se marcan como tales y van con voz de personaje), sin dos
puntos dentro de frase, sin «IA», cifra corta nunca sola.

## 4. Velocidad del vídeo completo

**V0. Clasificar las 27 versiones** de dinero-trabaja y anime: qué motivó cada una (regla incumplida
que una comprobación habría cazado, defecto de audio, cambio de gusto, cambio de guion). Sale de las
transcripciones de esas sesiones. Sin esto no sé cuánto ahorra V1.

**V1. Menos versiones.** Convertir en fallo automático lo que hoy se descubre mirando:
- en `check`: reglas A7, cierre «Síguenos para más», enlace solo en el cierre, gancho distinto de los
  últimos 10 de `calendario.md`;
- en `qa`: escenas con subtítulo estimado, primer frame sin contenido, efectos por encima de voz −8 dB,
  problemas de zona segura (hoy solo se imprimen).
Comprobación: contar mp4 por vídeo. Objetivo, no estimación: 3 o menos en lo que sea regla; los
cambios de gusto («mejorable la lucha», el oído sobre el audio) seguirán pidiendo versiones.

**V2. Etapa de audio más barata.**
- Aceptación temprana: parar en la primera toma que pasa la puerta A3 en vez de generar siempre N.
- Una pasada de Whisper por toma (con tiempos de palabra) en vez de dos o tres.
- Un solo proceso para todo el audio (el modelo se carga una vez).
- Un solo trabajo de voz a la vez (cerrojo): hoy coincidieron dos y cada frase pasó de 6 s a 44–59 s.
- Menos pasos de difusión: no concluyente. Una muestra con 6 pasos salió a 25 caracteres/s (el tope
  de rechazo actual es 21), pero la de pasos por defecto también rozó el tope (21,1).
Estimación sin carga para 23 frases: de ≈13 min (4 tomas fijas) a 4–6 min si la mayoría pasa a la
primera o segunda toma. Es una estimación, no una medida.

**V3. Borrador antes del render final.** Hoja de fotogramas con tiempos de borrador (ya existe
`--board`) y render a media escala para revisar composición antes de la voz definitiva.

**V4. Render.** Ya es rápido. Único cambio: no volver a renderizar escenas cuyo bloque y audio no han
cambiado (hoy `build` rehace todas salvo que se pase `--scenes`).

**V5. Tamaño frente al tope de subida.** `qa` informa del tamaño del máster frente al tope de la
herramienta de subida (10.111 KB). No se recodifica: la regla es publicar el original. El último máster
(9.846 KB) cabe; si uno no cabe, se sabe al construir y se decide con el usuario cómo entra.

## 5. Gancho y guion para Instagram y TikTok

**G0. Leer primero los datos propios.** Lo único que se ve desde fuera: los cinco reels en 2D
(educativos o con historia) tienen 136–182 vistas y los tres de capturas de la app 19–25, unas 7 veces
menos. Coincide con el cambio de formato, aunque también cambiaron fecha y antigüedad de la cuenta.
Dentro del formato 2D las vistas son planas: no separan un gancho de otro. Lo que califica el gancho es
la retención a 3 s y el tiempo medio de visionado, que solo están en Insights con sesión. Pedir al
usuario capturas de los 8 reels (o leerlas con él delante) y rellenar `calendario.md`.

**G1. Tres ganchos de fórmulas distintas por vídeo**, sobre el panel de críticos que ya existe
(espectador, estratega, escéptico): el panel puntúa los tres, cada uno con frase hablada y texto en
pantalla escritos por separado (6 palabras o menos en pantalla). La versión que se produce es la
última que pasó por el panel (la v7 de analiza-accion no pasó). Se aprueban como hoy. A/B con reel de
prueba según `publicacion.md`, y esta vez se registra el resultado.

**G2. Primer segundo.** Reglas nuevas, comprobables en frames:
- frame 0 completo (hoy entra en fundido y sale casi vacío);
- voz desde 0,1 s, no 0,36 s;
- un solo texto en el primer segundo (hoy título + bocadillo + subtítulo, y la voz dice lo contrario
  del título);
- la tensión antes de 2 s.

**G3. Estructura con promesa y pago.** Gancho (0–2 s) → por qué te afecta (2–7 s) → cuerpo con un
cambio de plano o un giro cada 3–5 s → pago de la promesa → una sola petición → última frase que
recoge una palabra del gancho para el bucle. `check` avisa si pasan más de 5 s sin cambio de plano.

**G4. Texto de la app legible.** Las tablas reales a tamaño de móvil no se leen (PER 13,7 / 69,9,
directivos). En historia: una cifra grande por plano, no la tabla.

**G5. Validación de tema** como ya está escrito (varias cuentas, múltiplo sobre la mediana de cada
una, más de 3× en dos cuentas). Añadir: guardar la tabla en un fichero de referencia para que el
siguiente vídeo parta de ella.

**G6. `hookscore.py` no sirve tal cual en español** (solo cuenta palabras ASCII y vocabulario inglés:
puntúa 30–62 los ganchos publicados). Su propio autor dice que no predice vistas. Usarlo como mucho
para detectar saludos y ganchos largos, tras añadir vocabulario español, o no usarlo.

Hipótesis externas, sin medir aquí: Instagram prioriza tiempo de visionado, «me gusta» por alcance y
envíos por alcance (Mosseri, enero 2025; los pesos exactos que circulan no están confirmados);
retención a 3 s del 65–85 % como referencia en TikTok según blogs de proveedores, sin cifra oficial.

## 6. Orden propuesto

1. Decisiones de la sección 2: tomadas (2026-12-15). Datos de Insights (G0): solo el usuario, pendiente.
2. A1–A4: módulo de audio con normalizador, puerta con suelo y alineación forzada.
3. V0, luego V1–V2: clasificar las versiones, comprobaciones automáticas y audio más barato.
4. G1–G4 en el siguiente guion.
5. A5–A6: coherencia y banco fonético, con pruebas A/B que el usuario escucha.
6. Reescribir `SKILL.md`, `formato.md`, `guion.md`, `ganchos.md` con lo decidido.

## 7. Pruebas de hoy sobre la voz local

Una muestra por caso, con otra sesión generando voz a la vez: los tiempos no valen, el resto sí.

| Caso | Resultado |
|---|---|
| Misma semilla dos veces | audio idéntico |
| Frase B sola | 124 Hz, 21,1 car/s; Whisper oyó «dinero. Pesa más» (corte donde el guion pone coma) |
| Frase B en modo continuación tras A | texto correcto, no repite A; 143 Hz |
| Frase B con 6 pasos | 120 Hz, 25,0 car/s (acelerada) |
| Frase B con 16 pasos | 144 Hz, 19,3 car/s |
| Frase A de referencia | 108 Hz, 19,7 car/s |

Lectura: en estas muestras la misma frase salió entre 120 y 144 Hz según la toma. Hay variación de
tono entre tomas y hoy nada la mide (punto A5). Con una muestra por caso no se puede decir si el modo
continuación o el número de pasos ayudan. Sobre calidad de voz decide el oído del usuario.

Sin verificar: precisión de `stable-ts align()` en MLX; utilidad real del reconocedor de fonemas en
español; estimación de 3–5 min de la etapa de audio; todo lo que depende de escuchar.

## 8. Hecho: A1–A4 (2026-12-14)

Ficheros: `scripts/frases.py` (texto, puerta, tiempos), `scripts/frases_voz.py` (tomas con la voz
local), `scripts/alinear.py` (alineación forzada). Se usa con `frases:` en la escena y
`release.py tts`; documentado en `SKILL.md`, apartado 3.

| Objetivo | Evidencia | Alcance |
|---|---|---|
| Una sola fuente de texto, sin script por release | 3 escenas reales generadas solo con `escenas.yaml` + `release.py tts`; repetir tarda 1 s (caché por frase); borrar la caché y regenerar da el mismo fichero (md5 igual) | escenas escritas con `frases:` |
| Ninguna toma con palabras de menos o de más | auto-tests con las transcripciones reales; en la prueba se rechazaron «Karensic a», «Mike Bray Stock», «Atis», «mybracetalk» y la falta de «tres»; ya no existe el «elige entre todas» | escenas con `frases:` |
| Un fallo no deja audio viejo | prueba forzada: `tts` sale con 1, borra el wav y el tiempo de la escena, `build` se niega | todo el pipeline |
| 0 escenas con tiempos estimados | escenas nuevas `alineado: true`; fotogramas con «20» y la marca resaltados en su momento; alineación sobre el audio del build de las 09:20: 7 de 7 escenas (antes 4 de 7), las 36 pausas tras la palabra con puntuación | `frases:` siempre; `narration:` se alinea también cuando el recuento no coincide (probado con «20 %» + marca) |
| Nada roto | voz Edge y escenas con `narration:` siguen igual; `build` + `qa` del vídeo de prueba: ok, −16,0 LUFS | |

Lo que la prueba real cambió respecto al plan:
- La puerta antigua (silencio interno de 0,17 s, corte de 0,045 s en la marca) rechazaba casi todas las
  tomas con coma o con la marca, y el «elige entre todas» lo tapaba. Ahora: respiro en coma hasta 0,4 s;
  silencio dentro de palabra o sin coma, 0,17 s; corte dentro de «mái brein stoc», 0,1 s.
- Si ninguna de las 4 tomas pasa, sigue hasta 12 y para en la primera que pasa. Si ninguna: la frase falla.
- `escuchar` usa la misma comparación que la puerta (antes daba «falta por ciento» con «20%»). Da 0 % en
  las 45 palabras, pero ya no es un control independiente de la puerta: comparten código.

Umbrales contra audio ya aprobado (dinero-trabaja publicado, día-inversor, analiza-acción):
- silencio sin coma: máximo 0,17 s; dentro de palabra: máximo 0,14 s. El 0,17 se mantiene.
- corte dentro de la marca: 0,066 a 0,115 s en los 6 casos. Ninguno cumplía el 0,045 antiguo; con 0,1
  pasan 5 de 6.
- respiro en coma dentro de una toma: solo 2 casos (0,13 y 0,26 s), porque antes se partía en la coma.
  Las pausas puestas a mano en esas comas van de 0,3 a 0,6 s. El 0,4 es coherente con eso, no medido.

Añadido al migrar analiza-acción (mismo día):
- Tono: cada toma se compara con su voz de referencia. A más de 8 semitonos falla; al elegir, primero
  las que quedan dentro de 5. El límite sale de narración aprobada (81 frases de 3 vídeos: de −5,1 a
  +7,2 semitonos, p90 +4,8). Para Marcos y Juan no hay audio aprobado: ahí el límite es una suposición
  y puede estar quitando el grito («¡Que se escapa!» pasó de 266 Hz a 130 Hz).
- Segunda escucha: una toma que pasa se da a oír a otros dos modelos (Whisper medium y small). Si los
  dos oyen otra cosa en la misma palabra, falla. Motivo: «¡Date prisa!» pasó la puerta y los dos oían
  una sílaba de más. Uno solo no basta: cada modelo tiene sus errores propios.
- Margen estrecho: en la mitad de las frases solo pasa una toma de 4; en las de dos palabras, una de 10.
- Los dos puntos se escriben y se muestran, pero a la voz le llega una coma.
- Frases de voces distintas se igualan de volumen antes de nivelar la escena.
- `release_2026-12-analiza-accion` ya usa `frases:` (su `phrases.py` queda en `.fuente/antes-frases/`).

Pendiente:
- Escuchar. El «%» tras una cifra no se resalta en el karaoke (ya era así).
- Emoción por frase: hecho (`emocion:` en la frase, 2026-12-15). Con la misma voz de referencia, en 5 de
  las 7 frases de personaje sube el rango de tono (p. ej. 7,4 → 18,3 semitonos); «¡vende ya!» no mejora.
  Falta el veredicto a oído, y saber si el acento se mantiene castellano.
- Parecido de voz entre frases sin medir (falta `resemblyzer` en el entorno de voz).
- El 0,4 s de respiro en coma sigue sin medir en audio aprobado (máximo visto dentro de una toma: 0,26 s).

## 9. Hecho: resto del plan (2026-12-15)

Nada está en git. Nada de esto cambia el audio v9 de analiza-acción (congelado en `.fuente/audio-v9/`),
que sigue sin veredicto del usuario.

### Hecho y probado

| Punto | Qué hay | Evidencia | Límite |
|---|---|---|---|
| V0 | 24 versiones de dos vídeos clasificadas por causa | regla 3 (6 con causas secundarias), gusto 10, guion 5, oído 4, propia 2 | El objetivo «3 versiones o menos» no se alcanza con comprobaciones: quitan como mucho 6 de 24. El resto lo cubren borrador y aprobaciones por etapa |
| A7 / V1 | `scripts/reglas.py`, dentro de `check` | auto-test OK. analiza-acción y dinero-trabaja: 0 errores. dia-inversor: error por marca en `giro`. banco-anime, landing-es, comisiones, pérdidas: error por cierre sin «Síguenos para más» (son anteriores a la regla) | Errores: «IA», enlace o marca antes del cierre, cierre, gancho repetido. Avisos: cifra sin pausa, frase de 2 palabras, voz tarde, 2 textos en el primer segundo, más de 5 s sin corte, cola de bocadillo lejos del personaje |
| V1 qa | primer fotograma, inicio de voz, efectos, zona segura, tamaño | v7 de analiza: 5 % de lo dibujado al segundo 1, falla. Copia de prueba con `intro: false` + `lead: 0.1`: 71 %, qa ok, fotograma visto (título, dos personajes, bocadillo). Efecto subido 14 dB: lo marca (+2,6 dB sobre la voz) | Falla por debajo del 15 % solo si la primera escena es 2D; entre 15 y 60 %, o en otro tipo de apertura, avisa (vídeos publicados dan 22–46 %, y los de apertura oscura 2–6 %, sin juicio del usuario). Los efectos mezclados fuera del pipeline no se ven: el caso real (peleas de dinero-trabaja v14) no se habría detectado |
| Motor | `intro: false`: el primer plano abre compuesto | fotograma 0 con todo en pantalla en dos boards | Solo con la marca puesta; sin ella nada cambia |
| V2 | cerrojo de voz (`voz.lock`), rechazo barato antes de Whisper | md5 de 3 escenas igual antes y después de todos los cambios del día (reorden y lectura de tono): `9e4e3f23…`, `d5e3f1e8…`, `33cfb58e…`. Tiempo 216 s frente a 218 s. Cerrojo: un `tts` lanzado con el banco en marcha esperó («otro trabajo de voz en marcha (pid 37987); espero mi turno») y acabó bien | El reorden no ahorra nada medible. La ganancia es no solapar trabajos: 3732 s con dos a la vez; «unos 900 s» en solitario es estimación. Parar en la primera toma buena: descartado (quita elegir la más viva) |
| V3 | `release.py borrador`: hoja de 3 fotogramas por escena sin voz | 7 s; hoja vista en dos boards | Tiempos estimados por palabras, no los reales |
| V4 | `build` conserva los clips 2D sin cambios (`--force`) | 26,8 s a 3,4 s sin cambios; al tocar una escena solo se rehace esa | Solo clips 2D |
| A5 | `release.py frases`: tabla por frase con qué escuchar primero | sobre v9: 9 frases con una sola toma válida; ritmo raro en 3 | La tabla de v9 guarda el tono anterior al arreglo en los dos gritos (201 y 195 Hz); no enviarla sin corregir. El A/B de la puerta (semitonos, parecido de voz) no está hecho |
| Tono | lectura con dos techos (350 y 500 Hz) | 30 frases en caché de 3 builds: solo cambian los dos gritos | «¡Date prisa!» queda cerca de 400 Hz, octava y media sobre la voz. «¡Que se escapa!» es incierto: 195 a 361 Hz según el estimador |
| G1 | tres ganchos + panel en `guion.md`; `check` avisa si faltan | auto-test; la plantilla nueva avisa hasta que se rellena | Solo comprueba que existen, no que sean buenos |
| G3–G6 | estructura promesa/pago, una cifra por plano, `validacion_tema.md`, `hookscore.py` fuera | escrito en `guion.md`, `ganchos.md` y plantillas | Se aplican desde el próximo guion; no hay vídeo hecho con ellas |
| Formato | `init` crea una historia 2D (escenas, config, guion, validación); `--formato grabacion` para la otra | `init` + `check` + `borrador` en carpeta temporal: OK, hoja vista; la plantilla de grabación pasa las reglas nuevas salvo lo que rellena `gather` | |
| Regresión | camino sin voz local: `narration:` y `frases:` con voz Edge | board de prueba: `check` OK, `tts` 2 escenas, `build` 9,9 s, `qa` ok sin avisos (−15,6 LUFS); segundo `build` conserva los dos clips | El camino de grabación de la app (`record`, escenas `ui`) no se ha ejecutado hoy: solo `init --formato grabacion` + `check` |
| Docs | `SKILL.md` (flujo de tres aprobaciones), `formato.md`, `guion.md`, `ganchos.md`, `explainer2d.md`, `config.example.yaml` | releídos contra el código; auto-tests de `frases.py`, `reglas.py`, `claims.py` OK | |

### Hecho, pendiente del oído del usuario

- **Audio v9** de analiza-acción. Al escucharlo, una pregunta concreta: ¿los dos gritos («¡Date prisa!», «¡Que se escapa!») suenan al mismo hombre? Suben mucho más de lo que la puerta creía.
- **`emocion:`** por frase, y el margen de 20 semitonos para esas frases: puesto para que v9 siga pasando, no medido en audio aprobado.
- **Banco de palabras** (`release.py banco`, `references/banco_fonetico.yaml`). 12 grafías × 5 tomas × 3 oyentes. Resultado no concluyente: la grafía de la marca usada en vídeos publicados da 3/5 y «mybrainstock.com» 2/5; lo que mide es cómo escribe Whisper un nombre que no conoce. Frase de control sin palabra difícil («Juan lo escribe ahora, en frío.»): 2/5 limpias, así que 2–3 de 5 es el suelo de ruido, no un defecto de la palabra. Lo único que destaca: «Úsalo» 0/5, oído «un salo» o «un salón» en 4 de 5 por los tres oyentes; y «ese i pe» 1/5. «Usaló» da 5/5, pero mueve el acento y ningún oyente oye eso. Las cifras («36.400», «20 %», «1,8 %») dan 5/5. No se ha tocado `pronunciacion.yaml`.
- **Pausa tras cifra**: el 2026-12-09 se pidió «después de cada número» y esa misma tarde «no todos los números necesitan una coma detrás ... Simplemente me refería al 34.000». `check` solo avisa hasta que el usuario diga cuál vale.

### No hecho

- ~~Reconocedor de fonemas y parecido de voz~~ (2026-12-20, descargados con tu sí): `release.py oido`, ver `SKILL.md`. Medido con la misma frase en tres voces edge: θ oídas 5/5 (España), 3/5 (México), 2/5 (Argentina); parecido a la voz del narrador en escenas aprobadas 0,89–0,97, voz de España 0,75, México 0,56. Límites: es por escena, no por frase; no mide acento de sílaba (la «ú» de «Úsalo»), solo seseo; el umbral de θ sale de 3 voces y las escenas aprobadas que dan 0,5 son de 2 θ esperadas (por eso solo se avisa con 4 o más). Sin oído del usuario sobre las tomas con `emocion:`.
- A/B de umbrales de la puerta de tomas (2026-12-20): 8 frases × 10 tomas con todas las señales registradas (ritmo, tono, oyentes, viveza), elegidas con seis ajustes. **Tono** (tono_max 12, usual 8 o 3, o sin preferir tono): elige la misma toma en las 8 frases, no hay nada que decidir ahí. **Ritmo** (límite 21 frente a 23 car/s): lo mueve todo: en 3 de 8 frases cambia la toma elegida, y deja pasar de 1/10 a 7/10 tomas en «Estás perdiendo dinero sin darte cuenta.». **Segundo oyente**: solo cambia la frase de la marca (rechaza la toma 6, vivacidad 10,6 frente a 8,9 de la elegida; sus oyentes oyen «mybrainstop»). Falta el oído del usuario: `ab_umbrales_puerta.m4a` (4 pares ciegos) enviado; la clave está en `ab_clave.json` del scratchpad y no se abre hasta tener su veredicto. Hasta entonces la puerta no cambia.
- ~~Límite de 0,4 s de respiro en coma~~: medido el 2026-12-20 en 78 comas de 15 builds ya publicados o aprobados: mediana 0,16 s, p90 0,28 s, máximo 0,35 s (silencio real en el wav, ventana de 10 ms). El 0,4 queda por encima de todo lo aprobado; no se toca.
- ~~«Úsalo»~~ (2026-12-20): al principio de frase da 0/5 limpias (los tres oyentes: «un salo», «un salón»); a mitad de frase («Entra y úsalo gratis…») 5/5 con «úsalo» y con «usalo». Es la frase, no la palabra: no abrir una frase con «Úsalo». Falta el oído del usuario, como siempre.
- ~~Solape de personajes~~: `check` avisa si dos personajes de un plano están a menos de 130 px × (escala1 + escala2). Calibrado en dinero-trabaja y banco-anime (el par más justo aprobado: 340 px frente a 292 del límite): 0 avisos. No se ha probado contra el caso que el usuario corrigió (banco v11), que ya no existe con esa geometría.
- ~~Efectos fuera del pipeline~~, a medias: `qa` avisa de sonido en la mezcla final sin voz encima y a menos de 8 dB de ella. Calibrado en 6 vídeos: las pausas quedan 11–23 dB por debajo de la voz; una versión antigua de banco-anime da −1,5 dB en los cambios de escena. No ve un efecto que caiga bajo la voz (el caso de dinero-trabaja v14): para eso los efectos tienen que ir por `sfx:` de la escena.
- G0, capturas de Insights de Instagram y TikTok: solo las puede sacar el usuario.
- analiza-acción: los 6 bocadillos apuntan a 120–180 px del personaje y el máster de prueba pesa 10.197 KB (tope de subida 10.111). Lo lleva la sesión del vídeo; avisada.
