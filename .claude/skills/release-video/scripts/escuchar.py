"""«Escucha» cada escena con Whisper local (gratis, sin red) y la compara con lo que debía decir.

Filtro previo, no un oyente humano: Whisper entiende lo que se pronuncia mal pero es inteligible, y no
juzga entonación ni ritmo. La regla «lo valida una persona» sigue en pie.

Por escena: transcribe build/audio/<id>.wav y compara con la narración HABLADA (tras el léxico de
references/pronunciacion*.yaml, igual que tts.py; cifras a letra en ambos lados). Escribe
build/audio/escucha.json: WER global y por escena, palabras mal oídas (candidatas a pronunciacion.yaml),
faltan/sobran y pausas largas. Código 1 si el WER global supera --max-wer.

Requiere `mlx-whisper` (solo Apple Silicon) y bajar el modelo la primera vez (~1,6 GB). Se llama con
`release.py escuchar --work W --format 9x16`.
"""
from __future__ import annotations

import difflib
import json
import re
import sys
import unicodedata
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from common import SUFFIX, write_json  # noqa: E402
from frases import heard_tokens  # noqa: E402
from tts import load_lexicon, to_spoken  # noqa: E402

DEFAULT_MODEL = 'mlx-community/whisper-large-v3-turbo'
TOKEN = re.compile(r'[a-zñü0-9]+')


def _num_es(n: int) -> str:
    try:
        from num2words import num2words
    except ImportError:  # sin num2words las cifras quedan como dígitos y cuentan como fallo
        return str(n)
    return num2words(n, lang='es')


def tokens(text: str) -> list[str]:
    """Palabras normalizadas (minúsculas, sin tildes); las cifras pasan a letra en ambos lados."""
    text = re.sub(r'(\d+)', lambda m: f' {_num_es(int(m.group(1)))} ', text)
    text = unicodedata.normalize('NFD', text.lower())
    text = ''.join(c for c in text if unicodedata.category(c) != 'Mn')
    return TOKEN.findall(text)


def written_forms(lexicon: dict) -> dict[str, str]:
    """Spoken form (normalised, joined) → written form (joined). Whisper writes names as spelled
    («S&P», «MyBrainStock»), not as the lexicon says them («ese i pe», «mai brein stoc»): that is not a
    voice error, so such a span is not counted as one."""
    return {''.join(tokens(str(v))): ''.join(tokens(str(k))) for k, v in lexicon.items() if v}


def wer(ref: list[str], hyp: list[str], written: dict[str, str] | None = None) -> tuple[int, list[dict]]:
    sm = difflib.SequenceMatcher(a=ref, b=hyp, autojunk=False)
    issues, errors = [], 0
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == 'equal':
            continue
        esperada, oida = ' '.join(ref[i1:i2]), ' '.join(hyp[j1:j2])
        if op == 'replace' and written and written.get(''.join(ref[i1:i2])) == ''.join(hyp[j1:j2]):
            issues.append({'tipo': 'forma escrita (no cuenta)', 'esperada': esperada, 'oída': oida, 'pos': i1})
            continue
        errors += max(i2 - i1, j2 - j1)
        issues.append({'tipo': {'replace': 'mal oída', 'delete': 'falta', 'insert': 'sobra'}[op],
                       'esperada': esperada, 'oída': oida, 'pos': i1})
    return errors, issues


def run(work: Path, build: Path, board: dict, cfg: dict, model: str = DEFAULT_MODEL,
        max_wer: float = 0.05, only: list[str] | None = None) -> int:
    """
    Transcribe every scene's audio and compare with its spoken narration; write build/audio/escucha.json.

    :param work: Path, release work directory (unused beyond the storyboard, kept for symmetry)
    :param build: Path, build directory (holds audio/<id>.wav)
    :param board: dict, storyboard (scenes)
    :param cfg: dict, config (`lexicon` key picks the pronunciation dictionary)
    :param model: str, mlx-whisper repo id
    :param max_wer: float, global word error rate allowed
    :param only: list[str] | None, scene ids to check (default all)
    :return: int, 0 ok, 1 WER above limit, 2 missing dependency or audio
    """
    try:
        import mlx_whisper  # noqa: E402  (tarda en importar: solo si hace falta)
    except ImportError:
        print('ERROR falta mlx-whisper: `~/.cache/release-video/venv/bin/pip install mlx-whisper` (solo Apple Silicon)')
        return 2

    audio_dir = build / 'audio'
    lexicon = load_lexicon(cfg.get('lexicon', 'pronunciacion.yaml'))
    written = written_forms(lexicon)
    scenes = [s for s in board['scenes'] if (s.get('narration') or '').strip() and (not only or s['id'] in only)]
    missing = [s['id'] for s in scenes if not (audio_dir / f"{s['id']}.wav").exists()]
    if missing:
        print(f'ERROR sin audio para {missing}: genera la voz con `release.py tts` antes')
        return 2

    per, total_err, total_ref = [], 0, 0
    for sc in scenes:
        sid = sc['id']
        expected = to_spoken(sc['narration'], lexicon)[0]
        ref = tokens(expected)
        res = mlx_whisper.transcribe(str(audio_dir / f'{sid}.wav'), path_or_hf_repo=model, language='es',
                                     word_timestamps=True, condition_on_previous_text=False, temperature=0.0)
        heard = [(w['word'].strip(), w['start'], w['end']) for seg in res['segments'] for w in seg.get('words', [])]
        # Whisper writes «20%» and «MyBrainstock»: read them back as they are said before comparing.
        hyp = heard_tokens(' '.join(w for w, _, _ in heard), lexicon)
        err, issues = wer(ref, hyp, written)
        pauses = [{'tras': p[0], 'segundos': round(q[1] - p[2], 2)}
                  for p, q in zip(heard, heard[1:]) if q[1] - p[2] > 1.0]
        total_err, total_ref = total_err + err, total_ref + len(ref)
        rate = err / max(len(ref), 1)
        per.append({'id': sid, 'wer': round(rate, 4), 'palabras': len(ref), 'oido': res['text'].strip(),
                    'esperado': expected, 'problemas': issues, 'pausas_largas': pauses})
        print(f'  {sid}: WER {rate:.1%} ({len(issues)} diferencias, {len(ref)} palabras)')
        for it in issues[:6]:
            print(f"    {it['tipo']}: esperada «{it['esperada']}» / oída «{it['oída']}»")

    rate = total_err / max(total_ref, 1)
    ok = rate <= max_wer
    write_json(build / 'audio' / 'escucha.json', {
        'ok': ok, 'wer': round(rate, 4), 'max_wer': max_wer, 'modelo': model, 'escenas': per,
        'nota': 'Filtro previo con Whisper; la voz la valida una persona.'})
    print(f'{work.name}{SUFFIX}: WER global {rate:.1%} sobre {total_ref} palabras')
    print('OK' if ok else f'FALLA: WER > {max_wer:.0%}. Revisa pronunciacion*.yaml o el texto de la escena.')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit('Usa: release.py escuchar --work <dir> --format 9x16')
