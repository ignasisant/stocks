"""Frame-stepping renderer for anim3d scenes: three.js in headless Chromium, frames piped to ffmpeg."""

import argparse
import json
import mimetypes
import subprocess
import sys
from pathlib import Path

from common import FPS, OUT_H, OUT_W, ffmpeg, load_config, write_json

HERE = Path(__file__).resolve().parent
ENGINE_DIR = HERE / 'anim3d'
FONTS_DIR = HERE.parent / 'assets' / 'fonts'
ORIGIN = 'http://anim3d.local'
# SwiftShader gives WebGL without a GPU: the same flags the canal renderer uses.
CHROME_ARGS = [
    '--use-gl=angle',
    '--use-angle=swiftshader',
    '--enable-unsafe-swiftshader',
    '--ignore-gpu-blocklist',
    '--no-sandbox',
    '--hide-scrollbars',
]


def build_spec(spec: dict, timing: dict | None, brand: dict, scale: float) -> dict:
    """
    Fill defaults the engine needs: size, fps, brand tokens and spoken words.

    :param spec: dict, scene spec (width, height, fps, scenes[...])
    :param timing: dict | None, timings.json of the scene (words with start/end)
    :param brand: dict, config `brand:` block
    :param scale: float, render scale (0.5 gives a draft)
    :return: dict, spec ready to serve to the page
    """
    out = dict(spec)
    out.setdefault('width', 1080)
    out.setdefault('height', 1920)
    out.setdefault('fps', FPS)
    out['width'] = int(out['width'] * scale)
    out['height'] = int(out['height'] * scale)
    out['brand'] = {k: v for k, v in brand.items() if isinstance(v, str) and v.startswith('#')}
    if timing and not out.get('words'):
        out['words'] = [
            {'text': w['text'], 't0': w['start'], 't1': w['end']}
            for w in timing.get('words', [])
        ]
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
        ctype = mimetypes.guess_type(file.name)[0] or 'application/octet-stream'
        return route.fulfill(status=200, content_type=ctype, body=file.read_bytes())

    page.route(f'{ORIGIN}/**', serve)
    page.goto(f'{ORIGIN}/index.html')
    page.wait_for_function('window.ready === true', timeout=60000)
    return browser, page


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
    return n


def render_anim3d(clip_dir: Path, scene: dict, timing: dict, cfg: dict) -> dict:
    """
    Build the clip of a `kind: anim3d` scene: lead + narration + tail at the output size.

    :param clip_dir: Path, scene directory to write clip.mp4 and clip.json into
    :param scene: dict, the scene's `anim3d:` block (set, cam, actors, speaker, title, subtitle)
    :param timing: dict, narration timing (duration, words with start/end, scene-relative)
    :param cfg: dict, full skill config
    :return: dict, clip metadata
    """
    v = cfg['video']
    lead, tail = v['scene_lead'], v['scene_tail']
    audio = timing.get('duration', 2.5)
    total = lead + audio + tail
    spec = {
        'width': OUT_W, 'height': OUT_H, 'fps': FPS, 'captions': False,
        'words': [
            {'text': w['text'], 't0': lead + w['start'], 't1': lead + w['end']}
            for w in timing.get('words', [])
        ],
        'scenes': [{**scene, 'start': 0, 'end': total}],
    }
    spec = build_spec(spec, None, cfg.get('brand', {}), 1.0)
    clip_dir.mkdir(parents=True, exist_ok=True)
    render_clip(spec, clip_dir / 'clip.mp4')
    meta = {
        'duration': round(round(total * FPS) / FPS, 3),
        'narration_offset': lead,
        'narration_duration': audio,
        'overrun': 0,
        'trimmed': 0,
        'cut_holds': 0,
        'highlights': [],
    }
    write_json(clip_dir / 'clip.json', meta)
    return meta


def render(args: argparse.Namespace) -> None:
    """
    CLI body: a still with --still, otherwise a clip.

    :param args: argparse.Namespace, parsed CLI options
    :return: None
    """
    spec_in = json.loads(Path(args.spec).read_text())
    timing = json.loads(Path(args.timing).read_text()) if args.timing else None
    brand = load_config(args.config).get('brand', {})
    spec = build_spec(spec_in, timing, brand, args.scale)
    out = Path(args.out)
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
    ap.add_argument('--spec', required=True, help='anim3d spec JSON')
    ap.add_argument('--timing', help='timings.json with words {text,start,end} for the mouth and captions')
    ap.add_argument('--config', help='config.yaml (for brand:)')
    ap.add_argument('--out', required=True, help='output .mp4 (or .png with --still)')
    ap.add_argument('--still', type=float, help='render one frame at this second')
    ap.add_argument('--from', dest='start', type=float, help='clip start (s)')
    ap.add_argument('--to', dest='end', type=float, help='clip end (s)')
    ap.add_argument('--scale', type=float, default=1.0, help='0.5 renders a half-size draft')
    render(ap.parse_args())


if __name__ == '__main__':
    main()
