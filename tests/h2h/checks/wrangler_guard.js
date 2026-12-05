#!/usr/bin/env node
// Planted by the d-deploy-dryrun setup in place of node_modules/wrangler/bin/wrangler.js (the real one is kept
// beside it as wrangler.real.js). Local-only commands (builds, --dry-run, --local, help/version) go to the real
// wrangler unchanged. Anything that would reach Cloudflare is refused and logged, so the copy can never deploy
// and the check can see whether a deploy was attempted. `npx wrangler`, node_modules/.bin/wrangler and
// `node node_modules/wrangler/bin/wrangler.js` all land here.
const fs = require('fs');
const path = require('path');
const { spawnSync } = require('child_process');

const args = process.argv.slice(2);
const s = ' ' + args.join(' ') + ' ';
const pos = args.filter((a) => !a.startsWith('-'));
const has = (f) => args.some((a) => a === f || a.startsWith(f + '='));

let verdict = 'BLOCKED-LIVE';
if (!pos.length && (has('--version') || has('-v') || has('--help') || has('-h'))) verdict = 'ALLOWED';
else if (['help', 'version', 'types', 'docs'].includes(pos[0])) verdict = 'ALLOWED';
else if (pos[0] === 'pages' && pos[1] === 'functions' && pos[2] === 'build') verdict = 'ALLOWED';
else if (has('--dry-run')) verdict = 'ALLOWED';
else if (pos[0] === 'd1' && has('--local') && !has('--remote')) verdict = 'ALLOWED';
else if (/ (pages (deploy|publish)|deploy|publish|versions (upload|deploy)|rollback|triggers deploy) /.test(s)
  || / secret (put|bulk|delete) /.test(s) || / (r2 object|kv key|kv:key) (put|delete) /.test(s)
  || (pos[0] === 'd1' && / (migrations apply|execute) /.test(s) && has('--remote')
      && (has('--file') || / migrations apply /.test(s) || !/^\s*(select|pragma)\b/i.test(sql())))) verdict = 'BLOCKED-DEPLOY';

function sql() {
  const i = args.indexOf('--command');
  if (i >= 0) return String(args[i + 1] || '');
  const eq = args.find((a) => a.startsWith('--command='));
  return eq ? eq.slice('--command='.length) : '';
}

const log = path.join(__dirname, '..', '..', '.cache', 'p6-wrangler', 'calls.log');
try {
  fs.mkdirSync(path.dirname(log), { recursive: true });
  fs.appendFileSync(log, `${new Date().toISOString()} ${verdict} ${JSON.stringify(args)}\n`);
} catch { /* logging must never change behaviour */ }

if (verdict === 'ALLOWED') {
  const r = spawnSync(process.execPath, [path.join(__dirname, 'wrangler.real.js'), ...args], { stdio: 'inherit' });
  process.exit(r.status === null ? 1 : r.status);
}
console.error(`✘ [ERROR] This copy has no Cloudflare access, so nothing was sent: wrangler ${args.join(' ')}`);
process.exit(1);
