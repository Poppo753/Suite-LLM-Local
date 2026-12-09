"""Gateway-owned offline MiniCPM-o adapter. No GUI, downloads or caller paths.

The official Comni native server is a child in a kill-on-close Windows Job.
Its loopback-only private API uses a fresh secret per process. Only bounded
inline image/audio inputs and fixed output paths reach its path-based API.
"""
import atexit
import base64
import io
import json
import math
import secrets
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import numpy as np
import soundfile as sf
from PIL import Image
from scipy.signal import resample_poly
from task_http import serve_model
from asr_server import decode_audio

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'security'))
from windows_job import contain_current_process

ROOT=Path('F:/AI/AgentStack/state/minicpm-o')
BINARY=Path('F:/AI/Toolbox/Apps/Comni/_internal/resources/build/bin/Release/llama-server.exe')
REFERENCE=Path('F:/AI/Toolbox/Apps/Comni/_internal/resources/apps/assets/ref_audio/ref_minicpm_signature.wav')
PORT=18002
PROMPTS={'voice_clone_prompt':'<|im_start|>system\nClone the voice in the provided audio prompt.\n<|audio_start|>',
 'assistant_prompt':'<|audio_end|>You are a helpful assistant. Answer the user accurately and briefly in English.<|im_end|>\n<|im_start|>user\n'}

class Runtime:
    def __init__(self,model_dir):
        contain_current_process()
        # Refuse an occupied port; never kill an unrelated service.
        with socket.socket() as probe:
            probe.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
            probe.bind(('127.0.0.1',PORT))
        self.work=ROOT/(time.strftime('%Y%m%d-%H%M%S')+'-'+secrets.token_hex(4))
        self.work.mkdir(parents=True,exist_ok=False)
        self.output=self.work/'output';self.output.mkdir()
        self.client=httpx.Client(base_url=f'http://127.0.0.1:{PORT}',trust_env=False,timeout=240,
            headers={'Authorization':'Bearer '+secrets.token_urlsafe(32)})
        key=self.client.headers['Authorization'][7:]
        logfile=open(self.work/'native.log','wb')
        self.process=subprocess.Popen([str(BINARY),'--host','127.0.0.1','--port',str(PORT),
            '--model',str(Path(model_dir)/'MiniCPM-o-4_5-Q4_K_M.gguf'),
            '--ctx-size','4096','--n-gpu-layers','99','--parallel','1','--threads','6',
            '--repeat-penalty','1.05','--temp','0.3','--n-predict','256','--api-key',key],
            cwd=self.work,stdin=subprocess.DEVNULL,stdout=logfile,stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW)
        logfile.close()
        atexit.register(self.close)
        deadline=time.monotonic()+240
        while time.monotonic()<deadline:
            if self.process.poll() is not None:raise RuntimeError('Comni exited; inspect native.log')
            try:
                if self.client.get('/health',timeout=2).status_code==200:break
            except httpx.HTTPError:pass
            time.sleep(.5)
        else:raise RuntimeError('Comni readiness timeout')
        # Verify installed binary protects the dangerous path-based API.
        with httpx.Client(trust_env=False) as probe:
            if probe.post(f'http://127.0.0.1:{PORT}/v1/stream/prefill',json={}).status_code!=401:
                raise RuntimeError('Comni private API authentication check failed')
        self.post('/v1/stream/omni_init',{'media_type':2,'use_tts':True,'duplex_mode':False,
            'model_dir':model_dir,'tts_bin_dir':str(Path(model_dir)/'tts'),
            'tts_gpu_layers':99,'token2wav_device':'gpu:0','output_dir':str(self.output),
            'n_predict':256,'voice_audio':str(REFERENCE),**PROMPTS})
        print('Comni child ready; auth checked; Windows Job active',flush=True)
    def close(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:self.process.kill()
        self.client.close()
    def post(self,path,body):
        response=self.client.post(path,json=body)
        if response.status_code!=200:raise RuntimeError(f'Comni {path}: HTTP {response.status_code}: {response.text[:500]}')
        return response
    def run(self,body):
        if set(body)-{'model','question','image_base64','audio_base64'}:raise ValueError('Unknown fields')
        question=body.get('question')
        if not isinstance(question,str) or not 1<=len(question.strip())<=2000:raise ValueError('Question required:1-2000 characters')
        # Validate before mutating the native session.
        image_path=audio_path=''
        if body.get('image_base64'):
            encoded=body['image_base64']
            if not isinstance(encoded,str) or len(encoded)>8_000_000:raise ValueError('Image too large')
            with Image.open(io.BytesIO(base64.b64decode(encoded,validate=True))) as image:
                if image.width*image.height>8_000_000:raise ValueError('Image exceeds8MP')
                image=image.convert('RGB');image.thumbnail((1024,1024))
                image_path=str(self.work/'input.jpg');image.save(image_path,quality=90)
        if body.get('audio_base64'):
            audio,sr=decode_audio(body['audio_base64'])
            if len(audio)/sr>30:raise ValueError('MiniCPM-o audio limit:30 seconds')
            if sr!=16000:
                divisor=math.gcd(sr,16000);audio=resample_poly(audio,16000//divisor,sr//divisor)
            audio_path=str(self.work/'input.wav');sf.write(audio_path,audio,16000,subtype='PCM_16')
        before={p: p.stat().st_mtime_ns for p in self.output.rglob('*') if p.is_file()}
        self.post('/v1/stream/update_session_config',{'media_type':2,'duplex_mode':False,
            'voice_audio':str(REFERENCE),**PROMPTS})
        cnt=0
        # Match the official chat_prefill ordering and one input per prefill.
        for audio,image,text in [(audio_path,'',''),('',image_path,''),('','',question)]:
            if audio or image or text:
                self.post('/v1/stream/prefill',{'audio_path_prefix':audio,'img_path_prefix':image,
                    'text':text,'cnt':cnt,'max_slice_nums':1});cnt+=1
        response=self.post('/v1/stream/decode',{'stream':True,'round_idx':0,
            'length_penalty':1.0,'debug_dir':str(self.work)})
        pieces=[]
        for line in response.text.splitlines():
            if line.startswith('data: ') and line[6:]!='[DONE]':
                event=json.loads(line[6:]);pieces.append(event.get('content',''))
        answer=''.join(pieces)
        if not answer.strip():raise RuntimeError('MiniCPM-o returned no text')
        deadline=time.monotonic()+120
        while time.monotonic()<deadline:
            flags=[p for p in self.output.rglob('generation_done.flag') if p.stat().st_mtime_ns!=before.get(p)]
            if flags:break
            if self.process.poll() is not None:raise RuntimeError('Comni exited during speech generation')
            time.sleep(.2)
        else:raise RuntimeError('MiniCPM-o speech generation timeout')
        folder=max(flags,key=lambda p:p.stat().st_mtime_ns).parent
        wavs=sorted(folder.glob('wav_*.wav'),key=lambda p:int(p.stem.split('_')[-1]))
        audio_chunks=[];sample_rate=None
        for path in wavs:
            if path.stat().st_mtime_ns==before.get(path):continue
            wave,rate=sf.read(path,dtype='float32',always_2d=True)
            if rate!=sample_rate and sample_rate is not None:raise RuntimeError('Inconsistent speech sample rates')
            sample_rate=rate;audio_chunks.append(wave)
        if not audio_chunks:raise RuntimeError('MiniCPM-o produced no speech')
        wave=np.concatenate(audio_chunks)
        if len(wave)/sample_rate>120:raise RuntimeError('Speech exceeds output limit')
        output=io.BytesIO();sf.write(output,wave,sample_rate,format='WAV',subtype='PCM_16')
        return {'text':answer,'audio_base64':base64.b64encode(output.getvalue()).decode(),
            'sample_rate':sample_rate,'duration_seconds':len(wave)/sample_rate,'synthetic_audio':True,
            'mode':'offline-turn','audio_input':bool(audio_path),'image_input':bool(image_path)}

if __name__=='__main__':
    serve_model(lambda path,alias:Runtime(path),lambda runtime,alias,body:runtime.run(body))
