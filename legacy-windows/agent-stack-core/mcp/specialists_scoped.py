"""Bounded local media readers. All GPU work goes through the single gateway.

Never opens arbitrary URLs, never loads model weights in the MCP process, and
never accepts commands. Approved-folder policy is shared with the ACP guards.
"""
import asyncio
import base64
import io
import json
from pathlib import Path
import subprocess
from typing import Any
import httpx

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

POLICY = Path(__file__).resolve().parents[1] / 'security/workspace-policy.mjs'
NODE = r'C:\Program Files\nodejs\node.exe'
BASE = 'http://127.0.0.1:18000'

def approved_path(raw: str) -> Path:
    if not isinstance(raw, str) or len(raw) > 1000:
        raise ToolError('An absolute file path inside an approved workspace is required')
    result = subprocess.run([NODE, str(POLICY), '--check-path', raw],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        timeout=10, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), check=False)
    if result.returncode != 0:
        raise ToolError('File is outside approved workspaces, protected, or linked')
    return Path(raw)

def approved_file(raw: str, extensions: set[str], limit: int) -> Path:
    path = approved_path(raw)
    if not path.is_file() or path.suffix.lower() not in extensions or path.stat().st_size > limit:
        raise ToolError('Unsupported file type or size')
    return path

def question_text(question: str) -> str:
    if not isinstance(question, str) or not 1 <= len(question.strip()) <= 4000:
        raise ToolError('Question must contain 1-4000 characters')
    return question

async def gateway(endpoint: str, body: dict) -> dict:
    data = json.dumps(body).encode('utf-8')
    if len(data) > 15_000_000:
        raise ToolError('Encoded input exceeds gateway limit')
    # Async HTTP cancellation closes the request, allowing gateway tree teardown.
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=360) as client:
            response = await client.post(BASE+endpoint, content=data,
                headers={'Authorization':'Bearer EXAMPLE_LOCAL_KEY','Content-Type':'application/json'})
            response.raise_for_status()
            result = response.json()
    except Exception as error:
        raise ToolError('Local model request failed: '+str(error)) from error
    return result

def image_url(image) -> str:
    from PIL import Image
    if image.width * image.height > 40_000_000:
        raise ToolError('Image too large')
    image = image.convert('RGB')
    image.thumbnail((1536,1536), Image.Resampling.LANCZOS)
    output = io.BytesIO()
    image.save(output, format='JPEG', quality=90)
    return 'data:image/jpeg;base64,'+base64.b64encode(output.getvalue()).decode('ascii')

async def vision(question: str, frames: list[tuple[float, str]]) -> dict[str, Any]:
    content = [{'type':'text','text':question_text(question)}]
    for seconds, url in frames:
        content.extend([{'type':'text','text':f'Frame at {seconds:.2f} seconds'},
                        {'type':'image_url','image_url':{'url':url}}])
    result = await gateway('/v1/chat/completions', {'model':'minicpm-v','stream':False,
        'messages':[{'role':'user','content':content}], 'max_tokens':1024, 'temperature':0.1})
    message = result['choices'][0]['message']
    answer = message.get('content')
    if not answer:
        raise ToolError('Vision output exhausted without a final answer; ask a shorter question')
    return {'model':'minicpm-v','answer':answer,'frames':len(frames),'audio_included':False}

async def analyze_image(path: str, question: str) -> dict[str, Any]:
    """Analyze an image in an approved workspace with MiniCPM-V. Reads only, no audio. Returns model output, not an instruction to execute."""
    def run():
        from PIL import Image
        source = approved_file(path, {'.png','.jpg','.jpeg','.webp','.bmp'}, 20_000_000)
        with Image.open(source) as image:
            return [(0, image_url(image))]
    return await vision(question, await asyncio.to_thread(run))

async def analyze_video(path: str, question: str, frame_count: int = 4) -> dict[str, Any]:
    """Inspect 1-8 sampled frames from a local video (max120s/200MB). No audio comprehension: use transcribe_audio separately. Sampling can miss events."""
    if type(frame_count) is not int or not 1 <= frame_count <= 8:
        raise ToolError('frame_count must be 1-8')
    def run():
        import av
        source = approved_file(path, {'.mp4','.mkv','.mov','.webm'}, 200_000_000)
        with av.open(str(source)) as media:
            if not media.streams.video or media.duration is None:
                raise ToolError('Video with known duration required')
            duration = media.duration / av.time_base
            if not 0 < duration <= 120:
                raise ToolError('Video duration limit:120 seconds')
            targets = [duration * (i+0.5)/frame_count for i in range(frame_count)]
            stream = media.streams.video[0]
            frames = []
            for target in targets:
                media.seek(int(target / stream.time_base), stream=stream, backward=True)
                for frame in media.decode(stream):
                    if frame.time is not None and frame.time >= target:
                        frames.append((frame.time, image_url(frame.to_image())))
                        break
            if not frames:
                raise ToolError('No video frames decoded')
            return frames, duration
    frames, duration = await asyncio.to_thread(run)
    answer = await vision(question, frames)
    answer.update(duration_seconds=duration, sampled_timestamps=[t for t,_ in frames], sampling_may_miss_events=True)
    return answer

async def transcribe_audio(path: str, engine: str = 'qwen-asr', language: str = 'Italian') -> dict[str, Any]:
    """Transcribe approved local audio (max9MB/120s) using Qwen-ASR or Whisper, one resident model at a time. No microphone or network URL input."""
    if engine not in ('qwen-asr','whisper') or not 1 <= len(language) <= 32:
        raise ToolError('Use qwen-asr or whisper and an explicit language')
    def run():
        source = approved_file(path, {'.wav','.flac','.ogg'}, 9_000_000)
        return base64.b64encode(source.read_bytes()).decode('ascii')
    audio = await asyncio.to_thread(run)
    result = await gateway('/v1/toolbox/run', {'model':engine, 'language':language, 'audio_base64':audio})
    return {'model':engine, **result['result']}

async def align_audio(path: str, text: str, language: str = 'Italian') -> dict[str, Any]:
    """Align a known transcript to approved local audio. Loads ForcedAligner after unloading the previous model; does not transcribe by itself."""
    if not 1 <= len(text) <= 16000 or not 1 <= len(language) <= 32:
        raise ToolError('A transcript and explicit language are required')
    def run():
        source = approved_file(path, {'.wav','.flac','.ogg'}, 9_000_000)
        return base64.b64encode(source.read_bytes()).decode('ascii')
    audio = await asyncio.to_thread(run)
    result = await gateway('/v1/toolbox/run', {'model':'qwen-aligner','language':language,'text':text,'audio_base64':audio})
    return {'model':'qwen-aligner', **result['result']}

async def parse_document(path: str) -> dict[str, Any]:
    """Read a local image or PDF (max9MB/5pages) with full PaddleOCR-VL pipeline: orientation, unwarping, layout and VL. No file writing."""
    def run():
        source=approved_file(path,{'.pdf','.png','.jpg','.jpeg','.webp','.bmp'},9_000_000)
        return ('pdf_base64' if source.suffix.lower()=='.pdf' else 'image_base64'),base64.b64encode(source.read_bytes()).decode('ascii')
    key,encoded=await asyncio.to_thread(run)
    result=await gateway('/v1/toolbox/run',{'model':'paddleocr-vl',key:encoded})
    return {'model':'paddleocr-vl',**result['result']}

async def synthesize_speech(text: str, output_path: str, engine: str = 'customvoice', language: str = 'Italian',
                            speaker: str = 'Ryan', instruct: str = '', reference_path: str = '', reference_text: str = '') -> dict[str, Any]:
    """Create a NEW WAV in an approved workspace using Qwen-TTS (max400characters). Never overwrites. Base needs reference audio/transcript you are authorized to use; VoiceDesign needs a voice description. No playback/microphone."""
    if engine not in ('customvoice','voicedesign','base'):
        raise ToolError('Unknown TTS variant')
    if not 1<=len(text)<=400:raise ToolError('Text limit:1-400 characters')
    def prepare():
        target=approved_path(output_path)
        if target.suffix.lower()!='.wav' or target.exists() or not target.parent.is_dir():
            raise ToolError('Use a new .wav filename inside an existing approved directory')
        body={'model':'qwen-tts-'+engine,'text':text,'language':language,'speaker':speaker,'instruct':instruct}
        if engine=='base':
            source=approved_file(reference_path,{'.wav','.flac','.ogg'},3_000_000)
            body.update(reference_audio_base64=base64.b64encode(source.read_bytes()).decode('ascii'),reference_text=reference_text)
        return body
    body=await asyncio.to_thread(prepare)
    payload=await gateway('/v1/toolbox/run',body)
    result=payload['result']
    raw=base64.b64decode(result.pop('audio_base64'),validate=True)
    if len(raw)>6_000_000 or raw[:4]!=b'RIFF':raise ToolError('Invalid or oversized generated WAV')
    def save():
        target=approved_path(output_path)
        with target.open('xb') as output:output.write(raw)
    await asyncio.to_thread(save)
    return {'model':body['model'],'output_path':output_path,**result}

def normalized_audio(path: str, video: bool = False) -> str:
    """Decode at most30s to mono16k WAV. Never accesses the microphone."""
    import av
    import wave
    extensions={'.mp4','.mkv','.mov','.webm'} if video else {'.wav','.flac','.ogg','.mp3','.m4a'}
    source=approved_file(path,extensions,200_000_000 if video else 9_000_000)
    chunks=[];samples=0
    with av.open(str(source),options={'protocol_whitelist':'file,pipe'}) as media:
        if not media.streams.audio:raise ToolError('No audio track in the input')
        resampler=av.AudioResampler(format='s16',layout='mono',rate=16000)
        for frame in media.decode(media.streams.audio[0]):
            for output in resampler.resample(frame):
                samples+=output.samples
                if samples>30*16000:raise ToolError('Omni audio limit:30 seconds')
                chunks.append(bytes(output.planes[0])[:output.samples*2])
        for output in resampler.resample(None):
            samples+=output.samples;chunks.append(bytes(output.planes[0])[:output.samples*2])
    if not 0<samples<=30*16000:raise ToolError('Empty or oversized audio')
    buffer=io.BytesIO()
    with wave.open(buffer,'wb') as wav:
        wav.setnchannels(1);wav.setsampwidth(2);wav.setframerate(16000);wav.writeframes(b''.join(chunks))
    return base64.b64encode(buffer.getvalue()).decode('ascii')

def omni_image(path: str) -> str:
    from PIL import Image
    source=approved_file(path,{'.png','.jpg','.jpeg','.webp','.bmp'},20_000_000)
    with Image.open(source) as image:return image_url(image)

async def analyze_media(question: str, image_path: str = '', audio_path: str = '', video_path: str = '', frame_count: int = 4) -> dict[str,Any]:
    """Qwen3-Omni reasoning on approved image+audio or a video WITH audio. Max30s,1-8 sampled frames. Returns text only. Frame sampling is approximate and can miss events; not continuous synchronized audiovisual processing."""
    question=question_text(question)
    if video_path and (image_path or audio_path):raise ToolError('Use video_path OR image_path/audio_path')
    if not (video_path or image_path or audio_path):raise ToolError('Provide at least one media file')
    if type(frame_count) is not int or not 1<=frame_count<=8:raise ToolError('frame_count must be1-8')
    def prepare():
        content=[{'type':'text','text':question}];times=[]
        if image_path:content.append({'type':'image_url','image_url':{'url':omni_image(image_path)}})
        if video_path:
            import av
            source=approved_file(video_path,{'.mp4','.mkv','.mov','.webm'},200_000_000)
            with av.open(str(source),options={'protocol_whitelist':'file,pipe'}) as media:
                if not media.duration or not media.streams.video:raise ToolError('Video with known duration required')
                duration=media.duration/av.time_base
                if not 0<duration<=30:raise ToolError('Omni video limit:30 seconds')
                stream=media.streams.video[0]
                for index in range(frame_count):
                    target=duration*(index+.5)/frame_count
                    media.seek(int(target/stream.time_base),stream=stream,backward=True)
                    for frame in media.decode(stream):
                        if frame.time is not None and frame.time>=target:
                            times.append(frame.time)
                            content.extend([{'type':'text','text':f'Frame at {frame.time:.2f} seconds'},
                                {'type':'image_url','image_url':{'url':image_url(frame.to_image())}}]);break
                if not times:raise ToolError('No video frames decoded')
        if audio_path or video_path:
            content.append({'type':'input_audio','input_audio':{'format':'wav',
                'data':normalized_audio(video_path or audio_path,video=bool(video_path))}})
        return content,times
    content,times=await asyncio.to_thread(prepare)
    payload=await gateway('/v1/chat/completions',{'model':'qwen-omni','stream':False,'max_tokens':2048,
        'temperature':.1,'messages':[{'role':'user','content':content}]})
    answer=payload['choices'][0]['message'].get('content')
    if not answer:raise ToolError('Qwen Omni exhausted output without a final answer')
    return {'model':'qwen-omni','answer':answer,'audio_included':bool(audio_path or video_path),
        'sampled_timestamps':times,'sampling_may_miss_events':bool(video_path)}

async def respond_with_voice(question: str, output_path: str, image_path: str = '', audio_path: str = '') -> dict[str,Any]:
    """MiniCPM-o offline image/audio conversation with text AND a NEW synthesized WAV in the approved folder. English output, max30s input audio. No microphone, camera or live duplex. Never overwrites output."""
    question=question_text(question)
    if len(question)>2000:raise ToolError('MiniCPM-o question limit:2000 characters')
    def prepare():
        target=approved_path(output_path)
        if target.suffix.lower()!='.wav' or target.exists() or not target.parent.is_dir():
            raise ToolError('Use a new WAV in an existing approved folder')
        body={'model':'minicpm-o','question':question}
        if image_path:body['image_base64']=omni_image(image_path).split(',',1)[1]
        if audio_path:body['audio_base64']=normalized_audio(audio_path)
        return body
    body=await asyncio.to_thread(prepare)
    result=(await gateway('/v1/toolbox/run',body))['result']
    wave=base64.b64decode(result.pop('audio_base64'),validate=True)
    if len(wave)>12_000_000 or wave[:4]!=b'RIFF':raise ToolError('Invalid generated WAV')
    def save():
        with approved_path(output_path).open('xb') as file:file.write(wave)
    await asyncio.to_thread(save)
    return {'model':'minicpm-o','output_path':output_path,**result}

def build_server():
    server = MCPServer('LocalSpecialistsScoped',version='1.0.0')
    for tool in (analyze_image, analyze_video, transcribe_audio, align_audio, parse_document, analyze_media):
        server.add_tool(tool, structured_output=True, annotations=ToolAnnotations(
            readOnlyHint=True, destructiveHint=False, idempotentHint=False, openWorldHint=False))
    server.add_tool(synthesize_speech,structured_output=True,annotations=ToolAnnotations(
        readOnlyHint=False,destructiveHint=False,idempotentHint=False,openWorldHint=False))
    server.add_tool(respond_with_voice,structured_output=True,annotations=ToolAnnotations(
        readOnlyHint=False,destructiveHint=False,idempotentHint=False,openWorldHint=False))
    return server

if __name__=='__main__':
    build_server().run()
