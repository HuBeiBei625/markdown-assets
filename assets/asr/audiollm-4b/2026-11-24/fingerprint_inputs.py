"""Read-only comparison of selected payloads. Arguments: main, adapter and synth data directories."""
import hashlib, json, struct, sys
from pathlib import Path

def digest(b):
    return hashlib.sha256(b).hexdigest()

def fingerprints(directory, prefixes):
    records={}
    for p in sorted(directory.glob('*.safetensors')):
        with p.open('rb') as f:
            n=struct.unpack('<Q',f.read(8))[0]
            header=json.loads(f.read(n))
            keys=sorted(k for k in header if k!='__metadata__')
            for prefix in prefixes:
                k=next((k for k in keys if prefix in k),None)
                if k is None or k in records:
                    continue
                v=header[k]
                a,b=v['data_offsets']
                f.seek(8+n+a)
                records[k]=dict(dtype=v['dtype'],shape=v['shape'],first_65536_bytes_sha256=digest(f.read(min(b-a,65536))))
    return records

main,adapter,data=map(Path,sys.argv[1:])
out={'main':fingerprints(main,['audio_encoder.conv1.weight','audio_proj.conv.weight','embed_tokens.weight','lm_head.weight','layers.0.self_attn.q_proj.weight']),'adapter':fingerprints(adapter,['embed_tokens.weight','layers.0.mlp.gate_proj.lora_A.weight']),'wav':{}}
for n in ('audio/synth/000000.wav','audio/synth/000001.wav','audio/synth/001000.wav','audio/synth_noise/000000.wav'):
    out['wav'][n]=digest((data/n).read_bytes())
print(json.dumps(out,indent=2,sort_keys=True))
