"""Optional offline Piper voices: fixed local files; no runtime downloads."""
import base64
import os
import sys
import importlib.util
import subprocess
import tempfile
import threading
import wave
from pathlib import Path

VOICES={'de':'de_DE-thorsten-medium','en':'en_US-lessac-medium'}
_SLOT=threading.BoundedSemaphore(1)

def voice_path(language):
    root=os.environ.get('FRH_PIPER_VOICE_DIR')
    if not root or language not in VOICES or importlib.util.find_spec('piper_tts') is None:
        return None
    p=Path(root)/(VOICES[language]+'.onnx')
    return p if p.is_file() and Path(str(p)+'.json').is_file() else None

def available():
    return any(voice_path(lang) for lang in VOICES)

def synthesize(text,language='de'):
    if (not isinstance(text,str) or not text.strip() or len(text)>240
            or any(ord(c)<32 and c not in '\n\t' for c in text)
            or not isinstance(language,str) or language not in VOICES):
        raise ValueError('invalid_tts_arguments')
    model=voice_path(language)
    if not model: raise ValueError('neural_voice_unavailable')
    if not _SLOT.acquire(blocking=False): raise ValueError('tts_busy')
    try:
        with tempfile.TemporaryDirectory(prefix='frh-piper-') as tmp:
            src=Path(tmp)/'text.txt'
            out=Path(tmp)/'speech.wav'
            src.write_text(text,encoding='utf-8')
            try:
                subprocess.run([sys.executable,'-I',str(Path(__file__).with_name('piper_worker.py')),str(model),str(src),str(out)],
                               stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                               timeout=45,check=True,env={'PATH':os.environ.get('PATH','/usr/bin:/bin'),
                                   'LANG':'C.UTF-8','OMP_NUM_THREADS':'1','OPENBLAS_NUM_THREADS':'1','HOME':tmp})
                if not 44<out.stat().st_size<=1_400_000: raise ValueError('invalid_audio')
                with wave.open(str(out),'rb') as wav:
                    if wav.getnchannels()!=1 or wav.getnframes()<=0 or not any(wav.readframes(wav.getnframes())):
                        raise ValueError('invalid_audio')
                    rate=wav.getframerate()
                return {'mime_type':'audio/wav','sample_rate':rate,'engine':'piper','voice':VOICES[language],
                        'audio_base64':base64.b64encode(out.read_bytes()).decode('ascii')}
            except (OSError,subprocess.SubprocessError,wave.Error,EOFError):
                raise ValueError('neural_tts_failed') from None
    finally:
        _SLOT.release()
