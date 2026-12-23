#!/usr/bin/env python3
"""
Rules of the story format that `check` enforces before any voice or render: what used to be found by
watching a finished version. Each rule is a user decision (date beside it) and can be switched in
`reglas:` of the config; nothing here judges taste.

Run `python reglas.py --selftest` after touching it.
"""

import re
import sys
import unicodedata
from pathlib import Path

DEFAULTS = {
    'sin_ia': True,  # no «IA» in the narration: the voice misreads it (say «asistente»)
    'pausa_cifra': True,  # 2026-12-09: a number with no pause after it is flagged (a warning: not every number needs one)
    'cierre': {'es': 'Síguenos para más'},  # 2026-12-13: last words of every video, after the CTA
    'enlace_solo_cierre': True,  # 2026-12-06: the link shows only in the closing scene
    'marca_solo_cierre': True,  # 2026-12-15: in a story, nothing of the brand before the closing scene
    'gancho_ultimos': 10,  # the hook repeats none of the last N rows of calendario.md
    'plano_max': 5.0,  # seconds without a cut before it is flagged
    'voz_desde': 0.15,  # the first word starts this early (s)
    'textos_primer_segundo': 1,  # written texts on screen in the first second, captions apart
    'solape_personajes': 130,  # px of half-width per unit of scale; two characters closer than k*(s1+s2) overlap (2026-12-10: none may overlap another)
    'cola_bocadillo': 100,  # px a bubble's tail tip may sit from the nearest character's axis (2026-12-10: the tail points at who speaks)
    'frase_corta': 2,  # a phrase of this many words or fewer passes about one take in ten
}
# After a number these still belong to it: the pause goes after the last of them.
UNITS = {
    '%', '€', '$', 'euros', 'euro', 'dólares', 'dolares', 'mil', 'millón', 'millon', 'millones', 'por', 'ciento',
    'años', 'año', 'meses', 'mes', 'días', 'dias', 'día', 'dia', 'veces', 'puntos',
}  # fmt: skip
MONTHS = {
    'enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio', 'agosto', 'septiembre', 'setiembre',
    'octubre', 'noviembre', 'diciembre',
}  # fmt: skip
PAUSE = re.compile(r'[.,;:!?…]["»”)]*$')
NOT_TEXT = {'src', 'type', 'kind', 'color', 'side', 'from', 'fx', 'on', 'id', 'font', 'tint', 'bg', 'ease', 'anim', 'pose', 'face', 'look'}


def options(cfg: dict) -> dict:
    """
    :param cfg: dict, full skill config
    :return: dict, DEFAULTS overridden by `reglas:` of the config
    """
    return {**DEFAULTS, **(cfg.get('reglas') or {})}


def norm(text: str) -> list[str]:
    """
    :param text: str, any sentence
    :return: list[str], its words lower-cased, without accents or punctuation
    """
    flat = unicodedata.normalize('NFD', str(text).lower())
    flat = ''.join(c for c in flat if unicodedata.category(c) != 'Mn')
    return re.findall(r'[a-z0-9ñ]+', flat)


def numbers_without_pause(text: str) -> list[str]:
    """
    Numbers the voice would run into the next word: no punctuation after the number and its unit, and
    more words follow. «cae un 20 %?» and «12.000 €.» are fine; «150 € al mes» is not.

    :param text: str, one phrase (a phrase end is a pause)
    :return: list[str], each offending number with the word that follows it
    """
    words, out, i = text.split(), [], 0
    units = {(norm(u) or [u])[0] for u in UNITS}

    def word(k: int) -> str:
        return (norm(words[k]) or [words[k].strip('.,;:!?…"»”)')])[0] if k < len(words) else ''

    while i < len(words):
        if not re.match(r'[«“"(¿¡]*\d', words[i]):
            i += 1
            continue
        j = i
        while not PAUSE.search(words[j]) and j + 1 < len(words):
            nxt = word(j + 1)
            date = nxt == 'de' and word(j + 2) in MONTHS  # «31 de diciembre»
            month = word(j) == 'de' and nxt in MONTHS
            rate = nxt == 'al' and word(j + 2) in units  # «al año», «al mes»
            if nxt in units or date or month or rate:
                j += 1
            else:
                break
        if not PAUSE.search(words[j]) and j + 1 < len(words):
            out.append(f'{" ".join(words[i:j + 1])} → {words[j + 1]}')
        i = j + 1
    return out


def texts(node, key: str = '') -> list[str]:
    """
    Every string of a scene block that can end up drawn on screen (titles, bubbles, labels, CTAs).

    :param node: any, a scene's `explainer2d:` / `card:` block or a part of it
    :param key: str, the key this node hangs from
    :return: list[str], drawn strings; paths, colours and prop names are left out
    """
    if isinstance(node, dict):
        return [t for k, v in node.items() if k not in NOT_TEXT for t in texts(v, k)]
    if isinstance(node, (list, tuple)):
        return [t for v in node for t in texts(v, key)]
    if isinstance(node, str) and node.strip() and not re.match(r'^(#[0-9a-fA-F]{3,8}|[\w./~-]+\.(png|jpe?g|svg|webp|mp4|mov|wav))$', node.strip()):
        return [node]
    return []


def drawn(scene: dict) -> list[str]:
    """
    :param scene: dict, storyboard scene
    :return: list[str], strings the scene draws (not its narration)
    """
    return texts({k: scene.get(k) for k in ('explainer2d', 'card', 'headline', 'badge', 'anim3d') if scene.get(k)})


def sentences(scene: dict) -> list[str]:
    """
    :param scene: dict, storyboard scene
    :return: list[str], its phrases (`frases:`) or the sentences of its narration
    """
    if isinstance(scene.get('frases'), list):
        from frases import parse

        return [p['texto'] for p in parse(scene) if p['texto']]
    return [s.strip() for s in re.split(r'(?<=[.!?…])\s+', scene.get('narration', '')) if s.strip()]


def calendar_hooks(path: Path, skip: list[str], last: int) -> list[str]:
    """
    Hook lines of the most recent videos in calendario.md.

    :param path: Path, calendario.md
    :param skip: list[str], words that mark this release's own row (version, title)
    :param last: int, rows to read
    :return: list[str], the cells of those rows (a hook is one of them)
    """
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding='utf-8').splitlines():
        cells = [c.strip() for c in line.strip().strip('|').split('|')]
        if len(cells) < 4 or not re.match(r'\d{4}-\d{2}-\d{2}$', cells[0]):
            continue
        if any(len(s) >= 4 and s.lower() in line.lower() for s in skip):
            continue
        rows.append(cells)
    rows.sort(key=lambda c: c[0], reverse=True)
    return [c for cells in rows[:last] for c in cells[1:]]


def shot_gaps(scene: dict, timing: dict | None, wps: float, lead: float) -> list[tuple[float, float]]:
    """
    Stretches of one scene without a cut.

    :param scene: dict, storyboard scene
    :param timing: dict | None, its entry in timings.json (None before the voice exists: word times are estimated)
    :param wps: float, planned words per second
    :param lead: float, silence before the narration
    :return: list[tuple[float, float]], (start, length) of each shot in scene seconds
    """
    from recorder import _norm

    words = scene.get('narration', '').split()
    if timing and timing.get('words'):
        starts = [lead + w['start'] for w in timing['words']]
        total = lead + float(timing.get('duration') or 0)
    else:
        starts = [lead + i / wps for i in range(len(words))]
        total = lead + len(words) / wps
    cuts = [0.0]
    for sh in ((scene.get('explainer2d') or {}).get('shots') or [])[1:]:
        if 'on' in sh:
            hit = next((i for i, w in enumerate(words) if _norm(w).startswith(_norm(str(sh['on'])))), None)
            if hit is not None and hit < len(starts):
                cuts.append(starts[hit])
        elif isinstance(sh.get('at'), (int, float)) and sh['at'] > 0:
            cuts.append(float(sh['at']))
    cuts = sorted(set(cuts))
    return [(a, b - a) for a, b in zip(cuts, cuts[1:] + [total])]


CAST = ('person', 'juan', 'persona', 'lucia', 'clerk', 'monster')


def loose_tails(scene: dict, limit: float) -> list[tuple[str, int]]:
    """
    Speech bubbles whose tail ends away from every character of their shot. Only the horizontal distance
    is judged: the head's height over a prop's origin depends on the prop.

    :param scene: dict, storyboard scene
    :param limit: float, px (1080-wide frame) the tail tip may sit from the nearest character's axis
    :return: list[tuple[str, int]], (bubble text, px off) per loose tail
    """
    block, out = scene.get('explainer2d') or {}, []
    for shot in block.get('shots') or [block]:
        props = [p for p in shot.get('props') or [] if isinstance(p, dict)]
        cast = [float(p.get('x', 0)) for p in props if p.get('type') in CAST]
        for p in props:
            if p.get('type') != 'bubble' or not cast:
                continue
            side = 1 if p.get('side') == 'r' else -1
            tip = float(p.get('x', 0)) + side * (float(p.get('w', 420)) / 2 - 10) * float(p.get('s', 1))
            off = min(abs(tip - x) for x in cast)
            if off > limit:
                out.append((str(p.get('text', '')), round(off)))
    return out


def overlapping_cast(scene: dict, k: float) -> list[tuple[int, int]]:
    """
    Characters of one shot drawn so close that their bodies overlap. A character is about 2*k*scale px wide
    with its arms up; the default k was set on the boards approved after the overlap complaint (their
    tightest pair sits at 340 px against 292 here).

    :param scene: dict, storyboard scene
    :param k: float, half-width in px per unit of scale
    :return: list[tuple[int, int]], (shot index, px apart) per overlapping pair
    """
    block, out = scene.get('explainer2d') or {}, []
    for i, shot in enumerate(block.get('shots') or [block]):
        cast = [p for p in shot.get('props') or [] if isinstance(p, dict) and p.get('type') in CAST]
        for a in range(len(cast)):
            for b in range(a + 1, len(cast)):
                gap = abs(float(cast[a].get('x', 0)) - float(cast[b].get('x', 0)))
                if gap < k * (float(cast[a].get('s', 1)) + float(cast[b].get('s', 1))):
                    out.append((i, round(gap)))
    return out


def first_second_texts(scene: dict) -> list[str]:
    """
    Written texts a story's first scene shows during its first second (captions apart).

    :param scene: dict, first scene of the storyboard
    :return: list[str], title, sub and bubbles that are up before 1 s
    """
    e = scene.get('explainer2d') or {}
    first = {**e, **((e.get('shots') or [{}])[0])}
    out = [str(first[k]) for k in ('title', 'sub') if str(first.get(k) or '').strip()]
    for p in first.get('props') or []:
        if isinstance(p, dict) and p.get('type') == 'bubble' and float(p.get('at') or 0) < 1 and str(p.get('text') or '').strip():
            out.append(str(p['text']))
    return out


def check(board: dict, cfg: dict, timings: dict | None = None, calendar: Path | None = None) -> tuple[list[str], list[str]]:
    """
    Apply the format rules to a storyboard.

    :param board: dict, storyboard with `narration` filled
    :param cfg: dict, full skill config (`reglas:`, `brand.name`, `words_per_second`, `video.scene_lead`)
    :param timings: dict | None, timings.json when the voice already exists
    :param calendar: Path | None, calendario.md
    :return: tuple[list[str], list[str]], (errors, warnings)
    """
    opt, errs, warns = options(cfg), [], []
    rel = board.get('release', {})
    scenes = board.get('scenes', [])
    told = [s for s in scenes if s.get('narration', '').strip()]
    if not told:
        return errs, warns
    story = all(s.get('kind') == 'explainer2d' for s in scenes)
    lang = str(rel.get('language') or cfg.get('language') or 'es')[:2]
    brand = ''.join(norm((cfg.get('brand') or {}).get('name') or 'MyBrainStock'))
    last = scenes[-1]
    for sc in told:
        for i, ph in enumerate(sentences(sc), 1):
            if opt['sin_ia'] and re.search(r'\bI\.?A\b\.?', ph):
                errs.append(f'{sc["id"]}: «IA» in the narration (phrase {i}); the voice misreads it, say «asistente»')
            if opt['pausa_cifra']:
                for bad in numbers_without_pause(ph):
                    # A warning, not an error: the rule of 2026-12-09 («después de cada número») was narrowed the same
                    # evening («no todos los números necesitan una coma detrás»), so the ear decides which numbers need it.
                    warns.append(f'{sc["id"]}: no pause after the number in «{bad}» (phrase {i}); listen to it, and end the phrase there or put a comma if it runs on')
            n = len(ph.split())
            if isinstance(sc.get('frases'), list) and n <= opt['frase_corta'] and not norm(ph) == norm(opt['cierre'].get(lang, '')):
                warns.append(f'{sc["id"]}: phrase {i} «{ph}» has {n} words; that short, about one take in ten passes (slow to voice)')
    # The closing is the last scene; when that one holds nothing but the follow line, the CTA scene before it too.
    want = (opt['cierre'] or {}).get(lang)
    tail_only = bool(want) and len(scenes) > 2 and [norm(p)[: len(norm(want))] for p in sentences(last)] == [norm(want)]
    for sc in scenes[:-2] if tail_only else scenes[:-1]:
        seen = ' '.join([sc.get('narration', '')] + drawn(sc))
        flat = ''.join(norm(seen))
        if opt['enlace_solo_cierre'] and re.search(rf'{brand}\s*\.\s*(com|app)', seen, re.I):
            errs.append(f'{sc["id"]}: the link shows before the closing scene; it goes only in {last["id"]}')
        elif story and opt['marca_solo_cierre'] and brand in flat:
            errs.append(f'{sc["id"]}: the brand shows before the closing scene; in a story it goes only in {last["id"]}')
    if want:
        tail = sentences(told[-1])[-1] if sentences(told[-1]) else ''
        if norm(tail)[: len(norm(want))] != norm(want) or told[-1] is not last:
            errs.append(f'{told[-1]["id"]}: the video must end on «{want}.» (last phrase of the last scene), not «{tail}»')
    if calendar is not None and opt['gancho_ultimos']:
        hook = norm(sentences(told[0])[0])
        skip = [str(rel.get('version') or ''), str(rel.get('title') or '')]
        for cell in calendar_hooks(calendar, skip, int(opt['gancho_ultimos'])):
            other = norm(cell)
            if len(hook) >= 3 and other == hook:
                errs.append(f'{told[0]["id"]}: the hook «{sentences(told[0])[0]}» repeats one of the last {opt["gancho_ultimos"]} videos (calendario.md)')
                break
            if len(hook) >= 4 and len(other) >= 4 and len(set(hook) & set(other)) / len(set(hook) | set(other)) >= 0.7:
                warns.append(f'{told[0]["id"]}: the hook is close to a recent one in calendario.md: «{cell}»')
                break
    if story:
        base = (cfg.get('video') or {}).get('scene_lead', 0.35)
        wps = float(cfg.get('words_per_second') or 2.4)
        first = scenes[0]
        lead = float((first.get('explainer2d') or {}).get('lead', base))
        if first.get('narration', '').strip() and lead > opt['voz_desde']:
            warns.append(f'{first["id"]}: the voice starts at {lead:.2f} s; set `lead: 0.1` in its explainer2d block so the first word lands at once')
        shown = first_second_texts(first)
        if len(shown) > opt['textos_primer_segundo']:
            warns.append(f'{first["id"]}: {len(shown)} written texts in the first second ({" / ".join(t[:28] for t in shown)}); keep {opt["textos_primer_segundo"]}')
        for sc in scenes:
            for text, off in loose_tails(sc, opt['cola_bocadillo']):
                warns.append(f'{sc["id"]}: the tail of «{text[:24]}» ends {off} px from the nearest character; point it at who speaks (tip x = x ± (w/2 − 10))')
        for sc in scenes:
            for shot, gap in overlapping_cast(sc, opt['solape_personajes']):
                warns.append(f'{sc["id"]}: two characters overlap in shot {shot} ({gap} px apart); move them apart or shrink them (none may overlap another)')
        for sc in told:
            lead = float((sc.get('explainer2d') or {}).get('lead', base))
            for at, length in shot_gaps(sc, (timings or {}).get(sc['id']), wps, lead):
                if length > opt['plano_max'] + 0.25:
                    how = 'measured' if (timings or {}).get(sc['id']) else 'estimated'
                    warns.append(f'{sc["id"]}: {length:.1f} s without a cut from {at:.1f} s ({how}); add a shot (`shots:` with `on:`)')
    return errs, warns


def script(path: Path) -> list[str]:
    """
    What guion.md lacks for the hook to have been chosen, not just written: three candidates with the
    spoken line and the on-screen text apart, and the critics' round of the version that is produced.

    :param path: Path, guion.md of the release
    :return: list[str], warnings (empty when the file is missing: older releases have no such section)
    """
    if not path.exists():
        return []
    text, warns = path.read_text(encoding='utf-8'), []
    block = re.search(r'^##\s*Ganchos\s*$(.*?)(?=^##\s|\Z)', text, re.M | re.S)
    rows = [[c.strip() for c in ln.strip().strip('|').split('|')] for ln in (block.group(1) if block else '').splitlines() if ln.strip().startswith('|')]
    rows = [r for r in rows if len(r) >= 4 and not set(''.join(r)) <= set('-: ') and r[1].lower() != 'fórmula']
    if len(rows) < 3:
        warns.append(f'guion.md: {len(rows)} hook candidates under «## Ganchos»; write three of different formulas (voice and on-screen text apart)')
    elif len({r[1].lower() for r in rows}) < len(rows):
        warns.append('guion.md: two hook candidates share a formula; each one must try a different one')
    for r in rows:
        if len(r[3].split()) > 6:
            warns.append(f'guion.md: hook {r[0]} shows {len(r[3].split())} words on screen («{r[3]}»); 6 at most')
    if not re.search(r'^Panel:.*\d', text, re.M):
        warns.append('guion.md: no «Panel:» line with the critics\' scores; the version produced is the last one the panel saw')
    return warns


def _selftest() -> None:
    """
    Check the rules against lines of approved scripts and their known offenders.

    :return: None
    """
    ok = ['¿qué haré si cae un 20 %?', 'son 12.000 €. Con el', 'Cerca de un 1,8 % al año.', 'ahora cuesta 126.', 'Pasaron 10 años, y nada.',
          'antes del 31 de diciembre, pagas menos', 'subió un 26 %: lo que', 'valen casi 36.400.']  # fmt: skip
    bad = {'Juan mete 150 € al mes en el fondo': '150 € al mes → en', 'En 2016 guardó 12.000 € en el banco': '2016 → guardó', 'más de 2.000 € de valor': '2.000 € → de',
           'el 31 de diciembre pagas': '31 de diciembre → pagas'}  # fmt: skip
    for t in ok:
        assert numbers_without_pause(t) == [], (t, numbers_without_pause(t))
    for t, first in bad.items():
        assert numbers_without_pause(t)[0] == first, (t, numbers_without_pause(t))
    assert texts({'title': 'Hola', 'props': [{'type': 'image', 'src': '/a/mybrainstock/x.png'}, {'type': 'bubble', 'text': '¿Y si cae?', 'color': '#fff'}]}) == ['Hola', '¿Y si cae?']
    cfg = {'brand': {'name': 'MyBrainStock'}, 'words_per_second': 2.4, 'video': {'scene_lead': 0.35}}
    e2d = lambda **k: {'kind': 'explainer2d', 'explainer2d': {'shots': [{'at': 0}], **k}}  # noqa: E731
    good = {'release': {'version': 'x'}, 'scenes': [
        {'id': 'gancho', **e2d(lead=0.1), 'narration': '¿Y si cae? Antes de decidir, mira esto.'},
        {'id': 'cierre', **e2d(title='*MyBrainStock*', sub='mybrainstock.com'), 'narration': 'Gratis, en mybrainstock.com. Síguenos para más.'},
    ]}  # fmt: skip
    assert check(good, cfg) == ([], []), check(good, cfg)
    worse = {'release': {'version': 'x'}, 'scenes': [
        {'id': 'gancho', **e2d(title='Mira', sub='MyBrainStock'), 'narration': 'La IA te lo dice en mybrainstock.com ahora mismo.',
         'frases': ['La IA te lo dice en mybrainstock.com ahora mismo.']},
        {'id': 'medio', **e2d(), 'narration': 'Con MyBrainStock ves 150 € al mes en casa. ' + 'Y sigue ' * 8},
        {'id': 'otra', **e2d(), 'narration': 'Una frase más.'},
        {'id': 'cierre', **e2d(), 'narration': 'Gratis. Úsalo ya.'},
    ]}  # fmt: skip
    errs, warns = check(worse, cfg)
    for need in ('«IA»', 'the link shows before', 'the brand shows before', 'must end on'):
        assert any(need in e for e in errs), (need, errs)
    for need in ('no pause after the number', 'voice starts at 0.35', 'written texts in the first second', 'without a cut'):
        assert any(need in w for w in warns), (need, warns)
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        cal = Path(d) / 'calendario.md'
        cal.write_text('| fecha | tema | fórmula | gancho | estado | publicado | resultado |\n|---|---|---|---|---|---|---|\n'
                       '| 2026-12-10 | otro | pregunta | Estás perdiendo dinero. | publicado | - | - |\n| 2026-12-14 | miversion | pregunta | ¿Y si cae? | guion | - | - |\n')  # fmt: skip
        assert check({**good, 'release': {'version': 'miversion'}}, cfg, calendar=cal)[0] == [], 'own row must be skipped'
        assert any('repeats' in e for e in check({**good, 'release': {'version': 'nuevo'}}, cfg, calendar=cal)[0])
    with tempfile.TemporaryDirectory() as d:
        g = Path(d) / 'guion.md'
        assert script(g) == []
        g.write_text('# x\n\n## Ganchos\n| | Fórmula | Voz | Pantalla | Panel |\n|---|---|---|---|---|\n| A | pregunta | ¿Y si cae? | ¿Y si cae? | 7 |\n'
                     '| B | pregunta | Otra | Una dos tres cuatro cinco seis siete | 6 |\n\n## Escenas\n')
        got = script(g)
        assert any('2 hook candidates' in w for w in got) and any('7 words' in w for w in got) and any('Panel' in w for w in got), got
        g.write_text('## Ganchos\n| | Fórmula | Voz | Pantalla | Panel |\n|---|---|---|---|---|\n| A | pregunta | a | b | 7 |\n| B | cifra | a | b | 7 |\n| C | error común | a | b | 7 |\n\nPanel: ronda 2 · espectador 8\n')
        assert script(g) == [], script(g)
    # A brand mention in the scene before the closing is not excused by the closing zone (dia-inversor's shape) ...
    late = {'release': {'version': 'x'}, 'scenes': [
        {'id': 'gancho', **e2d(lead=0.1), 'narration': 'Hoy no miro la cartera.'},
        {'id': 'giro', **e2d(lead=0.1), 'narration': 'Lo veo en MyBrainStock.'},
        {'id': 'cierre', **e2d(), 'narration': 'Gratis, en mybrainstock.com. Síguenos para más.'},
    ]}  # fmt: skip
    assert any('giro: the brand shows before' in e for e in check(late, cfg)[0]), check(late, cfg)
    # ... unless the last scene is the follow line alone: then the CTA scene before it is the closing too.
    split = {'release': {'version': 'x'}, 'scenes': [
        {'id': 'gancho', **e2d(lead=0.1), 'narration': 'Hoy no miro la cartera.'},
        {'id': 'cta', **e2d(), 'narration': 'Gratis, en mybrainstock.com.'},
        {'id': 'sigue', **e2d(), 'narration': 'Síguenos para más.'},
    ]}  # fmt: skip
    assert check(split, cfg)[0] == [], check(split, cfg)
    talk = {'explainer2d': {'shots': [{'props': [{'type': 'person', 'x': 290}, {'type': 'bubble', 'text': 'Hola', 'side': 'r', 'w': 420, 'x': 270}]}]}}
    assert loose_tails(talk, 100) == [('Hola', 180)], loose_tails(talk, 100)
    talk['explainer2d']['shots'][0]['props'][1]['x'] = 90
    assert loose_tails(talk, 100) == []
    pair = {'explainer2d': {'shots': [{'props': [{'type': 'person', 'x': -100, 's': 0.9}, {'type': 'person', 'x': 120, 's': 0.9}]}]}}
    assert overlapping_cast(pair, 130) == [(0, 220)], overlapping_cast(pair, 130)
    pair['explainer2d']['shots'][0]['props'][1]['x'] = 300
    assert overlapping_cast(pair, 130) == []
    assert shot_gaps({'narration': 'a b c d e f', 'explainer2d': {'shots': [{'at': 0}, {'on': 'd'}]}}, None, 2.0, 0.0) == [(0.0, 1.5), (1.5, 1.5)]
    print('reglas selftest OK')


if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    if '--selftest' in sys.argv:
        _selftest()
