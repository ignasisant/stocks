"""claims.md: every claim a video may make, with its origin and certainty, and the check that binds the script to it.

Idea from the canal's `investigador` (a fact without a source does not reach the script), adapted to a
product video: the facts are what the PRs, the feature description and the product's own copy say.

`gather` writes `claims.md` (candidates); the person writing the script raises or lowers each certainty
after looking at the app; `release.py check` then requires every narration sentence of `escenas.yaml` to
cite claim ids in the scene's `claims:` list (one entry per sentence, in order).

Run `python claims.py --selftest` for the self-tests (no pytest needed).
"""

import json
import re
import sys
from pathlib import Path

from common import SKILL_DIR

REPO_ROOT = SKILL_DIR.parents[2]
LOCALES = REPO_ROOT / 'src' / 'stocks' / 'web' / 'locales' / 'es'
# alta: seen in the app or said by the product itself; media: declared in a PR/commit, not yet seen;
# baja: inferred or doubtful, may not be cited.
CERTAINTY = ('alta', 'media', 'baja')
# `-` instead of a claim id: the sentence states nothing checkable (a question, the call to action).
NO_CLAIM = '-'
PRODUCT_KEYS = (('landing.json', ('hero_title', 'hero_sub', 'hero_badge')), ('tour.json', ('welcome_body',)))
ROW = re.compile(r'^\|\s*(C\d+)\s*\|(.*)\|\s*$')
SENTENCE = re.compile(r'(?<=[.!?])\s+|(?<=…)\s+(?=[A-ZÁÉÍÓÚÑ¿¡])')
HEADER = (
    '# Claims — everything the video may say\n\n'
    'Certainty: `alta` seen in the app or said by the product itself · `media` declared by a PR, not yet seen '
    '(look at it in the app before the script is approved) · `baja` inferred, may not be cited.\n'
    'Each narration sentence of `escenas.yaml` cites ids in its scene `claims:` list; `-` only for a question or the call to action.\n\n'
    '| id | claim | origin | certainty |\n|---|---|---|---|\n'
)


def split_sentences(text: str) -> list[str]:
    """
    Split narration into sentences at . ! ? followed by a space (… only before a capital).

    :param text: str, narration
    :return: list[str], non-empty sentences
    """
    return [s for s in SENTENCE.split(' '.join(text.split())) if s.strip()]


def _cell(text: str) -> str:
    """
    Make a string safe for a markdown table cell.

    :param text: str, raw text
    :return: str, one line without pipes
    """
    return ' '.join(text.replace('|', '/').split())


def parse_claims(path: Path) -> dict[str, dict]:
    """
    Read claims.md rows.

    :param path: Path, claims.md
    :return: dict[str, dict], {id: {'claim', 'origin', 'certainty'}}; empty when the file is missing
    """
    out: dict[str, dict] = {}
    if not Path(path).exists():
        return out
    for line in Path(path).read_text().splitlines():
        m = ROW.match(line)
        if not m:
            continue
        cells = [c.strip() for c in m.group(2).split('|')]
        if len(cells) >= 3:
            out[m.group(1)] = {'claim': cells[0], 'origin': cells[1], 'certainty': cells[2].lower()}
    return out


def render_claims(claims: dict[str, dict]) -> str:
    """
    Render claims as the claims.md table.

    :param claims: dict[str, dict], claims keyed by id
    :return: str, markdown
    """
    rows = [
        f'| {cid} | {_cell(c["claim"])} | {_cell(c["origin"])} | {c["certainty"]} |'
        for cid, c in sorted(claims.items(), key=lambda kv: int(kv[0][1:]))
    ]
    return HEADER + '\n'.join(rows) + '\n'


def _pr_candidates(pr: dict) -> list[tuple[str, str, str]]:
    """
    Claim candidates from one PR: its title and the bullet points / sentences of its body.

    :param pr: dict, PR facts from gather.fetch_pr
    :return: list[tuple[str, str, str]], (claim, origin, certainty)
    """
    ref = f'PR {pr["repo"]}#{pr["number"]}'
    out = [(pr['title'], f'{ref} title', 'media')]
    body = re.split(r'\n#+\s*(?:test|plan de pruebas|how to test)', pr.get('body') or '', flags=re.I)[0]
    for raw in body.splitlines():
        line = raw.strip()
        if not line or line.startswith(('#', '>', '|', '```', '🤖', 'Co-Authored')) or re.match(r'^[-*]\s*\[[ x]\]', line):
            continue
        line = re.sub(r'^[-*\d.)\s]+', '', line).strip()
        if len(line) >= 25:
            out.append((line[:220], f'{ref} body', 'media'))
    return out[:14]


def _product_copy(pr_text: str, locales: Path) -> list[tuple[str, str, str]]:
    """
    The product's own words: its definition (landing hero, tour welcome) and the tour card copy that shares
    vocabulary with the change. What the product says about itself is certainty alta.

    :param pr_text: str, PR titles and bodies, lowercased, used to find the related tour copy
    :param locales: Path, es locale directory
    :return: list[tuple[str, str, str]], (claim, origin, certainty)
    """
    out = []
    for fname, keys in PRODUCT_KEYS:
        f = locales / fname
        if not f.exists():
            continue
        data = json.loads(f.read_text())
        out += [(data[k], f'{fname}:{k}', 'alta') for k in keys if isinstance(data.get(k), str)]
    tour = locales / 'tour.json'
    if tour.exists() and pr_text:
        words = {w for w in re.findall(r'[a-záéíóúñ]{6,}', pr_text)}
        scored = []
        for k, v in json.loads(tour.read_text()).items():
            if k.endswith('_body') and k != 'welcome_body' and isinstance(v, str):
                hits = len(words & set(re.findall(r'[a-záéíóúñ]{6,}', v.lower())))
                if hits:
                    scored.append((hits, v, f'tour.json:{k}'))
        out += [(v, o, 'alta') for _, v, o in sorted(scored, reverse=True)[:4]]
    return out


def build_claims(ctx: dict, features: list[str], existing: dict[str, dict], locales: Path = LOCALES) -> dict[str, dict]:
    """
    Candidate claims from the gathered PRs, the user's feature text and the product copy, merged into the
    existing table: claims already there (and their edited certainty) are kept, new ones get the next ids.

    :param ctx: dict, contexto.json content (`prs`)
    :param features: list[str], free-text description(s) of the feature given by the user
    :param existing: dict[str, dict], rows already in claims.md
    :param locales: Path, es locale directory (tour.json, landing.json)
    :return: dict[str, dict], the merged table
    """
    cand: list[tuple[str, str, str]] = []
    for text in features:
        cand += [(s, 'feature (user)', 'alta') for s in split_sentences(text)]
    for pr in ctx.get('prs', []):
        cand += _pr_candidates(pr)
    pr_text = ' '.join(f'{p["title"]} {p.get("body") or ""}' for p in ctx.get('prs', [])).lower()
    pr_text += ' ' + ' '.join(features).lower()
    cand += _product_copy(pr_text, locales)
    out = dict(existing)
    seen = {c['claim'] for c in out.values()}
    n = max((int(i[1:]) for i in out), default=0)
    for claim, origin, certainty in cand:
        if claim not in seen:
            n += 1
            seen.add(claim)
            out[f'C{n}'] = {'claim': claim, 'origin': origin, 'certainty': certainty}
    return out


def write_claims(work: Path, ctx: dict, features: list[str]) -> Path:
    """
    Write (or extend) W/claims.md.

    :param work: Path, release directory
    :param ctx: dict, contexto.json content
    :param features: list[str], user feature descriptions
    :return: Path, claims.md
    """
    path = Path(work) / 'claims.md'
    path.write_text(render_claims(build_claims(ctx, features, parse_claims(path))))
    return path


def check_scene(scene: dict, claims: dict[str, dict]) -> tuple[list[str], list[str]]:
    """
    Check one scene: every narration sentence cites existing claims, none of them `baja`.

    :param scene: dict, scene with `id`, `kind`, `narration` and `claims` (one entry per sentence)
    :param claims: dict[str, dict], table from claims.md
    :return: tuple[list[str], list[str]], (errors, warnings)
    """
    errs, warns = [], []
    sid = scene['id']
    sentences = split_sentences(scene.get('narration', ''))
    cites = scene.get('claims') or []
    if not isinstance(cites, list):
        return [f'{sid}: `claims:` must be a list with one entry per narration sentence'], warns
    if len(cites) > len(sentences):
        errs.append(f'{sid}: `claims:` has {len(cites)} entries for {len(sentences)} narration sentences')
    for i, sent in enumerate(sentences):
        if i >= len(cites) or not str(cites[i]).strip():
            errs.append(f'{sid}: sentence {i + 1} cites no claim: "{sent[:60]}"')
            continue
        ids = [c.strip() for c in str(cites[i]).replace(';', ',').split(',') if c.strip()]
        if ids == [NO_CLAIM]:
            if not (sent.rstrip().endswith('?') or scene.get('kind') == 'outro'):
                errs.append(f'{sid}: sentence {i + 1} uses `-` but states something: "{sent[:60]}"')
            continue
        for cid in ids:
            c = claims.get(cid)
            if c is None:
                errs.append(f'{sid}: sentence {i + 1} cites {cid}, not in claims.md')
            elif c['certainty'] not in CERTAINTY:
                errs.append(f'{sid}: {cid} has certainty {c["certainty"]!r} (use {"/".join(CERTAINTY)})')
            elif c['certainty'] == 'baja':
                errs.append(f'{sid}: sentence {i + 1} cites {cid}, certainty baja: verify it or cut the sentence')
            elif c['certainty'] == 'media':
                warns.append(f'{sid}: {cid} is only declared (media): look at it in the app before approval')
    return errs, warns


def check_board(board: dict, work: Path) -> tuple[list[str], list[str]]:
    """
    Check every scene's narration against W/claims.md. `release.claims: false` opts a legacy board out.

    :param board: dict, storyboard
    :param work: Path, release directory
    :return: tuple[list[str], list[str]], (errors, warnings)
    """
    if (board.get('release') or {}).get('claims') is False:
        return [], ['claims check off (release.claims: false): legacy board']
    claims = parse_claims(Path(work) / 'claims.md')
    if not claims:
        return [
            'claims.md missing or empty: run `gather` (it writes it) and cite its ids in each scene `claims:`'
        ], []
    errs, warns = [], []
    for sc in board['scenes']:
        if sc.get('narration', '').strip():
            e, w = check_scene(sc, claims)
            errs += e
            warns += w
    return errs, sorted(set(warns))


def _selftest() -> None:
    """
    Self-tests: sentence splitting, claim round trip, merge keeping edits, and every failure `check` must catch.

    :return: None
    """
    import tempfile

    assert split_sentences('¿Buen negocio… y barato? Sí.') == ['¿Buen negocio… y barato?', 'Sí.']
    assert split_sentences('¿Qué es? Mira 2.340 euros. Gratis en mybrainstock.com.') == [
        '¿Qué es?', 'Mira 2.340 euros.', 'Gratis en mybrainstock.com.'
    ]
    ctx = {'prs': [{'repo': 'o/r', 'number': 7, 'title': 'Compara con el índice', 'body': '## Resumen\n- La cartera frente al S&P 500 con tu mismo dinero\n- [ ] probado\n## Test plan\n- no entra', 'commits': []}]}
    with tempfile.TemporaryDirectory() as d:
        loc = Path(d) / 'es'
        loc.mkdir()
        (loc / 'landing.json').write_text(json.dumps({'hero_sub': 'Un asistente que ya ha leído tu cartera'}))
        (loc / 'tour.json').write_text(json.dumps({'compare_body': 'Compara tu cartera con un índice desde tu primer día', 'other_body': 'Nada que ver'}))
        table = build_claims(ctx, ['Funciona desde el primer día.'], {}, loc)
        texts = [c['claim'] for c in table.values()]
        assert 'Compara con el índice' in texts and any('S&P 500' in t for t in texts), texts
        assert not any('probado' in t or 'no entra' in t for t in texts), texts
        assert any(c['origin'] == 'tour.json:compare_body' for c in table.values())
        assert not any(c['origin'] == 'tour.json:other_body' for c in table.values())
        path = Path(d) / 'claims.md'
        path.write_text(render_claims(table))
        again = parse_claims(path)
        assert again == table
        again['C1']['certainty'] = 'baja'
        path.write_text(render_claims(again))
        merged = build_claims(ctx, [], parse_claims(path), loc)
        assert merged['C1']['certainty'] == 'baja' and len(merged) == len(table), 'merge must keep edits, add nothing twice'
        alta = next(i for i, c in again.items() if c['certainty'] == 'alta')
        media = next(i for i, c in again.items() if c['certainty'] == 'media')
        sc = {'id': 's', 'kind': 'ui', 'narration': '¿Y tu cartera? Se compara con el índice.', 'claims': ['-', alta]}
        assert check_scene(sc, again) == ([], [])
        assert check_scene({**sc, 'claims': ['-']}, again)[0], 'a sentence without an entry must fail'
        assert check_scene({**sc, 'claims': ['-', 'C999']}, again)[0], 'unknown id must fail'
        assert check_scene({**sc, 'claims': [alta, alta]}, again)[0] == [], 'cited alta claim passes (a question may cite)'
        assert check_scene({**sc, 'claims': ['-', '-']}, again)[0], '`-` on a statement must fail'
        assert check_scene({**sc, 'claims': ['-', 'C1']}, again)[0], 'baja must fail'
        errs, warns = check_scene({**sc, 'claims': ['-', media]}, again)
        assert not errs and warns, 'media passes with a warning'
        assert check_board({'release': {}, 'scenes': [sc]}, Path(d) / 'none')[0], 'missing claims.md must fail'
        assert check_board({'release': {'claims': False}, 'scenes': [sc]}, Path(d) / 'none')[0] == []
    print('claims selftest OK')


if __name__ == '__main__':
    if '--selftest' in sys.argv:
        _selftest()
    else:
        sys.exit(__doc__)
