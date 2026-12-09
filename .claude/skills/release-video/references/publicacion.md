# Publicación y alcance (aprendido de reels de referencia, 2026-12-05)

Fuente: el texto de dos reels de Instagram que pasó el usuario (@crececonjonas, @cesarsanchezmedia;
no se pudo leer el audio ni el vídeo). Son afirmaciones de creadores de marketing, **sin medir**:
tómalas como hipótesis que probar con nuestras propias estadísticas, nunca como hechos.
Nada de esto cambia el vídeo en sí (formato.md manda): es cómo se **publica** y se **mide**.
La skill no publica: el usuario sube, tú dejas los textos y el plan en `notas_release.md`.

## 1. Reel de prueba (trial reel): misma pieza, doble prueba
Instagram enseña el reel normal a seguidores y a algunos desconocidos; el reel de prueba solo a
gente que no te sigue. Receta para un vídeo de una release:
1. Guardar el vídeo como borrador antes de publicar.
2. Duplicar el borrador (tres puntos en el borrador).
3. Un borrador sale como **reel de prueba** (solo no seguidores). El otro, como reel normal.
4. **Cambiar el gancho** del reel de prueba (los primeros 2-3 s) para comparar cuál retiene más.
5. Mirar estadísticas **a las 48 h** antes de decidir. Si el de prueba gana, ese gancho/formato
   es el que se repite.

Cómo se traduce aquí: en 9:16 el gancho es la escena 1 (`gancho + mapa`, UI real ya con zoom desde
`at: 0`). Para la variante B no se rehace el vídeo: se cambia solo el titular de esa escena y la
primera frase de la voz (`$PY $R tts|build --scenes <gancho> --format 9x16`) y se exporta aparte
(`release_<ver>_9x16_B.mp4`, nunca sobrescribir el entregado). Las dos variantes llevan su gancho
aprobado por el usuario (regla del guion: nada se locuta sin aprobación).

`notas_release.md` lleva entonces: gancho A, gancho B, y la hora a la que mirar las estadísticas
(publicación + 48 h). Registrar el resultado en `references/formato.md` ("Gancho que ganó") para
que la próxima release parta de lo que ya retuvo, no de intuición.

## 2. Estructura para desmontar un reel de referencia: gancho, desarrollo, cierre
El método (de @ailab.ia): coger un reel con muchas vistas, partirlo en gancho / desarrollo /
cierre y escribir el guion nuevo con la misma estructura. Encaja con lo que ya hay:
- Las cifras de ritmo salen de `scripts/analyze_reference.py` (cortes/min, primer corte, LUFS).
- Etiquetar además cada referencia con **qué hace el gancho** (pregunta, cifra, promesa, error
  común) y **cómo cierra** (CTA, bucle). Anotarlo junto a los números en `formato.md`.
- Solo con ficheros que aporte el usuario; nunca descargar ni reutilizar metraje ajeno.
- Se copia la estructura, no la frase.

## 3. Caption y CTA
- Estos reels piden **comentar una palabra clave** para recibir algo gratis. Funciona porque el
  comentario es una señal de interacción y deja una acción de un toque. Para MyBrainStock el
  CTA por defecto sigue siendo `Gratis en mybrainstock.com` (en el vídeo y en el caption). Una
  palabra clave a comentar solo si el usuario monta algo que enviar y lo pide; no la inventes.
- Caption: gancho en la primera línea (es lo único visible antes de "más"), beneficio, enlace.
  Mantener el tope de `notas_release.md` (≤40 palabras): los captions largos de referencia son de
  creadores que venden formación, no de producto.
- Guardable: lo que se guarda (listas de pasos, "guárdalo para…") alarga la vida del reel. Si la
  release tiene pasos útiles, ofrecer el cierre "guárdalo" como variante, no como obligación.

## 4. No adoptado
- Sacar los seguidores de un competidor con una herramienta de terceros para subirlos a Meta como
  audiencia: datos personales sin consentimiento, contra las normas de la plataforma y de nuestro
  trato con los datos. No se usa ni se sugiere.
- Ninguna promesa de "duplicar visitas": se mide, no se promete.
