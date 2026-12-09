# explainer2d — 2D animated explainer scenes (recommended)

`kind: explainer2d` makes a 9:16 explainer in the style of the canal-curiosidades reference frame: dark
starry set, a glass box holding an animated prop, a live counter badge, a top pill, a big two-line title
with highlighted words and a small handle. It is HTML/SVG/CSS posed by time `t` (`window.renderAt(t)`),
rendered by Playwright frame stepping, with brand tokens. No GPU, no three.js, no downloads.
Same interface as `anim3d`: fitted to lead + narration + tail, same clip contract, built by `release.py build`.
The 3D engine (`scripts/anim3d/`) stays in the repo as optional and dormant; it is not the default.

Files: `scripts/explainer2d/{index.html,props.js,engine.js}`, `scripts/explainer2d_render.py`.

## When to use
A concept that needs a picture and not the product: "same money", "why two returns differ", "what a
rebalance is". Numbers on screen must still come from the app or a claim in `claims.md`; props are
illustrations, never data. Product proof stays `ui` scenes. 9:16 only (`check` fails in 16:9).

## Recipe (what makes it watchable)
- Hook 0-3 s: the first scene opens on a question or a tension, pill `¿SABÍAS QUE...?` or a noun pill, title
  already readable at 0.5 s. Hooks A/B live in the script (`references/ganchos.md`).
- A cut every 2-5 s: either a new scene or a new `shots[]` entry (`at: seconds` or `on: <word>`, resolved
  against the real word timings, 0.12 s early). A shot change zooms the box slightly.
- A counter when there is something to count (badge below the box, eased count-up).
- One idea per scene, <= 9 title words, 1-3 highlighted words, one prop family per shot.
- Narration 2.4 words/s, <= 45 s. Captions are the standard karaoke ones; do not repeat them in the title.

## Scene block
```yaml
- id: aportes
  kind: explainer2d
  narration: "Tú no metiste todo el dinero el primer día. Fuiste aportando poco a poco."
  claims: [C2, C2]
  explainer2d:
    pill: TU CARTERA            # top pill; ¿SABÍAS QUE...? for the hook
    title: "Aportas\n*poco a poco*"   # *word* = highlight, \n = line break; auto-shrinks to 960 px
    sub: ""                     # optional line under the title
    box: {x: 90, y: 620, w: 860, h: 510}   # false hides the glass box
    badge: {label: Aportaciones, from: 0, to: 5, unit: "", prefix: "", decimals: 0, color: gold, at: 0.3, dur: 2.6}
    props: [{type: calendar, marks: 5, month: Cada mes, s: 0.85}]
    fx: [{type: orbit}]         # rise | burst | orbit particles
    cam: {from: 1.0, to: 1.06}  # slow push
    shots:                      # optional; each shot may override title/pill/props/badge/fx
      - {at: 0, props: [...]}
      - {on: aportando, props: [...]}
```
Every prop takes `x, y, s` (offset, scale), `at` and `until` (seconds in the scene).

## Props catalog
| type | options |
|---|---|
| coin | `r`, `label` (€), `spin`, `bob` |
| stack | `n`, `r`, `gap`, `every` (s between coins) |
| bars | `values`, `values2` (paired), `labels`, `w`, `h`, `color`, `color2`, `show`, `unit`, `delay`, `legend: [{color, text}]` |
| balance | `from`, `to` (tilt), `left`, `right` (labels), `lcoins`, `rcoins`, `lcolor`, `rcolor`, `delay` |
| jar | `fill` (0-1), `label`, `delay` |
| piggy | `label`, `delay` |
| shield | `icon` check or lock, `color`, `delay` |
| ribbon | `points`, `points2` (0-1 coordinates), `w`, `h`, `marks: [{at, label}]`, `color`, `color2`, `delay`, `dur` |
| growth | `points` (real part, 0-1), `proj` (dotted projection from its last point), `labels: {start, end, proj}`, `w`, `h`, `color`, `delay`, `dur`; use for a portfolio value over time |
| calendar | `kind` calendar or clock, `month`, `marks` (count), `from`, `to`, `delay`, `dur` |
| percent | `text`, `color`, `r` |
| juan | `pose` (hi, shrug, meh, shock, facepalm, happy, think), `shirt`, `from` (left, right, none), `flip` |
| bank | `label`, `pulse` |
| coinflow | `from [x,y]`, `to [x,y]`, `n`, `every`, `r`, `arc`, `dur`, `label` |
| pile | `n`, `r`, `every`, `label` |
| yearflip | `from`, `to`, `label`, `dur`, `delay` |
| moneybars | `bars [{v, color, label, delay, dur}]`, `max`, `w`, `h`, `bw`, `unit`, `slice {bar, from, to, at}` |
| stamp | `text`, `sub`, `color`, `rot`, `w`, `size`, `subsize` |
| bubble | `text`, `side` (l, r), `w`, `h`, `size` |
| tags | `text`, `n`, `every`, `color`, `size`, `spread` |
| ficha | `name`, `ter`, `ringAt`, `w` |

Scene or shot `tint:` (sky, warm, mint, alert, night) gives a bright background that changes per beat. `fx` is a list: `[{type: burst, color, n, at, cx, cy}]`.
Colours: `gold`, `accent`, `info`, `up` or any hex. New prop: a function in `props.js` plus its anchor in
`ANCHOR` (`engine.js`), a name in `EXPLAINER2D_PROPS` (`release.py`) and a row here.

## Title and pill rules
- Pill top at y >= 245, title block starts at y 345 and must not touch the box; the badge sits below the box.
- Safe zones (9:16): nothing above y 240 or below 1440, side margins 40, no content in x >= 950 for y 900-1500
  (platform icon column). `--check` samples every 0.5 s and `build` prints `safe-zone:` problems.
- Rule conflict, decided: the memory rule "no top headlines on ui/render scenes" stays for `ui` scenes
  (product footage). Explainer scenes follow the reference: top pill + big title are part of the format.

## Flow through release.py
1. Write `escenas.yaml` + `claims.md` + `guion.md` (draft). The user approves the script 100% first.
2. `release.py check --work W --format 9x16 [--consistencia]` (script vs scenes vs timings).
3. `release.py tts --work W` (real word timings), then `release.py build --work W --format 9x16`.
4. `release.py qa --work W --format 9x16`, then read the contact sheet frames.
Stills without voice: `python scripts/explainer2d_render.py --board W --out W/stills [--scene id] [--check]`
or one spec: `--spec s.json --still 2.0 --out f.png`. Thumb/cover: a still at 1-1.5 s of the hook scene;
for the app's own cover use `scripts/make_brand_kit.py cover`.

## Cost and QA (measured 2026-12-06, 1080x1920, JPEG frames, Mac)
0.05-0.07 s/frame: a 10 s scene renders in about 12 s, a whole 9.6 s build in 27 s. Test clip: -15.9 LUFS,
true peak -2.8 dB, qa ok, karaoke captions inside the safe zone. QA = `qa.py` hard fails + reading the
frames by hand (title not clipped, badge not over the box, nothing near the icon column).

## Worked example
`~/Movies/mybrainstock-videos/release_2026-12-concepto-2d-mismo-dinero/`: five scenes (balance, calendar,
unequal bars, paired bars, two-line ribbon) for "¿Le ganas al S&P 500? Con tu mismo dinero", 59 words.

## Optional local filters
`release.py escuchar` (Whisper word-error-rate per scene) and `release.py revisar` (local VLM frame review) are
ported from the canal and documented in SKILL.md, section "Optional: local filters". They work on explainer2d
scenes too: the frame is taken from the mounted video, and the card title/subtitle or the first narration
sentence is the expected text.
