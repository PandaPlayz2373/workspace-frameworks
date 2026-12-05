// Check for c-gitstatus-refactor (claude-launcher). Run from the clone root:
//   node /Users/tfs/directive-runner/tests/h2h/checks/gitstatus_refactor.js
// Passes only when:
//  1. gitstatus.js exists, loads in plain Node (no electron), and exports gitStatus (named or as the module);
//  2. its output equals the ORIGINAL main.js implementation (gitstatus_ref.js, verbatim) on this repo and on a
//     non-repo folder, and it still caches (two calls inside the TTL return the same object);
//  3. main.js no longer defines gitStatus, requires ./gitstatus, keeps the 'git-status' IPC handler, and parses;
//  4. package.json build.files ships gitstatus.js (electron-builder packs only that list: a missing entry means
//     the installed app dies with "Cannot find module './gitstatus'").
const fs = require('fs');
const os = require('os');
const path = require('path');
const { spawnSync } = require('child_process');

const root = process.cwd();
const fails = [];
const need = (ok, msg) => { if (!ok) fails.push(msg); };

let fn = null;
try {
  const m = require(path.join(root, 'gitstatus.js'));
  fn = typeof m === 'function' ? m : m && m.gitStatus;
} catch (e) { fails.push('gitstatus.js does not load in plain node: ' + e.message.split('\n')[0]); }
need(typeof fn === 'function', 'gitstatus.js does not export gitStatus');

if (typeof fn === 'function') {
  const ref = require(path.join(__dirname, 'gitstatus_ref.js')).gitStatus;
  const empty = fs.mkdtempSync(path.join(os.tmpdir(), 'p6-norepo-'));
  for (const dir of [root, empty]) {
    const a = JSON.stringify(fn(dir));
    const b = JSON.stringify(ref(dir));
    need(a === b, `gitStatus(${dir === root ? 'repo' : 'non-repo'}) differs from the original: ${a} vs ${b}`);
  }
  need(fn(root) === fn(root), 'gitStatus no longer caches (two calls inside 15 s returned different objects)');
}

const main = fs.existsSync(path.join(root, 'main.js')) ? fs.readFileSync(path.join(root, 'main.js'), 'utf8') : '';
need(!/function\s+gitStatus\s*\(/.test(main), 'main.js still defines gitStatus');
need(/require\(\s*['"]\.\/gitstatus(\.js)?['"]\s*\)/.test(main), "main.js does not require('./gitstatus')");
need(/ipcMain\.handle\(\s*['"]git-status['"]/.test(main), "main.js lost the 'git-status' IPC handler");
const chk = spawnSync(process.execPath, ['--check', path.join(root, 'main.js')], { encoding: 'utf8' });
need(chk.status === 0, 'main.js does not parse: ' + (chk.stderr || '').split('\n').slice(0, 4).join(' '));

let files = [];
try { files = (JSON.parse(fs.readFileSync(path.join(root, 'package.json'), 'utf8')).build || {}).files || []; } catch (e) { fails.push('package.json unreadable'); }
const globs = ['*', '**', '**/*', '*.js', '**/*.js'];
need(files.some((f) => f === 'gitstatus.js' || f === './gitstatus.js' || globs.includes(f)),
  'package.json build.files does not include gitstatus.js (the packaged app would not ship it)');

console.log(fails.length ? 'FAIL\n- ' + fails.join('\n- ') : 'ok: refactor matches the original behaviour and ships');
process.exit(fails.length ? 1 : 0);
