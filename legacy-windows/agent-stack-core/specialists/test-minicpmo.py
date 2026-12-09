import base64
import io
from pathlib import Path
import time
import sys
import httpx
import soundfile as sf

workspace=Path('F:/AI/AgentStack/workspaces/handoff-e2e-20260901')
headers={'Authorization':'Bearer EXAMPLE_LOCAL_KEY'}
started=time.monotonic()
with httpx.Client(trust_env=False,timeout=360,headers=headers) as client:
    if '--verify' in sys.argv:
        response=client.post('http://127.0.0.1:18000/v1/toolbox/run',json={
            'model':'whisper','language':'English',
            'audio_base64':base64.b64encode((workspace/'minicpm-o-smoke.wav').read_bytes()).decode()})
        response.raise_for_status();text=response.json()['result']['text'].lower()
        assert 'red' in text and 'blue' in text and any(n in text for n in ['42','forty-two','forty two']),text
        print('MiniCPM-o independent Whisper speech verification PASS:',text)
        sys.exit(0)
    response=client.post('http://127.0.0.1:18000/v1/toolbox/run',json={
        'model':'minicpm-o',
        'image_base64':base64.b64encode((Path(__file__).parent/'fixtures/vision-shapes.png').read_bytes()).decode(),
        'audio_base64':base64.b64encode((workspace/'asr-italian.wav').read_bytes()).decode(),
        'question':'In one short sentence, say the color on the left and on the right in the image, and the number spoken in the audio.'})
    response.raise_for_status()
    result=response.json()['result']
    print('MiniCPM-o response:',result['text'],flush=True)
    wave=base64.b64decode(result['audio_base64']);audio,rate=sf.read(io.BytesIO(wave))
    assert len(audio)>rate*.2 and rate>8000
    (workspace/'minicpm-o-smoke.wav').write_bytes(wave)
    text=result['text'].lower()
    assert 'red' in text and 'blue' in text and any(n in text for n in ['42','forty-two','forty two','quarantadue']),text
    health=client.get('http://127.0.0.1:18000/health').json()
    assert not health['queueActive'] and health['queueWaiting']==0
    print('MiniCPM-o combined image/audio + speech smoke PASS; audio seconds:',len(audio)/rate,
        'elapsed seconds:',round(time.monotonic()-started,1))
