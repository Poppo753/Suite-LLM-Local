import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const policyFile = fileURLToPath(new URL('./workspace-policy.json', import.meta.url));
const within = (root, target) => {
  const relative = path.relative(root, target);
  return relative === '' || (!relative.startsWith(`..${path.sep}`) && relative !== '..' && !path.isAbsolute(relative));
};

export function createWorkspacePolicy(file = policyFile) {
  function readPolicy() {
    const policy = JSON.parse(fs.readFileSync(file, 'utf8').replace(/^\uFEFF/, ''));
    if (policy.schema !== 2 || !Array.isArray(policy.writeRoots) || !Array.isArray(policy.readRoots) ||
        !Array.isArray(policy.ragRoots) || policy.allowCommands !== false)
      throw new Error('Invalid workspace policy; access denied');
    return policy;
  }
  function canonicalNoLinks(input) {
    if (typeof input !== 'string' || !path.isAbsolute(input) || /[\x00-\x1f]/.test(input))
      throw new Error('Absolute local path required');
    if (process.platform === 'win32' && (!/^[a-z]:[\\/]/i.test(input) || /[:*?"<>|]/.test(input.slice(2))))
      throw new Error('Device, UNC, ADS or wildcard paths are not permitted');
    const absolute = path.resolve(input);
    const parsed = path.parse(absolute);
    let cursor = parsed.root;
    for (const segment of absolute.slice(parsed.root.length).split(path.sep).filter(Boolean)) {
      if (process.platform === 'win32' && (/[. ]$/.test(segment) || /^(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)/i.test(segment)))
        throw new Error('Ambiguous Windows path');
      cursor = path.join(cursor, segment);
      let stat;
      try { stat = fs.lstatSync(cursor); }
      catch (error) { if (error.code === 'ENOENT') continue; throw error; }
      if (stat.isSymbolicLink() || (stat.isFile() && stat.nlink > 1)) throw new Error('Linked path denied');
      if (!stat.isFile() && !stat.isDirectory()) throw new Error('Special file denied');
      cursor = fs.realpathSync.native(cursor);
    }
    return cursor;
  }
  function canonicalRoots(rawRoots) {
    return rawRoots.map(root => {
      const resolved = canonicalNoLinks(root);
      if (!fs.statSync(resolved).isDirectory() || path.parse(resolved).root === resolved)
        throw new Error('Invalid approved root');
      return resolved;
    });
  }
  function protectedPath(policy, root, absolute) {
    const protectedNames = new Set((policy.protectedNames ?? []).map(name => String(name).toLowerCase()));
    const sensitiveNames = new Set((policy.sensitiveNames ?? []).map(name => String(name).toLowerCase()));
    return path.relative(root, absolute).split(path.sep).some(part => {
      const name = part.toLowerCase();
      return protectedNames.has(name) || sensitiveNames.has(name) || name === '.env' || name.startsWith('.env.');
    });
  }
  function assertIn(input, rawRoots) {
    const policy = readPolicy();
    const absolute = canonicalNoLinks(input);
    const root = canonicalRoots(rawRoots).find(candidate => within(candidate, absolute));
    if (!root || protectedPath(policy, root, absolute)) throw new Error('Path outside permitted roots or protected');
    return absolute;
  }
  function assertReadPath(input) {
    const policy = readPolicy();
    return assertIn(input, [...policy.writeRoots, ...policy.readRoots]);
  }
  function assertWritePath(input) {
    const policy = readPolicy();
    return assertIn(input, policy.writeRoots);
  }
  function assertRagRoot(input) {
    const policy = readPolicy();
    const absolute = canonicalNoLinks(input);
    const root = canonicalRoots(policy.ragRoots).find(candidate => candidate.toLowerCase() === absolute.toLowerCase());
    if (!root || protectedPath(policy, root, absolute)) throw new Error('RAG root is not permitted');
    return absolute;
  }
  function isReadPathAllowed(input) { try { assertReadPath(input); return true; } catch { return false; } }
  function isWritePathAllowed(input) { try { assertWritePath(input); return true; } catch { return false; } }
  function decidePermission(params, cwd) {
    const deny = { outcome: 'reject_once' };
    try {
      const call = params?.toolCall;
      if (!call || !['read', 'edit', 'delete', 'move'].includes(call.kind)) return deny;
      const tool = call._meta?.toolName ?? call.rawInput?.tool;
      if (tool && !['read_file', 'write_file', 'edit', 'patch', 'notebook_edit', 'read', 'write'].includes(tool)) return deny;
      const candidates = [];
      const pathKeys = new Set(['path', 'filepath', 'file_path', 'source', 'destination', 'oldpath', 'newpath', 'movepath', 'targetpath']);
      function collect(value) {
        if (!value || typeof value !== 'object') return;
        for (const [key, child] of Object.entries(value)) {
          const name = key.toLowerCase();
          if (['command', 'cmd', 'argv', 'script', 'executable'].includes(name)) throw new Error('Command request denied');
          if (pathKeys.has(name) && typeof child === 'string') candidates.push(child);
          else if (typeof child === 'object') collect(child);
        }
      }
      for (const location of call.locations ?? []) if (location?.path) candidates.push(location.path);
      for (const item of call.content ?? []) if (item.type === 'diff' && item.path) candidates.push(item.path);
      collect(call.rawInput);
      if (candidates.length === 0) return deny;
      for (const candidate of candidates) {
        const absolute = path.resolve(cwd, candidate);
        if (call.kind === 'read') assertReadPath(absolute); else assertWritePath(absolute);
      }
      return { outcome: 'allow_once' };
    } catch { return deny; }
  }
  return { assertReadPath, assertWritePath, assertRagRoot, isReadPathAllowed, isWritePathAllowed, decidePermission };
}

const policy = createWorkspacePolicy();
export const assertWorkspacePath = policy.assertReadPath;
export const isWorkspacePathAllowed = policy.isWritePathAllowed;
export const isWorkspaceReadPathAllowed = policy.isReadPathAllowed;
export const isWorkspaceWritePathAllowed = policy.isWritePathAllowed;
export const assertWorkspaceReadPath = policy.assertReadPath;
export const assertWorkspaceWritePath = policy.assertWritePath;
export const assertRagRoot = policy.assertRagRoot;
export const decideWorkspacePermission = policy.decidePermission;

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const command = process.argv[2];
  try {
    if (command === '--check-path' || command === '--check-read-path') policy.assertReadPath(process.argv[3]);
    else if (command === '--check-write-path') policy.assertWritePath(process.argv[3]);
    else if (command === '--check-rag-root') policy.assertRagRoot(process.argv[3]);
    else throw new Error('Unknown policy check');
    process.exitCode = 0;
  } catch { process.exitCode = 1; }
}
