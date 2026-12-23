"""Frame-stepping renderer for explainer2d scenes: HTML/SVG/CSS posed by time in headless Chromium, frames piped to ffmpeg."""

import argparse
import base64
import json
import mimetypes
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

from common import FPS, ffmpeg, load_config, write_json

HERE = Path(__file__).resolve().parent
ENGINE_DIR = HERE / 'explainer2d'
FONTS_DIR = HERE.parent / 'assets' / 'fonts'
ORIGIN = 'http://explainer2d.local'
CHROME_ARGS = ['--no-sandbox', '--hide-scrollbars', '--force-color-profile=srgb']
# Platform UI (9:16): nothing that matters above y 240 or below y 1440, nor under the right icon column.
W, H = 1080, 1920  # always portrait: 16:9 builds skip this kind (release.py check says so)
SAFE_TOP, SAFE_BOTTOM, ICON_X, ICON_Y = 240, 1440, 950, (900, 1500)


def norm(s: str) -> str:
    """
    Lowercase without accents or punctuation, for word matching.

    :param s: str, any word
    :return: str, normalised word
    """
    s = unicodedata.normalize('NFD', s.lower())
    return ''.join(c for c in s if c.isalnum())


def resolve_cuts(scene: dict, words: list[dict]) -> dict:
    """
    Turn each shot's `on: <word>` into an `at:` second, searched forward through the narration.

    :param scene: dict, the `explainer2d:` block
    :param words: list[dict], words with t0/t1 in scene seconds
    :return: dict, copy of the scene with every shot carrying `at`
    """
    out = dict(scene)
    shots = []
    pos = 0
    for sh in scene.get('shots') or []:
        sh = dict(sh)
        if True in sh:  # YAML 1.1 reads a bare `on:` key as boolean True
            sh['on'] = sh.pop(True)
        if 'on' in sh:
            key = norm(str(sh.pop('on')))
            hit = next((i for i in range(pos, len(words)) if norm(words[i]['text']).startswith(key)), None)
            if hit is None:
                raise ValueError(f'explainer2d: `on: {key}` not found in narration after word #{pos}')
            sh['at'] = max(0.0, words[hit]['t0'] - 0.12)
            pos = hit + 1
        shots.append(sh)
    if shots:
        shots[0]['at'] = 0.0
        out['shots'] = shots
    return out


def resolve_sfx(scene: dict, words: list[dict]) -> list[dict]:
    """
    Turn the scene's `sfx:` list into cues in scene seconds: `at: <s>` or `on: <word>` plus `kind`.

    `on:` finds the word searched forward through the narration and lands on its start. A riser's time
    is the payoff (assemble starts it earlier).

    :param scene: dict, the `explainer2d:` block
    :param words: list[dict], words with t0/t1 in scene seconds
    :return: list[dict], [{'t', 'kind'}]
    """
    from assemble import SFX_KINDS

    cues, pos = [], 0
    for c in scene.get('sfx') or []:
        c = dict(c)
        if True in c:  # YAML 1.1 reads a bare `on:` key as boolean True
            c['on'] = c.pop(True)
        if c.get('kind') not in SFX_KINDS:
            raise ValueError(f'explainer2d: sfx kind {c.get("kind")!r} not in {SFX_KINDS}')
        if 'on' in c:
            key = norm(str(c['on']))
            hit = next((i for i in range(pos, len(words)) if norm(words[i]['text']).startswith(key)), None)
            if hit is None:
                raise ValueError(f'explainer2d: sfx `on: {key}` not found in narration after word #{pos}')
            t, pos = words[hit]['t0'], hit + 1
        else:
            t = float(c['at'])
        cues.append({'t': round(t, 3), 'kind': c['kind']})
    return cues


def build_spec(spec: dict, timing: dict | None, brand: dict, scale: float, watermark: str = '') -> dict:
    """
    Fill defaults the engine needs: size, fps, brand tokens, watermark and spoken words.

    :param spec: dict, scene spec (width, height, fps, scenes[...])
    :param timing: dict | None, timings.json of the scene (words with start/end)
    :param brand: dict, config `brand:` block
    :param scale: float, render scale (0.5 gives a draft)
    :param watermark: str, small handle shown at the bottom of the free zone
    :return: dict, spec ready to serve to the page
    """
    out = dict(spec)
    out.setdefault('width', 1080)
    out.setdefault('height', 1920)
    out.setdefault('fps', FPS)
    out['width'] = int(out['width'] * scale)
    out['height'] = int(out['height'] * scale)
    out['brand'] = {k: v for k, v in brand.items() if isinstance(v, str) and v.startswith('#')}
    out.setdefault('watermark', watermark)
    if timing and not out.get('words'):
        out['words'] = [{'text': w['text'], 't0': w['start'], 't1': w['end']} for w in timing.get('words', [])]
    return out


def duration(spec: dict) -> float:
    """
    Length of the spec: the end of its last scene.

    :param spec: dict, scene spec
    :return: float, seconds
    """
    return max(float(s['end']) for s in spec['scenes'])


def launch_and_open(pw, spec: dict):
    """
    Open the engine page with the spec served from memory and wait until it is ready.

    :param pw: playwright instance
    :param spec: dict, spec built by build_spec
    :return: tuple, (browser, page)
    """
    try:
        browser = pw.chromium.launch(channel='chrome', args=CHROME_ARGS)
    except Exception:
        browser = pw.chromium.launch(args=CHROME_ARGS)
    page = browser.new_page(viewport={'width': spec['width'], 'height': spec['height']})
    page.on('pageerror', lambda e: print(f'page error: {e}', file=sys.stderr))

    def serve(route):
        path = route.request.url.removeprefix(ORIGIN + '/').split('?')[0] or 'index.html'
        if path == 'spec.json':
            return route.fulfill(status=200, content_type='application/json', body=json.dumps(spec))
        base = FONTS_DIR if path.startswith('fonts/') else ENGINE_DIR
        file = base / path.removeprefix('fonts/')
        if not file.is_file():
            return route.fulfill(status=404, body='')
        return route.fulfill(
            status=200, content_type=mimetypes.guess_type(file.name)[0] or 'application/octet-stream', body=file.read_bytes()
        )

    page.route(f'{ORIGIN}/**', serve)
    page.goto(f'{ORIGIN}/index.html')
    page.wait_for_function('window.ready === true', timeout=60000)
    return browser, page


def safe_problems(report: list[dict]) -> list[str]:
    """
    Compare one frame's boxes with the platform safe zones and with each other.

    :param report: list[dict], boxes from window.safeReport() (name, x1, y1, x2, y2)
    :return: list[str], human-readable problems (empty when the frame is clean)
    """
    by = {r['name']: r for r in report}
    out = []
    for name in ('pill', 'title', 'sub', 'badge', 'wm'):
        r = by.get(name)
        if not r:
            continue
        if r['y1'] < SAFE_TOP:
            out.append(f'{name} starts at y {r["y1"]:.0f} (< {SAFE_TOP}, under the top bar)')
        if r['y2'] > SAFE_BOTTOM:
            out.append(f'{name} ends at y {r["y2"]:.0f} (> {SAFE_BOTTOM}, under captions/UI)')
        if r['x2'] > ICON_X and r['y2'] > ICON_Y[0] and r['y1'] < ICON_Y[1]:
            out.append(f'{name} reaches x {r["x2"]:.0f} inside the right icon column')
        if r['x1'] < 40 or r['x2'] > 1040:
            out.append(f'{name} leaves the side margins ({r["x1"]:.0f}..{r["x2"]:.0f})')
    top = max((by[n]['y2'] for n in ('title', 'sub') if n in by), default=None)
    if top is not None and 'box' in by and top > by['box']['y1'] - 12:
        out.append(f'title/sub bottom y {top:.0f} touches the box top y {by["box"]["y1"]:.0f}')
    if 'badge' in by and 'box' in by and by['badge']['y1'] < by['box']['y2'] - 4:
        out.append('badge overlaps the box')
    return out


def check_safe(spec: dict, step: float = 0.5) -> list[str]:
    """
    Sample the scene every `step` seconds and collect the distinct safe-zone problems.

    :param spec: dict, spec built by build_spec
    :param step: float, seconds between samples
    :return: list[str], unique problems prefixed with the second they were first seen
    """
    from playwright.sync_api import sync_playwright

    seen: dict[str, float] = {}
    with sync_playwright() as pw:
        browser, page = launch_and_open(pw, spec)
        t = 0.5  # the first half second is the entrance animation, still moving
        end = duration(spec)
        while t < end:
            page.evaluate('t => window.renderAt(t)', t)
            for p in safe_problems(page.evaluate('window.safeReport()')):
                seen.setdefault(p, t)
            t += step
        browser.close()
    return [f'{t:.1f}s: {p}' for p, t in seen.items()]


def render_still(spec: dict, t: float, out: Path) -> None:
    """
    Render one frame to a PNG.

    :param spec: dict, spec built by build_spec
    :param t: float, second to render
    :param out: Path, PNG to write
    :return: None
    """
    from playwright.sync_api import sync_playwright

    out.parent.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser, page = launch_and_open(pw, spec)
        page.evaluate('t => window.renderAt(t)', t)
        out.write_bytes(page.screenshot(type='png'))
        browser.close()


def render_clip(spec: dict, out: Path, start: float = 0.0, end: float | None = None) -> int:
    """
    Step the engine frame by frame and pipe JPEGs to ffmpeg.

    :param spec: dict, spec built by build_spec
    :param out: Path, MP4 to write
    :param start: float, first second
    :param end: float | None, last second (defaults to the end of the spec)
    :return: int, number of frames written
    """
    from playwright.sync_api import sync_playwright

    fps = int(spec['fps'])
    end = duration(spec) if end is None else end
    n = max(1, round((end - start) * fps))
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg(), '-y', '-loglevel', 'error', '-f', 'image2pipe', '-framerate', str(fps),
        '-c:v', 'mjpeg', '-i', '-', '-an', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '17',
        '-pix_fmt', 'yuv420p', '-colorspace', 'bt709', '-color_primaries', 'bt709',
        '-color_trc', 'bt709', '-vf', 'scale=out_color_matrix=bt709', '-movflags', '+faststart',
        str(out),
    ]
    t0 = time.time()
    with sync_playwright() as pw:
        browser, page = launch_and_open(pw, spec)
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
        for i in range(n):
            page.evaluate('t => window.renderAt(t)', start + i / fps)
            proc.stdin.write(page.screenshot(type='jpeg', quality=95))
        proc.stdin.close()
        code = proc.wait()
        browser.close()
    if code != 0:
        sys.exit('ffmpeg failed')
    print(f'render: {n} frames in {time.time() - t0:.1f}s = {(time.time() - t0) / n:.3f} s/frame ({spec["width"]}x{spec["height"]})')
    return n


def inline_images(node):
    """
    Replace every `image` prop's `src` (a PNG path) with an inline `href` data URI, so the page needs no extra route.

    :param node: any, spec fragment; walked in place
    :return: None
    """
    if isinstance(node, dict):
        if node.get('type') in ('image', 'backdrop') and 'src' in node:
            data = Path(node.pop('src')).read_bytes()
            node['href'] = 'data:image/png;base64,' + base64.b64encode(data).decode()
        for v in node.values():
            inline_images(v)
    elif isinstance(node, list):
        for v in node:
            inline_images(v)


def scene_spec(scene: dict, timing: dict, cfg: dict) -> tuple[dict, float, float, float]:
    """
    Wrap a scene's `explainer2d:` block into a full spec: lead + narration + tail, cuts resolved on real words.

    :param scene: dict, the scene's `explainer2d:` block (pill, title, props... or shots[])
    :param timing: dict, narration timing (duration, words with start/end, scene-relative)
    :param cfg: dict, full skill config
    :return: tuple, (spec, total, lead, audio)
    """
    v = cfg['video']
    lead, tail = scene.get('lead', v['scene_lead']), scene.get('tail', v['scene_tail'])
    audio = timing.get('duration', 2.5)
    total = lead + audio + tail
    words = [{'text': w['text'], 't0': lead + w['start'], 't1': lead + w['end']} for w in timing.get('words', [])]
    spec = {
        'width': W, 'height': H, 'fps': FPS,
        'style': v.get('explainer2d_style', ''),
        'words': words,
        'scenes': [{**resolve_cuts(scene, words), 'start': 0, 'end': total}],
    }
    # No standing link on screen: the URL appears only on the outro (user rule 2026-12-06).
    inline_images(spec)
    return build_spec(spec, None, cfg.get('brand', {}), 1.0, ''), total, lead, audio


def render_explainer2d(clip_dir: Path, scene: dict, timing: dict, cfg: dict) -> dict:
    """
    Build the clip of a `kind: explainer2d` scene: lead + narration + tail at the output size.

    :param clip_dir: Path, scene directory to write clip.mp4 and clip.json into
    :param scene: dict, the scene's `explainer2d:` block
    :param timing: dict, narration timing (duration, words with start/end, scene-relative)
    :param cfg: dict, full skill config
    :return: dict, clip metadata
    """
    spec, total, lead, audio = scene_spec(scene, timing, cfg)
    clip_dir.mkdir(parents=True, exist_ok=True)
    problems = check_safe(spec)
    for p in problems:
        print(f'  safe-zone: {p}', file=sys.stderr)
    render_clip(spec, clip_dir / 'clip.mp4')
    meta = {
        'duration': round(round(total * FPS) / FPS, 3),
        'narration_offset': lead,
        'narration_duration': audio,
        'overrun': 0,
        'trimmed': 0,
        'cut_holds': 0,
        'highlights': [],
        'sfx': resolve_sfx(scene, spec['words']) if scene.get('sfx') else [],
        'safe_problems': problems,
    }
    write_json(clip_dir / 'clip.json', meta)
    return meta


def draft_timing(narration: str, wps: float = 2.4) -> dict:
    """
    Stand-in word timing for stills before any voice exists: words evenly spread at the script's pace.

    :param narration: str, the scene's narration
    :param wps: float, words per second (the script budget)
    :return: dict, timing with duration and words {text, start, end}
    """
    ws = narration.split()
    step = 1 / wps
    return {
        'duration': round(len(ws) * step, 3),
        'words': [{'text': w, 'start': round(i * step, 3), 'end': round((i + 1) * step, 3)} for i, w in enumerate(ws)],
    }


def render_board_stills(work: Path, ids: list[str] | None, times: list[float], out: Path, cfg: dict) -> None:
    """
    Stills of explainer2d scenes straight from escenas.yaml, with draft timing (no voice needed).

    :param work: Path, release directory
    :param ids: list[str] | None, scene ids (all explainer2d scenes when empty)
    :param times: list[float], seconds into each scene (scene lead included), one PNG per time
    :param out: Path, directory for the PNGs
    :param cfg: dict, skill config
    :return: None
    """
    import yaml

    board = yaml.safe_load((work / 'escenas.yaml').read_text())
    for sc in board['scenes']:
        if sc.get('kind') != 'explainer2d' or (ids and sc['id'] not in ids):
            continue
        timing = draft_timing(sc.get('narration', ''))
        spec, *_ = scene_spec(sc['explainer2d'], timing, cfg)
        for t in times:
            dest = out / f'{sc["id"]}_{t:04.1f}.png'
            render_still(spec, t, dest)
            print(dest)


def render(args: argparse.Namespace) -> None:
    """
    CLI body: a still with --still, a safe-zone check with --check, otherwise a clip.

    :param args: argparse.Namespace, parsed CLI options
    :return: None
    """
    if args.board:
        times = [float(x) for x in args.times.split(',')]
        render_board_stills(Path(args.board), args.scene, times, Path(args.out), load_config(args.config))
        return
    spec_in = json.loads(Path(args.spec).read_text())
    timing = json.loads(Path(args.timing).read_text()) if args.timing else None
    cfg = load_config(args.config)
    if 'scenes' not in spec_in:
        spec, *_ = scene_spec(spec_in, timing or {'duration': args.length, 'words': []}, cfg)
        spec = build_spec(spec, None, cfg.get('brand', {}), args.scale, spec.get('watermark', ''))
    else:
        spec = build_spec(spec_in, timing, cfg.get('brand', {}), args.scale, '')
    out = Path(args.out) if args.out else None
    if args.check:
        probs = check_safe(spec)
        print('\n'.join(probs) if probs else 'safe zones: clean')
        sys.exit(1 if probs else 0)
    if args.still is not None:
        render_still(spec, args.still, out)
        print(f'still {args.still}s -> {out}')
        return
    n = render_clip(spec, out, args.start or 0.0, args.end)
    print(f'{n} frames @ {spec["fps"]} fps -> {out}')


def main() -> None:
    """
    CLI entry point.

    :return: None
    """
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--board', help='release directory: stills of its explainer2d scenes with draft timing (needs --out dir, --times)')
    ap.add_argument('--scene', action='append', help='with --board: only this scene id (repeatable)')
    ap.add_argument('--times', default='1.0,3.0', help='with --board: seconds into each scene')
    ap.add_argument('--spec', help='explainer2d block (JSON) or a full spec with scenes[]')
    ap.add_argument('--timing', help='timings.json of the scene (words {text,start,end}); cuts `on:` word resolve against it')
    ap.add_argument('--config', help='config.yaml (for brand: and video:)')
    ap.add_argument('--out', help='output .mp4 (or .png with --still)')
    ap.add_argument('--still', type=float, help='render one frame at this second')
    ap.add_argument('--check', action='store_true', help='only check safe zones over the whole scene')
    ap.add_argument('--length', type=float, default=6.0, help='narration seconds when no --timing is given')
    ap.add_argument('--from', dest='start', type=float, help='clip start (s)')
    ap.add_argument('--to', dest='end', type=float, help='clip end (s)')
    ap.add_argument('--scale', type=float, default=1.0, help='0.5 renders a half-size draft')
    render(ap.parse_args())


if __name__ == '__main__':
    main()
