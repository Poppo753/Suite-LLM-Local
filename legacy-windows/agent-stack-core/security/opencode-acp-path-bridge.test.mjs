import test from 'node:test';
import assert from 'node:assert/strict';
import { createPathEnricher } from './opencode-acp-path-bridge.mjs';

test('only fills missing read permission path from the same pending session/tool call', () => {
  const enrich = createPathEnricher();
  const notification = { method: 'session/update', params: { sessionId: 'a', update: {
    sessionUpdate: 'tool_call', kind: 'read', toolCallId: 'one', status: 'pending', rawInput: {filePath: 'D:/test/a.txt'},
  } } };
  const request = {method:'session/request_permission', params:{sessionId:'a',toolCall:{kind:'read',toolCallId:'one',rawInput:{},locations:[]}}};
  enrich(notification);
  assert.equal(enrich(request).params.toolCall.rawInput.filePath, 'D:/test/a.txt');
  for (const different of [
    {...request,params:{...request.params,sessionId:'b'}},
    {...request,params:{...request.params,toolCall:{...request.params.toolCall,kind:'execute'}}},
    {...request,params:{...request.params,toolCall:{...request.params.toolCall,toolCallId:'two'}}},
    {...request,params:{...request.params,toolCall:{...request.params.toolCall,rawInput:{filePath:'D:/other.txt'}}}},
  ]) assert.deepEqual(enrich(different),different);
  enrich({...notification,params:{...notification.params,update:{...notification.params.update,status:'completed'}}});
  assert.deepEqual(enrich(request),request);
});
