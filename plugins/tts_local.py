"""Bounded offline speech synthesis using a fixed eSpeak NG executable."""
import base64
import shutil
import subprocess
import tempfile
import threading
import wave
from pathlib import Path

VOICES = frozenset({'de', 'en', 'fr', 'es', 'it'})
MAX_WAV = 2_000_000
_SLOT = threading.BoundedSemaphore(1)

def available():
    return shutil.which('espeak-ng') is not None

def synthesize(text, language='de', rate=175):
    if (not isinstance(text, str) or not text.strip() or len(text) > 240
            or any(ord(c) < 32 and c not in '\n\t' for c in text)
            or not isinstance(language, str) or language not in VOICES
            or type(rate) is not int or not 160 <= rate <= 220):
        raise ValueError('invalid_tts_arguments')
    binary = shutil.which('espeak-ng')
    if not binary:
        raise ValueError('tts_engine_unavailable')
    if not _SLOT.acquire(blocking=False):
        raise ValueError('tts_busy')
    try:
        with tempfile.TemporaryDirectory(prefix='frh-tts-') as tmp:
            path = Path(tmp) / 'speech.wav'
            try:
                subprocess.run([binary, '-v', language, '-s', str(rate), '-w', str(path), '--stdin'],
                               input=text.encode('utf-8'), stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=15, check=True,
                               env={'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8'})
                if not 44 < path.stat().st_size <= MAX_WAV:
                    raise ValueError('invalid_tts_audio')
                with wave.open(str(path), 'rb') as audio:
                    if audio.getnframes() <= 0 or audio.getnchannels() != 1:
                        raise ValueError('invalid_tts_audio')
                    sample_rate = audio.getframerate()
                return {'mime_type':'audio/wav', 'sample_rate':sample_rate,
                        'audio_base64':base64.b64encode(path.read_bytes()).decode('ascii')}
            except (OSError, subprocess.SubprocessError, wave.Error) as exc:
                raise ValueError('tts_synthesis_failed') from None
    finally:
        _SLOT.release()
