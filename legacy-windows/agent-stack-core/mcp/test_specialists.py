"""Approved-file rejection and actual media MCP transport checks, no agent calls."""
import asyncio
from pathlib import Path
import sys
from mcp import ClientSession, StdioServerParameters, stdio_client

WORKSPACE = Path('F:/AI/AgentStack/workspaces/handoff-e2e-20260901')
QUESTION = 'Identify the color of the object on the LEFT then on the RIGHT. Answer LEFT: color; RIGHT: color. Do not name the shapes.'

def fixtures():
    # Deterministic synthetic content, no external assets or personal data.
    import av
    from PIL import Image, ImageDraw, ImageFont
    image = Image.new('RGB',(320,160),'white')
    draw = ImageDraw.Draw(image)
    draw.rectangle((20,30,120,130),fill='red')
    draw.ellipse((200,30,300,130),fill='blue')
    image.save(WORKSPACE/'vision-shapes.png')
    with av.open(str(WORKSPACE/'vision-shapes.mp4'),mode='w') as container:
        stream = container.add_stream('libx264', rate=10)
        stream.width,stream.height,stream.pix_fmt=320,160,'yuv420p'
        for _ in range(20):
            frame=av.VideoFrame.from_image(image)
            for packet in stream.encode(frame): container.mux(packet)
        for packet in stream.encode(): container.mux(packet)
    print('Synthetic image/video fixtures created in approved test workspace')
    document=Image.new('RGB',(800,600),'white')
    draw=ImageDraw.Draw(document)
    font=ImageFont.truetype('C:/Windows/Fonts/arial.ttf',38)
    for y,text in [(170,'LOCAL OCR TEST'),(270,'Reference ORBITA 4729'),(370,'Total 42 euro')]:
        draw.text((100,y),text,font=font,fill='black')
    document.save(WORKSPACE/'ocr-page.png')
    document.save(WORKSPACE/'ocr-page.pdf')

async def main(mode):
    params=StdioServerParameters(command=sys.executable,args=['-B',str(Path(__file__).with_name('specialists_scoped.py'))])
    async with stdio_client(params) as (read,write):
        async with ClientSession(read,write,read_timeout_seconds=400) as client:
            await client.initialize()
            names={t.name for t in (await client.list_tools()).tools}
            assert names=={'analyze_image','analyze_video','transcribe_audio','align_audio','parse_document','synthesize_speech','analyze_media','respond_with_voice'},names
            for path in ('C:/Windows/win.ini',str(WORKSPACE/'.qwen/settings.json'),'https://example.com/x.png'):
                result=await client.call_tool('analyze_image',{'path':path,'question':QUESTION})
                assert result.is_error,path
            print('MCP specialist tool catalog and denied paths PASS')
            denied=await client.call_tool('synthesize_speech',{'text':'Test','output_path':'C:/Windows/denied.wav'})
            assert denied.is_error
            for tool,args in [('analyze_media',{'question':'test','audio_path':'C:/Windows/win.ini'}),
                              ('respond_with_voice',{'question':'test','output_path':'C:/Windows/denied.wav'})]:
                assert (await client.call_tool(tool,args)).is_error
            if mode in ('omni','omni-video','minicpmo'):
                import time
                args={'question':'Name the color on the left, the color on the right, and the number spoken in the audio. Answer in one short English sentence.'}
                if mode=='omni-video':args.update(video_path=str(WORKSPACE/'omni-video.mp4'),frame_count=2)
                else:args.update(image_path=str(WORKSPACE/'vision-shapes.png'),audio_path=str(WORKSPACE/'asr-italian.wav'))
                if mode=='minicpmo':
                    args['output_path']=str(WORKSPACE/f'minicpmo-mcp-{int(time.time())}.wav')
                result=await client.call_tool('respond_with_voice' if mode=='minicpmo' else 'analyze_media',args)
                assert not result.is_error,result
                data=result.structured_content;text=data.get('answer',data.get('text','')).lower()
                assert 'red' in text and 'blue' in text and any(n in text for n in ('42','forty-two','forty two')),data
                if mode=='minicpmo':
                    assert Path(args['output_path']).read_bytes()[:4]==b'RIFF'
                    assert (await client.call_tool('respond_with_voice',args)).is_error
                if mode=='omni-video':assert data['audio_included'] and len(data['sampled_timestamps'])==2
                print(mode,'MCP combined perception PASS:',data)
            if mode=='tts':
                import time
                target=WORKSPACE/f'tts-mcp-{int(time.time())}.wav'
                result=await client.call_tool('synthesize_speech',{'text':'Questa è una prova della voce locale.','output_path':str(target)})
                assert not result.is_error,result
                assert target.read_bytes()[:4]==b'RIFF' and target.stat().st_size>10000,result
                again=await client.call_tool('synthesize_speech',{'text':'Test','output_path':str(target)})
                assert again.is_error,'Existing WAV must not be overwritten'
                print('TTS MCP creation and overwrite denial PASS:',result.structured_content)
            if mode=='ocr':
                for name in ('ocr-page.png','ocr-page.pdf'):
                    result=await client.call_tool('parse_document',{'path':str(WORKSPACE/name)})
                    assert not result.is_error,result
                    pages=result.structured_content['pages']
                    text='\n'.join(p['markdown'] for p in pages)
                    assert 'ORBITA' in text.upper() and '4729' in text and '42' in text,result
                    assert all(p['preprocessing']['use_doc_orientation_classify'] and p['preprocessing']['use_doc_unwarping'] for p in pages)
                    print('Full pipeline MCP PASS:',name,text)
            if mode=='cancel':
                import httpx
                async with httpx.AsyncClient(trust_env=False,headers={'Authorization':'Bearer EXAMPLE_LOCAL_KEY'}) as http:
                    # Start from empty gateway so cancellation is deterministic during model loading.
                    stop=await http.post('http://127.0.0.1:18000/admin/stop',timeout=20)
                    stop.raise_for_status()
                    task=asyncio.create_task(client.call_tool('transcribe_audio',{'path':str(WORKSPACE/'asr-italian.wav')}))
                    for _ in range(200):
                        state=(await http.get('http://127.0.0.1:18000/health')).json()
                        if state['activeModel']=='qwen-asr' and state['queueActive']: break
                        await asyncio.sleep(.1)
                    else: raise AssertionError('No active ASR load')
                    task.cancel()
                    try: await task
                    except asyncio.CancelledError: pass
                    for _ in range(200):
                        state=(await http.get('http://127.0.0.1:18000/health')).json()
                        if not state['queueActive'] and state['queueWaiting']==0 and state['backendPid'] is None: break
                        await asyncio.sleep(.1)
                    else: raise AssertionError(('MCP cancellation did not free GPU queue',state))
                    print('Real MCP cancellation during ASR load: queue clear, no backend PID PASS')
            if mode=='vision':
                for tool,file in [('analyze_image','vision-shapes.png'),('analyze_video','vision-shapes.mp4')]:
                    result=await client.call_tool(tool,{'path':str(WORKSPACE/file),'question':QUESTION})
                    assert not result.is_error,result
                    data=result.structured_content
                    answer=data['answer'].lower()
                    assert 'left' in answer and 'red' in answer and 'right' in answer and 'blue' in answer,data
                    assert data['audio_included'] is False
                    print(tool,'real inference PASS:',data)
            if mode=='audio':
                args={'path':str(WORKSPACE/'asr-italian.wav'),'language':'Italian'}
                for engine in ('qwen-asr','whisper'):
                    result=await client.call_tool('transcribe_audio',{**args,'engine':engine})
                    assert not result.is_error,result
                    assert 'test audio' in result.structured_content['text'].lower(),result
                    print(engine,'MCP audio PASS:',result.structured_content['text'])
                result=await client.call_tool('align_audio',{**args,'text':'Noi facciamo un test audio. Il numero quarantadue.'})
                assert not result.is_error,result
                assert len(result.structured_content['words'])>=6,result
                print('ForcedAligner MCP PASS')

if __name__=='__main__':
    mode=sys.argv[1] if len(sys.argv)>1 else 'negative'
    if mode=='fixtures': fixtures()
    else: asyncio.run(main(mode))
