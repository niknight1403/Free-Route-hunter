"""Explicit setup only; download public, pinned voices and verify ONNX digests."""
import argparse
import hashlib
from pathlib import Path
from urllib.request import urlopen
VOICES={
 'de_DE-thorsten-medium':('de/de_DE/thorsten/medium','7e64762d8e5118bb578f2eea6207e1a35a8e0c30595010b666f983fc87bb7819'),
 'en_US-lessac-medium':('en/en_US/lessac/medium','5efe09e69902187827af646e1a6e9d269dee769f9877d17b16b1b46eeaaf019f'),
}
def install(root):
    root.mkdir(parents=True,exist_ok=True)
    for name,(folder,digest) in VOICES.items():
        for suffix,limit in (('.onnx',80_000_000),('.onnx.json',100_000),('MODEL_CARD',100_000)):
            filename='MODEL_CARD' if suffix=='MODEL_CARD' else name+suffix
            dest=root/(name+'.MODEL_CARD' if suffix=='MODEL_CARD' else filename)
            url='https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/'+folder+'/'+filename
            with urlopen(url,timeout=60) as response:
                data=response.read(limit+1)
            if not data or len(data)>limit: raise ValueError('invalid voice file')
            if suffix=='.onnx' and hashlib.sha256(data).hexdigest()!=digest:
                raise ValueError('voice digest mismatch')
            temp=dest.with_suffix(dest.suffix+'.tmp')
            temp.write_bytes(data)
            temp.replace(dest)
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--dir',required=True,type=Path)
    install(p.parse_args().dir)
