#!/usr/bin/env python3
"""Cliente mínimo de Ollama (modelos locales, gratis). Sin dependencias: solo la librería estándar.

Uso como módulo:
    from local_llm import chat, ensure_server
    out = chat("qwen3:8b", "Resume...", schema={...})        # dict validado con el esquema
    out = chat("qwen3-vl:8b", "¿Se lee el título?", images=["escena.png"], schema={...})

Reglas:
- Si Ollama no está levantado o el modelo no está bajado, FALLA con un mensaje claro. No hay vuelta
  atrás silenciosa a otro modelo: lo que decide un modelo local debe ser reproducible.
- Con `schema` la salida es JSON; si no valida contra el esquema se reintenta una vez.
- Un modelo cada vez y se descarga a los 2 min (OLLAMA_KEEP_ALIVE): no dejar modelos cargados
  mientras Chrome renderiza (24 GB de memoria unificada).

Uso en terminal (prueba rápida):  python3 scripts/local_llm.py qwen3:8b "Di hola en una palabra"
"""
import base64
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

import jsonschema

HOST = os.environ.get("OLLAMA_HOST_URL", "http://localhost:11434")


class LocalLLMError(RuntimeError):
    pass


def _post(path: str, body: dict, timeout: int = 600) -> dict:
    req = urllib.request.Request(HOST + path, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:300]
        if e.code == 404:
            raise LocalLLMError(f"modelo no encontrado: bájalo con `ollama pull {body.get('model')}` ({detail})") from e
        raise LocalLLMError(f"Ollama devolvió {e.code}: {detail}") from e
    except urllib.error.URLError as e:
        raise LocalLLMError(f"Ollama no responde en {HOST}. Arráncalo con `brew services start ollama` "
                            f"o `ollama serve`. ({e.reason})") from e


def ensure_server() -> str:
    try:
        with urllib.request.urlopen(HOST + "/api/version", timeout=3) as r:
            return json.loads(r.read())["version"]
    except Exception as e:  # noqa: BLE001
        raise LocalLLMError(f"Ollama no responde en {HOST}. Arráncalo con `ollama serve`.") from e


def chat(model: str, prompt: str, *, system: str | None = None, images: list | None = None,
         schema: dict | None = None, temperature: float = 0.0, max_tokens: int = 1200) -> dict | str:
    """Una pregunta, una respuesta. Con `schema` devuelve un dict validado; si no, un str."""
    msgs = []
    if system:
        msgs.append({"role": "system", "content": system})
    user = {"role": "user", "content": prompt}
    if images:
        user["images"] = [base64.b64encode(Path(p).read_bytes()).decode() for p in images]
    msgs.append(user)
    body = {"model": model, "messages": msgs, "stream": False, "think": False,
            "options": {"temperature": temperature, "num_predict": max_tokens, "num_ctx": 8192}}
    if schema:
        body["format"] = schema
    last = ""
    for attempt in range(2):
        text = _post("/api/chat", body)["message"]["content"].strip()
        if not schema:
            return text
        try:
            data = json.loads(text)
            jsonschema.validate(data, schema)
            return data
        except (json.JSONDecodeError, jsonschema.ValidationError) as e:
            last = f"{e}"[:200]
            body["messages"] = msgs + [{"role": "assistant", "content": text},
                                       {"role": "user", "content": "Tu respuesta no es JSON válido con el esquema. Responde solo el JSON."}]
    raise LocalLLMError(f"{model} no devolvió JSON válido tras reintentar: {last}")


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(2)
    try:
        print(chat(sys.argv[1], " ".join(sys.argv[2:])))
    except LocalLLMError as e:
        print(f"ERROR {e}")
        sys.exit(1)
