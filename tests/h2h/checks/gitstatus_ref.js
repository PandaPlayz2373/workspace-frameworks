// Original gitStatus from claude-launcher main.js @16bf8ff (lines 760-790), verbatim, for the refactor check.
const { spawnSync } = require('child_process');
// ---- git status (for project cards) ----
const gitCache = new Map(); // path -> { time, data }
const GIT_TTL = 15000;
function git(projectPath, args) {
  const r = spawnSync('git', args, { cwd: projectPath, encoding: 'utf8', timeout: 4000, windowsHide: true });
  if (r.status !== 0 || r.error) return null;
  return (r.stdout || '').trim();
}
function gitStatus(projectPath) {
  const hit = gitCache.get(projectPath);
  if (hit && Date.now() - hit.time < GIT_TTL) return hit.data;
  let data = { isRepo: false };
  try {
    const inside = git(projectPath, ['rev-parse', '--is-inside-work-tree']);
    if (inside === 'true') {
      const branch = git(projectPath, ['rev-parse', '--abbrev-ref', 'HEAD']) || '';
      const porcelain = git(projectPath, ['status', '--porcelain']);
      const dirty = porcelain ? porcelain.split('\n').filter(Boolean).length : 0;
      let ahead = 0, behind = 0;
      const lr = git(projectPath, ['rev-list', '--count', '--left-right', '@{upstream}...HEAD']);
      if (lr && /\d+\s+\d+/.test(lr)) { const [b, a] = lr.split(/\s+/).map(Number); behind = b || 0; ahead = a || 0; }
      const last = git(projectPath, ['log', '-1', '--format=%h\x1f%cr\x1f%s']);
      let commit = null;
      if (last) { const [hash, rel, subject] = last.split('\x1f'); commit = { hash, rel, subject: (subject || '').slice(0, 100) }; }
      data = { isRepo: true, branch, dirty, ahead, behind, commit };
    }
  } catch { /* not a repo / git missing */ }
  gitCache.set(projectPath, { time: Date.now(), data });
  return data;
}
module.exports = { gitStatus };
