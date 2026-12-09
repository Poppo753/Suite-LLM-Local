"""One Qwen3-TTS variant resident at a time; inline audio, no arbitrary paths."""
import base64
import io
import numpy as np
import soundfile as sf
from task_http import serve_model

KINDS={'qwen-tts-base','qwen-tts-customvoice','qwen-tts-voicedesign'}

def load(path,alias):
    if alias not in KINDS:raise ValueError('Unknown fixed TTS profile')
    import torch
    from qwen_tts import Qwen3TTSModel
    torch.set_num_threads(6)
    if not torch.cuda.is_available():raise RuntimeError('CUDA required; no silent CPU fallback')
    return Qwen3TTSModel.from_pretrained(path,device_map='cuda:0',dtype=torch.bfloat16,attn_implementation='sdpa')

def run(model,alias,body):
    if set(body)-{'model','text','language','speaker','instruct','reference_audio_base64','reference_text'}:
        raise ValueError('Unknown TTS fields')
    text=body.get('text');language=body.get('language','Italian');instruct=body.get('instruct','')
    if not isinstance(text,str) or not 1<=len(text)<=400:raise ValueError('Text limit:1-400 characters')
    if not isinstance(language,str) or len(language)>32:raise ValueError('Invalid language')
    if not isinstance(instruct,str) or len(instruct)>1000:raise ValueError('Instruction limit:1000 characters')
    kwargs=dict(text=text,language=language,max_new_tokens=512,non_streaming_mode=True)
    if alias=='qwen-tts-customvoice':
        speaker=body.get('speaker','Ryan')
        if not isinstance(speaker,str) or len(speaker)>40:raise ValueError('Invalid speaker')
        waves,sr=model.generate_custom_voice(**kwargs,speaker=speaker,instruct=instruct)
    elif alias=='qwen-tts-voicedesign':
        if not instruct:raise ValueError('VoiceDesign requires a voice description')
        waves,sr=model.generate_voice_design(**kwargs,instruct=instruct)
    else:
        encoded=body.get('reference_audio_base64');ref_text=body.get('reference_text')
        if not isinstance(encoded,str) or len(encoded)>4_000_000:raise ValueError('Base requires bounded reference audio')
        if not isinstance(ref_text,str) or not 1<=len(ref_text)<=4000:raise ValueError('Base requires reference transcript')
        raw=base64.b64decode(encoded,validate=True)
        with sf.SoundFile(io.BytesIO(raw)) as audio:
            if not 8000<=audio.samplerate<=48000 or not 1<=audio.channels<=2 or not 1<=len(audio)/audio.samplerate<=30:
                raise ValueError('Reference must be1-30s audio at8-48kHz')
            ref=audio.read(dtype='float32',always_2d=True).mean(axis=1)
            if not np.isfinite(ref).all():raise ValueError('Invalid reference samples')
            ref_sr=audio.samplerate
        waves,sr=model.generate_voice_clone(**kwargs,ref_audio=(ref,ref_sr),ref_text=ref_text)
    wave=np.asarray(waves[0],dtype='float32')
    if not np.isfinite(wave).all() or len(wave)==0:raise RuntimeError('Invalid generated audio')
    output=io.BytesIO();sf.write(output,wave,sr,format='WAV',subtype='PCM_16')
    return {'audio_base64':base64.b64encode(output.getvalue()).decode('ascii'),'sample_rate':sr,
            'duration_seconds':len(wave)/sr,'format':'wav','synthetic_audio':True,'generation_max_new_tokens':512}

if __name__=='__main__':serve_model(load,run)
