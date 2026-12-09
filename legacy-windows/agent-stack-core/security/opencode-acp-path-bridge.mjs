import { Transform } from 'node:stream';
import { StringDecoder } from 'node:string_decoder';

// OpenCode 1.18.23 read.ts sends metadata:{} for read permission. Recover
// only the actual file path from the preceding matching ACP tool notification.
// This supplies missing context, never an approval. ACPX still validates it.
export function createPathEnricher() {
  const pending = new Map();
  const keyFor = (session, call) => JSON.stringify([session, call]);
  return message => {
    const p = message?.params;
    const u = p?.update;
    if (message.method === 'session/update' && p?.sessionId && u?.toolCallId) {
      const key = keyFor(p.sessionId, u.toolCallId);
      if (['completed', 'failed'].includes(u.status)) pending.delete(key);
      else if (['tool_call', 'tool_call_update'].includes(u.sessionUpdate)) {
        const prior = pending.get(key);
        const kind = u.kind ?? prior?.kind;
        const target = u.rawInput?.filePath ?? prior?.target;
        if (pending.size >= 128) pending.delete(pending.keys().next().value);
        if (kind === 'read') pending.set(key, {kind, target});
        else pending.delete(key);
      }
    }
    if (message.method === 'session/request_permission' && p?.toolCall?.kind === 'read') {
      const target = pending.get(keyFor(p.sessionId, p.toolCall.toolCallId))?.target;
      if (typeof target === 'string' && target && Object.keys(p.toolCall.rawInput ?? {}).length === 0 &&
          (p.toolCall.locations ?? []).length === 0) {
        return { ...message, params: { ...p, toolCall: {
          ...p.toolCall, rawInput: { filePath: target }, locations: [{ path: target }],
        } } };
      }
    }
    return message;
  };
}

export function createPathBridge() {
  const enrich = createPathEnricher();
  const decoder = new StringDecoder('utf8');
  let remainder = '';
  return new Transform({
    transform(chunk, encoding, callback) {
      remainder += decoder.write(chunk);
      if (remainder.length > 32 * 1024 * 1024) return callback(new Error('ACP message exceeds bridge limit'));
      let end;
      while ((end = remainder.indexOf('\n')) !== -1) {
        const line = remainder.slice(0, end);
        remainder = remainder.slice(end + 1);
        try { this.push(JSON.stringify(enrich(JSON.parse(line))) + '\n'); }
        catch { this.push(line + '\n'); }
      }
      callback();
    },
    flush(callback) { remainder += decoder.end(); if (remainder) this.push(remainder); callback(); },
  });
}
