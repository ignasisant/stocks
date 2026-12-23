#!/usr/bin/env python3
"""release — explainer video of a MyBrainStock release or feature. Run `release.py <command> -h` for each step."""

import argparse
import asyncio
import json
import os
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

# The output format must be known before `common` is imported: its size constants are read at import.
for _i, _arg in enumerate(sys.argv):
    if _arg.startswith('--format='):
        os.environ['RELEASE_VIDEO_FORMAT'] = _arg.split('=', 1)[1]
    elif _arg == '--format' and _i + 1 < len(sys.argv):
        os.environ['RELEASE_VIDEO_FORMAT'] = sys.argv[_i + 1]

from common import (  # noqa: E402
    ASSETS,
    CACHE,
    CLIPS,
    VERTICAL,
    load_config,
    load_storyboard,
    read_json,
)

KINDS = {'ui', 'card', 'title', 'outro', 'diagram', 'video', 'explainer2d', 'anim3d'}
CARD_KINDS = {'card', 'title', 'outro', 'diagram'}


EXPLAINER2D_PROPS = {'coin', 'stack', 'bars', 'balance', 'jar', 'piggy', 'shield', 'checklist', 'taxyears', 'ribbon', 'growth', 'calendar', 'window', 'percent', 'persona', 'image', 'juan', 'bank', 'coinflow', 'pile', 'yearflip', 'moneybars', 'stamp', 'bubble', 'tags', 'ficha', 'cash', 'counter', 'globe', 'split', 'cart', 'pricetag', 'shrinkcoin', 'monster', 'hpbar', 'impact', 'compare', 'person', 'clock', 'device', 'sketch', 'appui'}


def _known_prop(name) -> bool:
    return name in EXPLAINER2D_PROPS or name == 'backdrop'  # backdrop is drawn by the engine itself, not by props.js


def build_dir(work: Path) -> Path:
    """
    Heavy intermediates (frames, audio, clips) live in the cache, not next to the deliverables.

    :param work: Path, release directory
    :return: Path, build directory
    """
    d = CACHE / 'builds' / work.resolve().name
    d.mkdir(parents=True, exist_ok=True)
    return d


def cmd_init(a: argparse.Namespace, cfg: dict) -> None:
    """
    Create the release directory.

    :param a: argparse.Namespace, CLI args (version)
    :param cfg: dict, config
    :return: None
    """
    slug = re.sub(r'[^\w.-]+', '-', a.version).strip('-')
    work = Path(cfg['output_dir']).expanduser() / f'release_{slug}'
    work.mkdir(parents=True, exist_ok=True)
    # Start from the standard format (references/formato.md), never from a blank file: a 2D story by
    # default, the app-recording spine with `--formato grabacion`.
    board, tpl = work / 'escenas.yaml', ASSETS / 'templates'
    story = a.formato == 'historia'
    if not board.exists():
        board.write_text((tpl / ('escenas_historia.yaml' if story else 'escenas.yaml')).read_text().replace('VERSION', slug, 1))
    if story:
        for name, src in (('config.yaml', 'config_historia.yaml'), ('guion.md', 'guion_historia.md'), ('validacion_tema.md', 'validacion_tema.md')):
            if not (work / name).exists():
                (work / name).write_text((tpl / src).read_text())
    print(
        json.dumps({'work': str(work), 'build': str(build_dir(work)), 'version': slug})
    )


def cmd_gather(a: argparse.Namespace, cfg: dict) -> None:
    """
    Read PRs with gh and list linked task codes / PRs into contexto.json.

    :param a: argparse.Namespace, CLI args (pr, jira, repo, owner)
    :param cfg: dict, config
    :return: None
    """
    from claims import write_claims
    from gather import gather

    ctx = gather(a.work, a.pr or [], a.jira or [], a.repo, a.owner)
    claims = write_claims(a.work, ctx, a.feature or [])
    for pr in ctx['prs']:
        print(
            f'PR {pr["repo"]}#{pr["number"]} [{pr["state"]}] {pr["title"]}  files={len(pr["files"])} jira={pr["jira_keys"]}'
        )
    for key, prs in ctx['prs_by_jira_key'].items():
        print(
            f'JIRA {key}: '
            + ', '.join(f'{p["repo"]}#{p["url"].rsplit("/", 1)[-1]}' for p in prs)
        )
    print(
        f'→ {a.work / "contexto.json"}  (add anything the PRs do not say under "notes")'
    )
    print(
        f'→ {claims}  (candidate claims: set each certainty after looking at the app; '
        'the script may cite only these)'
    )


# card.html geometry. 16:9 card canvas is 1440x810: the shot sits right: 72, top: 150, the text
# column ends at x 632 and subtitles start near y 690. 9:16 is 1080x1920: shot top 890, subtitles
# start near y 1470.
SHOT_DEFAULT = {'16x9': (728, 500), '9x16': (936, 440)}
SHOT_MAX = {'16x9': (696, 530), '9x16': (936, 560)}


def _png_size(path: Path) -> tuple[int, int] | None:
    """
    Read a PNG's pixel size from its header.

    :param path: Path, image file
    :return: tuple[int, int] | None, (width, height), None when not a PNG
    """
    import struct

    head = path.read_bytes()[:24]
    if head[:8] != b'\x89PNG\r\n\x1a\n':
        return None
    return struct.unpack('>II', head[16:24])


def _shot_box_errors(sc: dict, image: Path) -> list[str]:
    """
    Check a card shot's box: it must keep the image's proportions (the box uses object-fit: cover,
    so any other ratio crops the top/bottom or sides) and, on a plain card, stay inside the free
    area so it covers neither the title nor the subtitles.

    :param sc: dict, card scene
    :param image: Path, shot image
    :return: list[str], errors
    """
    size = _png_size(image)
    if not size:
        return []
    card = sc.get('card', {})
    ratio = size[0] / size[1]
    out = []
    pairs = (('16x9', 'shot_size'), ('9x16', 'shot_size_portrait'))
    if card.get('shot_portrait'):  # one image per format: check only this format's box
        pairs = pairs[1:] if VERTICAL else pairs[:1]
    for fmt, key in pairs:
        w, h = card.get(key) or SHOT_DEFAULT[fmt]
        if abs(w / h - ratio) / ratio > 0.04:
            fit = (w, round(w / ratio)) if w / ratio <= h else (round(h * ratio), h)
            out.append(
                f'{sc["id"]}: {key} {w}x{h} crops {image.name} ({size[0]}x{size[1]}); '
                f'use the same ratio, e.g. [{fit[0]}, {fit[1]}]'
            )
        mw, mh = SHOT_MAX[fmt]
        if sc['kind'] in ('card', 'outro') and (w > mw or h > mh):
            out.append(
                f'{sc["id"]}: {key} {w}x{h} leaves the free area ({mw}x{mh} max in {fmt}): '
                'it covers the title or the subtitles'
            )
    return out


def cmd_check(a: argparse.Namespace, cfg: dict) -> None:
    """
    Validate escenas.yaml: kinds, word budget, `on` words present, ui scenes have steps.

    :param a: argparse.Namespace, CLI args
    :param cfg: dict, config
    :return: None
    """
    from recorder import IMAGE_EXT, _norm

    board = load_storyboard(a.work)
    rel = board.get('release', {})
    errs, total = [], 0
    for key in ('version', 'title'):
        if not rel.get(key):
            errs.append(f'release.{key} missing')
    for sc in board['scenes']:
        if sc.get('kind') not in KINDS:
            errs.append(f'{sc["id"]}: kind must be one of {sorted(KINDS)}')
        words = [_norm(w) for w in sc.get('narration', '').split()]
        total += len(words)
        ons = [st['on'] for st in sc.get('steps', []) if 'on' in st]
        ons += [
            it['on']
            for it in sc.get('card', {}).get('items', [])
            if isinstance(it, dict) and it.get('on')
        ]
        pos = 0
        for on in ons:
            hit = next(
                (i for i in range(pos, len(words)) if words[i].startswith(_norm(on))),
                None,
            )
            if hit is None:
                errs.append(
                    f'{sc["id"]}: `on: {on}` not found in narration after word #{pos}'
                )
            else:
                pos = hit + 1 if sc['kind'] == 'ui' else pos
        if sc['kind'] == 'video' and not Path(str(sc.get('src', ''))).expanduser().exists():
            errs.append(f'{sc["id"]}: video scene needs an existing `src:` file')
        if sc['kind'] == 'anim3d' and not (isinstance(sc.get('anim3d'), dict) and sc['anim3d'].get('actors')):
            errs.append(f'{sc["id"]}: anim3d scene needs an `anim3d:` block with `actors:`')
        if sc['kind'] == 'explainer2d' and not VERTICAL:
            errs.append(f'{sc["id"]}: explainer2d is 9:16 only; build with --format 9x16')
        if sc['kind'] == 'explainer2d':
            e = sc.get('explainer2d')
            shots = e.get('shots') if isinstance(e, dict) else None
            if not isinstance(e, dict) or not (e.get('title') or shots):
                errs.append(f'{sc["id"]}: explainer2d scene needs an `explainer2d:` block with `title:` or `shots:`')
            else:
                bad = [p.get('type') for sh in (shots or [e]) for p in sh.get('props', []) if not _known_prop(p.get('type'))]
                if bad:
                    errs.append(f'{sc["id"]}: unknown explainer2d prop(s) {sorted(set(map(str, bad)))}; see references/explainer2d.md')
        if sc['kind'] == 'ui' and not sc.get('steps'):
            errs.append(f'{sc["id"]}: ui scene without steps')
        if sc['kind'] == 'outro':
            # The outro ends on the app itself: its phone screen in a handset (formato.md, "cierre").
            phone = sc.get('card', {}).get('phone')
            if not phone:
                errs.append(
                    f'{sc["id"]}: the outro needs `card.phone:` a phone-layout PNG of the app '
                    '(scripts/phone_shot.py makes it)'
                )
            elif not (a.work / phone).exists():
                errs.append(f'{sc["id"]}: phone image {phone} not found')
        elif sc['kind'] in CARD_KINDS:
            shot = sc.get('card', {}).get('shot')
            ids = {s['id']: s['kind'] for s in board['scenes']}
            ref = shot.get('scene') if isinstance(shot, dict) else shot
            if not shot:
                errs.append(
                    f'{sc["id"]}: a card needs real product behind it: `card.shot:` '
                    'a ui scene id or an image (see references/formato.md)'
                )
            elif isinstance(ref, str) and ref.lower().endswith(IMAGE_EXT):
                if not (a.work / ref).exists():
                    errs.append(f'{sc["id"]}: shot image {ref} not found')
                else:
                    errs += _shot_box_errors(sc, a.work / ref)
            elif ids.get(ref) != 'ui':
                errs.append(f'{sc["id"]}: shot {ref!r} is not a ui scene')
    if VERTICAL:
        for sc in board['scenes']:
            if sc.get('kind') == 'ui' and not sc.get('focus'):
                acts = [
                    st for st in sc.get('steps', []) if st.get('do') in ('zoom', 'click', 'fill', 'hover')
                ]
                if not acts:
                    print(f'WARN {sc["id"]}: no zoom/click/hover to follow; 9:16 shows the page centre (add `focus: [x, y]`, fractions 0-1)')
            if sc.get('kind') == 'video':
                print(f'WARN {sc["id"]}: external video is letterboxed into the 9:16 stage (it keeps its own 16:9)')
    from frases import narration as phrases_text, problems as phrase_problems
    from tts import load_lexicon

    lexicon = load_lexicon(cfg.get('lexicon', 'pronunciacion.yaml'))
    voices = (cfg['voice'].get('local') or {}).get('voces') or {}
    flat = lambda t: ' '.join(str(t).split())  # noqa: E731
    for sc in board['scenes']:
        if 'frases' not in sc:
            continue
        errs += phrase_problems(sc, lexicon, voices)
        if isinstance(sc['frases'], list) and flat(sc.get('narration', '')) != phrases_text(sc):
            errs.append(f'{sc["id"]}: `narration` and `frases` say different things; keep only `frases`')
    from claims import check_board

    claim_errs, claim_warns = check_board(board, a.work)
    errs += claim_errs
    for w in claim_warns:
        print(f'WARN {w}')
    import reglas

    tpath = build_dir(a.work) / 'audio' / 'timings.json'
    calendar = Path(str(cfg.get('output_dir', '~/Movies/mybrainstock-videos'))).expanduser() / 'calendario.md'
    rule_errs, rule_warns = reglas.check(board, cfg, read_json(tpath) if tpath.exists() else None, calendar)
    errs += rule_errs
    for w in rule_warns + reglas.script(a.work / 'guion.md'):
        print(f'WARN {w}')
    limit = rel.get('max_duration', cfg['max_duration'])
    budget = int(limit * cfg['words_per_second'] * 0.92)
    print(f'narration words {total} / budget {budget} for {limit}s')
    if getattr(a, 'consistencia', False):
        errs += _consistencia(a.work, board, cfg)
    if total > budget:
        errs.append(f'narration has {total} words; {limit}s allows about {budget}')
    print('\n'.join(f'ERROR {e}' for e in errs) or 'OK')
    sys.exit(1 if errs else 0)


def _consistencia(work: Path, board: dict, cfg: dict) -> list[str]:
    """
    Cross-check script, scenes and timing: every narration line is in guion.md, and once audio
    exists each scene's spoken text matches its narration and its pace stays near words_per_second.

    :param work: Path, work dir
    :param board: dict, storyboard
    :param cfg: dict, config
    :return: list[str], errors (pace outliers are only printed as WARN)
    """
    from recorder import _norm

    errs: list[str] = []
    flat = lambda t: ' '.join(_norm(w) for w in t.split())  # noqa: E731
    guion = work / 'guion.md'
    gtxt = flat(guion.read_text(encoding='utf-8')) if guion.exists() else None
    if gtxt is None:
        print('WARN consistencia: no guion.md in the work dir; script check skipped')
    tpath = next(iter(work.glob('**/audio/timings.json')), None)
    timings = read_json(tpath) if tpath else {}
    wps = cfg['words_per_second']
    from tts import load_lexicon, to_spoken

    lexicon = load_lexicon(cfg.get('lexicon', 'pronunciacion.yaml'))
    for sc in board['scenes']:
        text = sc.get('narration', '').strip()
        if not text:
            continue
        if gtxt is not None and flat(text) not in gtxt:
            errs.append(f'{sc["id"]}: narration is not in guion.md (script and board drifted)')
        expected, _ = to_spoken(text, lexicon)
        left = re.findall(r'\d\S*', expected)
        if left:
            errs.append(f'{sc["id"]}: digits would be read raw ({" ".join(left)}); write them so the number rules say them')
        t = timings.get(sc['id'])
        if not t:
            continue
        if flat(t.get('spoken', '')) != flat(expected):
            errs.append(f'{sc["id"]}: audio was spoken from different text; rerun tts')
        n, dur = len(text.split()), float(t.get('duration') or 0)
        if dur and not 0.55 * wps <= n / dur <= 1.6 * wps:
            print(f'WARN {sc["id"]}: pace {n / dur:.1f} words/s against {wps} planned')
    return errs


def cmd_tts(a: argparse.Namespace, cfg: dict) -> None:
    """
    Narrate scenes (all, or --scenes) into the build directory.

    :param a: argparse.Namespace, CLI args
    :param cfg: dict, config
    :return: None
    """
    from tts import synth_all

    board = load_storyboard(a.work)
    scenes = [s for s in board['scenes'] if s.get('narration', '').strip()]
    synth_all(build_dir(a.work), {**board, 'scenes': scenes}, cfg, a.scenes, a.semilla, a.tomas)


def cmd_frases(a: argparse.Namespace, cfg: dict) -> None:
    """
    Per-phrase table of the voice already made: pace, pitch, takes that passed, and what to listen to first.

    :param a: argparse.Namespace, CLI args (work, scenes)
    :param cfg: dict, config
    :return: None
    """
    from frases import report

    board = load_storyboard(a.work)
    scenes = [s for s in board['scenes'] if not a.scenes or s['id'] in a.scenes]
    lines = report(scenes, build_dir(a.work) / 'audio')
    print('\n'.join(lines) if lines else 'no scene voiced phrase by phrase yet (write `frases:` and run tts)')


def cmd_oido(a: argparse.Namespace, cfg: dict) -> None:
    """
    What Whisper cannot hear: is it still the same voice, and is the accent Castilian? Per scene wav of the build.
    Needs the voice env (phoneme model) and `~/.cache/release-video/sim-venv` (Resemblyzer); both are one-off downloads.

    :param a: argparse.Namespace, CLI args (work)
    :param cfg: dict, config
    :return: None
    """
    import subprocess

    board = load_storyboard(a.work)
    audio = CACHE / 'builds' / a.work.name / 'audio'
    wavs = [audio / f'{sc["id"]}.wav' for sc in board['scenes'] if (audio / f'{sc["id"]}.wav').exists()]
    ref = Path(str(((cfg.get('voice') or {}).get('local') or {}).get('ref', ''))).expanduser()
    sim = {}
    if wavs and ref.exists() and (CACHE / 'sim-venv' / 'bin' / 'python').exists():
        out = subprocess.run([str(CACHE / 'sim-venv' / 'bin' / 'python'), str(Path(__file__).parent / 'parecido.py'), str(ref), *map(str, wavs)], capture_output=True, text=True)
        sim = json.loads(out.stdout.strip().splitlines()[-1]) if out.returncode == 0 and out.stdout.strip() else {}
    import fonemas

    texts = {sc['id']: ' '.join(str(f['texto'] if isinstance(f, dict) else (f[0] if isinstance(f, list) else f)) for f in sc.get('frases', [])) or sc.get('narration', '') for sc in board['scenes']}
    print(f'{"escena":12} {"parecido":>9} {"θ oídas":>8}')
    for w in wavs:
        r = fonemas.accent(w, texts.get(w.stem, ''))
        s = sim.get(str(w))
        flags = []
        if s is not None and s < 0.85:
            flags.append('¿otra voz? (aprobadas: 0,89-0,97)')
        if r['theta_esperadas'] >= 4 and r['theta'] is not None and r['theta'] <= 0.6:
            flags.append('¿seseo? (castellano: ~1,0; mexicana 0,6; argentina 0,4)')
        print(f'{w.stem:12} {("%.2f" % s) if s is not None else "—":>9} {r["theta_oidas"]}/{r["theta_esperadas"]:<6} {" ".join(flags)}')


def cmd_banco(a: argparse.Namespace, cfg: dict) -> None:
    """
    Bank of hard words: each spelling said `--tomas` times, heard by three listeners (references/banco_fonetico.yaml).

    :param a: argparse.Namespace, CLI args (tomas, palabras)
    :param cfg: dict, config
    :return: None
    """
    import yaml

    from common import SKILL_DIR
    from frases import bank, bank_lines
    from tts import load_lexicon

    entries = yaml.safe_load((SKILL_DIR / 'references' / 'banco_fonetico.yaml').read_text())
    if a.palabras:
        entries = [e for e in entries if str(e['palabra']) in a.palabras]
    results = bank(cfg, load_lexicon(cfg.get('lexicon', 'pronunciacion.yaml')), entries, CACHE / 'banco', a.tomas)
    print('\n'.join(bank_lines(results)))
    print(f'OUT {CACHE / "banco" / "banco.json"}')


def cmd_browser(a: argparse.Namespace, cfg: dict) -> None:
    """
    Login browser: start (blocks; run in background), wait (until logged in), stop (wipe).

    :param a: argparse.Namespace, CLI args (action, env, url)
    :param cfg: dict, config
    :return: None
    """
    import browser

    env = cfg['environments'].get(a.env or '', {})
    if a.action == 'start':
        browser.start(a.url or env['login_url'])
    elif a.action == 'wait':
        browser.wait_login(a.pattern or env['logged_in'], a.timeout)
    elif a.action == 'tabs':
        print('\n'.join(browser.tabs()))
    else:
        browser.stop()


def cmd_record(a: argparse.Namespace, cfg: dict) -> None:
    """
    Record scene clips; failed UI scenes are reported so they can be fixed or turned into cards.

    :param a: argparse.Namespace, CLI args
    :param cfg: dict, config
    :return: None
    """
    from recorder import record

    board = {**load_storyboard(a.work), '_dir': str(a.work)}
    build = build_dir(a.work)
    tpath = build / 'audio' / 'timings.json'
    timings = read_json(tpath) if tpath.exists() else {}
    missing = [
        s['id']
        for s in board['scenes']
        if s.get('narration', '').strip() and s['id'] not in timings
    ]
    if missing:
        sys.exit(f'Run tts first; no narration for {missing}')
    if VERTICAL:
        # UI footage is shared with the 16:9 take: only the cards are re-recorded, at portrait size.
        ui_vp = cfg['video'].get('mobile_ui_viewport')
        if ui_vp:
            print(f'9:16: UI scenes recorded at the phone layout {ui_vp}')
            # `mobile:` overrides a scene's own keys (setup/steps/focus) for the phone layout.
            board = {
                **board,
                'scenes': [{**s, **s.get('mobile', {})} for s in board['scenes']],
            }
        else:
            print('9:16: recording cards only (UI scenes are re-framed from the 16:9 recording)')
            board = {
                **board,
                'scenes': [s for s in board['scenes'] if s['kind'] in CARD_KINDS],
            }
        cfg = {
            **cfg,
            'video': {**cfg['video'], 'viewport': [1080, 1920], 'ui_viewport': ui_vp},
        }
    failed = asyncio.run(
        record(
            build,
            board,
            cfg,
            timings,
            a.env,
            a.scenes,
            a.in_login_browser,
            a.setup_only,
        )
    )
    if failed:
        print(
            'FAILED '
            + ','.join(failed)
            + '  (see clips/<id>/failure.png; fix steps or switch the scene to kind: card)'
        )
        sys.exit(2)


def _clip_stamp(scene: dict, timing: dict, wav: Path, cfg: dict) -> str:
    """
    Everything a 2D clip is drawn from, as one hash: its block, its word times, its voice file, the config,
    the engine and every image it loads. Same stamp = same clip, so `build` keeps the one it has.

    :param scene: dict, storyboard scene (kind explainer2d)
    :param timing: dict, its entry in timings.json
    :param wav: Path, its narration wav
    :param cfg: dict, full skill config
    :return: str, hex digest
    """
    import hashlib

    here = Path(__file__).resolve().parent
    code = [here / 'explainer2d_render.py', *sorted((here / 'explainer2d').glob('*'))]
    files = [f for f in code if f.is_file()] + ([wav] if wav.exists() else [])
    block = json.dumps(scene['explainer2d'], sort_keys=True, ensure_ascii=False)
    images = [Path(m).expanduser() for m in re.findall(r'"src": "([^"]+)"', block)]
    h = hashlib.sha1()
    for part in (block, json.dumps(timing, sort_keys=True), json.dumps(cfg, sort_keys=True, default=str), os.environ.get('RELEASE_VIDEO_FORMAT', '')):
        h.update(part.encode())
    for f in files + [i for i in images if i.is_file()]:
        h.update(f.name.encode() + hashlib.sha1(f.read_bytes()).digest())
    return h.hexdigest()


def cmd_borrador(a: argparse.Namespace, cfg: dict) -> None:
    """
    Draft sheet before any voice: three stills of every 2D scene (start, middle, end) at the script's pace,
    tiled into `borrador.png`. Composition is judged here, not on a finished version.

    :param a: argparse.Namespace, CLI args (work, scenes)
    :param cfg: dict, config
    :return: None
    """
    from PIL import Image

    from explainer2d_render import draft_timing, render_still, scene_spec

    board = load_storyboard(a.work)
    out = build_dir(a.work) / 'borrador'
    out.mkdir(exist_ok=True)
    rows = []
    for sc in board['scenes']:
        if sc.get('kind') != 'explainer2d' or (a.scenes and sc['id'] not in a.scenes):
            continue
        timing = draft_timing(sc.get('narration', ''), cfg['words_per_second'])
        spec, total, _lead, _audio = scene_spec(sc['explainer2d'], timing, cfg)
        shots = []
        for i, frac in enumerate((0.0, 0.5, 0.96)):
            dest = out / f'{sc["id"]}_{i}.png'
            render_still(spec, round(total * frac, 2), dest)
            shots.append(Image.open(dest).convert('RGB').resize((270, 480)))
        rows.append(shots)
        print(f'BORRADOR {sc["id"]:<14} {total:5.1f}s (estimated)')
    if not rows:
        sys.exit('no explainer2d scenes to draft')
    sheet = Image.new('RGB', (270 * len(rows), 480 * 3), 'white')
    for x, shots in enumerate(rows):
        for y, im in enumerate(shots):
            sheet.paste(im, (270 * x, 480 * y))
    dest = a.work / 'borrador.png'
    sheet.save(dest)
    print(f'OUT {dest}  (columns = scenes, rows = start / middle / end)')


def cmd_build(a: argparse.Namespace, cfg: dict) -> None:
    """
    Compose every clip and assemble the final MP4 + SRT.

    :param a: argparse.Namespace, CLI args
    :param cfg: dict, config
    :return: None
    """
    from assemble import assemble
    from compose import compose_scene, compose_video

    board = load_storyboard(a.work)
    build = build_dir(a.work)
    timings = read_json(build / 'audio' / 'timings.json')
    unvoiced = [s['id'] for s in board['scenes'] if s.get('narration', '').strip() and s['id'] not in timings]
    if unvoiced:
        sys.exit(f'Run tts first; no narration for {unvoiced}')  # a scene whose voice failed is never built mute
    for sc in board['scenes']:
        if (
            a.scenes
            and sc['id'] not in a.scenes
            and (build / CLIPS / sc['id'] / 'clip.mp4').exists()
        ):
            continue
        # 9:16 re-frames the 16:9 recording of UI scenes; cards have their own portrait frames.
        src = build / CLIPS / sc['id']
        if not (src / 'timeline.json').exists():
            src = build / 'clips' / sc['id']
        focus = tuple(sc.get('focus', (0.5, 0.5)))
        badge = sc.get(
            'badge',
            board['release'].get('badge') if sc.get('kind') in ('ui', 'video') else None,
        )
        if sc.get('kind') == 'explainer2d':
            from explainer2d_render import render_explainer2d

            cdir = build / CLIPS / sc['id']
            stamp = _clip_stamp(sc, timings.get(sc['id'], {}), build / 'audio' / f'{sc["id"]}.wav', cfg)
            mark = cdir / 'clip.stamp'
            if not a.force and (cdir / 'clip.mp4').exists() and (cdir / 'clip.json').exists() and mark.exists() and mark.read_text() == stamp:
                print(f'CLIP {sc["id"]:<14} {read_json(cdir / "clip.json")["duration"]:5.1f}s  explainer2d (unchanged, kept)')
                continue
            mark.unlink(missing_ok=True)
            meta = render_explainer2d(cdir, sc['explainer2d'], timings.get(sc['id'], {}), cfg)
            mark.write_text(stamp)
            print(f'CLIP {sc["id"]:<14} {meta["duration"]:5.1f}s  explainer2d')
            continue
        if sc.get('kind') == 'anim3d':
            from anim3d_render import render_anim3d

            meta = render_anim3d(build / CLIPS / sc['id'], sc['anim3d'], timings.get(sc['id'], {}), cfg)
            print(f'CLIP {sc["id"]:<14} {meta["duration"]:5.1f}s  anim3d')
            continue
        if sc.get('kind') == 'video':
            meta = compose_video(
                build / CLIPS / sc['id'],
                timings.get(sc['id'], {}),
                cfg,
                sc['src'],
                sc.get('start', 0.0),
                sc.get('speed', 1.0),
                badge,
            )
            print(f'CLIP {sc["id"]:<14} {meta["duration"]:5.1f}s  video {sc["src"]}')
            continue
        meta = compose_scene(
            build / CLIPS / sc['id'],
            timings.get(sc['id'], {}),
            cfg,
            sc.get('hold'),
            badge,
            sc.get('auto_zoom', True),
            focus,
            src,
            sc.get('headline'),
        )
        print(
            f'CLIP {sc["id"]:<14} {meta["duration"]:5.1f}s  cut_holds={meta["cut_holds"]}s overrun={meta["overrun"]}s'
        )
    assemble(a.work, build, board, cfg, timings)


def cmd_qa(a: argparse.Namespace, cfg: dict) -> None:
    """
    Run the QA gate and print the report (exit 1 on hard failures).

    :param a: argparse.Namespace, CLI args
    :param cfg: dict, config
    :return: None
    """
    from qa import qa

    board = load_storyboard(a.work)
    build = build_dir(a.work)
    rep = qa(a.work, build, board, cfg, read_json(build / 'audio' / 'timings.json'))
    print(json.dumps(rep, ensure_ascii=False, indent=1))
    sys.exit(0 if rep['ok'] else 1)


def cmd_escuchar(a: argparse.Namespace, cfg: dict) -> None:
    """
    Optional local filter: Whisper hears each scene and compares it with the spoken narration.

    :param a: argparse.Namespace, CLI args
    :param cfg: dict, config
    :return: None
    """
    from escuchar import run

    sys.exit(run(a.work, build_dir(a.work), load_storyboard(a.work), cfg, a.model, a.max_wer, a.scenes))


def cmd_revisar(a: argparse.Namespace, cfg: dict) -> None:
    """
    Optional local filter: a local vision model reviews one frame per scene of the mounted video.

    :param a: argparse.Namespace, CLI args
    :param cfg: dict, config
    :return: None
    """
    from revisar_local import run

    sys.exit(run(a.work, build_dir(a.work), load_storyboard(a.work), a.model, a.scenes))


def cmd_clean(a: argparse.Namespace, cfg: dict) -> None:
    """
    Delete the build directory (frames, clips, audio) once the video is accepted.

    :param a: argparse.Namespace, CLI args
    :param cfg: dict, config
    :return: None
    """
    d = CACHE / 'builds' / a.work.resolve().name
    shutil.rmtree(d, ignore_errors=True)
    print(f'removed {d}')


def apply_language(cfg: dict, work: Path | None) -> None:
    """
    Switch voice, pronunciation lexicon, browser locale and demo account to the release's language.

    `release.language` in escenas.yaml (default: the config's `language`) picks an entry of
    `languages:`; an English release gets an English voice and UI, never the Spanish lexicon.

    :param cfg: dict, merged config, changed in place
    :param work: Path | None, release work directory
    :return: None
    """
    lang = cfg.get('language', 'es-ES')
    if work and (Path(work) / 'escenas.yaml').exists():
        lang = (load_storyboard(Path(work)).get('release') or {}).get('language') or lang
    spec = (cfg.get('languages') or {}).get(lang)
    if spec is None:
        raise SystemExit(f'language {lang!r} has no entry under `languages:` in the config')
    cfg['language'] = lang
    cfg['voice']['edge']['voice'] = spec['voice']
    if spec.get('provider'):
        cfg['voice']['provider'] = spec['provider']
    if spec.get('local'):
        cfg['voice']['local'] = {**(cfg['voice'].get('local') or {}), **spec['local']}
    if spec.get('rate'):
        cfg['voice']['edge']['rate'] = spec['rate']
    cfg['lexicon'] = spec.get('lexicon')
    cfg['timezone'] = spec.get('timezone', 'Europe/Madrid')
    for envc in (cfg.get('environments') or {}).values():
        if envc.get('demo_email') and spec.get('demo_email'):
            envc['demo_email'] = spec['demo_email']


def main() -> None:
    """
    Parse the CLI and dispatch.

    :return: None
    """
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        '--config', help='config file (default ~/.config/release-video/config.yaml)'
    )
    sub = p.add_subparsers(dest='cmd', required=True)
    work = argparse.ArgumentParser(add_help=False)
    work.add_argument(
        '--work', type=Path, required=True, help='release directory (from init)'
    )
    fmt = argparse.ArgumentParser(add_help=False)
    fmt.add_argument(
        '--format',
        choices=['16x9', '9x16'],
        default='16x9',
        help='output format: 16x9 master (default) or 9x16 re-framed from the same recording',
    )
    scenes = argparse.ArgumentParser(add_help=False)
    scenes.add_argument(
        '--scenes', type=lambda s: s.split(','), help='comma-separated scene ids'
    )

    s = sub.add_parser('init')
    s.add_argument('--version', required=True)
    s.add_argument('--formato', choices=['historia', 'grabacion'], default='historia', help='2D story (default) or the app-recording spine')
    s = sub.add_parser('gather', parents=[work])
    s.add_argument('--pr', nargs='*')
    s.add_argument('--issue', '--jira', dest='jira', nargs='*')
    s.add_argument(
        '--repo', default='ignasisant/stocks', help='repo for bare PR numbers'
    )
    s.add_argument('--owner', default='ignasisant')
    s.add_argument(
        '--feature',
        nargs='*',
        help='free-text description of the feature: each sentence becomes a claim (no PR needed)',
    )
    s = sub.add_parser('check', parents=[work, fmt])
    s.add_argument('--consistencia', action='store_true', help='also cross-check guion.md, scenes and timings')
    s = sub.add_parser('tts', parents=[work, scenes])
    s.add_argument('--semilla', type=int, default=0, help='scenes with `frases:`: new takes for every phrase voiced in this run')
    s.add_argument('--tomas', type=int, help='scenes with `frases:`: takes per phrase (default voice.frases.tomas, 4)')
    sub.add_parser('frases', parents=[work, scenes], help='per-phrase table of the voice: pace, pitch, takes, what to listen to')
    s = sub.add_parser('oido', help='same voice? castellano? (phoneme model + Resemblyzer, per scene wav)')
    s.add_argument('--work', required=True, type=Path)
    s = sub.add_parser('banco', help='bank of hard words: each spelling voiced N times and heard by three listeners')
    s.add_argument('--tomas', type=int, default=5)
    s.add_argument('--palabras', nargs='*', help='only these entries of references/banco_fonetico.yaml')
    s = sub.add_parser('browser')
    s.add_argument('action', choices=['start', 'wait', 'tabs', 'stop'])
    s.add_argument('--env')
    s.add_argument('--url', help='override login URL')
    s.add_argument('--pattern', help='override logged-in URL regex')
    s.add_argument('--timeout', type=int, default=900)
    s = sub.add_parser('record', parents=[work, scenes, fmt])
    s.add_argument('--env')
    s.add_argument(
        '--in-login-browser',
        action='store_true',
        help='record inside the visible window',
    )
    s.add_argument(
        '--setup-only',
        action='store_true',
        help='run setup steps only (selector check)',
    )
    s = sub.add_parser('build', parents=[work, scenes, fmt])
    s.add_argument('--force', action='store_true', help='render every 2D clip again, also the unchanged ones')
    sub.add_parser('borrador', parents=[work, scenes, fmt], help='draft sheet of the 2D scenes before any voice (borrador.png)')
    sub.add_parser('qa', parents=[work, fmt])
    sub.add_parser('clean', parents=[work])
    s = sub.add_parser('escuchar', parents=[work, scenes, fmt], help='optional: Whisper vs narration (needs mlx-whisper)')
    s.add_argument('--model', default='mlx-community/whisper-large-v3-turbo')
    s.add_argument('--max-wer', type=float, default=0.05)
    s = sub.add_parser('revisar', parents=[work, scenes, fmt], help='optional: local VLM frame review (needs Ollama)')
    s.add_argument('--model', default='qwen3-vl:8b-instruct')
    a = p.parse_args()
    cfg = load_config(a.config)
    apply_language(cfg, getattr(a, 'work', None))
    {
        'init': cmd_init,
        'gather': cmd_gather,
        'check': cmd_check,
        'tts': cmd_tts,
        'browser': cmd_browser,
        'record': cmd_record,
        'build': cmd_build,
        'banco': cmd_banco,
        'oido': cmd_oido,
        'frases': cmd_frases,
        'borrador': cmd_borrador,
        'qa': cmd_qa,
        'clean': cmd_clean,
        'escuchar': cmd_escuchar,
        'revisar': cmd_revisar,
    }[a.cmd](a, cfg)


if __name__ == '__main__':
    main()
