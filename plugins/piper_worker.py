"""Private fixed-input Piper worker, invoked with an isolated Python interpreter."""
import sys
import wave
from pathlib import Path
from piper_tts import PiperVoice

def main():
    model, src, out = (Path(p) for p in sys.argv[1:])
    voice = PiperVoice.load(str(model),use_cuda=False)
    text = src.read_text(encoding='utf-8')
    with wave.open(str(out),'wb') as wav:
        voice.synthesize_wav(text,wav)

if __name__=='__main__':
    main()
