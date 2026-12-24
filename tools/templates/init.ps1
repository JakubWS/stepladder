<#
.SYNOPSIS
  init.ps1 - ONE command that verifies everything before the plan is approved and before `flow start`.

.DESCRIPTION
  Lives in the project root. Run it from there (PowerShell 5.1 or 7):
      .\init.ps1            verify only (use it before showing the plan to the user)
      .\init.ps1 -Start     verify, and when everything passed run `flow start` (not together with -SkipProbe)
  When the execution policy refuses the script (Restricted, or a copied/unzipped file marked from the internet):
      powershell -NoProfile -ExecutionPolicy Bypass -File .\init.ps1 [-Start]
  It checks, in this order, and stops the run with exit code 1 on any FAIL:
    1. layout, python, git (repository, identity, remote, a base commit);
    2. tracked files missing from the working tree (a broken copy or unzip: restore them);
    3. a clean working tree (a WARN while planning, a FAIL with -Start: the autopilot needs a clean tree);
    4. `flow doctor --probe`  (toolchain, model endpoints, escalation/advisor CLI, config);
    5. `flow ready`           (lint, baseline build + tests on THIS machine, red-checks; a vulnerable
                               NuGet/npm package that breaks the build shows up here, not after the start);
    6. the PROJECT CHECKS block below (the architect adds the checks this stack/project needs);
    7. `flow status`          (which phase is next).
  It NEVER approves the plan (only the user does: `flow plan-approve`), never pushes and handles no secrets.
  On a pass it writes tmp/flow/init-ok.json (HEAD + clean flag); `flow doctor` reports whether it is current.

  The ARCHITECT owns this file: keep the generic part, fill the PROJECT CHECKS block, run the script until it
  passes, commit it. Keep the file ASCII-only (Windows PowerShell 5.1 reads BOM-less files in the ANSI code page).
#>
[CmdletBinding()]
param(
    [switch]$Start,
    [switch]$SkipProbe
)

if ($Start -and $SkipProbe) { Write-Host 'FAIL -Start cannot be combined with -SkipProbe: the model endpoints must be probed before a start.'; exit 1 }

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Continue'   # native stderr must not terminate the script; exit codes are checked explicitly
Set-Location -LiteralPath $PSScriptRoot

$script:Results = @()

function Add-Result([string]$Level, [string]$Name, [string]$Detail) {
    $script:Results += [pscustomobject]@{ Level = $Level; Name = $Name; Detail = $Detail }
    Write-Host ('{0,-4} {1}: {2}' -f $Level, $Name, $Detail)
}

function Invoke-Native([string]$Exe, [string[]]$Arguments) {
    $out = & $Exe @Arguments 2>&1 | ForEach-Object { "$_" }
    [pscustomobject]@{ Code = $LASTEXITCODE; Lines = @($out) }
}

# stdout only, for queries whose output is data (a stderr warning must not be read as a file name)
function Invoke-GitQuery([string[]]$Arguments) {
    $out = & git @Arguments 2>$null | ForEach-Object { "$_" }
    [pscustomobject]@{ Code = $LASTEXITCODE; Lines = @($out | Where-Object { $_ }) }
}

function Show-Matching($Lines, [string]$Pattern, [int]$Max = 12) {
    @($Lines | Where-Object { $_ -match $Pattern } | Select-Object -First $Max) | ForEach-Object { Write-Host "       $_" }
}

$flow = 'AGENT/tools/flow.py'

# ---- 1. layout, python, git --------------------------------------------------
if (Test-Path -LiteralPath $flow) { Add-Result 'OK' 'layout' 'AGENT/tools/flow.py found' }
else { Add-Result 'FAIL' 'layout' 'AGENT/tools/flow.py is missing: run install.py for this project' }

$py = Get-Command python -ErrorAction SilentlyContinue
if ($py) {
    $v = Invoke-Native 'python' @('--version')
    $vl = [string]($v.Lines | Select-Object -First 1)
    if ($v.Code -eq 0 -and $vl -match 'Python 3') { Add-Result 'OK' 'python' $vl }
    else { Add-Result 'FAIL' 'python' "python does not run ($vl): install Python 3 (the Windows Store stub does not count)"; $py = $null }
}
else { Add-Result 'FAIL' 'python' 'not in PATH' }

$git = Get-Command git -ErrorAction SilentlyContinue
if (-not $git) { Add-Result 'FAIL' 'git' 'not in PATH' }
elseif ((Invoke-GitQuery @('rev-parse', '--is-inside-work-tree')).Code -ne 0) { Add-Result 'FAIL' 'git' 'not a git repository' }
else {
    $head = Invoke-GitQuery @('rev-parse', '--verify', '-q', 'HEAD')
    if ($head.Code -eq 0) { Add-Result 'OK' 'git' 'repository with a base commit' }
    else { Add-Result 'FAIL' 'git' 'no commit yet (the autopilot needs a base commit)' }
    $name = (Invoke-GitQuery @('config', 'user.name')).Lines -join ''
    $mail = (Invoke-GitQuery @('config', 'user.email')).Lines -join ''
    if ($name -and $mail) { Add-Result 'OK' 'git identity' 'user.name/email set' }
    else { Add-Result 'FAIL' 'git identity' 'user.name/user.email not set (the autopilot commits)' }
    if ((Invoke-GitQuery @('remote')).Lines -join '') { Add-Result 'OK' 'git remote' 'configured' }
    else { Add-Result 'WARN' 'git remote' 'none (nothing can be pushed)' }

    # ---- 2. tracked files missing from the working tree ----------------------
    $q = Invoke-GitQuery @('ls-files', '--deleted')
    $gone = @($q.Lines)
    if ($q.Code -ne 0) { Add-Result 'FAIL' 'tracked files' 'git ls-files failed' }
    elseif ($gone.Count -gt 0) {
        Add-Result 'FAIL' 'tracked files missing' ("{0} file(s) are in git but not on disk, e.g. {1}. Restore: git checkout -- <path> (do NOT commit the deletion)" -f $gone.Count, (($gone | Select-Object -First 3) -join ', '))
    }
    else { Add-Result 'OK' 'tracked files' 'none missing from the working tree' }

    # ---- 3. clean working tree -----------------------------------------------
    $q = Invoke-GitQuery @('status', '--porcelain')
    $dirtyLines = @($q.Lines)
    if ($q.Code -ne 0) { Add-Result 'FAIL' 'working tree' 'git status failed' }
    elseif ($dirtyLines.Count -gt 0) {
        $lvl = if ($Start) { 'FAIL' } else { 'WARN' }
        Add-Result $lvl 'working tree' ('{0} uncommitted change(s); commit them before "flow start" (the autopilot needs a clean tree)' -f $dirtyLines.Count)
        $dirtyLines | Select-Object -First 8 | ForEach-Object { Write-Host "       $_" }
    }
    else { Add-Result 'OK' 'working tree' 'clean' }
}

# ---- 4. flow doctor ----------------------------------------------------------
if ((Test-Path -LiteralPath $flow) -and $py) {
    $dargs = @($flow, 'doctor'); if (-not $SkipProbe) { $dargs += '--probe' }
    $d = Invoke-Native 'python' $dargs
    Show-Matching $d.Lines '^(FAIL|WARN) '
    $last = $d.Lines | Where-Object { $_ -match '^DOCTOR: ' } | Select-Object -Last 1
    if ($last -and $last -match 'fail=0' -and $d.Code -eq 0) { Add-Result 'OK' 'flow doctor' $last }
    else { Add-Result 'FAIL' 'flow doctor' ([string]$last + ' (see the FAIL lines above; full output: python AGENT/tools/flow.py doctor --probe)') }

    # ---- 5. flow ready (lint + baseline + red-checks) --------------------------
    $r = Invoke-Native 'python' @($flow, 'ready')
    Show-Matching $r.Lines '^(FAIL|WARN) '
    $rl = $r.Lines | Where-Object { $_ -match '^READY: ' } | Select-Object -Last 1
    if ($rl -and $rl -match '^READY: PASS' -and $r.Code -eq 0) { Add-Result 'OK' 'flow ready' $rl }
    else {
        Add-Result 'FAIL' 'flow ready' ([string]$rl + ' (baseline build/tests, lint or a red-check failed)')
        Show-Matching $r.Lines 'error|FAIL|RESULT:' 10
    }
}

# ---- 6. PROJECT CHECKS (the architect fills this in) ----------------------------
# Add everything this project needs that the generic checks above cannot know, one Add-Result per check
# ('OK' / 'WARN' / 'FAIL'). Examples (delete what does not apply, add what does):
#   - toolchain versions:      $v = Invoke-Native 'dotnet' @('--version')
#   - dependency audit:        Invoke-Native 'dotnet' @('list', 'package', '--vulnerable', '--include-transitive')   (npm audit, pip-audit)
#   - required CLIs/env names: Get-Command gemini; [Environment]::GetEnvironmentVariable('NAME') -- check the NAME only, never print a value
#   - reachable services:      the model endpoint is already probed by `flow doctor --probe`
# PROJECT-CHECKS-BEGIN
# PROJECT-CHECKS-END

# ---- 7. phase -------------------------------------------------------------
if ((Test-Path -LiteralPath $flow) -and $py) {
    $s = Invoke-Native 'python' @($flow, 'status')
    Show-Matching $s.Lines '^(PHASE|DO|CMD):' 4
}

# ---- verdict -----------------------------------------------------------------
$fails = @($script:Results | Where-Object { $_.Level -eq 'FAIL' }).Count
$warns = @($script:Results | Where-Object { $_.Level -eq 'WARN' }).Count
if ($fails -eq 0) {
    try {
        # the baseline build/tests of `flow ready` may have changed the tree: look again now
        $h = (Invoke-GitQuery @('rev-parse', 'HEAD')).Lines | Select-Object -First 1
        $st = Invoke-GitQuery @('status', '--porcelain')
        $clean = ($st.Code -eq 0 -and @($st.Lines).Count -eq 0)
        New-Item -ItemType Directory -Force -Path 'tmp/flow' | Out-Null
        @{ head = [string]$h; clean = [bool]$clean; probed = (-not $SkipProbe); time = (Get-Date).ToString('s'); warns = $warns } |
            ConvertTo-Json | Set-Content -Encoding ASCII -Path 'tmp/flow/init-ok.json'
    }
    catch { Write-Host "WARN could not write tmp/flow/init-ok.json: $($_.Exception.Message)" }
}
Write-Host ("INIT: {0} fail={1} warn={2}" -f $(if ($fails) { 'FAIL' } else { 'PASS' }), $fails, $warns)
if ($fails -gt 0) {
    # one line in the flow-issues journal (tmp/flow/flow-issues.md) so the template can learn from what blocked the start
    if ((Test-Path -LiteralPath $flow) -and $py) {
        $why = (@($script:Results | Where-Object { $_.Level -eq 'FAIL' } | ForEach-Object { "$($_.Name): $($_.Detail)" }) -join ' | ')
        & python $flow issue --kind INIT --text $why 2>$null | Out-Null
    }
    exit 1
}

if ($Start) {
    Write-Host 'Starting the autopilot (it refuses to start while the plan is not approved by the user).'
    & python $flow start
    exit $LASTEXITCODE
}
Write-Host 'Next: show the plan to the user; only after their explicit OK run: python AGENT/tools/flow.py plan-approve'
exit 0
