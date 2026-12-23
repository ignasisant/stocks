"""
Castilian accent check from the phonemes actually spoken. Needs the voice environment (torch + transformers)
and the model facebook/wav2vec2-xlsr-53-espeak-cv-ft in the Hugging Face cache (1.2 GB, Apache-2.0).

The model writes what it hears as IPA with no knowledge of the text. Spain's Spanish has /θ/ for «z» and
«c» before e/i; a Latin American voice says /s/ there (seseo), which Whisper never flags because both
spellings read the same. Counting the /θ/ that was spoken against the ones the text asks for catches it.

Usage: python fonemas.py <wav> "<text>"   |   python fonemas.py --selftest
"""

import re
import sys
import unicodedata
from pathlib import Path

MODEL = 'facebook/wav2vec2-xlsr-53-espeak-cv-ft'
_CACHE: dict = {}


def expected_theta(text: str) -> int:
    """
    :param text: str, spoken text
    :return: int, how many /θ/ Castilian Spanish has in it: «z», and «c» before e or i
    """
    t = unicodedata.normalize('NFC', text.lower())
    return len(re.findall(r'z|c(?=[eiéí])', t))


def read(wav: Path) -> str:
    """
    :param wav: Path, speech at any sample rate
    :return: str, IPA phonemes heard, space separated
    """
    import scipy.signal as ss
    import soundfile as sf
    import torch
    from transformers import Wav2Vec2ForCTC, Wav2Vec2Processor

    w, sr = sf.read(str(wav))
    w = w.mean(1) if w.ndim > 1 else w
    if sr != 16000:
        w = ss.resample_poly(w, 16000, sr)
    if 'model' not in _CACHE:
        _CACHE['model'] = (Wav2Vec2Processor.from_pretrained(MODEL), Wav2Vec2ForCTC.from_pretrained(MODEL).eval())
    proc, model = _CACHE['model']
    with torch.no_grad():
        ids = model(proc(w, sampling_rate=16000, return_tensors='pt').input_values).logits.argmax(-1)
    return proc.batch_decode(ids)[0]


def accent(wav: Path, text: str) -> dict:
    """
    :param wav: Path, the take
    :param text: str, what it should say
    :return: dict, phonemes, expected and heard /θ/, and the share heard (None when the text has none)
    """
    ph = read(wav)
    heard, want = ph.split().count('θ'), expected_theta(text)
    return {'fonemas': ph, 'theta_esperadas': want, 'theta_oidas': heard, 'theta': round(heard / want, 2) if want else None}


def _selftest() -> None:
    assert expected_theta('Tres veces cinco, zapato y cerca.') == 4, expected_theta('Tres veces cinco, zapato y cerca.')
    assert expected_theta('Casa, sol, cuatro.') == 0
    print('fonemas selftest OK')


if __name__ == '__main__':
    if sys.argv[1:] == ['--selftest']:
        _selftest()
    else:
        print(accent(Path(sys.argv[1]), sys.argv[2]))
