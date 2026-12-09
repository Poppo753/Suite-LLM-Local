"""Real synthesis then optional independent local ASR of generated speech."""
import base64
import io
import json
from pathlib import Path
import sys
import urllib.request
import numpy as np
import soundfile as sf

selected=sys.argv[1] if len(sys.argv)>1 else 'qwen-tts-customvoice'
assert selected in {'qwen-tts-customvoice','qwen-tts-voicedesign','qwen-tts-base'}
workspace=Path('F:/AI/AgentStack/workspaces/handoff-e2e-20260901')
output=workspace/(selected+'-smoke.wav')
body={'model':selected,'text':'Questa è una prova della voce locale.','language':'Italian'}
if selected=='qwen-tts-voicedesign':body['instruct']='An adult female speaker with a warm, clear and calm voice, natural Italian pronunciation.'
if selected=='qwen-tts-base':
    body['reference_audio_base64']=base64.b64encode((workspace/'asr-italian.wav').read_bytes()).decode('ascii')
    body['reference_text']='Noi facciamo un test audio. Il numero quarantadue.'
verify='--verify' in sys.argv
if verify:
    body={'model':'whisper','language':'Italian','audio_base64':base64.b64encode(output.read_bytes()).decode('ascii')}
req=urllib.request.Request('http://127.0.0.1:18000/v1/toolbox/run',data=json.dumps(body).encode(),
    headers={'Authorization':'Bearer EXAMPLE_LOCAL_KEY','Content-Type':'application/json'},method='POST')
with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req,timeout=360) as response:payload=json.load(response)
result=payload['result']
if verify:
    text=result['text'].lower()
    assert 'prova' in text and 'voce locale' in text,(selected,result)
    print(selected,'independent Whisper transcript PASS:',result['text'])
else:
    raw=base64.b64decode(result.pop('audio_base64'),validate=True)
    wave,sr=sf.read(io.BytesIO(raw))
    assert 1<len(wave)/sr<45 and np.isfinite(wave).all() and np.max(np.abs(wave))>.01,result
    output.write_bytes(raw)
    print(selected,'waveform smoke PASS:',json.dumps(result),'output:',output)
