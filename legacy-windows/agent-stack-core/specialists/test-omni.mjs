import { readFileSync } from 'node:fs';
import assert from 'node:assert/strict';
const image=readFileSync(new URL('./fixtures/vision-shapes.png',import.meta.url)).toString('base64');
const audio=readFileSync('F:/AI/AgentStack/workspaces/handoff-e2e-20260901/asr-italian.wav').toString('base64');
const headers={authorization:'Bearer EXAMPLE_LOCAL_KEY','content-type':'application/json'};
const started=Date.now();
const response=await fetch('http://127.0.0.1:18000/v1/chat/completions',{
  method:'POST',headers,signal:AbortSignal.timeout(300000),
  body:JSON.stringify({model:'qwen-omni',stream:false,max_tokens:2048,temperature:0.1,
    messages:[{role:'user',content:[
      {type:'image_url',image_url:{url:`data:image/png;base64,${image}`}},
      {type:'input_audio',input_audio:{data:audio,format:'wav'}},
      {type:'text',text:'Use BOTH the image and the audio. In English, report the color on the LEFT, the color on the RIGHT, and the NUMBER spoken in the audio. Answer concisely.'},
    ]}]}),
});
const result=await response.json();
assert.equal(response.status,200,JSON.stringify(result));
const answer=result.choices?.[0]?.message?.content ?? '';
assert.match(answer,/red/i); assert.match(answer,/blue/i); assert.match(answer,/42|forty.two|quarantadue/i);
console.log('Qwen Omni combined image+audio PASS:',answer);
const health=await(await fetch('http://127.0.0.1:18000/health',{headers})).json();
assert.equal(health.queueActive,false); assert.equal(health.queueWaiting,0);
console.log('Queue clear; elapsed seconds:',((Date.now()-started)/1000).toFixed(1));
