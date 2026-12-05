<#
    SessionStart hook: say so when this folder is not a DOE workspace.

    The Windows twin of shared/doe-guard.py on the mini. It is PowerShell rather
    than Python on purpose: a hook that fails is worse than a rule that goes
    unenforced, and PowerShell is always present on Windows while Python may not
    be. It also cannot share the mini's settings.json entry, because that one is
    POSIX shell (`2>/dev/null || true`, `python3`), none of which is valid here.

    It NEVER creates or modifies anything — it only prints a sentence, which
    Claude Code injects as session context. Opening a repo to read it stays clean.

    Silence a folder with a `.no-framework` file (`.no-doe` also works, it predates
    the rename). Established codebases are skipped
    automatically: the target is a bare new folder, not every repo you open.
#>

$ErrorActionPreference = 'SilentlyContinue'

try {
    # Claude Code hands the hook a JSON payload on stdin carrying `cwd`.
    $root = $null
    try {
        $raw = [Console]::In.ReadToEnd()
        if ($raw) { $root = ($raw | ConvertFrom-Json).cwd }
    }
    catch { }
    if (-not $root) { $root = (Get-Location).Path }
    if (-not (Test-Path $root)) { exit 0 }

    $dir  = Get-Item -LiteralPath $root
    $name = $dir.Name

    # Never nag in a home directory or at a drive root.
    if ($dir.FullName -eq $env:USERPROFILE -or -not $dir.Parent) { exit 0 }
    # Both names: .no-doe predates the rename and must keep working.
    if ((Test-Path (Join-Path $root '.no-framework')) -or (Test-Path (Join-Path $root '.no-doe'))) { exit 0 }

    # Marker sets, same rule as the mini: every marker in a set must be present,
    # because `directives/` alone is too weak — plenty of repos have one.
    #
    # Read from the registry so a new framework needs no edit here — the whole
    # point of framework.json is that the registry is data. The built-in map is
    # a fallback for a machine with no registry checkout: a guard must never
    # depend on another folder existing.
    $frameworks = @{
        doe = @('directives', 'execution\config.py')
        iae = @('sources', 'findings', 'check_iae.py')
    }
    $registry = Join-Path $env:USERPROFILE '.frameworks\frameworks'
    if (Test-Path $registry) {
        foreach ($entry in (Get-ChildItem $registry -Directory -ErrorAction SilentlyContinue)) {
            $manifest = Join-Path $entry.FullName 'framework.json'
            if (-not (Test-Path $manifest)) { continue }
            try {
                $spec = Get-Content $manifest -Raw | ConvertFrom-Json
                if ($spec.name -and $spec.markers) { $frameworks[$spec.name] = @($spec.markers) }
            }
            catch { }
        }
    }
    foreach ($fw in $frameworks.Keys) {
        $all = $true
        foreach ($m in $frameworks[$fw]) {
            if (-not (Test-Path (Join-Path $root $m))) { $all = $false; break }
        }
        if ($all) {
            if ($fw -eq 'doe') {
                # DOE briefing, same as hooks/framework-guard.py on the mini: the
                # live CONTEXT.md sections plus execution/INDEX.md, capped. Read-only
                # here; the mini's hook also trims and re-indexes.
                $parts = @("DOE workspace: $name. From CONTEXT.md (update it when you finish a chunk of work):")
                $ctx = Join-Path $root 'CONTEXT.md'
                if (Test-Path $ctx) {
                    $text = Get-Content $ctx -Raw -Encoding UTF8
                    $caps = [ordered]@{ 'where we are' = 1300; 'next steps' = 900; 'where things live' = 800 }
                    $secs = @{}
                    foreach ($m in [regex]::Matches($text, '(?ms)^## ([^\r\n]+)\r?\n(.*?)(?=^## |\z)')) {
                        $secs[$m.Groups[1].Value.Trim().ToLower()] = $m.Groups[2].Value.Trim()
                    }
                    foreach ($k in $caps.Keys) {
                        $hit = $secs.Keys | Where-Object { $_.StartsWith($k) } | Select-Object -First 1
                        if ($hit) {
                            $body = $secs[$hit]
                            if ($body.Length -gt $caps[$k]) { $body = $body.Substring(0, $caps[$k]) + "`n... (more in CONTEXT.md)" }
                            $parts += "## $((Get-Culture).TextInfo.ToTitleCase($k))`n$body"
                        }
                    }
                    if ((Get-Item $ctx).Length -gt 4096) { $parts += "CONTEXT.md is over the 4 KB cap; run: python execution/context_check.py --fix" }
                }
                $idx = Join-Path $root 'execution\INDEX.md'
                if (Test-Path $idx) {
                    $lines = (Get-Content $idx -Encoding UTF8 | Where-Object { $_ -match '^(- |## )' }) -join "`n"
                    if ($lines.Length -gt 1500) { $lines = $lines.Substring(0, 1500) + "`n... (more in execution/INDEX.md)" }
                    $parts += "## execution/INDEX.md (check here before writing a script)`n$lines"
                }
                $out = $parts -join "`n`n"
                if ($out.Length -gt 3800) { $out = $out.Substring(0, 3800) }
                Write-Output $out
            }
            exit 0
        }
    }

    $established = @(
        'package.json', 'pyproject.toml', 'Cargo.toml', 'go.mod', 'pom.xml',
        'Gemfile', 'composer.json', 'CMakeLists.txt', 'setup.py', 'requirements.txt'
    )
    foreach ($f in $established) {
        if (Test-Path (Join-Path $root $f)) { exit 0 }
    }

    if (Test-Path (Join-Path $root '.git')) {
        $count = 0
        try { $count = [int](git -C $root rev-list --count HEAD 2>$null) } catch { }
        if ($count -ge 5) { exit 0 }
    }

    $names = (($frameworks.Keys | Sort-Object) -join ', ')
    Write-Output ("FRAMEWORK: $name has no framework applied. The rule is that project " +
        "folders are built from a template, not by a bare mkdir. Available: $names " +
        "— doe structures work (automations, scripts, steps to run); iae structures " +
        "thinking (reading sources, reaching a defensible conclusion); bpo structures " +
        "delivery (claiming an outcome you measured the start of). " +
        "Before starting work here, offer the one that fits and say why; " +
        "ask rather than guess if it is not obvious. Applying one is additive and " +
        "never restructures what is already there. If the user declines, suggest a " +
        ".no-framework file to silence this folder for good.")
}
catch {
    # Fail open, always. Never block a session from starting.
}
exit 0
