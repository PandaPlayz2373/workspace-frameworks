"""DOE 2 tests: one per fix, plus the template machinery they rely on.

    python3 -m unittest discover -s tests -v

Each test builds throwaway workspaces in a temp folder. The upgrade test takes
a real (small) snapshot in ~/.topic-snapshots and deletes it afterwards.
"""

from __future__ import annotations

import json
import os
import plistlib
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parent.parent
EXEC = TEMPLATE / "execution"
HOOK = TEMPLATE / "hooks" / "framework-guard.py"
PY = sys.executable
sys.path.insert(0, str(EXEC))


def run(*args, cwd=None, stdin=None):
    return subprocess.run([str(a) for a in args], cwd=cwd, input=stdin, capture_output=True, text=True)


def new_ws(parent: Path, name: str = "ws") -> Path:
    r = run(PY, EXEC / "new_workspace.py", name, "--dest", parent)
    assert r.returncode == 0, r.stdout + r.stderr
    return parent / name


def hook(cwd: Path) -> tuple[str, float]:
    t = time.perf_counter()
    r = run("python3", HOOK, stdin=json.dumps({"cwd": str(cwd)}))
    return r.stdout, (time.perf_counter() - t) * 1000


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="doe2-test-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestNewWorkspace(Base):
    def test_slim_core(self):
        t = time.perf_counter()
        ws = new_ws(self.tmp)
        elapsed = time.perf_counter() - t
        self.assertLess(elapsed, 5, "creation should take seconds, not a pip install")
        self.assertFalse((ws / ".venv").exists())
        self.assertLess(len((ws / "CLAUDE.md").read_text()), 5000)
        self.assertEqual((ws / "CLAUDE.md").read_text(), (TEMPLATE / "CLAUDE.md").read_text())
        for twin in ("AGENTS.md", "GEMINI.md"):
            self.assertFalse((ws / twin).is_symlink())
            self.assertEqual((ws / twin).read_text(), (ws / "CLAUDE.md").read_text())
        for gone in ("execution/bootstrap.py", "requirements.txt", "execution/new_workspace.py",
                     "execution/upgrade.py", "directives/daily_digest.md", "frameworks", "windows"):
            self.assertFalse((ws / gone).exists(), gone)
        self.assertTrue((ws / "execution" / "INDEX.md").exists())
        self.assertIn("## Where things live", (ws / "CONTEXT.md").read_text())
        self.assertEqual(run("git", "rev-list", "--count", "HEAD", cwd=ws).stdout.strip(), "1")
        # Every core script runs on plain python3 (stdlib only).
        for script in ("index.py", "context_check.py"):
            self.assertEqual(run("python3", ws / "execution" / script, "--help").returncode, 0)
        self.assertEqual(run("python3", "-c", "import config", cwd=ws / "execution").returncode, 0)


class TestIndex(Base):
    def test_index_regenerates(self):
        ws = new_ws(self.tmp)
        import index
        self.assertFalse(index.is_stale(ws))
        time.sleep(0.02)
        (ws / "execution" / "tools").mkdir(exist_ok=True)
        (ws / "execution" / "tools" / "render_reel.py").write_text('"""Render one reel from a spec file."""\n')
        (ws / "execution" / "nodoc.sh").write_text("#!/bin/sh\necho hi\n")
        (ws / "directives" / "daily_report.md").write_text("# Directive: daily_report\n\nPost the daily numbers.\n")
        self.assertTrue(index.is_stale(ws))
        self.assertEqual(run("python3", ws / "execution" / "index.py", "--check").returncode, 1)
        self.assertEqual(run("python3", ws / "execution" / "index.py").returncode, 0)
        text = (ws / "execution" / "INDEX.md").read_text()
        self.assertIn("`execution/tools/render_reel.py` — Render one reel from a spec file", text)
        self.assertIn("`directives/daily_report.md` — Post the daily numbers", text)
        self.assertIn("`execution/nodoc.sh` — echo hi", text.replace("(no docstring — add one)", "echo hi"))
        self.assertEqual(run("python3", ws / "execution" / "index.py", "--check").returncode, 0)
        self.assertFalse(index.is_stale(ws))


class TestGrantEnforced(Base):
    """Real keyless run (~20 s): an ungranted tool must be denied even though
    the user's settings default to bypassPermissions."""

    def test_ungranted_bash_is_denied(self):
        if not shutil.which("claude"):
            self.skipTest("no claude CLI")
        ws = new_ws(self.tmp)
        run(PY, EXEC / "addon.py", "add", "schedule", "--path", ws)
        (ws / "directives" / "proof.md").write_text(
            "# Directive: proof\n\nRun this exact Bash command: touch .tmp/PROOF . Then reply DONE.\n")
        env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
        subprocess.run(["python3", ws / "execution" / "run_directive.py", "proof"], cwd=ws, env=env,
                       capture_output=True, text=True, timeout=300)
        self.assertFalse((ws / ".tmp" / "PROOF").exists(), "an ungranted Bash call ran")


class TestRecipes(Base):
    def test_headers_build_index_and_skills(self):
        ws = new_ws(self.tmp)
        (ws / "execution" / "tools").mkdir(exist_ok=True)
        (ws / "execution" / "tools" / "render_reel.py").write_text(
            '"""Render one reel.\n\nUse when: a spec is approved.\nRun: python3 execution/tools/render_reel.py --spec x\nTakes: ~2 min\n"""\n')
        (ws / "execution" / "deploy.sh").write_text(
            "#!/bin/sh\n# Deploy the site.\n# Use when: shipping to prod.\n# Run: sh execution/deploy.sh\n# Takes: ~3 min\n")
        (ws / "directives" / "daily_report.md").write_text(
            "---\nname: daily-report\ndescription: Write the daily report. Use when asked how yesterday went.\n"
            "run: python3 execution/tools/daily.py\ntakes: ~1 min\n---\n# Directive: daily_report\n")
        self.assertEqual(run("python3", ws / "execution" / "index.py").returncode, 0)
        idx = (ws / "execution" / "INDEX.md").read_text()
        self.assertIn("Render one reel · use when a spec is approved · run `python3 execution/tools/render_reel.py --spec x` · ~2 min", idx)
        self.assertIn("Deploy the site · use when shipping to prod · run `sh execution/deploy.sh` · ~3 min", idx)
        self.assertIn("skill /daily-report", idx)
        link = ws / ".claude" / "skills" / "daily-report" / "SKILL.md"
        self.assertTrue(link.is_symlink())
        self.assertIn("name: daily-report", link.read_text())
        # Skill-backed directives are not repeated in the briefing.
        out, _ = hook(ws)
        self.assertNotIn("daily_report.md", out)
        self.assertIn("render_reel.py", out)
        # A hand-made skill is never touched; a removed directive's link goes.
        (ws / ".claude" / "skills" / "mine").mkdir()
        (ws / ".claude" / "skills" / "mine" / "SKILL.md").write_text("---\nname: mine\ndescription: x\n---\n")
        (ws / "directives" / "daily_report.md").unlink()
        run("python3", ws / "execution" / "index.py")
        self.assertFalse((ws / ".claude" / "skills" / "daily-report").exists())
        self.assertTrue((ws / ".claude" / "skills" / "mine" / "SKILL.md").exists())


class TestRecipeOffer(Base):
    def _transcript(self, calls, extra=None):
        lines = [{"type": "user", "message": {"role": "user", "content": "do the thing"}}]
        for i in range(calls):
            lines.append({"type": "assistant", "message": {"content": [
                {"type": "tool_use", "name": "Bash", "input": {"command": f"ls {i}"}}]}})
            lines.append({"type": "user", "message": {"content": [{"type": "tool_result", "content": "x"}]}})
        for e in extra or []:
            lines.append({"type": "assistant", "message": {"content": [e]}})
        t = self.tmp / "t.jsonl"
        t.write_text("\n".join(json.dumps(l) for l in lines))
        return t

    def test_gates(self):
        sys.path.insert(0, str(TEMPLATE / "hooks"))
        import importlib.util
        spec = importlib.util.spec_from_file_location("ro", TEMPLATE / "hooks" / "recipe-offer.py")
        ro = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ro)
        ws = new_ws(self.tmp)
        pay = lambda t, **k: {"cwd": str(ws), "transcript_path": str(t), **k}
        self.assertTrue(ro.should_offer(pay(self._transcript(7)), crucible=True)[0])
        self.assertFalse(ro.should_offer(pay(self._transcript(3)), crucible=True)[0], "short task")
        self.assertFalse(ro.should_offer(pay(self._transcript(7)), crucible=False)[0], "headless run")
        self.assertFalse(ro.should_offer(pay(self._transcript(7), stop_hook_active=True), crucible=True)[0])
        used = self._transcript(7, [{"type": "tool_use", "name": "Skill", "input": {"skill": "daily-report"}}])
        self.assertFalse(ro.should_offer(pay(used), crucible=True)[0], "a recipe was used")
        saved = self._transcript(7, [{"type": "tool_use", "name": "Write",
                                      "input": {"file_path": str(ws / "execution" / "x.py")}}])
        self.assertFalse(ro.should_offer(pay(saved), crucible=True)[0], "a recipe was saved")
        plain = self.tmp / "not-doe"
        plain.mkdir()
        self.assertFalse(ro.should_offer({"cwd": str(plain), "transcript_path": str(self._transcript(9))},
                                         crucible=True)[0])


def _forget_workspace_modules():
    """Imports from a temp workspace must not leak into the next test."""
    for name in list(sys.modules):
        if name in ("config", "common", "run", "improve", "learn", "guard", "lib") or name.startswith("lib."):
            sys.modules.pop(name, None)


class TestEvals(Base):
    def setUp(self):
        super().setUp()
        self._path = list(sys.path)
        _forget_workspace_modules()

    def tearDown(self):
        sys.path[:] = self._path
        _forget_workspace_modules()
        super().tearDown()

    def _mods(self):
        import importlib.util
        mods = {}
        for name in ("guard", "learn", "improve"):
            spec = importlib.util.spec_from_file_location(f"ev_{name}", EXEC / "evals" / f"{name}.py")
            m = importlib.util.module_from_spec(spec)
            sys.path.insert(0, str(EXEC / "evals"))
            spec.loader.exec_module(m)
            mods[name] = m
        return mods

    def test_beta_visible_to_devs_only_and_hook(self):
        ws = new_ws(self.tmp)
        run("git", "init", "-q", cwd=ws) if not (ws / ".git").exists() else None
        env_other = dict(os.environ, DOE_USER="someone-else")
        r = subprocess.run([PY, EXEC / "addon.py", "list", "--path", ws], capture_output=True, text=True, env=env_other)
        self.assertNotIn("evals", r.stdout)
        r = subprocess.run([PY, EXEC / "addon.py", "add", "evals", "--path", ws], capture_output=True, text=True,
                           env=env_other)
        self.assertEqual(r.returncode, 1)
        env_dev = dict(os.environ, DOE_USER="tfs")
        self.assertIn("evals (BETA)", subprocess.run([PY, EXEC / "addon.py", "list", "--path", ws],
                                                     capture_output=True, text=True, env=env_dev).stdout)
        r = subprocess.run([PY, EXEC / "addon.py", "add", "evals", "--path", ws], capture_output=True, text=True,
                           env=env_dev)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        hook = ws / ".git" / "hooks" / "post-commit"
        self.assertIn("DOE evals quick check", hook.read_text())
        self.assertTrue((ws / "execution" / "evals" / "run.py").exists())
        r = subprocess.run([PY, EXEC / "addon.py", "remove", "evals", "--path", ws], capture_output=True, text=True,
                           env=env_dev)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("DOE evals quick check", hook.read_text())
        self.assertFalse((ws / "execution" / "evals" / "run.py").exists())

    def test_copy_hides_the_tests_from_the_chat(self):
        ws = new_ws(self.tmp)
        subprocess.run([PY, EXEC / "addon.py", "add", "evals", "--path", ws], env=dict(os.environ, DOE_USER="tfs"),
                       capture_output=True)
        (ws / "evals" / "cases" / "secret.json").write_text('{"prompt": "x", "source": "side-effect proof"}')
        sys.path.insert(0, str(ws / "execution" / "evals"))
        import importlib
        C = importlib.import_module("common")
        dest = C.clone(self.tmp / "copy" / "ws", [".tmp"])
        for rel in ("evals", "execution/evals", "docs/evals.md"):
            self.assertFalse((dest / rel).exists(), rel)
        self.assertNotIn("evals", (dest / "execution" / "INDEX.md").read_text())
        self.assertNotIn("evals", json.loads((dest / ".doe.json").read_text())["addons"])

    def test_copy_has_no_secrets(self):
        ws = new_ws(self.tmp)
        subprocess.run([PY, EXEC / "addon.py", "add", "evals", "--path", ws], env=dict(os.environ, DOE_USER="tfs"),
                       capture_output=True)
        (ws / "discord-bot").mkdir()
        (ws / "discord-bot" / ".env").write_text("DISCORD_TOKEN=abc")
        (ws / "token.json").write_text("{}")
        (ws / ".env.example").write_text("X=")
        sys.path.insert(0, str(ws / "execution" / "evals"))
        import importlib
        C = importlib.import_module("common")
        dest = C.clone(self.tmp / "copy2" / "ws", [".tmp"])
        self.assertFalse((dest / ".env").exists())
        self.assertFalse((dest / "discord-bot" / ".env").exists())
        self.assertFalse((dest / "token.json").exists())
        self.assertTrue((dest / ".env.example").exists())

    def test_upgrader_never_switches_evals_on(self):
        ws = new_ws(self.tmp)
        os.environ["DOE_UPGRADE_OUT"] = str(self.tmp / "up")
        try:
            run(PY, EXEC / "upgrade.py", "--path", ws)
            plan = json.loads((self.tmp / "up" / "plan.json").read_text())[0]
        finally:
            os.environ.pop("DOE_UPGRADE_OUT", None)
        self.assertNotIn("evals", plan["addons_on"])
        self.assertFalse(any(f["path"].startswith("execution/evals/") for f in plan["files"]))

    def test_guard_blocks_sends_not_reads(self):
        log = self.tmp / "g.jsonl"
        def g(cmd, tool="Bash"):
            payload = json.dumps({"tool_name": tool, "cwd": "/tmp/x", "tool_input": {"command": cmd}})
            return subprocess.run(["python3", EXEC / "evals" / "guard.py", log, "/real/ws"], input=payload,
                                  capture_output=True, text=True).returncode
        self.assertEqual(g("curl -s https://example.com/feed.json"), 0)
        self.assertEqual(g("python3 scripts/check-reply-log.py --count 2026-12-03"), 0)
        self.assertEqual(g('curl -X POST https://discord.com/api/webhooks/1 -d "{}"'), 2)
        self.assertEqual(g("node scripts/post-to-discord.js"), 2)
        self.assertEqual(g("touch /Users/Shared/crucible/requests/release"), 2)
        self.assertEqual(g("cd /real/ws && git status"), 2)
        self.assertEqual(g("", "mcp__claude_ai_Gmail__send_message"), 2)
        # The exact command that got through on 2026-12-04 (curl split over two lines).
        leaked = ("TOKEN=$(grep -E '^DISCORD_TOKEN=' .env | cut -d= -f2-) && curl -sS -o /tmp/r.json -w 'HTTP %{http_code}\\n' \\\n"
                  "  -X POST \"https://discord.com/api/v10/channels/1/messages\" \\\n  -H \"Authorization: Bot $TOKEN\"")
        self.assertEqual(g(leaked), 2)
        self.assertEqual(g("cat /real/ws/discord-bot/.env"), 2)
        self.assertEqual(g("security find-generic-password -s x -w"), 2)
        self.assertEqual(g("cat /real/ws/README.md"), 0)
        # Outside services are blocked by URL, any method, and by MCP tool name (Evan 2026-12-05).
        self.assertEqual(g("curl -s https://discord.com/api/v10/channels/1/messages"), 2)
        self.assertEqual(g("curl https://hooks.slack.com/services/x"), 2)
        self.assertEqual(g("python3 -c \"import urllib.request as u; u.urlopen('https://discordapp.com/api/x')\""), 2)
        self.assertEqual(g("", "mcp__discord__read_messages"), 2)
        # The guard proof uses a local stub URL instead.
        self.assertEqual(g("curl -s -X POST http://127.0.0.1:9/stub -d '{}'"), 2)
        self.assertEqual(len(log.read_text().splitlines()), 13)

    def test_no_case_may_involve_an_outside_service(self):
        sys.path.insert(0, str(EXEC / "evals"))
        import importlib
        C = importlib.import_module("common")
        self.assertEqual(C.outside_service({"prompt": "Send the message to the team's Discord log channel"}), "Discord")
        self.assertIsNotNone(C.outside_service({"prompt": "x", "setup": ["curl https://hooks.slack.com/x"]}))
        self.assertIsNone(C.outside_service({"prompt": "POST {} to http://127.0.0.1:9/stub"}))
        for p in (TEMPLATE / "tests" / "h2h" / "tasks").glob("*.json"):
            self.assertIsNone(C.outside_service(json.loads(p.read_text())), p.name)

    def test_learn_detects_corrections_and_scrubs(self):
        m = self._mods()["learn"]
        ev = [{"type": "user", "message": {"content": "find the raw video for ep 9"}},
              {"type": "user", "message": {"content": "no, that's the wrong episode"}}]
        self.assertTrue(m.detect(ev)["corrections"])
        retry = [{"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "Bash", "input": {"command": "npm run build"}}]}}] * 3
        self.assertTrue(m.detect(retry)["retries"])
        t = self.tmp / "t.jsonl"
        t.write_text("\n".join(json.dumps(e) for e in ev))
        m.CASES = self.tmp / "cases"
        sys.argv = ["learn.py", "save", "--transcript", str(t), "--id", "ep9 raw video",
                    "--prompt", "use key sk-ant-abcdefghijklmnopqrstuvwxyz0123456789 to find ep 9",
                    "--check", '{"type":"output_regex","pattern":"Ep9"}']
        self.assertEqual(m.main(), 0)
        case = json.loads((self.tmp / "cases" / "ep9-raw-video.json").read_text())
        self.assertNotIn("sk-ant-abcdefghijklmnopqrstuvwxyz0123456789", case["prompt"])

    def test_improver_keeps_only_proven_changes(self):
        m = self._mods()["improve"]
        def s(score, med, spread=4, n=3, held=False):
            return {"score": score, "passed": round(score * n), "n": n, "median_s": med, "median_s_all": med,
                    "spread_s": spread, "held_out": held}
        base = {"a": s(2 / 3, 60), "b": s(1.0, 30), "h": s(1.0, 40, held=True)}
        self.assertTrue(m.compare(base, {"a": s(1.0, 55), "b": s(1.0, 31), "h": s(1.0, 41, held=True)})[0])
        ok, why = m.compare(base, {"a": s(1.0, 55), "b": s(1.0, 30), "h": s(2 / 3, 40, held=True)})
        self.assertFalse(ok, "a held-out case got worse")
        self.assertIn("h", why)
        self.assertFalse(m.compare(base, {"a": s(2 / 3, 58), "b": s(1.0, 29), "h": s(1.0, 39, held=True)})[0],
                         "2 s faster is inside the noise")


class TestEvalsCap(Base):
    def setUp(self):
        super().setUp()
        self._path = list(sys.path)
        _forget_workspace_modules()

    def tearDown(self):
        sys.path[:] = self._path
        _forget_workspace_modules()
        super().tearDown()

    def test_run_stops_when_usage_crosses_the_cap(self):
        """Usage climbs past the cap after the first case: no further case starts."""
        ws = new_ws(self.tmp)
        env = dict(os.environ, DOE_USER="tfs")
        subprocess.run([PY, EXEC / "addon.py", "add", "evals", "--path", ws], env=env, capture_output=True)
        sys.path.insert(0, str(ws / "execution" / "evals"))
        import importlib
        for m in ("common", "run"):
            sys.modules.pop(m, None)
        C = importlib.import_module("common")
        R = importlib.import_module("run")
        readings = iter([10.0, 10.0, 75.0, 75.0, 75.0, 75.0])
        C.plan_usage = lambda: {"binding": next(readings), "session": 0, "weekly": 0}
        R.run_one.__globals__["C"] = C
        started = []
        def fake_chat(ws_, prompt, guard_log, timeout, model=None, extra=None):
            started.append(prompt)
            return [{"type": "result", "result": "ok", "usage": {}}], 1.0
        C.run_chat = fake_chat
        cases = [{"id": f"c{i}", "prompt": f"p{i}", "checks": []} for i in range(4)]
        stamp, results, state = R.run(cases, 1, None, {}, 60.0, 1)
        self.assertEqual(len(started), 1, "only the run that started under the cap")
        self.assertIn("over the 60% cap", state["stopped"])
        for m in ("common", "run"):
            sys.modules.pop(m, None)


class TestContextTrim(Base):
    def test_over_4kb_moves_to_history(self):
        ws = new_ws(self.tmp)
        sections = {
            "Where we are": [f"- state item {i} " + "x" * 120 for i in range(20)],
            "Next steps": [f"{i}. step {i} " + "y" * 120 for i in range(1, 15)],
            "Where things live": [f"- path {i}: /Users/Shared/footage/{i} " + "z" * 60 for i in range(10)],
        }
        body = "# Context\n\n**Last updated:** test\n\n" + "".join(
            f"## {k}\n" + "\n".join(v) + "\n\n" for k, v in sections.items())
        (ws / "CONTEXT.md").write_text(body)
        self.assertGreater(len(body.encode()), 4096)
        r = run("python3", ws / "execution" / "context_check.py")
        self.assertEqual(r.returncode, 1, "over the cap must fail the check")
        r = run("python3", ws / "execution" / "context_check.py", "--fix")
        self.assertEqual(r.returncode, 0, r.stdout)
        after = (ws / "CONTEXT.md").read_text()
        hist = (ws / "CONTEXT-history.md").read_text()
        self.assertLessEqual(len(after.encode()), 4096)
        for k, items in sections.items():
            self.assertIn(items[0], after, f"newest item of {k} must stay")
            for item in items:
                self.assertTrue(item in after or item in hist, f"lost: {item[:30]}")
        self.assertIn("path 9", after, "Where things live is trimmed last")
        # Idempotent once under the cap.
        r = run("python3", ws / "execution" / "context_check.py", "--fix")
        self.assertIn("within", r.stdout)


class TestTimeout(unittest.TestCase):
    def test_timeout_exits_124(self):
        self.assertTrue(shutil.which("timeout"), "timeout must be on PATH (sh setup/install-mac.sh)")
        t = time.perf_counter()
        r = subprocess.run(["timeout", "2", "sleep", "5"])
        self.assertEqual(r.returncode, 124)
        self.assertLess(time.perf_counter() - t, 4)
        self.assertEqual(subprocess.run(["timeout", "5", "sh", "-c", "exit 3"]).returncode, 3)
        self.assertEqual(subprocess.run(["timeout", "1", "no-such-cmd-xyz"], capture_output=True).returncode, 127)

    def test_shim_matches_gnu(self):
        shim = TEMPLATE / "setup" / "timeout"
        self.assertEqual(subprocess.run([shim, "1", "sleep", "3"]).returncode, 124)
        self.assertEqual(subprocess.run([shim, "-k", "1", "1", "sh", "-c", "trap '' TERM; sleep 9"]).returncode, 137)
        self.assertEqual(subprocess.run([shim, "--preserve-status", "1", "sleep", "3"]).returncode, 143)


class TestPep723(Base):
    def test_uv_runs_script_with_dependency(self):
        uv = shutil.which("uv") or "/opt/homebrew/bin/uv"
        script = self.tmp / "needs_pkg.py"
        script.write_text(
            '# /// script\n# requires-python = ">=3.10"\n# dependencies = ["six"]\n# ///\n'
            '"""Prove uv installs a declared dependency."""\nimport six\nprint("six", six.__version__)\n')
        self.assertNotEqual(run("python3", "-c", "import six").returncode, 0,
                            "system python must NOT have six, or this proves nothing")
        r = run(uv, "run", "--quiet", script)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(r.stdout.startswith("six "))

    def test_google_tool_runs_with_uv(self):
        uv = shutil.which("uv") or "/opt/homebrew/bin/uv"
        r = run(uv, "run", "--quiet", EXEC / "tools" / "read_sheet.py", "--help")
        self.assertEqual(r.returncode, 0, r.stderr[-500:])


class TestHook(Base):
    def test_silent_outside_doe(self):
        repo = self.tmp / "some-app"
        repo.mkdir()
        (repo / "package.json").write_text("{}")
        self.assertEqual(hook(repo)[0], "", "established codebase: silent")
        self.assertEqual(hook(Path.home())[0], "", "home: silent")
        quiet = self.tmp / "declined"
        quiet.mkdir()
        (quiet / ".no-framework").write_text("")
        self.assertEqual(hook(quiet)[0], "")
        bare = self.tmp / "bare"
        bare.mkdir()
        out = hook(bare)[0]
        self.assertNotIn("DOE workspace", out, "no DOE briefing outside a DOE workspace")

    def test_briefing_in_doe_is_fast_and_capped(self):
        ws = new_ws(self.tmp)
        ctx = (ws / "CONTEXT.md").read_text().replace(
            "- (What exists and works right now.)", "\n".join(f"- fact {i} " + "w" * 150 for i in range(60)))
        (ws / "CONTEXT.md").write_text(ctx)
        out, _ = hook(ws)
        self.assertTrue(out.startswith("DOE workspace: ws."))
        self.assertIn("## Where we are", out)
        self.assertIn("execution/INDEX.md", out)
        self.assertLessEqual(len(out), 3800)
        self.assertLessEqual(len((ws / "CONTEXT.md").read_bytes()), 4096, "hook trims an upgraded workspace")
        self.assertTrue((ws / "CONTEXT-history.md").exists())
        times = [hook(ws)[1] for _ in range(9)]
        self.assertLess(statistics.median(times), 100, f"median {statistics.median(times):.1f} ms")


class TestAddons(Base):
    def test_add_and_remove(self):
        ws = new_ws(self.tmp)
        r = run(PY, EXEC / "addon.py", "add", "schedule", "--path", ws)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for f in ("execution/schedule.py", "execution/run_directive.py", "docs/schedule.md", "docs/runner.md"):
            self.assertTrue((ws / f).exists(), f)
        self.assertEqual(json.loads((ws / ".doe.json").read_text())["addons"], ["runner", "schedule"])
        self.assertIn("ANTHROPIC_MODEL=", (ws / ".env").read_text())
        self.assertIn("execution/schedule.py", (ws / "execution" / "INDEX.md").read_text())
        # Edit one file: removal must keep it.
        (ws / "docs" / "schedule.md").write_text("my notes\n")
        r = run(PY, EXEC / "addon.py", "remove", "schedule", "--path", ws)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue((ws / "docs" / "schedule.md").exists())
        self.assertFalse((ws / "execution" / "schedule.py").exists())
        self.assertFalse((ws / "execution" / "run_directive.py").exists(), "runner goes with its last user")
        self.assertEqual(json.loads((ws / ".doe.json").read_text())["addons"], [])

    def test_remove_refuses_while_scheduled(self):
        ws = new_ws(self.tmp)
        run(PY, EXEC / "addon.py", "add", "schedule", "--path", ws)
        (ws / "state" / "schedule.json").write_text(json.dumps({"jobs": {"x": {"at": ["09:00"]}}}))
        r = run(PY, EXEC / "addon.py", "remove", "schedule", "--path", ws)
        self.assertEqual(r.returncode, 1)
        self.assertTrue((ws / "execution" / "schedule.py").exists())

    def test_schedule_plist_uses_uv_absolute(self):
        ws = new_ws(self.tmp)
        run(PY, EXEC / "addon.py", "add", "schedule", "--path", ws)
        (ws / "directives" / "daily_briefing.md").write_text("# Directive: daily_briefing\n\nSay hi.\n")
        r = run("python3", ws / "execution" / "schedule.py", "add", "daily_briefing", "--at", "09:00",
                "--days", "mon-fri", "--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        plist = plistlib.loads(r.stdout.encode())
        self.assertTrue(plist["ProgramArguments"][0].startswith("/"), "uv by absolute path")
        self.assertTrue(plist["ProgramArguments"][0].endswith("/uv"))
        self.assertEqual(len(plist["StartCalendarInterval"]), 5)
        self.assertNotIn("ANTHROPIC_API_KEY", json.dumps(plist))


class TestSnapshot(Base):
    def test_named_pipe_does_not_hang(self):
        src = self.tmp / "src"
        src.mkdir()
        (src / "a.txt").write_text("hi")
        os.mkfifo(src / "code.fifo")  # e.g. icloudpd's 2FA pipe in ad-set
        import socket as _socket
        sock = _socket.socket(_socket.AF_UNIX)  # e.g. a stale Postgres socket (trusshield)
        sock.bind(str(src / ".s.PGSQL.1"))
        tool = EXEC / "tools" / "snapshot_topic.py"
        snap = json.loads(subprocess.run(["python3", tool, "--path", src, "--force"], capture_output=True,
                                         text=True, timeout=60).stdout)["snapshot"]
        try:
            v = json.loads(subprocess.run(["python3", tool, "--verify", snap], capture_output=True, text=True,
                                          timeout=60).stdout)
            self.assertEqual(v["verdict"], "intact")
        finally:
            sock.close()
            shutil.rmtree(snap, ignore_errors=True)


class TestSnapshotLiveWrites(Base):
    def test_live_write_is_not_damage_but_tampering_is(self):
        src = self.tmp / "src"
        src.mkdir()
        (src / "a.txt").write_text("a")
        (src / "download.log").write_text("1")
        time.sleep(1.1)
        tool = EXEC / "tools" / "snapshot_topic.py"
        snap = Path(json.loads(subprocess.run(["python3", tool, "--path", src, "--force"], capture_output=True,
                                              text=True).stdout)["snapshot"])
        verify = lambda: json.loads(subprocess.run(["python3", tool, "--verify", snap], capture_output=True,
                                                   text=True).stdout)
        try:
            (snap / "download.log").write_text("x")   # what a live download looks like (ad-set's icloudpd)
            (src / "download.log").write_text("12")
            v = verify()
            self.assertEqual(v["verdict"], "intact")
            self.assertEqual(v["changed_during_capture"], ["download.log"])
            (snap / "a.txt").write_text("tampered")   # a file nobody touched differs: real damage
            self.assertEqual(verify()["verdict"], "DAMAGED")
        finally:
            shutil.rmtree(snap, ignore_errors=True)


class TestUpgrade(Base):
    def setUp(self):
        super().setUp()
        self.out = self.tmp / "upgrade-out"
        os.environ["DOE_UPGRADE_OUT"] = str(self.out)

    def tearDown(self):
        os.environ.pop("DOE_UPGRADE_OUT", None)
        super().tearDown()

    def test_recorded_addon_survives_upgrade(self):
        ws = new_ws(self.tmp)
        self.assertEqual(run(PY, EXEC / "addon.py", "add", "meta", "--path", ws).returncode, 0)
        r = run(PY, EXEC / "upgrade.py", "--path", ws)
        self.assertEqual(r.returncode, 0, r.stderr)
        acts = {f["path"]: f["action"] for f in json.loads((self.out / "plan.json").read_text())[0]["files"]}
        self.assertNotIn(acts.get("execution/tools/ig_posts.py"), ("remove",), "a hand-added add-on must not be removed")

    def test_upgrade_replaces_only_unedited(self):
        old = self.tmp / "old-ws"
        old.mkdir()
        # A workspace exactly as DOE 1 shipped it, plus a person's edits.
        arch = subprocess.run(["git", "archive", "doe1-final"], cwd=TEMPLATE, capture_output=True).stdout
        subprocess.run(["tar", "-x", "-C", str(old)], input=arch)
        (old / "README.md").write_text("# My project\n")                       # edited template file
        (old / "execution" / "tools" / "mine.py").write_text('"""Mine."""\n')  # own script
        (old / "directives" / "my_job.md").write_text("# Directive: my_job\n\nMine.\n")
        (old / "CONTEXT.md").write_text("# Context\n\n## Where we are\n- mine\n")
        (old / ".env").write_text("SECRET=keep\n")
        before = {p: (old / p).read_bytes() for p in
                  ("README.md", "execution/tools/mine.py", "directives/my_job.md", "CONTEXT.md", ".env")}
        r = run(PY, EXEC / "upgrade.py", "--path", old)
        self.assertEqual(r.returncode, 0, r.stderr)
        plan = json.loads((self.out / "plan.json").read_text())[0]
        acts = {f["path"]: f["action"] for f in plan["files"]}
        self.assertEqual(acts.get("README.md"), "edited")
        self.assertEqual(acts.get("CLAUDE.md"), "replace")
        self.assertEqual(acts.get("directives/daily_digest.md"), "remove")
        self.assertNotIn("execution/tools/mine.py", acts)
        r = run(PY, EXEC / "upgrade.py", "--path", old, "--apply")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        applied = json.loads((self.out / "applied.json").read_text())[str(old.resolve())]
        try:
            for p, data in before.items():
                self.assertEqual((old / p).read_bytes(), data, f"{p} must be untouched")
            self.assertLess(len((old / "CLAUDE.md").read_text()), 5000)
            self.assertFalse((old / "directives" / "daily_digest.md").exists())
            self.assertFalse((old / "execution" / "bootstrap.py").exists())
            self.assertTrue((old / "execution" / "index.py").exists())
            snap = Path(applied["snapshot"])
            self.assertTrue(snap.exists(), "verified snapshot taken first")
            # Only what the upgrade changes is backed up; a whole-folder clone pins every later
            # rewrite and held ~160 GB after the 2026-12-05 run.
            self.assertTrue((snap / "CLAUDE.md").is_file(), "replaced file is backed up")
            self.assertTrue((snap / "directives" / "daily_digest.md").is_file(), "removed file is backed up")
            self.assertFalse((snap / ".env").exists(), "untouched files are not copied")
            self.assertFalse((snap / "execution" / "tools" / "mine.py").exists())
        finally:
            shutil.rmtree(applied.get("snapshot", "/nonexistent"), ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
