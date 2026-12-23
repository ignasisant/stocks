---
name: release-video
description: Make a short explainer/social video (≤60 s) of a MyBrainStock release or feature — by default a 2D story with characters voiced phrase by phrase in the cloned Spanish voice; as a variant, real product footage of the app signed in as a throwaway demo account, recorded with Playwright — with burned-in + .srt subtitles, soft music, branded closing — plus post copy for Instagram/TikTok/X/LinkedIn. Use it whenever the user asks for a video of a release, PR or feature, a demo/tutorial/explainer clip, "vídeo de la release", "vídeo de las novedades", "vídeo para redes", or wants to show what a change does, even without saying "skill".
---

# release-video — vídeo de una novedad de MyBrainStock

Pipeline (historia 2D, por defecto): **tema → guion → aprobación → borrador → voz → aprobación → montaje → QA → aprobación → notas**.
Variante grabación de la app: gather → guion → aprobación → voz → grabación → montaje → QA → notas.
Mechanics are in `scripts/release.py`; your job is understanding the change, writing script and
storyboard, driving the app and judging the result. Adapted from Amphora's hermes-release-video.

```bash
R=.claude/skills/release-video/scripts/release.py; PY=~/.cache/release-video/venv/bin/python   # from the repo root; setup: README.md
```

## Inputs
A PR (URL / `owner/repo#n` / number) and/or a feature description — at least one. Optional: focus,
duration (60 s), language (es-ES), environment (`local-demo` default, `local-demo-en` for en-US).
There is no `--auto`: the script is approved by the user in 100 % of cases. Videos are made for social, so
**9:16 (1080×1920, Reels/TikTok/Shorts) is the primary deliverable** and 16:9 1080p30 (landing, YouTube, X,
LinkedIn) is optional: run `$PY $R check|record|build|qa --work $W --format 9x16` (16:9 is the default
format of the commands, so the flag is needed for the primary one). Ship the 9:16 first. UI scenes are
re-recorded in the phone layout (`video.mobile_ui_viewport`, 540×960, drawn 2× over the whole 1080×1920 canvas; headline and captions sit on the UI): the
app's real mobile UI, legible on a phone. A scene overrides its desktop steps with a `mobile:` block
(`setup`/`steps`): no side-menu closers or zooms, tab strips scroll, scroll the subject into view.
Set `mobile_ui_viewport: null` to fall back to cropping the 16:9 take (`focus: [fx, fy]`).
Deliverable: `release_<ver>_9x16.mp4`/`.srt`; optional `release_<ver>.mp4`. Free: ffmpeg only.

**Start from the standard format: read `references/formato.md` first.** Default since 2026-12-15 (user
decision): a 2D story (`kind: explainer2d`) with the local cloned voice, audio phrase by phrase and
three approvals (script, audio, video); the brand shows only in the closing scene. Recording the app
(hook on real UI → mapa → IA → MCP → branded outro, the flow sections 1, 4 and the template describe)
is the variant, for when the app on screen is the proof. Both share the landing branding.

## The default flow: a 2D story, three approvals
Each stage ends in something the user approves before the next one starts (script → audio → video).
`C="--config $W/config.yaml"` (written by `init`; a global flag, before the subcommand).

| # | Stage | Command | Done when |
|---|---|---|---|
| 1 | Topic | fill `W/validacion_tema.md` (`references/ganchos.md`, "Validación") | the table is shown to the user: outlier ×3 over the account's median in 2+ accounts |
| 2 | Script | write `W/guion.md` (three hooks, critics' round) and `escenas.yaml` with `frases:`; `$PY $R $C check --work $W --format 9x16` | `check` OK and **the user approves the script** |
| 3 | Draft | `$PY $R $C borrador --work $W --format 9x16` → `borrador.png` (no voice needed, seconds) | composition reads on a phone; fix planes here, not on a finished version |
| 4 | Audio | `$PY $R $C tts --work $W`, then `$PY $R $C frases --work $W` | every phrase voiced; listen list read; joined m4a sent and **the user approves the audio** |
| 5 | Video | `$PY $R $C build --work $W --format 9x16`, `$PY $R $C qa --work $W --format 9x16` | `qa` ok, self-review gate (section 5) passed, **the user approves the video** |

What `check` enforces for a story (`scripts/reglas.py`, switches under `reglas:` in the config; each is a
user decision): no «IA» in the narration; the video ends on «Síguenos para más.»; the link and the brand only in the closing scene (the
CTA scene, plus a follow scene of its own if there is one); the hook repeats none of the last 10 rows of
`calendario.md`. It warns on: a number with no pause after it (the user asked for one after every number, then said not
every number needs it: listen before adding the comma), a phrase of two words or fewer (about one take in ten passes), the voice
starting after 0.15 s, more than one written text in the first second, more than 5 s without a cut, a speech bubble whose tail ends over 100 px from every character, two characters drawn overlapping, and a
`guion.md` without three hook candidates of different formulas or without the critics' round.
Self-tests: `$PY scripts/reglas.py --selftest`.

What rules cannot do (measured on 24 versions of two videos, 2026-12-15): 3 versions were caused by a
checkable rule (6 counting secondary causes), 10 by taste, 5 by script changes, 4 by what only an ear
catches. Checks remove the first group; the draft sheet and the per-stage approvals are for the rest.

## 1. Gather and understand
1. `$PY $R init --version <slug>` → release dir `W` (`~/Movies/mybrainstock-videos`) with the story
   template: `escenas.yaml`, `config.yaml`, `guion.md`, `validacion_tema.md`. `--formato grabacion`
   copies the app-recording spine (`assets/templates/escenas.yaml`) instead.
2. `$PY $R gather --work $W --pr <refs…>` → `contexto.json` (PR body, commits, files). With no PR,
   read the code / `src/stocks/web/onboarding.py` card and write the context in `W/contexto.json` by hand.
   `gather` also writes `W/claims.md` (re-running it only appends): every claim the video may make with
   its origin (PR title/body, `--feature "text"` sentences, landing/tour copy) and certainty. Open the
   app and raise or lower each certainty: `alta` seen or said by the product itself, `media` only declared
   by a PR (check it in the app before approval), `baja` inferred (may not be cited). Nothing outside
   that table goes into the narration. Adapted from the canal's `investigador`.
3. Classify changes (visible feature / improvement / fix / internal). Internal stays out. Same bar as
   `CLAUDE.md`: a scene is somewhere new to go; "one more broker" is a line, not a scene.

## 2. Script — `guion.md` + `escenas.yaml`
**Hard rule: nothing is voiced, recorded or built until the user has approved the script in writing,
every time, for every video (also a rebuild of an existing one). No exceptions, no `--auto`.**
Before writing it, analyse the PRODUCT, not the scene you are about to film:
- Take the product's own definition from `src/stocks/web/locales/es/landing.json` (`hero_title`,
  `hero_sub`, `hero_badge`) and `tour.json` (`welcome_body`); the whole app is far more than one view
  (assistant, real returns/risk/tax, import, sell-or-reinforce, plan, journal, today, sectors, ticker,
  calendar, learn, MCP, notifications). List what adds value and decide which of it this video covers.
- A "what is X" video states what it IS in the product's own words (not one feature) in the first
  sentence, and the assistant is part of it. A feature video may zoom in, but must still name the
  product and its category up front.
- Show the user, for approval: the narration line by line, the on-screen content per line, the
  product coverage (what is in, what is left out and why) and the goal questions you will check.
After approval, any change to narration or headline goes back to the user first.
Read `references/guion.md` and `references/escenas.md`. Write both in `W`; `$PY $R check --work $W`
validates kinds, word budget (≈2.4 words/s), that every `on:` word is in its narration and that every
narration sentence cites a claim: the scene's `claims:` list has one entry per sentence (ids from
`claims.md`, several as `'C3,C4'`; `-` only for a question or the outro CTA). It fails on a sentence
without an entry, an unknown id or a `baja` claim, and warns on `media` ones. A legacy board opts out
with `release.claims: false`. Self-tests: `$PY scripts/claims.py --selftest`. The
script rules the duration: cut words, never speed the voice. Always show narration and
on-screen content and **wait for approval**. No promises of returns, no advice ("compra X"):
it is a tool for tracking and understanding a portfolio.

## 3. Voice
Stories use the local clone below (`voice.provider: local` in the release's `config.yaml`). Without it,
`$PY $R tts --work $W [--scenes a,b]` uses the edge-tts neural voice (config `voice`), word timestamps
included; ElevenLabs optional (`ELEVENLABS_API_KEY`). Never espeak/pyttsx3/gTTS. Names and acronyms
go in `references/pronunciacion.yaml` (audio only).

**Local clone, phrase by phrase** (the way story videos are voiced; replaces the `phrases.py` copied into
each release). Write the scene's text once, as `frases:` instead of `narration:`:
```yaml
frases:
  - ['¡Compra Nvidia ya o te quedas fuera!', 0.45]   # text, pause after it (s)
  - {texto: '¿Y si cae?', pausa: 0.5, voz: juan}     # voz: a name under voice.local.voces
  - {texto: '¡Vende ya!', emocion: 'panicking, shouting in fear'}   # how the line is said, in English
  - Antes de decidir, se hace cuatro preguntas.      # default pause 0.4; none after the last
```
`$PY $R --config W/config.yaml tts --work $W [--scenes a,b] [--tomas 6] [--semilla 1]` voices each phrase
alone: 4 takes with fixed seeds (same text + same seed = same audio), and up to 12 when none of the 4
passes at the voice's usual pitch, stopping at the first that does. A take passes only if:
- Whisper heard every word and none more (figures and lexicon names compared as said; a «¿» the text
  does not have = said as a question);
- no dip over 0.17 s inside a word or between words the text runs together; a breath at a comma may last 0.4 s;
- not faster than 21 characters/s;
- median pitch within 8 semitones of its reference voice. The limit comes from approved narration
  (-5 to +7); for a character who shouts it is a guess: raise `tono_max` in that release's config if the
  ear wants the shout;
- two other listeners (Whisper medium and small) do not both hear another word at the same place;
- no faint stretch inside the phrase: a word that trails off into a whisper reads as a pause the text does not have
  (`hueco_flojo` 0.2 s under `hueco_frac` 0.25 of the median speech level, where there is no comma; the silence
  test alone missed «quién la», 2026-12-20: 0.1 s of silence plus a 0.2 s tail). `frases` also marks a chosen take
  where Whisper wrote a comma or period the text does not have (a hint, not a gate: Whisper adds commas on its own);
- no cut over 0.1 s inside the brand (`sin_corte`, default the Spanish respelling «mái brein stoc»: a
  release in another language sets its own or the brand goes unprotected).

`emocion` goes to the voice as an instruction beside the reference, for a line a character shouts or
doubts, and its liveliest passing take wins. Not yet approved by ear (first used 2026-12-15): send the
line both ways before relying on it. Such a line may sit 20 semitones from the voice; that allowance is
provisional, set so the first audio made this way would still pass, where «¡Date prisa!» reads near 400 Hz
(about an octave and a half over the voice; ask the user whether it still sounds like the same man). Pitch
is read with two ceilings, because a shout over 350 Hz reads at half its pitch with the speech one; on a
shout the estimators disagree («¡Que se escapa!»: 195 to 361 Hz), so take those figures as rough. Among the passing takes, those within 5 semitones of the voice go first and the liveliest of them is
kept. A colon is written and shown but voiced as a comma (the clone stops too long at «:»). Phrases of
different voices are brought to the same loudness before the scene is levelled. **No passing take = the phrase fails**: its scene's wav and timing are
removed, `tts` exits 1 and `build` refuses to run. Expect it on phrases of two or three words, where
often one take in ten passes: a longer phrase is the fix. Change the text or give the phrase `semilla: 1`; never
lower the gate to get a scene through without listening to what it lets in. Word times come from forced
alignment against the spoken text (`scripts/alinear.py`), so figures and the brand keep exact karaoke;
`narration:` scenes get the same alignment when the provider counts words another way. Chosen takes are
cached per phrase: a rerun voices only what changed. `voice.frases` in the config overrides any default
of `frases.DEFAULTS` (changing one re-keys the cache: every phrase is voiced again, so freeze audio the
user is judging before touching them). Self-tests: `$PY scripts/frases.py --selftest`.

- **One voice job at a time.** `tts` and `banco` wait for their turn (`~/.cache/release-video/voz.lock`):
  two jobs at once swap and the same 24 phrases took 3732 s instead of about 900. The lock only knows
  this skill's jobs; check `pgrep -fl frases_voz` before starting anything else that loads the model.
- **`$PY $R $C frases --work $W`**: one line per phrase (who, length, pace, pitch against its voice,
  takes that passed, pause after) with what to listen to first marked: pitch far from the voice, pace
  far from the rest, only one take passed. Send that list with the audio.
- **`$PY $R $C banco [--palabras Nvidia …]`**: the bank of hard words (`references/banco_fonetico.yaml`).
  Each spelling is said 5 times inside a full sentence and three listeners hear it; its verdict is a place
  to listen, not a decision: the listeners misspell unknown names on their own (the brand spelling used in
  published videos scores 3/5) and write a word right even when its stress is wrong. Compare with the
  `control` entry (an easy sentence: 2/5 clean on 2026-12-15, so 2-3 of 5 is noise), and change `pronunciacion.yaml` only after the user has heard the takes.
- **`$PY $R $C oido --work $W`** (run with the voice env's python): per scene wav, how much it still
  sounds like the narrator (Resemblyzer cosine against `voice.local.ref`; approved scenes 0.89-0.97, Spain's
  edge voice 0.75, a Mexican one 0.56, so under 0.85 is flagged) and whether the accent is Castilian
  (phoneme model: share of the /θ/ the text asks for, «z» and «c» before e/i, that were heard; Spain 1.0,
  Mexican 0.6, Argentine 0.4: ≤ 0.6 with four or more expected is flagged as seseo). Whisper hears neither.
  One-off downloads, done 2026-12-20: model `facebook/wav2vec2-xlsr-53-espeak-cv-ft` (1.2 GB, Apache-2.0,
  Hugging Face cache) and `~/.cache/release-video/sim-venv` (Resemblyzer 0.1.4). Per scene, not per
  phrase, and a shouting character lowers the similarity: a flag is where to listen, not a verdict.
  Scripts: `scripts/fonemas.py`, `scripts/parecido.py`.
- Stopping at the first passing take was tried on paper and rejected: it drops the choice of the
  liveliest take, and flat character lines are the complaint on record.

## 4. Recording
- The app is account-only (guest mode retired in #300: `?guest=1` and every signed-out path show the
  landing). Takes run signed in as the throwaway demo account `video-demo@example.com` (`env local-demo`;
  `local-demo-en` = `video-demo-en@example.com` for en-US) on a **local** server: `uv run stocks dashboard`
  from `repo` (default `~/Documents/stocks`). `record` resets the account (`scripts/demo_reset.py`) and
  mints its session with the app's own secret; `recorder.demo_cookies` refuses anything but
  `*@example.com` on localhost. **Never record a real account or prod** — no `browser start`, no session copy.
- Missing demo account (`data/users/video_demo_*` absent): copy the sample book `data/users/_guest/*`
  into it and relabel its 'demo…' `note` rows (else `demo.has_real` walls /review) before recording.
- Unmerged branch: serve it from its worktree with the checkout's data and secret, so the minted cookie
  and the demo book are the same ones: `ln -s ~/Documents/stocks/secrets.toml <wt>/` then
  `STOCKS_DATA_DIR=~/Documents/stocks/data uv run stocks dashboard --port 8502` in `<wt>`, and set the
  env's `base_url` to that port.
- Explore before scripting steps: `$PY .claude/skills/release-video/scripts/inspect_page.py --env E --url … --shot x.png --text 1500 --code steps.py`; read screenshots for selectors.
  A scene the demo book cannot show well becomes a `card`/`diagram` (**plan B**).
- `$PY $R record --work $W --env E [--scenes …]`; `--setup-only` checks selectors. A failed scene
  leaves `clips/<id>/failure.png`; fix the step or turn it into a card.

## 5. Build and QA (mandatory)
1. `$PY $R build --work $W [--scenes changed]` — clips fitted to narration, zooms, crossfades,
   karaoke subtitles (spoken word in the accent), auto-zoom on clicks when a scene has no manual
   zooms, click/pop/whoosh SFX, music ducked, −16 LUFS, H.264/AAC 1080p30. A 2D clip whose block, word
   times, voice file, config and engine are unchanged is kept, not rendered again (`--force` renders all).
2. `$PY $R qa --work $W` — duration, format, loudness, sync, PII + error/loading text, plus
   `qa/contact_sheet.jpg`. It **fails** on: a 2D opening whose first frame has under 15 % of what is drawn
   at 1 s (open the first scene composed: `intro: false` in its `explainer2d` block; 15-60 %, or an empty
   opening of another kind, is a warning), a sound effect less than 8 dB under
   the voice (`sfx.bajo_voz_db`; measured on the stems, so effects mixed in outside the pipeline are not
   seen), and subtitle timing spread by word length instead of aligned. It **warns** on a voice that
   starts after 0.25 s (`lead: 0.1` in the first scene) on a sound in the final mix with no voice over it as loud as the voice allows (an effect mixed outside the pipeline), and on anything outside the safe zone. The report
   carries `size_kb` and `fits_upload` (upload tool cap, `upload_cap_kb`): the original is what gets
   published, so over the cap is a decision for the user, not a re-encode. **Look at the contact sheet and frames of every UI scene**: readable
   subtitles, right thing on screen, no sample-book weirdness, no error/empty screens. Traps: `references/problemas.md`.

3. **Self-review gate — before telling the user the video is ready.** `qa: ok` is only technical; it is
   never "done". Open EVERY `qa_<format>/frame_*.png` (not only the contact sheet) and judge each scene
   as a viewer on a phone, in the 9:16 file first. Write the verdict per scene (one line) in your reply;
   fix and rebuild until all pass. Do not wait for the user to find these:
   - **Hook (0-3 s)**: characters in a situation (story) or moving real UI (recording), or a question with
     stakes; never a static title card. Frame 0 is already composed.
   - **Frame**: nothing cut by the edges, caption or bottom nav; no dead black band; cards show whole.
   - **Cursor/highlight** never covers the text being narrated; zoom lands on the narrated element.
   - **Voice = screen** at each subtitle: what is said is what is visible (last words included).
   - **Something happens** in every UI scene (a click, an edit, a scroll), not a static page.
   - **Looks real**: no internal labels (model name, thread title, `example.com`), empty states,
     0 % tiles, error/price-feed banners, mock cards that pass as real captures of another product.
   - **Brand**: karaoke accent, colours and logo match the product being shown (Claude cards = Claude).
   - **Ending**: story: logo, name and CTA readable, then «Síguenos para más»; recording: the phone outro
     (formato.md "Cierre"), phone screen sharp and on the video's topic.
   - **Story only**: every bubble's tail ends on who speaks; no character covers another; nothing of the
     brand before the closing scene.
   - **Goal check (last, and the one that matters)**: write 3-4 questions about whether the video does
     its job and answer them from the video itself, not from the script. For a "what is X" video: does a
     stranger know what the product is within 5 s; is the NAME both said and on screen from the first
     scene (not only the closing card); does every scene serve that definition; is the next step clear.
     For a story (the default) the brand shows only in the closing scene (user, 2026-12-15): ask instead
     whether the hook's promise is paid, and whether name and next step are said and on screen at the end.
     Any "no" means redo the video, then re-run the gate. Put the questions and answers in your reply.
   - **Headlines** in 9:16 hold ~25 characters; check none is clipped at the sides.
   Report the problems you fixed and any you could not (e.g. needs a real capture).

## Optional: local filters (free, no Claude tokens)
Two pre-filters ported from the canal. Both are **filters, not verdicts**: the self-review gate above
still decides, and a flag only tells you where to look first.
- `$PY $R escuchar --work $W --format 9x16 [--max-wer 0.05]` — Whisper (`mlx-whisper`, Apple Silicon) hears
  each scene's wav and compares it with the spoken narration. Writes `build/audio/escucha.json` (WER per scene,
  mis-heard words, long pauses). Names Whisper writes as spelled («S&P», «MyBrainStock») are not counted as
  errors: the voice said the lexicon form. The check cannot catch a voice that is wrong but spelled right.
  First run downloads the model (~1.6 GB). Exit 1 if WER > limit: fix `pronunciacion*.yaml` or the text.
- `$PY $R revisar --work $W --format 9x16 [--scenes a,b]` — Ollama `qwen3-vl:8b-instruct` reads one frame per
  scene of the mounted video against the card title/subtitle and narration. Writes
  `build/qa_9x16/revision_local.json` (`marcadas` = scenes to look at first). Needs `ollama serve` and
  `ollama pull qwen3-vl:8b-instruct`; ~3–40 s per run for five scenes. Fails with exit 2 if Ollama is down.
Both read the build from the mandatory `build` step (`build/audio`, `build/video_9x16.mp4`); run them after
`build`. Trial period: adopt them as a gate only after they miss no problem Claude sees, across three videos.

## Optional: measure and choose
- **Pace targets from references**: `$PY scripts/analyze_reference.py <local.mp4> --out DIR` → cuts/min, median shot,
  first cut, LUFS. Run on 2–3 product videos you like (the user supplies the files; never download or reuse
  third-party footage) and compare with ours (`qa` output). Record the numbers in `references/formato.md`.
- **Taste round**: when a style is open (card look, caption style, music), render 3–5 options on one short
  scene into a folder, check each against its label, then `$PY scripts/review_page.py DIR --open`. The user
  marks keep/maybe/drop and pastes the verdicts; write the winners as rules in `formato.md` / `problemas.md`.

## Rules learned (video review 2026-11)
- **Never label footage as sample/example.** The video must look like a real user on a professional
  product (user, 2026-11-27): no `release.badge`, no "ejemplo"/"inventado"/"Ilustración" in narration, card
  tags or post copy; narrate "tu cartera". Make the demo data earn it: no `example.com` email on screen,
  no empty-state numbers, no price-feed banners. Never show a named sell/buy recommendation (e.g. "Recortar
  AAPL") as advice: prefer ticker, calendar, sectors. Mock cards of other products need a real capture.
- **No internal labels on cards.** The card footer shows `release.version` by default: set `tag:` on every
  card to a neutral brand line (e.g. `tag: mybrainstock.com`) so the release dir name never leaks.
- **Subtitles must not cover UI.** In qa frames check the bottom cards/numbers; keep copy short or
  move the zoom/scroll so the figure being narrated is not under the caption.
- **Voice matches screen.** Do not narrate what is not shown; the page
  title on screen must match the word used (Asignación vs cartera).
- **Hook = a number or a question with stakes in the first 3 s**, not a static title; zooms ≥1.6×
  and thicker highlights so they read on a phone; no silent gaps >2 s.
- **Differentiators first.** For MyBrainStock: the Quality×Price map on `/review` (with the 1A/2A trail),
  the AI assistant answering about the book, and the MCP connector (Claude reading your book).
  Value/TWR/FIFO/sell lists are copyable basics: supporting shots only, never the spine of a video.
- **AI footage** runs on the same demo account (`env local-demo`). Gemini BYOK via
  `scripts/demo_gemini.py`, model flash-lite. Never the owner's account. Full workflow: `references/formato.md`.
- **Branding = the web landing**, never a generic dark card: every card has a real `shot`, `*gradient*`
  title words, the outro a `cta` and the app's phone screen (`card.phone`). `check` enforces both.
- **MCP lives in Claude's client**, not the app: Playwright cannot record it, and the connected
  `mcp__topstocks__*` tools read the owner's real book — never put that output on screen.
- **Review frames densely** (≈2 fps per UI clip), not 6 stills: zooms must land on the narrated element
  (`zoom target:`, not guessed `box:` pixels). You cannot hear audio: voice is the user's call — give
  2–3 short samples before building. No draft goes to the user that you would not post yourself.
- 9:16 re-records UI in the phone layout: give each UI scene a `mobile:` block; a transient yfinance banner ("la fuente de precios no responde") can show in a recording, hide it in setup. `kind: video` scenes are letterboxed.
- **Two platforms = two looks.** When a scene is about another product (Claude…), its card, logo, colours and
  imagery are that product's, never MyBrainStock's, or the viewer cannot tell them apart. `card.brand:`
  overrides the global brand per card (`name, logo, plain: true, accent, cta, info, soft, up, background,
  text, muted, border`); Claude theme: `assets/logo/claude.svg`, terracotta `#D97757` on cream `#F5F4ED`.
  Until a real capture exists, a mock page of the other product is a placeholder: say so to the user.
- **A shot shows ONE thing, whole.** A zoom-baked frame cover-cropped in the shot box cuts the page and the
  viewer does not know what to look at. For a card, screenshot exactly the element at 2× (`clip=`) into a PNG
  in the release dir, hide floating bits (chat FAB, banners), and size the frame to it with
  `shot_size: [w, h]` (+ `shot_zoom: [1, 1.03]` for a gentle drift). Both boxes keep the PNG's ratio
  (`object-fit: cover` crops anything else) and stay in the free area: `shot_size` ≤ 696×530 (the 16:9 card
  canvas is 1440×810, not 1920×1080) and `shot_size_portrait` ≤ 936×560 (default 936×440 crops a tall shot).
  Render mocks at their content height (no empty flex space). `check` fails on either mistake.
- **Playwright `get_by_role(name=…)` matches substrings**: "Plegar el menú" also hits "Desplegar el menú" and
  toggles the persisted fold. Always `exact=True`; wait for the button before clicking.

## 6. Deliver
- `W/release_<version>_9x16.mp4`, `.srt` (plus `release_<version>.mp4` if 16:9 was asked), `guion.md`, `notas_release.md` (template in `references/guion.md`).
- `notas_release.md` carries post copy per network (IG/TikTok caption + hashtags, X, LinkedIn), in Spanish, ≤40 words each, link `mybrainstock.com`.
- Concept scenes (a picture, not the product): `kind: explainer2d` (2D animated explainer, 9:16 only, recipe in `references/explainer2d.md`). Numbers still come from claims. A 3D `kind: anim3d` exists but is optional and dormant, not the default.
- Before approving a script: check the last 10 rows of `~/Movies/mybrainstock-videos/calendario.md` (copy `assets/templates/calendario.md` there if absent) so topic and hook do not repeat; hook formulas in `references/ganchos.md`. Add the new row when delivering.
- `notas_release.md` also carries the publishing plan from `references/publicacion.md` (trial reel + two hooks, check stats at +48 h). Hooks A/B are approved by the user like any narration.
- Offer `$PY $R clean --work $W` (frames ≈1 GB). Report: paths, QA numbers, what was synthetic or a card. Do not publish anything; the user posts.
