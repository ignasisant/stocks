# Paridad de capacidades (release-video)

Estado a 2026-12-06. Misma forma que el documento equivalente del canal; este lo mantiene la skill de
MyBrainStock. Estados: `hecho` (en uso), `parcial`, `experimental` (existe, no adoptado), `falta`.

| Capacidad | Estado | Dónde |
|---|---|---|
| Voz | hecho: Edge neural es-ES/en-US, ritmo y silencios por escena; `voice.tighten_gap` comentado en config (sin activar) | `scripts/tts.py`, `config.example.yaml` |
| Fonética | hecho: léxico por idioma aplicado palabra a palabra, sin "IA" en locución | `references/pronunciacion.yaml`, `pronunciacion.en-US.yaml` |
| Subtítulos | hecho: quemados + `.srt`, karaoke por palabra desde `timings.json`, zona segura 9:16 | `scripts/subtitles.py`, `scripts/assemble.py` |
| Audio | hecho: música suave con ducking, SFX sintéticos, mezcla y LUFS | `scripts/make_music.py`, `make_sfx.py`, `assemble.py` |
| QA | hecho: puerta `qa` con fallos duros (LUFS, subtítulos, zona segura 9:16 en explainer2d); `check --consistencia` cruza guion, escenas y tiempos; revisión de fotogramas a mano antes de entregar | `scripts/qa.py`, `scripts/release.py`, `references/formato.md` |
| Guion | hecho: aprobación del usuario antes de voz o build; **claims**: `gather` escribe `claims.md`, cada frase cita un claim y `check` falla si falta o es de certeza baja | `references/guion.md`, `scripts/claims.py` (`--selftest`), `release.py check` |
| Publicación | parcial: texto y plan (reel de prueba A/B, +48 h) en `notas_release.md`; la skill no publica | `references/publicacion.md`, `references/guion.md` |
| Ganchos | hecho (documento): fórmulas para producto y finanzas, sin promesas de rentabilidad; **sin datos propios todavía** en "Gancho que ganó" | `references/ganchos.md`, `references/formato.md` |
| Animación | hecho: `kind: explainer2d` (2D, HTML/SVG por tiempo `t`, Playwright, colores de marca, ~0,06 s/fotograma, `on:` contra tiempos reales de voz); 3D (`anim3d`) opcional y dormido | `scripts/explainer2d/`, `scripts/explainer2d_render.py`, `references/explainer2d.md`, `scripts/anim3d/` |
| Investigación | parcial: `gather` (PR, diff, locales es, features) + claims; el canal investiga con agente propio: no portado | `scripts/gather.py`, `scripts/claims.py`, `scripts/analyze_reference.py` (solo con ficheros del usuario) |
| Calendario | hecho (plantilla): sin repetir tema ni gancho de los últimos 10; el fichero vivo está en `~/Movies/mybrainstock-videos/calendario.md` y se crea copiando la plantilla | `assets/templates/calendario.md` |
| Sala (vista de agentes) | experimental, opt-in, sin hooks activados; guarda solo nombre de agente y estado | `scripts/sala/` |

## Animación: 2D por defecto, 3D opcional
`explainer2d` da el acabado de la referencia (fondo estrellado, caja de cristal, contador, pastilla, título con
palabras resaltadas) con ilustraciones SVG de marca y cifras solo de claims. Receta: `references/explainer2d.md`.
`anim3d` (three.js, WebGL por software, ~0,1 s/fotograma a 540x960) funciona pero da un muñeco de juguete:
queda como opcional y dormido, sin pulir. Herramientas del canal: `escuchar.py` (Whisper) y `revisar_local.py`
(Ollama) portadas como filtros opcionales (`release.py escuchar|revisar`, sección "Optional: local filters" de
SKILL.md); el resto duplica lo que ya hay (loudness, subtítulos).
