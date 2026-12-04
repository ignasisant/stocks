"""swap_outro — give a finished video a new outro without re-recording or re-voicing it.

Usage: swap_outro.py --work W --video in.mp4 --format 9x16|16x9 --out out.mp4 [--at SECONDS] [--scene ID]
Renders the release's `outro` card (escenas.yaml, as it is now) frame by frame, and crossfades it in
just before the old outro: from there to the end the picture is the new card, the audio track is kept
as it is. `--at` defaults to where the old outro's crossfade sits (the last big change of picture). The new
card has no burned-in captions: the outro's copy is on screen already.
"""

import argparse
import asyncio
import os
import subprocess
import sys
import tempfile
from pathlib import Path

FPS = 30
XFADE = 0.5
LEAD = 0.3  # seconds between the end of our crossfade and the detected old outro
# Each frame is the animations' state at t, written as plain inline styles and the animations removed:
# a paused compositor animation is painted from a stale, low-res layer (a dark box around the glow,
# a blurred phone screen). The inline styles are cleared first, or a keyframe list with only `to`
# would start from the previous frame's value.
SEEK = """(t) => {
  for (const a of window.__anims) {
    const el = a.effect.target;
    for (const k of a.effect.getKeyframes()) for (const p of Object.keys(k))
      if (!['offset', 'easing', 'composite', 'computedOffset'].includes(p)) el.style.removeProperty(p.replace(/[A-Z]/g, (c) => '-' + c.toLowerCase()));
  }
  for (const a of window.__anims) { a.play(); a.pause(); a.currentTime = t; }
  for (const a of window.__anims) { try { a.commitStyles(); } catch (e) {} }
  for (const a of window.__anims) a.cancel();
}"""


def ffmpeg() -> str:
    """
    Path of the ffmpeg binary bundled with imageio-ffmpeg.

    :return: str, ffmpeg executable
    """
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def duration(video: Path) -> float:
    """
    Length of a video in seconds.

    :param video: Path, media file
    :return: float, seconds
    """
    err = subprocess.run([ffmpeg(), '-i', str(video)], capture_output=True, text=True).stderr
    h, m, s = err.split('Duration: ')[1].split(',')[0].split(':')
    return int(h) * 3600 + int(m) * 60 + float(s)


def find_outro(video: Path, vertical: bool) -> float:
    """
    Middle of the crossfade into the old outro: the last time the picture is still far from the final frame.

    :param video: Path, finished video
    :param vertical: bool, 9:16 file
    :return: float, seconds from the start
    """
    import numpy as np

    w, h = (54, 96) if vertical else (96, 54)
    raw = subprocess.run(
        [ffmpeg(), '-v', 'error', '-sseof', '-12', '-i', str(video), '-vf', f'fps=20,scale={w}:{h},format=gray',
         '-f', 'rawvideo', '-'],
        capture_output=True, check=True,
    ).stdout
    frames = np.frombuffer(raw, np.uint8)[: len(raw) // (w * h) * w * h].reshape(-1, h, w).astype(float)
    diff = np.abs(frames - frames[-1]).mean(axis=(1, 2))
    lo, hi = diff[-20:].min(), diff[:20].max()
    far = [i for i, v in enumerate(diff) if v > lo + 0.5 * (hi - lo)]
    return duration(video) - len(frames) / 20 + (far[-1] if far else 0) / 20


async def render(url: str, size: tuple[int, int], scale: float, secs: float, out: Path) -> None:
    """
    Render the card page to PNG frames, seeking every CSS animation (deterministic, no real-time capture).

    :param url: str, card URL (card_url)
    :param size: tuple[int, int], CSS viewport
    :param scale: float, device scale factor (frame = size × scale)
    :param secs: float, length to render
    :param out: Path, frames directory
    :return: None
    """
    from playwright.async_api import async_playwright

    async with async_playwright() as pw:
        b = await pw.chromium.launch(headless=True)
        page = await b.new_page(viewport={'width': size[0], 'height': size[1]}, device_scale_factor=scale)
        await page.goto(url)
        await page.wait_for_function('window.__cardReady === true', timeout=15000)
        await page.wait_for_timeout(300)
        await page.evaluate('window.__cardPlay()')
        await page.evaluate('() => { document.body.offsetHeight; window.__anims = document.getAnimations(); }')
        for i in range(round(secs * FPS)):
            await page.evaluate(SEEK, i * 1000 / FPS)
            await page.screenshot(path=str(out / f'{i:05d}.png'))
        await b.close()


def main(a: argparse.Namespace) -> None:
    """
    Render the outro card and splice it over the end of the video.

    :param a: argparse.Namespace, CLI args
    :return: None
    """
    os.environ['RELEASE_VIDEO_FORMAT'] = a.format
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from common import load_config, load_storyboard
    from recorder import card_url

    vertical = a.format == '9x16'
    cfg = load_config()
    board = load_storyboard(Path(a.work).expanduser())
    scene = next(
        (s for s in board['scenes'] if (s['id'] == a.scene if a.scene else s['kind'] == 'outro')), None
    )
    if not scene:
        raise SystemExit('no outro scene in escenas.yaml')
    video = Path(a.video).expanduser()
    total = duration(video)
    at = a.at if a.at is not None else find_outro(video, vertical)
    # The new card is fully in before the old one starts to show (its crossfade and the first
    # frames of its rise read as a ghost title otherwise): `at` sits mid-way into the old card.
    start = max(0.0, at - XFADE - LEAD)
    secs = total - start
    size, scale = ((1080, 1920), 1) if vertical else (tuple(cfg['video']['viewport']), 1920 / cfg['video']['viewport'][0])
    print(f'outro from {start:.2f}s ({secs:.2f}s) of {total:.2f}s')
    with tempfile.TemporaryDirectory() as tmp:
        frames = Path(tmp)
        asyncio.run(render(card_url(scene, cfg, board), size, scale, secs, frames))
        w, h = (1080, 1920) if vertical else (1920, 1080)
        subprocess.run(
            [ffmpeg(), '-v', 'error', '-y', '-i', str(video), '-framerate', str(FPS), '-i', str(frames / '%05d.png'),
             '-filter_complex',
             f'[0:v]trim=0:{start + XFADE:.3f},setpts=PTS-STARTPTS,fps={FPS},scale={w}:{h},format=yuv420p[a];'
             f'[1:v]fps={FPS},scale={w}:{h},format=yuv420p[b];'
             f'[a][b]xfade=transition=fade:duration={XFADE}:offset={start:.3f}[v]',
             '-map', '[v]', '-map', '0:a', '-c:v', 'libx264', '-preset', 'slow', '-crf', '18', '-pix_fmt', 'yuv420p',
             '-c:a', 'copy', '-movflags', '+faststart', '-t', f'{total:.3f}', str(Path(a.out).expanduser())],
            check=True,
        )
    print(a.out)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--work', required=True, help='release dir with escenas.yaml')
    p.add_argument('--video', required=True)
    p.add_argument('--format', choices=['9x16', '16x9'], required=True)
    p.add_argument('--out', required=True)
    p.add_argument('--at', type=float, help='seconds where the old outro crossfade sits (default: detected)')
    p.add_argument('--scene', help='outro scene id (default: the kind: outro scene)')
    main(p.parse_args())
