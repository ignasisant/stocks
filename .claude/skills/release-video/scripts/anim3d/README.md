# anim3d — toy 3D scenes (optional, dormant)

The 2D `kind: explainer2d` (`../explainer2d/`, `references/explainer2d.md`) is the default for concept scenes since 2026-12-06; this 3D engine is kept as is and not polished.

`engine.js` and `index.html` are copied from the canal-curiosidades skill `animacion-estilo-lpa`
(`template/engine.js`, `template/index.html`, 2026-12-05) and adapted here: brand colours and fonts
come from config `brand:` instead of the canal yellow and Montserrat, a `mbs` set (brand dark) and a
`grow` prop animation were added, and the page loads three.js from `vendor/` (no CDN, no npm at
render time). The canal project is untouched.

- `vendor/` — three.js r187 (`three.module.js`, `three.core.js`, MIT, `LICENSE-three`).
- Fonts are served from `../../assets/fonts` (Epilogue, Instrument Sans).
- Driver: `../anim3d_render.py` (Playwright, frame stepping through `window.renderAt(t)`, JPEG frames
  piped to ffmpeg). Chrome is used if installed (`channel='chrome'`), else Playwright Chromium;
  WebGL runs in software (SwiftShader), roughly 0.1 s per frame at 540x960 and more at full size.
- Scene spec: `assets/templates/anim3d_twr.json`. Actors, sets and cameras: `references/escenas.md`.
- Add a character or set: a function in `engine.js` (`SETS` / `BUILD`) and a line in `escenas.md`.
- Status: optional, dormant. Credit: engine adapted from the canal-curiosidades skill `animacion-estilo-lpa`. Assessment in `references/PARIDAD.md`.
