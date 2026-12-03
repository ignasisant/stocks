# Known problems and fixes

Lessons from hand-made tutorials and from building this skill. Check here before improvising a workaround.

| Symptom | Cause | Fix (already in the scripts unless noted) |
|---|---|---|
| Copying the Firefox session is denied ("Credential Exploration") | auto-mode classifier | Never read browser profiles. The user logs in by hand in `release.py browser start`. |
| `page.screenshot` times out, frames stop | headed window minimised / occluded → Chromium stops painting | Record headless with the session copied in memory (default). The login window also gets no-throttle flags for `--in-login-browser`. |
| A text locator clicks the overlay's own label | overlay text in the DOM | Overlay text is CSS `::after` content. |
| Ring / cursor hidden behind a modal | modal in the top layer | Overlay is a `popover` re-shown on every ring/badge. |
| `waitForURL` hangs on a SPA route change | no `load` event | Use `wait_for` on an element of the new view instead. |
| Video much longer than the voice (36–63 s dead waits) | fixed waits recorded as-is | Loading waits are holds and get cut; each clip is fitted to its narration. |
| Recording died after a save | one long take with writes | One clip per scene; never record writes. The demo account is throwaway; `demo_reset.py` cleans it before each take. Never a real account. |
| Subtitles drift | timed by character count | Word timestamps from the TTS provider; fallback spreads by characters only if counts disagree. |
| Clipping (peak 0 dBFS) | no loudness pass | Two-pass `loudnorm` to −16 LUFS / −1.5 dBTP. |
| Soft zooms | the CDP screencast delivers CSS-pixel frames whatever the device scale | 1440×810 frames upscaled to 1080p; zooms up to ~2.4× stay legible on large UI text (map labels, buttons) but soften small print — check frames. For a crisper UI use `viewport: [1920, 1080]` (smaller UI on screen). |
| Fullscreen pages render at 800×600 / map framed wrong | `chromium-headless-shell` uses an 800×600 screen for the Fullscreen API | Record with new headless (`channel='chromium'`) and `screen` = viewport. |
| Steps fire all at once, ignoring the narration | PyYAML reads the key `on:` as boolean `True` | `load_storyboard` restores `on` keys. |
| `storage_state()` empty after `connect_over_cdp` | Playwright limitation with persistent contexts | `browser.session_state()` reads localStorage from the open tabs, in memory. |
| A locator matches a hidden twin (hidden tabs, off-screen copies) | duplicates in the DOM | Add `:visible` (or a `:not(...)` of the twin's class) to the css. |
| QA flags data hidden off-canvas (notification drawer) | text scan of the whole DOM | Text scan keeps only on-screen, uncovered elements. |
| `libx264` missing in system ffmpeg (Fedora) | ffmpeg-free build | `imageio-ffmpeg` static binary (libx264 + libass) from the venv. |
| Subtitles fall back to another font | brand fonts not installed | Fonts in `assets/fonts` passed as `fontsdir`. |
| `tee` polluted a JSON file | shell plumbing | Scripts write their own files; never pipe JSON through `tee`. |
| Cards: subtitles over the logo | footer at the bottom | Card footer sits at the top; the bottom band belongs to subtitles. |
| `storage_state` session not accepted headless | app keeps auth in sessionStorage / memory | `record --in-login-browser` records inside the visible window (keep it un-minimised). |
| edge-tts fails intermittently | free endpoint, network | Retries ×3; if it keeps failing, `voice.provider: elevenlabs` with a key. |
| Release dir name in card corner | `tag` defaults to product · version | Set `tag:` on every card. |
| Looks like advice | named buy/sell shown | Demo data must look real (no sample label); no named recommendations. See SKILL.md 'Rules learned'. |
| Zoom lands on the wrong thing / on the chat drawer | a drawer or panel left open by an earlier take shifts the layout (prefs remember `chat_panel_open`) | Setup closes the drawer (`button.ag-chat-icon.ag-chat-head-wide` when `:root[data-chat=open]`) and collapses the sidebar ("Plegar el menú"); re-measure boxes with a probe screenshot. |
| Chat take leaves an empty "Conversación nueva" / failure toast / POST /chat/runs 404 | a failed turn, or an empty `chat.json` (the app then invents a new thread id per read) | `record` runs `scripts/demo_reset.py` (real empty thread, drawer closed); `--probe` checks the AI first. |
| AI scene: "El asistente no está disponible… api_error" | local free chain dead: Groq 403s from the dev network, OpenRouter free has a daily cap (resets 00:00 UTC) | Probe first: `llm._free_backends()` and stream "di hola" per backend; record the AI take only when one answers. |
| Framed square in the middle of a chat take | overlay `<style>` unparsed after the drawer opened; root fell back to the UA popover box | Overlay CSS is also an adopted stylesheet. |
| Cursor covers the text being typed | pointer parked on the input | `fill` hides the cursor until the next mouse move. |
| Zoom pumps / page jumps when the answer lands | zoom_out + re-zoom, visible scroll | Chain zooms without zoom_out; scroll with `held: true`. |
| Video looks like Ánfora, a title sits alone | generic card | Landing card template; `card.shot` required (formato.md). |
| Hook frame is the whole page, tiny | first zoom eased in late (lead before narration) | Start zoomed on the answer to the hook question (`at: 0`, short `dur`), reveal the whole view on the next phrase. |
| Click on a small control unreadable | clicked at full frame | Zoom to the control (≈2.4×) on the word before, click, then pull back. |
| Disclosure pill covers page title | pill top-centre | Pill burned top-right. |
| `ffmpeg` not on PATH (macOS) | no system ffmpeg | `$PY -c "import imageio_ffmpeg;print(imageio_ffmpeg.get_ffmpeg_exe())"`; 2 fps sheets: `-vf "fps=2,scale=480:-1,tile=4x3"`. |
| Clip zooms/pops on a click nobody sees | setup steps (unrecorded) left events in the timeline | `Recorder.start()` empties `events`. |
| Subtitles cover the question being typed | bottom subtitles over the chat input | `fill` marks a `type` event: subtitles go to the top while it types. |
| Tooltip cut at the top under auto-zoom | hover zoomed like a click | Hover auto-zoom uses 0.8× the scale. |
| Sidebar unfolded in a later scene / zooms land wrong | `get_by_role('button', name='Plegar el menú')` matched "Desplegar el menú" and toggled the persisted fold | `exact=True` and `wait_for` the button in every setup. |
| Mi plan tab shows a skeleton while recording | the tab loads slowly | Warm it in setup (visit the tab), then switch away and record. |
| Transient banner "la fuente de precios no responde" in frame 0 | price feed retry at page load | Start with a zoom at `at: 0` that excludes it; hide it in clean screenshots. |
| Card shot cropped, unclear what it shows | recorded frame zoomed + `object-fit: cover` | Dedicated 2× element screenshot, `shot_size`; see SKILL.md 'A shot shows ONE thing'. |
| Claude scene looks like MyBrainStock | global brand on every card | `card.brand` override (logo, colours) and a Claude-looking shot. |

| Map tooltip never opens on hover | `ring: true` draws an overlay that takes the pointer | No `ring` on a `hover` step; highlight the tooltip on a later word instead. |
| Clicking a map dot opens the detail sheet, not the tooltip | the mobile UI context is a mouse context (no touch): a mouse click = expand | `hover` the dot's hit circle (`.ag-rev-dot[aria-label^="XOM"] circle`); the tooltip opens after 300 ms. |
| `add_style_tag` silently does nothing | app CSP blocks inline `<style>` | Hide things from a `python` step with a MutationObserver setting `element.style`. |
| `shot: scene 'X' not recorded yet` in 9:16 | a card shot `{scene: X}` reads the 16:9 clip | Record 16:9 first, or use a PNG shot. |
| Highlight on "arriba/derecha" hits the help paragraph | text match finds the hidden copy first | Map axes are `text.ag-rev-map-axis`: quality axis `[transform]` (wide) / `[y="10"]` (narrow), cheap axis by its exact text. |
| Outro shot covers the title / runs off the bottom | `shot_size` in card px (canvas 1440×810), not image px | Keep it within 696×530 (16:9) and 936×560 (9:16) at the PNG's ratio; `check` now enforces it on outros too. Card frames render at `record`, so re-record the card after changing it. |
| `mobile:` block with YAML anchors fails "list indices must be integers" | nested lists not flattened in the mobile override | Fixed in `common.load_storyboard` (flattens `mobile.setup/steps`). |
| Demo book reset between scenes / chat thread gone | `record` runs `demo_reset.py` every time | `RELEASE_VIDEO_KEEP_DEMO=1` keeps the seeded demo (card written, thread kept). |
| `set_content` page keeps the app's CSP / overlay missing | content set on top of an app page | `page.goto('about:blank')` first, then `set_content`, then `await rec.overlay()`. |
| Next scene opens zoomed in | a `zoom` persists across a `goto` | Start each scene with its own zoom at `at: 0` or `zoom_out`. |
| Static page clip is a handful of frames | nothing moves: dupes are dropped | Give the scene a zoom/scroll/highlight per narrated beat. |
| Stale-price note `.ag-stale` still on screen | it is a `<p>`, not a `div` | Hide `.ag-stale` by class; `.ag-activity` (background-job toast) and `.ag-chat-fab` too. |
| `inspect_page.py` hangs | `networkidle` never settles (polls) | Use `domcontentloaded` + `wait_for` a selector in ad-hoc scripts. |
| Click lands after the narration moved on | action anchored to the last word | Put the action early (`at: 0.15` or an early `on:` word); setups park the cursor (`hover`) on the target. |
| `--format 9x16` ignored / argparse error | format passed inside a quoted variable | Pass `--format 9x16` literally. |
| Today's "Hoy" tile contradicts the AI headline / jumps between scenes | live quotes after the US open; card written hours earlier | Record outside 15:30–22:00 CET, or rewrite the card (`POST /today?force=true`) and serve one `GET /api/v1/today` snapshot via `page.route` to every scene. Check the snapshot has `personal.book.rows` first: with the price feed down the rewrite comes back with `book: null` (no tiles). |
| Index line (S&P 500) missing on /today chart | `EURUSD=X` download failed; SPY has no ECB fallback in `daily_book.compare_series` | Check `/api/v1/today/book?index=SPY` returns two lines before recording; NordVPN exit IPs get Yahoo 429. |
| 9:16 app looks cropped / small on the phone | old square stage (540×600 in a 1080×1200 box) | Phone viewport 540×960 drawn 2× over the whole 1080×1920 canvas (`mobile_ui_viewport`); headline sits on a top scrim; a scene with `headline` gets body `padding-top: 150px` + `scroll-padding-top: 160px` so `scrollIntoView` lands below it; captions are an opaque box (MarginV 330), keep the narrated element above y≈1450. |
| Mobile step clicks a mode chip but the next frame shows the old mode | click lands before the chart re-renders (2A on the map) | `wait_for` text that only the new mode shows (e.g. 'Más baratos') before the next step. |
| Chat scene answers on the previous video's thread | `RELEASE_VIDEO_KEEP_DEMO=1` skips `demo_reset`, so the chat is not cleared | Record a chat-question scene without KEEP_DEMO (the reset only clears chat, seeds rules, closes the drawer); use KEEP_DEMO only to re-take a later scene on the same thread. |
| /today shows the AI headline "X cumple su regla de salida…" (reads as sell advice) | demo exit rules + daily card | In setup: `.td-headline` `visibility: hidden` and hide `.td-lines > li` containing "regla de salida"; start on `.ag-kpis`. |
| Local screen crashes "Esta pantalla ha fallado" (`reading 'length'`) | 8502 server older than the bundle it serves (new endpoint 404) | Restart the local server after rebuilding the bundle; check the new endpoint returns 200. |
| /today KPIs show only the S&P 500 (no "Desde tu inicio" book tile) | the stored daily card lost `facts.index` (index download failed when it was written) so `book` is `{}` | Click `button[aria-label="Regenerar"]` on /today once the feed answers, then record with `RELEASE_VIDEO_KEEP_DEMO=1` so the card stays. |
| "Ver análisis" opens only at the scene's end ("Resumiendo la comparativa…") | the line's analysis is written by the LLM on first open | Warm it in setup: click the toggle, wait for `.td-an-verdict`, click again to fold; the scene's click then opens it at once. |
