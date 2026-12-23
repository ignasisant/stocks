"""
Speaker similarity of scene wavs against the narrator's reference recording. Runs in its own environment
(`~/.cache/release-video/sim-venv`, Resemblyzer) so the voice environment stays as it is.

Usage: sim-venv/bin/python parecido.py <reference> <wav> [<wav> ...]   → one JSON object {wav: cosine}
Measured 2026-12-15..20: approved scenes 0.89-0.97 against vcB; Spain's edge voice 0.75, a Mexican one 0.56.
"""

import json
import sys


def main() -> None:
    from resemblyzer import VoiceEncoder, preprocess_wav

    enc = VoiceEncoder()
    ref = enc.embed_utterance(preprocess_wav(sys.argv[1]))
    print(json.dumps({w: round(float(ref @ enc.embed_utterance(preprocess_wav(w))), 3) for w in sys.argv[2:]}))


if __name__ == '__main__':
    main()
