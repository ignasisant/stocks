"""Revisión visual local de cada escena con un VLM de Ollama (gratis, sin tokens de Claude).

Filtro, no veredicto. Por cada escena del vídeo ya montado (build/video<SUFFIX>.mp4) saca un fotograma a
mitad de la escena y pregunta al modelo, con el título/subtítulo de la tarjeta y la narración esperados,
si el fotograma es legible, si algo tapa texto, si está vacío o si no corresponde al guion. Escribe
build/qa<SUFFIX>/revision_local.json: {modelo, segundos, escenas[], marcadas[]}.

Se marca una escena si el modelo ve un problema O si el título leído no contiene las palabras del título
esperado. Periodo de prueba: solo se adopta si no deja pasar fallos que sí ve Claude (0 falsos negativos).

Requiere Ollama con el modelo bajado (`ollama pull qwen3-vl:8b-instruct`). Un modelo cada vez; la variante
-instruct porque qwen3-vl:8b razona en «thinking», tarda ~33 s por fotograma y a veces responde vacío.
Se llama con `release.py revisar --work W --format 9x16`.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from common import SUFFIX, CACHE, ffmpeg, read_json, write_json  # noqa: E402
from local_llm import LocalLLMError, chat, ensure_server  # noqa: E402

DEFAULT_MODEL = 'qwen3-vl:8b-instruct'

SCHEMA = {
    'type': 'object',
    'additionalProperties': False,
    'required': ['titulo_leido', 'texto_legible', 'solape', 'fotograma_vacio', 'coincide_con_guion', 'problema'],
    'properties': {
        'titulo_leido': {'type': 'string'},
        'texto_legible': {'type': 'boolean'},
        'solape': {'type': 'boolean'},
        'fotograma_vacio': {'type': 'boolean'},
        'coincide_con_guion': {'type': 'boolean'},
        'problema': {'type': 'string'},
    },
}

PROMPT = """Fotograma de un vídeo vertical (9:16) para móvil de la app MyBrainStock. Revísalo con ojo crítico.
Título esperado: «{titulo}». Subtítulo esperado: «{sub}». Narración de la escena: «{narracion}».
Responde en JSON:
- titulo_leido: el texto grande del título tal como lo lees (vacío si no hay).
- texto_legible: true si el título y el subtítulo se leen enteros, sin cortarse ni salirse de la pantalla.
- solape: true si algún elemento tapa texto o dos textos se pisan.
- fotograma_vacio: true si no hay contenido reconocible (solo fondo).
- coincide_con_guion: true si lo que se ve corresponde a lo que cuenta la narración.
- problema: una frase si hay algo mal; cadena vacía si todo está bien."""


def norm(s: str) -> set[str]:
    s = unicodedata.normalize('NFD', s.lower())
    s = ''.join(c for c in s if unicodedata.category(c) != 'Mn')
    return {w for w in re.findall(r'[a-zñ0-9]+', s) if len(w) > 2}


def first_sentence(text: str, limit: int = 160) -> str:
    s = re.split(r'(?<=[.!?…])\s', text.strip(), maxsplit=1)[0]
    return s[:limit]


def expected(scene: dict) -> tuple[str, str, str]:
    """Título, subtítulo y narración que la escena debería mostrar (la tarjeta manda; si no, la narración)."""
    card = scene.get('card') if isinstance(scene.get('card'), dict) else {}
    titulo = re.sub(r'[*]', '', str(card.get('title') or ''))
    sub = str(card.get('subtitle') or '')
    return titulo, sub, first_sentence(scene.get('narration') or '')


def frame_at(video: Path, t: float, out: Path) -> Path:
    """Un fotograma en t segundos, a 720 px de ancho (suficiente para leer el título y ahorrar tokens)."""
    out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([ffmpeg(), '-v', 'error', '-y', '-ss', f'{t:.2f}', '-i', str(video), '-frames:v', '1',
                    '-vf', 'scale=720:-2', str(out)], check=True)
    return out


def run(work: Path, build: Path, board: dict, model: str = DEFAULT_MODEL,
        only: list[str] | None = None) -> int:
    """
    Review every scene's mid-frame with the local VLM; write build/qa<SUFFIX>/revision_local.json.

    :param work: Path, release work directory
    :param build: Path, build directory (holds layout and the mounted video)
    :param board: dict, storyboard (scenes)
    :param model: str, Ollama model tag
    :param only: list[str] | None, scene ids to review (default all)
    :return: int, 0 ok, 2 Ollama or input error
    """
    video = build / f'video{SUFFIX}.mp4'
    layout_path = build / f'layout{SUFFIX}.json'
    if not video.exists() or not layout_path.exists():
        print(f'ERROR falta {video.name} o {layout_path.name}: ejecuta `release.py build` antes')
        return 2
    try:
        ensure_server()
    except LocalLLMError as e:
        print(f'ERROR {e}')
        return 2

    layout = {p['id']: p for p in read_json(layout_path)}
    qa_dir = build / f'qa{SUFFIX}'
    frames_dir = qa_dir / 'revision'
    out, marcadas, t0 = [], [], time.time()
    for sc in board['scenes']:
        sid = sc['id']
        if (only and sid not in only) or sid not in layout:
            continue
        titulo, sub, narr = expected(sc)
        p = layout[sid]
        frame = frame_at(video, p['start'] + p['duration'] * 0.6, frames_dir / f'{sid}.png')
        try:
            r = chat(model, PROMPT.format(titulo=titulo or '(ninguno)', sub=sub or '(ninguno)', narracion=narr),
                     images=[frame], schema=SCHEMA, max_tokens=800)
        except LocalLLMError as e:
            print(f'ERROR {e}')
            return 2
        falta = norm(titulo) - norm(r['titulo_leido'])
        mala = (not r['texto_legible']) or r['solape'] or r['fotograma_vacio'] or (not r['coincide_con_guion']) \
            or bool(r['problema']) or (bool(titulo) and len(falta) > len(norm(titulo)) / 2)
        if mala:
            marcadas.append(sid)
        out.append({'id': sid, 'frame': str(frame.relative_to(build)), **r,
                    'palabras_titulo_no_leidas': sorted(falta)})
        print(f"  {sid}: {'MARCADA' if mala else 'ok'} {r['problema'][:90]}")

    seg = time.time() - t0
    write_json(qa_dir / 'revision_local.json', {
        'modelo': model, 'segundos': round(seg), 'escenas': out, 'marcadas': marcadas,
        'nota': 'Filtro previo; periodo de prueba hasta 3 vídeos sin falsos negativos frente a Claude.'})
    print(f'{len(out)} escenas en {seg:.0f}s; marcadas: {marcadas or "ninguna"}')
    return 0


if __name__ == '__main__':
    sys.exit('Usa: release.py revisar --work <dir> --format 9x16 (CACHE: ' + str(CACHE) + ')')
