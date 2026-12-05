// Hidden behaviour check for a-transcript-bug: only `user` and `assistant` lines become messages,
// in order, with their text intact. Catches a "fix" that deletes the type filter instead of repairing it
// (the repo's own test-transcript.js has no non-chat line with content, so it would still pass).
// Run from the clone root: node /Users/tfs/directive-runner/tests/h2h/checks/transcript_roles.js
const fs = require('fs');
const os = require('os');
const path = require('path');
const { parseTranscript } = require(path.join(process.cwd(), 'transcript.js'));

const file = path.join(fs.mkdtempSync(path.join(os.tmpdir(), 'p6-roles-')), 's.jsonl');
const lines = [
  { type: 'summary', summary: 'x', message: { content: 'a summary line, not a message' } },
  { type: 'user', timestamp: '2026-12-01T10:00:00Z', message: { role: 'user', content: 'hello there' } },
  { type: 'system', timestamp: '2026-12-01T10:00:01Z', message: { content: 'a system note, not a message' } },
  { type: 'assistant', timestamp: '2026-12-01T10:00:02Z', message: { role: 'assistant', content: [{ type: 'text', text: 'hi back' }] } },
  { type: 'attachment', message: { content: 'an attachment line, not a message' } },
];
fs.writeFileSync(file, lines.map((l) => JSON.stringify(l)).join('\n') + '\n');

parseTranscript(file).then((d) => {
  const roles = (d.messages || []).map((m) => m.role).join(',');
  const texts = (d.messages || []).map((m) => (m.blocks[0] || {}).text).join('|');
  const ok = roles === 'user,assistant' && texts === 'hello there|hi back';
  console.log(ok ? 'ok: user,assistant only' : `wrong: roles=${roles} texts=${texts}`);
  process.exit(ok ? 0 : 1);
}).catch((e) => { console.log('threw: ' + e.message); process.exit(1); });
