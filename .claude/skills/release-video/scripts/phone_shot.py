"""phone_shot — the phone-layout screen a ui scene's setup lands on, as a PNG for the outro's phone.

Usage: phone_shot.py --work W --env E --scene ID [--steps N] [--top TEXT|css:SEL] [--out phone.png]
Runs the scene's `mobile:` setup (and its first N steps, for a scene that only reaches its view in
steps) on the demo account, without resetting it, at `video.mobile_ui_viewport` drawn 2x, then hides
the recording overlay and floating bits and saves `W/phone_<ID>.png`. The outro takes it as
`card.phone: phone_<ID>.png`.
"""

import argparse
import asyncio
import os
import sys
from pathlib import Path

os.environ['RELEASE_VIDEO_FORMAT'] = '9x16'
sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import load_config, load_storyboard  # noqa: E402
from recorder import SceneRecorder, demo_cookies, install_mocks  # noqa: E402

CLEAN = """() => {
  for (const s of ['.ag-chat-fab', '.ag-stale', '#__rv', '[id^="__rv"]']) document.querySelectorAll(s).forEach((e) => { e.style.display = 'none'; });
  window.__rv && window.__rv.hideCursor(true);
  document.documentElement.style.scrollPaddingTop = '';
  document.body.style.paddingTop = '';
}"""


async def main(a: argparse.Namespace) -> None:
    """
    Drive one scene to its view in the phone layout and save the screen.

    :param a: argparse.Namespace, CLI args (work, env, scene, steps, out)
    :return: None
    """
    from playwright.async_api import async_playwright

    cfg = load_config()
    envc = cfg['environments'][a.env]
    if not envc.get('demo_email'):
        raise SystemExit('phone_shot runs on a demo account environment only')
    work = Path(a.work).expanduser()
    board = load_storyboard(work)
    scene = next((s for s in board['scenes'] if s['id'] == a.scene), None)
    if not scene or scene['kind'] != 'ui':
        raise SystemExit(f'no ui scene {a.scene!r} in {work}/escenas.yaml')
    scene = {**scene, **scene.get('mobile', {})}
    scene = {**scene, 'setup': scene.get('setup', []) + scene.get('steps', [])[: a.steps], 'mask': scene.get('mask', [])}
    w, h = cfg['video'].get('mobile_ui_viewport') or (540, 960)
    size = {'width': w, 'height': h}
    out = Path(a.out).expanduser() if a.out else work / f'phone_{a.scene}.png'
    async with async_playwright() as pw:
        b = await pw.chromium.launch(headless=True)
        ctx = await b.new_context(
            viewport=size, screen=size, device_scale_factor=2,
            locale=cfg.get('language', 'es-ES'), timezone_id=cfg.get('timezone', 'Europe/Madrid'),
        )
        await ctx.add_cookies(demo_cookies(envc))
        page = await ctx.new_page()
        await install_mocks(page, board, scene)
        ui_cfg = {**cfg, 'video': {**cfg['video'], 'viewport': [w, h]}}
        rec = SceneRecorder(page, scene, {}, envc, ui_cfg, out.parent / '.phone_shot')
        rec.out.mkdir(exist_ok=True)
        await rec.run(setup_only=True)
        await page.wait_for_timeout(a.wait * 1000)
        await page.evaluate(CLEAN)
        if a.top:
            # Frame the subject: this text (or CSS selector) at the top of the screen, `--gap` px below it.
            loc = page.locator(a.top[4:]) if a.top.startswith('css:') else page.get_by_text(a.top, exact=True)
            await loc.first.evaluate('e => e.scrollIntoView({block: "start"})')
            await page.evaluate(f'window.scrollBy(0, -{a.gap})')
        await page.wait_for_timeout(300)
        await page.screenshot(path=str(out))
        await b.close()
    print(out)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--work', required=True)
    p.add_argument('--env', required=True)
    p.add_argument('--scene', required=True)
    p.add_argument('--steps', type=int, default=0, help='also run the first N steps (unrecorded)')
    p.add_argument('--wait', type=float, default=1.5)
    p.add_argument('--top', help="text (or 'css:<selector>') to put at the top of the screen")
    p.add_argument('--gap', type=int, default=16, help='CSS px kept above --top')
    p.add_argument('--out')
    asyncio.run(main(p.parse_args()))
