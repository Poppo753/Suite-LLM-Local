import { readFileSync } from 'node:fs';
import assert from 'node:assert/strict';
const png = readFileSync(new URL('./fixtures/vision-shapes.png', import.meta.url)).toString('base64');
const headers = {authorization:'Bearer EXAMPLE_LOCAL_KEY', 'content-type':'application/json'};
const response = await fetch('http://127.0.0.1:18000/v1/chat/completions', {
  method:'POST', headers, signal:AbortSignal.timeout(180000),
  body:JSON.stringify({model:'minicpm-v', max_tokens:1024, temperature:0.1, stream:false,
    messages:[{role:'user', content:[
      {type:'image_url', image_url:{url:`data:image/png;base64,${png}`}},
      {type:'text', text:'Look at the image and identify the color of the object on the LEFT, then on the RIGHT. Answer in English as LEFT: color; RIGHT: color. Do not name the shapes.'},
    ]}]}),
});
const body = await response.json();
assert.equal(response.status, 200, JSON.stringify(body));
const answer = body.choices?.[0]?.message?.content ?? '';
assert.match(answer, /left[^;\n]*red/i); assert.match(answer, /right[^;\n]*blue/i);
console.log('MiniCPM-V image transport and spatial-color smoke PASS:', answer);
const health = await (await fetch('http://127.0.0.1:18000/health', {headers})).json();
assert.equal(health.queueActive, false); assert.equal(health.queueWaiting, 0);
console.log('Gateway queue clear:', health.activeModel, health.backendPid);
