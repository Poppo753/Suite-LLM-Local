"""One resident ASR OR aligner OR Whisper model, owned by the Model Gateway.

Inputs are bounded audio bytes, never arbitrary paths/URLs or commands.
The gateway terminates this process tree to cancel an active GPU task.
"""
import argparse
import base64
import hmac
import io
import json
import os
from pathlib import Path
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

def decode_audio(encoded):
    import soundfile as sf
    import numpy as np
    if not isinstance(encoded, str) or len(encoded) > 12_000_000:
        raise ValueError('Audio base64 missing or too large (max9MB decoded)')
    raw = base64.b64decode(encoded, validate=True)
    with sf.SoundFile(io.BytesIO(raw)) as source:
        if not 8000 <= source.samplerate <= 192000 or not 1 <= source.channels <= 8:
            raise ValueError('Unsupported sample rate/channels')
        if len(source) / source.samplerate > 120:
            raise ValueError('Initial service limit: 120 seconds per request')
        data = source.read(dtype='float32', always_2d=True).mean(axis=1)
        if not len(data) or not np.isfinite(data).all():
            raise ValueError('Empty or invalid audio')
        return data, source.samplerate

def load_model(kind, path):
    import torch
    torch.set_num_threads(6)
    if not torch.cuda.is_available():
        raise RuntimeError('CUDA unavailable; no silent CPU fallback')
    if kind == 'qwen-asr':
        from qwen_asr import Qwen3ASRModel
        return Qwen3ASRModel.from_pretrained(path, dtype=torch.bfloat16, device_map='cuda:0',
            attn_implementation='sdpa', max_inference_batch_size=1, max_new_tokens=1024)
    if kind == 'qwen-aligner':
        from qwen_asr import Qwen3ForcedAligner
        return Qwen3ForcedAligner.from_pretrained(path, dtype=torch.bfloat16, device_map='cuda:0',
            attn_implementation='sdpa')
    if kind == 'whisper':
        # CTranslate2 needs the same official CUDA/cuDNN DLL directory as torch.
        library = str(Path(torch.__file__).parent / 'lib')
        os.environ['PATH'] = library + os.pathsep + os.environ.get('PATH', '')
        from faster_whisper import WhisperModel
        return WhisperModel(path, device='cuda', compute_type='int8_float16', num_workers=1,
                            cpu_threads=6, local_files_only=True)
    raise ValueError('Unknown fixed runtime kind')

def run_task(model, kind, body):
    allowed = {'model', 'audio_base64', 'language', 'text'}
    if set(body) - allowed:
        raise ValueError('Unknown task fields')
    audio, sr = decode_audio(body.get('audio_base64'))
    language = body.get('language')
    if language is not None and (not isinstance(language, str) or len(language) > 32):
        raise ValueError('Invalid language')
    if kind == 'qwen-asr':
        result = model.transcribe(audio=(audio, sr), language=language)[0]
        return {'text': result.text, 'language': result.language}
    if kind == 'qwen-aligner':
        text = body.get('text')
        if not isinstance(text, str) or not text or len(text) > 16000 or not language:
            raise ValueError('Aligner requires text and language')
        items = model.align(audio=(audio, sr), text=text, language=language)[0]
        return {'words': [{'text': x.text, 'start': float(x.start_time), 'end': float(x.end_time)} for x in items]}
    if sr != 16000:
        import librosa
        audio = librosa.resample(audio, orig_sr=sr, target_sr=16000)
    aliases = {'Italian': 'it', 'English': 'en', 'French':'fr', 'German':'de', 'Spanish':'es'}
    segments, info = model.transcribe(audio, language=aliases.get(language, language), beam_size=5,
                                      vad_filter=False, word_timestamps=True)
    segments = list(segments)
    return {'text': ''.join(s.text for s in segments).strip(), 'language': info.language,
            'segments': [{'text':s.text, 'start':s.start, 'end':s.end} for s in segments],
            'words': [{'text':w.word,'start':w.start,'end':w.end} for s in segments for w in (s.words or [])]}

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('-m', required=True); parser.add_argument('--alias', required=True)
    parser.add_argument('--host', choices=['127.0.0.1'], required=True)
    parser.add_argument('--port', type=int, required=True); parser.add_argument('--api-key', required=True)
    parser.add_argument('--kind', choices=['qwen-asr','qwen-aligner','whisper'], required=True)
    args=parser.parse_args()
    os.environ['HF_HUB_OFFLINE']='1'; os.environ['TRANSFORMERS_OFFLINE']='1'
    os.environ['HF_HUB_DISABLE_TELEMETRY']='1'
    model=load_model(args.kind, args.m)
    lock=threading.Lock()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args): pass
        def reply(self, status, value):
            data=json.dumps(value, ensure_ascii=False).encode('utf-8')
            self.send_response(status); self.send_header('Content-Type','application/json')
            self.send_header('Content-Length',str(len(data))); self.end_headers()
            try: self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError): pass
        def authorized(self):
            return hmac.compare_digest(self.headers.get('Authorization',''), 'Bearer '+args.api_key)
        def do_GET(self):
            if not self.authorized(): return self.reply(401, {'error':'Unauthorized'})
            if self.path=='/health': return self.reply(200, {'status':'ok','kind':args.kind})
            if self.path=='/v1/models': return self.reply(200, {'data':[{'id':args.alias}]})
            return self.reply(404, {'error':'Unknown endpoint'})
        def do_POST(self):
            if not self.authorized(): return self.reply(401, {'error':'Unauthorized'})
            if self.path!='/v1/toolbox/run': return self.reply(404, {'error':'Unknown endpoint'})
            try:
                size=int(self.headers.get('Content-Length','0'))
                if not 1 <= size <= 13_000_000: raise ValueError('Invalid request size')
                body=json.loads(self.rfile.read(size))
                if not isinstance(body,dict) or body.get('model')!=args.alias: raise ValueError('Invalid model')
                with lock: result=run_task(model,args.kind,body)
                return self.reply(200, {'model':args.alias,'result':result})
            except ValueError as error: return self.reply(400, {'error':str(error)})
            except Exception as error:
                print(type(error).__name__+': '+str(error), flush=True)
                return self.reply(500, {'error':type(error).__name__+': '+str(error)})
    print(f'Ready: {args.alias} on loopback; one resident model',flush=True)
    ThreadingHTTPServer((args.host,args.port),Handler).serve_forever()

if __name__=='__main__': main()
