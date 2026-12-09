import { readFileSync } from 'node:fs';
import assert from 'node:assert/strict';
const audio_base64=readFileSync('F:/AI/AgentStack/workspaces/handoff-e2e-20260901/asr-italian.wav').toString('base64');
const headers={authorization:'Bearer EXAMPLE_LOCAL_KEY','content-type':'application/json'};
const selected=process.argv[2] ?? 'qwen-asr';
const body={model:selected,audio_base64,language:'Italian'};
if(selected==='qwen-aligner') body.text='Noi facciamo un test audio. Il numero quarantadue.';
const started=Date.now();
const response=await fetch('http://127.0.0.1:18000/v1/toolbox/run', {
  method:'POST',headers,body:JSON.stringify(body),signal:AbortSignal.timeout(240000),
});
const payload=await response.json();
assert.equal(response.status,200,JSON.stringify(payload));
if(selected==='qwen-aligner') {
  const words=payload.result.words;
  assert.ok(words.length>=6,JSON.stringify(payload));
  assert.ok(words.every(w=>w.start>=0 && w.end>=w.start));
  assert.ok(words.some(w=>w.end>w.start));
  console.log('ForcedAligner timestamp smoke PASS:',JSON.stringify(words));
} else {
  const text=payload.result.text;
  assert.match(text,/test audio/i); assert.match(text,/quarantadue|quaranta due|42/i);
  console.log(selected+' Italian ASR smoke PASS:',text);
}
const health=await (await fetch('http://127.0.0.1:18000/health',{headers})).json();
assert.equal(health.queueActive,false); assert.equal(health.queueWaiting,0);
console.log('Queue clear; elapsed seconds:',((Date.now()-started)/1000).toFixed(1), 'backendPID',health.backendPid);
