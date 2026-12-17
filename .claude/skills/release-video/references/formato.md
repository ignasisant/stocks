# Formato estándar MyBrainStock (≈35–45 s, 9:16 primero con `--format 9x16`; 16:9 opcional)

## Formato por defecto: historia en 2D (usuario, 2026-12-15)
Decidido por el usuario; gana sobre cualquier regla de más abajo que lo contradiga.
- **Por defecto**: historia en 2D (`kind: explainer2d`, `explainer2d.md`), voz clonada local, audio frase
  a frase (`frases:`, SKILL.md apartado 3) y tres aprobaciones: guion, audio, vídeo.
- **Variante**: grabación de la app (la columna «gancho + mapa → ia → mcp → cierre» de abajo). Solo
  cuando la app en pantalla es la prueba, o si el usuario la pide.
- **La marca, solo en el cierre.** En una historia no aparece nada de la marca antes de la última
  escena: ni nombre dicho, ni logo, ni enlace, ni marca de agua. La última escena la lleva entera
  (logo, nombre, CTA) y el vídeo acaba en ese fotograma. La antigua regla «nombre en los primeros 5 s»
  queda retirada para las historias.
- **Gancho**: miedo a perder y urgencia se permiten si la cifra o el plazo son reales (`ganchos.md`).

## Variante: grabación de la app
Every app-recording video starts from `assets/templates/escenas.yaml` (`init` copies it). Change the copy and the
steps; keep the shape. It is the shape the 2026-11 "mapa + IA" video reached after many takes, so
departing from it needs a reason.

## The spine

| # | Scene | kind | Length | What is on screen |
|---|---|---|---|---|
| 1 | gancho + mapa | `ui` | 15–18 s | Real UI from frame 0 already zoomed (`at: 0`) on the answer to the hook question. Then the explanation with zooms that land on each narrated thing, and one click that changes the view. |
| 2 | ia | `ui` | 8–10 s | Chat drawer on the same page: type the question (input zoomed), answer arrives in a cut, zoom on its first paragraph, ring on the line with the figures. |
| 3 | mcp | `video` (or `card` until the clip exists) | 6–8 s | Claude Desktop/claude.ai reading the demo book through the connector. The user records it; see "MCP clip". |
| 4 | cierre | `outro` | 5–6 s | The app in a phone: brand lockup, gradient title, CTA `Gratis en mybrainstock.com`, the video's own screen in a handset (`card.phone`). See "Cierre". |

One differentiator per scene. Basics (value, TWR, FIFO) never get a scene of their own.

## Non-negotiables
- **Never a bare title.** Every card has `card.shot` (the outro: `card.phone`) (a ui scene id, `{scene: id, at: 0–1}`, or a PNG in
  the release dir); `check` fails without it. The shot sits in the landing's bordered card with a slow
  Ken Burns; aim it with `shot_focus: [x%, y%]` and `shot_zoom: [from, to]`. What the shot shows is
  the feature, not necessarily an app capture: see "Designed renders" below.
- **Landing branding, not Ánfora.** Colours, fonts and glows come from `brand:` in config
  (= `src/stocks/web/landing_css.py`, dark). Titles mark the gradient words with `*asterisks*`:
  `'Tu cartera, *dentro de Claude*'`. Kicker = mono eyebrow pill. Outro carries `cta:`.
- **Hook in ≤2 s on real UI**: a question with stakes, already zoomed on where the answer is.
- **Looks real**: no sample/example label anywhere (no `release.badge`, narration, tags); `tag:` is a neutral brand line.
- **Short copy**: ≈2.4 words/s; cards ≤2 items; subtitles ≤42 chars × 2 lines.

## Designed renders: the default for new videos (user, 2026-12-04, supersedes "a real shot behind every card")
Captures of the app fail on a phone (tiny text, scroll jumps, taps landing on the nav, preselected state,
figures that drift daily). The default is an HTML scene at 540×960 in the brand tokens (`brand:`), animated
with CSS/JS and recorded through the same `ui` pipeline, so karaoke, safe zones and zooms still apply.
Not the app's exact UI, but video-native: clearer, big type, one idea.
- **Truthful**: figures, labels and behaviour are what the app really does; numbers come from the demo
  book, words match the narration. Never invent a capability.
- **Looks real**: still no sample/"ejemplo" label anywhere, and a designed render never passes as a
  capture of another vendor's UI (Claude client: a real capture, see "MCP clip").
- **No scene headlines** at the top (`headline:` omitted); content centred in the free zone (y 450–1290),
  captions and the outro card carry the message.
- Real captures are still right when the app itself is the proof (an answer arriving in the chat).

## Polish (on by default)
- **Karaoke subtitles**: the word being said turns `brand.accent`. Off: `subtitles.karaoke: false`.
- **Auto-zoom** on clicks/hovers/fills in scenes without manual zooms (see escenas.md, `auto_zoom`).
- **SFX**: soft click on each click, pop on each highlight/card item, whoosh on each scene change,
  mixed under the voice before loudnorm (`sfx.volume_db` −12, per-effect `sfx.gain`, `sfx.enabled`).
  Also `riser`, `impact`, `tension` (explainer2d `sfx:` cues, see explainer2d.md).
  The wavs in `assets/sfx/` are synthesized by `scripts/make_sfx.py` (original, license-free); rerun it
  to regenerate.

## No standing link on screen (user rule 2026-12-06)
`mybrainstock.com` shows only in the outro CTA, never as a corner watermark or persistent tag across the video. `explainer2d_render.py` defaults the watermark to empty; leave `watermark` unset in specs. Check qa frames of the middle scenes for any URL.

## Cierre (picked by the user 2026-12-03, over a centred logo and a big shot)
The last frame is the one people screenshot and the one a loop lands on, so it ends on the product:
- **Layout**: logo + MyBrainStock, the title (`*gradient*` words), CTA `Gratis en mybrainstock.com`,
  and the phone. 9:16: centred column from y≈150, the phone under it running off the bottom under a
  fade (platform UI covers the bottom ~400 px). 16:9: copy on the left, the phone on the right.
- **The phone shows the video's topic** in the real phone layout, scrolled to the subject:
  `$PY scripts/phone_shot.py --work $W --env demo-8502 --scene <ui id> [--steps N] [--top TEXT|css:SEL]`
  writes `phone_<id>.png` (setup of that scene's `mobile:` block, demo account, no reset, overlay and
  floating bits hidden). Then `card: {title: …, cta: 'Gratis en mybrainstock.com', phone: phone_<id>.png}`.
  Look at the PNG: no price-feed banner, no empty state, nothing cut under the sticky tabs.
- **No captions on it**: the card already says what the voice says.
- **A video already built** gets a new outro without re-recording or re-voicing:
  `$PY scripts/swap_outro.py --work $W --video in.mp4 --format 9x16 --out out.mp4` renders the outro
  card and crossfades it in where the old one starts (detected), keeping the audio. Never overwrite a
  delivered file: write next to it.

## Card fields (landing template)
`kicker` (eyebrow pill) · `title` (`*grad*`) · `subtitle` · `items` (≤2, `{title, text, on}`) ·
`cta` (outro button) · `phone` (outro: phone-layout PNG) · `tag` (top-right) · `shot` · `shot_focus` · `shot_zoom`.

## AI scene: the demo account
Every take (AI or not) runs on `video-demo@example.com` (`env local-demo`) on a local server; the
app has no guest mode. Never the owner, never a real user.

1. Server with the demo book: `uv run stocks dashboard --port 8502` (any port; set `base_url`).
2. Key once: `uv run python .claude/skills/release-video/scripts/demo_gemini.py video-demo@example.com`
   — the user pastes a Gemini key (getpass, BYOK on the demo account only). Model `gemini-flash-lite-latest`
   (8–25 s per answer). The free chain (Groq/OpenRouter) is too often rate-limited to record on.
3. Before a take: `uv run python .claude/skills/release-video/scripts/demo_reset.py video-demo@example.com --probe`
   — real empty thread, drawer closed, one probe answer (fails if error or >40 s). `record` runs the
   reset itself for any env with `demo_email`.
4. **Never show chat Settings** (masked key on screen). Never put `mcp__topstocks__*` output on screen.

Recipe that reads well (copy from the template):
- setup: open `/review`, close drawer, fold the menu, set `chatPanelWidth` 640px, click the fab.
- steps: `zoom` input 1.7× `at: 0` → `fill` (`delay: 25`; the cursor hides while typing) → `press Enter`
  → `wait_for` `.ag-chat-assistant .ag-chat-meta-btn` (a hold: the wait is cut) → `python` scroll with
  `held: true` (lands in the same cut, no visible jump) → `zoom` 2.3× on `.ag-chat-bubble > :first-child`
  → `highlight` on the `li` with the figures, `on:` the word "cifras".

## MCP clip
Playwright cannot record Claude's client. The user records it (screen recording of Claude Desktop or
claude.ai with the connector on an account holding only the sample book — never the real one; the
prod connector of the owner reads the real book), drops the file in
the release dir and the scene becomes `kind: video, src: mcp.mov, start: <s>, speed: 1.0–1.25`.
Review every frame of `src` before building. Until it exists, the mcp scene is a `card` with a shot.

## Review before delivering
- `qa` passes, then 2 fps contact sheets of the **whole** video:
  `$FF -i release_*.mp4 -vf "fps=2,scale=480:-1,tile=4x5" sheet%02d.png`
  (`FF=$($PY -c "import imageio_ffmpeg;print(imageio_ffmpeg.get_ffmpeg_exe())")`).
- Check: hook frame, each zoom on its word, auto-zooms landing on the clicked thing, nothing cut under the badge or subtitles, no cursor
  artefacts, cards with a visible shot, CTA readable. Not something you would post yourself = not delivered.
- You cannot hear: SFX/whoosh levels are the user's call. Name them when delivering.

## Lessons this format already absorbs
- Overlay CSS is an adopted stylesheet: a `<style>` could end up unparsed after the drawer opened and
  the overlay root fell back to the UA popover box (framed square mid-screen).
- `held: true` on any step runs it inside a hold: used for scrolls that must not show as a jump.
- Zoom then zoom_out then zoom pumps; chain zooms directly.
- Empty `chat.json` invents a new thread id per read (POST /chat/runs 404): `demo_reset` seeds a real thread.

## Comparison videos (X vs MyBrainStock)
- Scenes about the other platform: own logo, colours and imagery (`card.brand`), real clips from a sample-book-only account when the user provides them (`kind: video`); mock pages only as a flagged placeholder.
- Neutral example values, no named buy/sell, no signals matrix.

## 9:16: la app ocupa toda la pantalla, lo importante en la zona libre
La vertical se graba en el layout móvil real (viewport 540×960) dibujado 2× sobre todo el lienzo 1080×1920:
nada de escenario cuadrado ni bandas negras. TikTok y Reels pintan su propia UI encima: la fila de
pestañas arriba (hasta y≈240), usuario, descripción y sonido abajo (desde y≈1440) y los iconos a la
derecha (x≥950, y≈900–1500). Por eso (`common.py`, tomando el margen mayor de las guías):
- Titular de escena desde y 255, sobre un degradado opaco que desaparece en y≈470.
- Subtítulos en caja hasta y 1450 (MarginV 470), márgenes laterales de 140 px (26 caracteres por línea).
- Suelo: desde y 1390 la app se funde con el fondo; el texto de la plataforma cae sobre fondo liso.
- Zona libre `SAFE_Y` = y 450–1290. Cada sujeto (highlight, campo que se escribe) entra en ella:
  la página se desplaza en vertical lo mínimo (sin zoom; el fondo de la app es el del lienzo, no se ve
  el borde) y vuelve a su sitio cuando el sujeto termina sin otro detrás (pregunta enviada → respuesta).
  En cada `mobile:` haz scroll para que lo narrado sin highlight quede en y≈450–1290.
- Tarjetas y cierre empiezan en y 270.
Sin zooms en móvil: el teléfono ya muestra la app a tamaño legible. Antes de entregar, mira la vertical
con las zonas pintadas encima o súbela a TikTok Studio (vista previa, Descartar).

## Gancho que ganó
Resultado de cada A/B de gancho (`publicacion.md`), a las 48 h, para que la próxima release parta de
lo medido y no de intuición. Una línea por vídeo: fecha, fórmula (`ganchos.md`), gancho ganador, métrica.
Mismo registro en `calendario.md` (plantilla en `assets/templates/calendario.md`, copia en
`~/Movies/mybrainstock-videos/`). Vacío hasta que haya datos propios; las cifras de otros creadores
son hipótesis, no entran aquí.

- (sin datos todavía)
