# flaui_driver.ps1 - UI-automation driver for `flow proof`, built on FlaUI (UIA3). Windows PowerShell 5.1 or PowerShell 7. Pure ASCII.
#
#   flaui_driver.ps1 SCENARIO.json RESULT.json EVIDENCE_DIR     run one scenario (contract: tools/flowlib/proof.py)
#   flaui_driver.ps1 probe                                      print 'PROBE: OK ...' / 'PROBE: FAIL ...' (FlaUI loadable? desktop readable?)
#
# STATUS: written without access to Windows. Verify with `flow proof --selfcheck` (demo app + two demo scenarios) before trusting it.
#
# Rules this driver keeps:
#   - It ALWAYS writes RESULT.json and exits 0. FAIL = the application does not behave as the scenario says; ERROR = the proof itself
#     could not run (no FlaUI, no interactive desktop, a scenario the driver cannot execute): ERROR never becomes a fix step.
#   - Controls are found by AutomationId (Name as a fallback), every wait is a poll with a timeout - there are no fixed sleeps.
#   - Only windows of the started process and its children count (a foreign window with the same title cannot satisfy a scenario).
#   - Click uses the UIA Invoke pattern (no mouse movement) unless the target says "mouse": true. A button whose handler opens a MODAL
#     dialog can block Invoke: give that target "mouse": true.
#   - On a failure it dumps the UI tree as TEXT (tree-<n>.txt: the local model cannot look at screenshots) and a screenshot.
#   - The scenario has its own deadline a little before the orchestrator's timeout, so a hang is reported as kind 'timeout' with evidence.
#   - The application and every process it started are always killed before the driver returns.

param(
    [Parameter(Position = 0)][string]$Scenario = '',
    [Parameter(Position = 1)][string]$ResultPath = '',
    [Parameter(Position = 2)][string]$Evidence = ''
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 2.0

$script:T0 = [DateTime]::UtcNow
$script:Limit = [DateTime]::MaxValue
$script:TimeoutSec = 180
$script:CurAction = 0
$script:LastErr = ''
$script:Actions = New-Object System.Collections.ArrayList
$script:EvidenceFiles = New-Object System.Collections.ArrayList
$script:Proc = $null
$script:Tree = @{}
$script:TreeAt = [DateTime]::MinValue
$script:Win = $null
$script:Automation = $null
$script:CF = $null
$script:Desktop = $null
$script:FlaUiDir = ''
$script:ExitCode = $null
$script:Closed = $false

function Prop($o, $name, $default = $null) {
    if ($null -eq $o) { return $default }
    $p = $o.PSObject.Properties[$name]
    if ($null -eq $p) { return $default }
    return $p.Value
}

function Has($o, $name) {
    return ($null -ne $o) -and ($null -ne $o.PSObject.Properties[$name])
}

function Fail($kind, $n, $msg) {
    throw ('FLOWFAIL|' + $kind + '|' + $n + '|' + $msg)
}

function Is-Flow($err) {
    return ([string]$err.Exception.Message).StartsWith('FLOWFAIL|')
}

function Clip($s, $n) {
    $s = [string]$s
    $s = $s -replace '[\r\n]+', ' '
    if ($s.Length -gt $n) { return $s.Substring(0, $n) + '...' }
    return $s
}

function Norm($v) {
    if ($v -is [bool]) { return $v.ToString().ToLower() }
    if ($null -eq $v) { return '' }
    return [string]$v
}

function To-Target($t) {
    if ($t -is [string]) { return [pscustomobject]@{ id = $t } }
    return $t
}

function Label($t) {
    $id = Prop $t 'id'
    if ($id) { return [string]$id }
    return [string](Prop $t 'name' '?')
}

function Write-Result($status, $kind, $message, $failed) {
    if (-not $ResultPath) { return }
    $o = [ordered]@{
        status        = $status
        kind          = $kind
        message       = $message
        failed_action = $failed
        actions       = @($script:Actions)
        evidence      = @($script:EvidenceFiles)
        app_exit_code = $script:ExitCode
        driver        = 'flaui'
    }
    $json = ConvertTo-Json -InputObject $o -Depth 6
    [System.IO.File]::WriteAllText($ResultPath, $json, (New-Object System.Text.UTF8Encoding($false)))
}

function Check-Deadline($n) {
    if ([DateTime]::UtcNow -gt $script:Limit) {
        Fail 'timeout' $n ('the scenario time limit of ' + $script:TimeoutSec + 's is nearly used up (the application or a dialog hangs, or the waits add up)')
    }
}

# ---------------------------------------------------------------- FlaUI
# Every DLL is looked up on its own: FLOW_FLAUI_DIR, tools/proof/lib, then the NuGet cache (each DLL lives in its own package there).
function Find-Dll($file, $pkg) {
    $dirs = New-Object System.Collections.ArrayList
    if ($env:FLOW_FLAUI_DIR) { [void]$dirs.Add($env:FLOW_FLAUI_DIR) }
    [void]$dirs.Add((Join-Path $PSScriptRoot 'lib'))
    foreach ($d in $dirs) {
        $p = Join-Path $d $file
        if (Test-Path -LiteralPath $p) { return $p }
    }
    if ($env:USERPROFILE) {
        $root = Join-Path $env:USERPROFILE (Join-Path '.nuget\packages' $pkg)
        if (Test-Path -LiteralPath $root) {
            $hits = @(Get-ChildItem -LiteralPath $root -Recurse -Filter $file -ErrorAction SilentlyContinue | Sort-Object FullName -Descending)
            foreach ($rx in @('[\\/]lib[\\/]net4\d*[\\/]', '[\\/]lib[\\/]netstandard')) {
                foreach ($h in $hits) { if ($h.FullName -match $rx) { return $h.FullName } }
            }
        }
    }
    return $null
}

# '' when FlaUI is loaded and UI Automation is started, else the reason why it is not available.
function Initialize-FlaUi {
    $core = Find-Dll 'FlaUI.Core.dll' 'flaui.core'
    $uia3 = Find-Dll 'FlaUI.UIA3.dll' 'flaui.uia3'
    if ((-not $core) -or (-not $uia3)) {
        return 'FlaUI.Core.dll / FlaUI.UIA3.dll not found (set proof.flaui_dir in AGENT/flow.json or env FLOW_FLAUI_DIR; see tools/proof/README.md)'
    }
    try {
        $interop = Find-Dll 'Interop.UIAutomationClient.dll' 'interop.uiautomationclient'
        if ($interop) { [void][System.Reflection.Assembly]::LoadFrom($interop) }
        [void][System.Reflection.Assembly]::LoadFrom($core)
        [void][System.Reflection.Assembly]::LoadFrom($uia3)
        $script:Automation = New-Object FlaUI.UIA3.UIA3Automation
        $script:CF = $script:Automation.ConditionFactory
        $script:Desktop = $script:Automation.GetDesktop()
    } catch {
        return ('FlaUI could not be loaded or started from ' + (Split-Path -Parent $core) + ': ' + (Clip $_.Exception.Message 300))
    }
    $script:FlaUiDir = Split-Path -Parent $core
    return ''
}

function Test-Desktop {
    if (-not [Environment]::UserInteractive) {
        return 'this process is not in an interactive window station (service or scheduled task without a desktop)'
    }
    try { $n = @($script:Desktop.FindAllChildren()).Count } catch { return ('UI Automation cannot read the desktop: ' + $_.Exception.Message) }
    if ($n -lt 1) { return 'UI Automation sees no top-level windows: the session is locked or disconnected' }
    return ''
}

# ---------------------------------------------------------------- the application's process tree
# PID -> creation time of the started process and everything it started (children, grandchildren, orphans). Remembered, because once
# the root has exited taskkill /T can no longer find its children. The creation time protects against a reused PID.
function Snapshot-Tree($force = $false) {
    if ($null -eq $script:Proc) { return }
    if ((-not $force) -and (([DateTime]::UtcNow - $script:TreeAt).TotalMilliseconds -lt 1000)) { return }
    $script:TreeAt = [DateTime]::UtcNow
    try {
        $all = @(Get-CimInstance -ClassName Win32_Process -Property ProcessId, ParentProcessId, CreationDate -ErrorAction Stop)
        $rootId = [int]$script:Proc.Id
        if (-not $script:Tree.ContainsKey($rootId)) {
            foreach ($p in $all) { if ([int]$p.ProcessId -eq $rootId) { $script:Tree[$rootId] = $p.CreationDate } }
        }
        do {
            $grew = $false
            foreach ($p in $all) {
                $id = [int]$p.ProcessId
                $parent = [int]$p.ParentProcessId
                if ((-not $script:Tree.ContainsKey($id)) -and $script:Tree.ContainsKey($parent) -and ($p.CreationDate -ge $script:Tree[$parent])) {
                    $script:Tree[$id] = $p.CreationDate
                    $grew = $true
                }
            }
        } while ($grew)
    } catch { }
}

function Tree-Pids {
    Snapshot-Tree
    $ids = @($script:Tree.Keys)
    if (($null -ne $script:Proc) -and ($ids -notcontains [int]$script:Proc.Id)) { $ids += [int]$script:Proc.Id }
    return $ids
}

function Kill-Tree($processId) {
    try { & taskkill.exe /PID $processId /T /F 2>&1 | Out-Null } catch { }
}

function Stop-Tree {
    if ($null -eq $script:Proc) { return }
    Snapshot-Tree $true
    try { if (-not $script:Proc.HasExited) { Kill-Tree $script:Proc.Id } } catch { }
    try {
        $now = @{}
        foreach ($p in @(Get-CimInstance -ClassName Win32_Process -Property ProcessId, CreationDate -ErrorAction Stop)) { $now[[int]$p.ProcessId] = $p.CreationDate }
        foreach ($id in @($script:Tree.Keys)) {
            if ($now.ContainsKey($id) -and ($now[$id] -eq $script:Tree[$id])) { Stop-Process -Id $id -Force -ErrorAction SilentlyContinue }
        }
    } catch { }
}

function Test-Exited {
    if ($null -eq $script:Proc) { return $false }
    try { return [bool]$script:Proc.HasExited } catch { return $false }
}

# The application died by itself (not through close_app): say so instead of 'element not found' five seconds later.
function Assert-Alive($n) {
    if ((-not $script:Closed) -and (Test-Exited)) {
        try { $script:ExitCode = $script:Proc.ExitCode } catch { }
        Fail 'app_exited' $n ('the application exited with code ' + $script:ExitCode + ' while the scenario was running')
    }
}

# ---------------------------------------------------------------- finding things
function Window-Matches($w, $title, $match) {
    $n = ''
    try { $n = [string]$w.Properties.Name.ValueOrDefault } catch { }
    if ($match -eq 'equals') { return ($n -eq $title) }
    if ($match -eq 'regex') {
        try { return ($n -match $title) } catch { Fail 'driver' $script:CurAction ('the window title pattern ''' + $title + ''' is not a valid regular expression') }
    }
    return ($n.IndexOf($title, [System.StringComparison]::OrdinalIgnoreCase) -ge 0)
}

# A window of the application's own process tree whose title matches; $null after $timeoutMs (0 = look once).
function Find-Window($title, $timeoutMs, $match = 'contains') {
    $deadline = [DateTime]::UtcNow.AddMilliseconds($timeoutMs)
    $wt = [FlaUI.Core.Definitions.ControlType]::Window
    while ($true) {
        $mine = @(Tree-Pids)
        $cands = New-Object System.Collections.ArrayList
        try { foreach ($w in @($script:Desktop.FindAllChildren($script:CF.ByControlType($wt)))) { [void]$cands.Add($w) } } catch { }
        if ($script:Win) {
            try { foreach ($w in @($script:Win.FindAllDescendants($script:CF.ByControlType($wt)))) { [void]$cands.Add($w) } } catch { }
        }
        foreach ($w in $cands) {
            if (-not (Window-Matches $w $title $match)) { continue }
            $wp = 0
            try { $wp = [int]$w.Properties.ProcessId.ValueOrDefault } catch { }
            if ($mine -contains $wp) { return $w }
        }
        if ([DateTime]::UtcNow -ge $deadline) { return $null }
        Start-Sleep -Milliseconds 150
    }
}

function Find-Container($t) {
    $in = Prop $t 'in'
    if (-not $in) { return $script:Win }
    $w = Find-Window ([string]$in) 0
    if ($w) { return $w }
    return $script:Win.FindFirstDescendant($script:CF.ByAutomationId([string]$in))
}

function Find-Element($t, $timeoutSec) {
    $type = Prop $t 'type'
    $ct = $null
    if ($type) {
        try { $ct = [Enum]::Parse([FlaUI.Core.Definitions.ControlType], [string]$type, $true) }
        catch { Fail 'driver' $script:CurAction ('unknown control type ''' + $type + ''' in the scenario (use a FlaUI ControlType name such as Button, Edit, CheckBox)') }
    }
    $deadline = [DateTime]::UtcNow.AddSeconds($timeoutSec)
    while ($true) {
        try {
            $root = Find-Container $t
            if ($root) {
                $id = Prop $t 'id'
                $name = Prop $t 'name'
                $cond = $null
                if ($id) { $cond = $script:CF.ByAutomationId([string]$id) } elseif ($name) { $cond = $script:CF.ByName([string]$name) }
                if ($ct -and $cond) { $cond = $cond.And($script:CF.ByControlType($ct)) }
                if ($cond) {
                    $idx = [int](Prop $t 'index' 0)
                    if ($idx -gt 0) {
                        $all = @($root.FindAllDescendants($cond))
                        if ($all.Count -gt $idx) { return $all[$idx] }
                    } else {
                        $el = $root.FindFirstDescendant($cond)
                        if ($el) { return $el }
                    }
                }
            }
        } catch {
            if (Is-Flow $_) { throw }
            $script:LastErr = Clip $_.Exception.Message 160
        }
        if ([DateTime]::UtcNow -ge $deadline) { return $null }
        Start-Sleep -Milliseconds 150
    }
}

function Err-Hint {
    if ($script:LastErr) { return (' (last UI Automation error: ' + $script:LastErr + ')') }
    return ''
}

function Need-Element($rawTarget, $n) {
    $t = To-Target $rawTarget
    $el = Find-Element $t 5
    if (-not $el) {
        Assert-Alive $n
        Fail 'not_found' $n ('no element with AutomationId/Name ''' + (Label $t) + ''' found within 5s' + (Err-Hint))
    }
    return $el
}

# ---------------------------------------------------------------- reading properties
function Get-Prop($el, $prop) {
    if ($prop -eq 'exists') { return $true }
    if ($prop -eq 'name') { return [string]$el.Properties.Name.ValueOrDefault }
    if ($prop -eq 'text' -or $prop -eq 'value') {
        $v = $null
        try { if ($el.Patterns.Value.IsSupported) { $v = [string]$el.Patterns.Value.Pattern.Value.ValueOrDefault } } catch { }
        if ($prop -eq 'value') {
            if ($null -ne $v) { return $v }
            try { if ($el.Patterns.RangeValue.IsSupported) { return [string]$el.Patterns.RangeValue.Pattern.Value.ValueOrDefault } } catch { }
            return ''
        }
        # 'text': the Value pattern of an input control; for a label (some advertise an EMPTY Value) the UIA Name is the visible text.
        $ct = ''
        try { $ct = [string]$el.Properties.ControlType.ValueOrDefault } catch { }
        if (($null -ne $v) -and (($v -ne '') -or (@('Edit', 'Document', 'ComboBox', 'Spinner') -contains $ct))) { return $v }
        return [string]$el.Properties.Name.ValueOrDefault
    }
    if ($prop -eq 'enabled') { return [bool]$el.IsEnabled }
    if ($prop -eq 'visible') { return (-not [bool]$el.Properties.IsOffscreen.ValueOrDefault) }
    if ($prop -eq 'checked') {
        try { if ($el.Patterns.Toggle.IsSupported) { return ([string]$el.Patterns.Toggle.Pattern.ToggleState.Value -eq 'On') } } catch { }
        try { if ($el.Patterns.SelectionItem.IsSupported) { return [bool]$el.Patterns.SelectionItem.Pattern.IsSelected.Value } } catch { }
        return $false
    }
    if ($prop -eq 'selected') {
        try { if ($el.Patterns.SelectionItem.IsSupported) { return [bool]$el.Patterns.SelectionItem.Pattern.IsSelected.Value } } catch { }
        return $false
    }
    if ($prop -eq 'count') { return @($el.FindAllChildren()).Count }
    return ''
}

function Test-Match($actual, $a) {
    $act = Norm $actual
    if (Has $a 'equals') { return ($act -ceq (Norm $a.equals)) }
    if (Has $a 'not_equals') { return ($act -cne (Norm $a.not_equals)) }
    if (Has $a 'contains') { return ($act.Contains([string]$a.contains)) }
    if (Has $a 'matches') { return ($act -cmatch [string]$a.matches) }
    return ($act -eq 'true')
}

function Expectation-Text($a) {
    foreach ($k in @('equals', 'not_equals', 'contains', 'matches')) {
        if (Has $a $k) { return ($k + ' ''' + (Norm $a.$k) + '''') }
    }
    return 'equals ''true'''
}

# ---------------------------------------------------------------- evidence
function Dump-Tree($el, $depth, $lines, $maxDepth) {
    if ($lines.Count -ge 150 -or $depth -gt $maxDepth) { return }
    $name = ''; $id = ''; $type = ''; $en = ''; $off = ''; $val = ''
    try {
        $name = $el.Properties.Name.ValueOrDefault
        $id = $el.Properties.AutomationId.ValueOrDefault
        $type = $el.Properties.ControlType.ValueOrDefault
        $en = $el.Properties.IsEnabled.ValueOrDefault
        $off = $el.Properties.IsOffscreen.ValueOrDefault
    } catch { }
    try { if ($el.Patterns.Value.IsSupported) { $val = $el.Patterns.Value.Pattern.Value.ValueOrDefault } } catch { }
    $pad = ' ' * (2 * $depth)
    [void]$lines.Add(($pad + [string]$type + ' id=''' + [string]$id + ''' name=''' + (Clip $name 60) + ''' value=''' + (Clip $val 60) + ''' enabled=' + [string]$en + ' offscreen=' + [string]$off))
    $kids = @()
    try { $kids = @($el.FindAllChildren()) } catch { }
    foreach ($k in $kids) { Dump-Tree $k ($depth + 1) $lines $maxDepth }
}

# The application window, or - when the application is gone - the list of top-level windows (a dead window dumps as one blank line).
function Save-Tree($n) {
    try {
        $lines = New-Object System.Collections.ArrayList
        if ($script:Win -and -not (Test-Exited)) { Dump-Tree $script:Win 0 $lines 9 } else { Dump-Tree $script:Desktop 0 $lines 1 }
        $name = 'tree-' + $n + '.txt'
        [System.IO.File]::WriteAllText((Join-Path $Evidence $name), (($lines.ToArray()) -join "`r`n"), (New-Object System.Text.UTF8Encoding($false)))
        [void]$script:EvidenceFiles.Add($name)
    } catch { }
}

function Save-Shot($name) {
    try {
        $safe = ([string]$name) -replace '[^A-Za-z0-9_.-]', '_'
        $target = $script:Win
        if ((-not $target) -or (Test-Exited)) { $target = $script:Desktop }
        [FlaUI.Core.Capturing.Capture]::Element($target).ToFile((Join-Path $Evidence ($safe + '.png')))
        [void]$script:EvidenceFiles.Add($safe + '.png')
    } catch { }
}

# ---------------------------------------------------------------- the application
# One command-line argument in the MSVCRT convention (empty argument kept, quotes and trailing backslashes escaped).
function Quote-Arg($a) {
    $s = [string]$a
    if (($s -eq '') -or ($s -match '[\s"]')) { return '"' + (($s -replace '(\\*)"', '$1$1\"') -replace '(\\+)$', '$1$1') + '"' }
    return $s
}

function Start-App($scn) {
    $app = Prop $scn 'app'
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = [string](Prop $app 'exe')
    $argList = @()
    if (Prop $app 'args') { $argList = @($app.args) }
    $psi.Arguments = (($argList | ForEach-Object { Quote-Arg $_ }) -join ' ')
    $cwd = Prop $app 'cwd'
    if ($cwd) { $psi.WorkingDirectory = [string]$cwd }
    $psi.UseShellExecute = $false
    $vars = Prop $app 'env'
    if ($vars) { foreach ($p in $vars.PSObject.Properties) { $psi.EnvironmentVariables[$p.Name] = [string]$p.Value } }
    try { $script:Proc = [System.Diagnostics.Process]::Start($psi) }
    catch { Fail 'app_exited' 0 ('the application could not be started: ' + (Clip $_.Exception.Message 200)) }
    Snapshot-Tree $true
    $timeout = [double](Prop $app 'start_timeout_sec' 30)
    $deadline = [DateTime]::UtcNow.AddSeconds($timeout)
    $win = Prop $app 'window'
    while ([DateTime]::UtcNow -lt $deadline) {
        Check-Deadline 0
        if (Test-Exited) {
            try { $script:ExitCode = $script:Proc.ExitCode } catch { }
            Fail 'app_exited' 0 ('the application exited during start with code ' + $script:ExitCode)
        }
        if ($win) {
            $w = Find-Window ([string]$win.title) 500 ([string](Prop $win 'match' 'contains'))
            if ($w) { $script:Win = $w; return }
        } else {
            try {
                $a = [FlaUI.Core.Application]::Attach($script:Proc)
                $w = $a.GetMainWindow($script:Automation, [TimeSpan]::FromMilliseconds(500))
                if ($w) { $script:Win = $w; return }
            } catch { Start-Sleep -Milliseconds 200 }
        }
    }
    Fail 'window_not_found' 0 ('the main window did not appear within ' + $timeout + 's (the process is running but shows no window of its own; only windows of the started process and its children count)')
}

function Close-App {
    if ($null -eq $script:Proc) { return }
    Snapshot-Tree $true
    try {
        if (-not $script:Proc.HasExited) {
            try { if ($script:Win -and $script:Win.Patterns.Window.IsSupported) { $script:Win.Patterns.Window.Pattern.Close() } } catch { }
            if (-not $script:Proc.WaitForExit(8000)) {
                [void]$script:Proc.CloseMainWindow()
                if (-not $script:Proc.WaitForExit(4000)) { Stop-Tree; [void]$script:Proc.WaitForExit(5000) }
            }
        }
        if ($script:Proc.HasExited) { $script:ExitCode = $script:Proc.ExitCode }
    } catch { }
    $script:Closed = $true
}

# ---------------------------------------------------------------- actions
function Do-Click($el, $t, $double, $n) {
    if (-not [bool]$el.IsEnabled) { Fail 'action' $n ('cannot click ''' + (Label $t) + ''': the control is disabled') }
    try {
        if ($double) { $el.DoubleClick(); return }
        $mouse = [bool](Prop $t 'mouse' $false)
        $inv = $null
        try { if ((-not $mouse) -and $el.Patterns.Invoke.IsSupported) { $inv = $el.Patterns.Invoke.Pattern } } catch { }
        if ($inv) { $inv.Invoke() } else { $el.Click() }
    } catch {
        if (Is-Flow $_) { throw }
        # a click on 'Exit' can end the process before UIA answers: the next checks (exit code, files) decide
        if ((-not $script:Closed) -and (Test-Exited)) { return }
        throw
    }
}

function Do-Type($el, $text, $n) {
    $done = $false
    try {
        if ($el.Patterns.Value.IsSupported -and -not [bool]$el.Patterns.Value.Pattern.IsReadOnly.ValueOrDefault) {
            $el.Patterns.Value.Pattern.SetValue($text)
            $done = $true
        }
    } catch { }
    if (-not $done) {
        # no Value pattern: type like a user, replacing the old content (SetValue replaces too)
        $el.Focus()
        $selectAll = [FlaUI.Core.WindowsAPI.VirtualKeyShort[]]@([FlaUI.Core.WindowsAPI.VirtualKeyShort]::CONTROL, [FlaUI.Core.WindowsAPI.VirtualKeyShort]::KEY_A)
        [FlaUI.Core.Input.Keyboard]::TypeSimultaneously($selectAll)
        [FlaUI.Core.Input.Keyboard]::Type($text)
    }
}

function Do-Select($el, $item, $n) {
    $expanded = $false
    try { if ($el.Patterns.ExpandCollapse.IsSupported) { $el.Patterns.ExpandCollapse.Pattern.Expand(); $expanded = $true } } catch { }
    $deadline = [DateTime]::UtcNow.AddSeconds(3)
    $li = $null
    do {
        $li = $el.FindFirstDescendant($script:CF.ByName($item))
        if (-not $li) { Start-Sleep -Milliseconds 150 }
    } while ((-not $li) -and [DateTime]::UtcNow -lt $deadline)
    if (-not $li) {
        try { if ($expanded) { $el.Patterns.ExpandCollapse.Pattern.Collapse() } } catch { }
        Fail 'not_found' $n ('no item named ''' + $item + ''' in the list')
    }
    $selected = $false
    try { if ($li.Patterns.SelectionItem.IsSupported) { $li.Patterns.SelectionItem.Pattern.Select(); $selected = $true } } catch { }
    if (-not $selected) { $li.Click() }
    try { if ($expanded) { $el.Patterns.ExpandCollapse.Pattern.Collapse() } } catch { }
}

function Do-Toggle($el, $want, $n) {
    if (-not $el.Patterns.Toggle.IsSupported) { Fail 'action' $n 'the control has no Toggle pattern (it is not a check box)' }
    $p = $el.Patterns.Toggle.Pattern
    for ($i = 0; $i -lt 3; $i++) {
        $on = ([string]$p.ToggleState.Value -eq 'On')
        if ($on -eq $want) { return }
        $p.Toggle()
        Start-Sleep -Milliseconds 100
    }
    Fail 'action' $n 'the check box did not reach the requested state'
}

function Do-Keys($spec, $n) {
    $map = @{
        'CTRL' = 'CONTROL'; 'ENTER' = 'RETURN'; 'ESC' = 'ESCAPE'; 'DEL' = 'DELETE'; 'BACKSPACE' = 'BACK'; 'WIN' = 'LWIN'
        'PGUP' = 'PRIOR'; 'PAGEUP' = 'PRIOR'; 'PGDN' = 'NEXT'; 'PAGEDOWN' = 'NEXT'
    }
    $codes = New-Object System.Collections.ArrayList
    foreach ($part in ([string]$spec -split '\+')) {
        $k = $part.Trim().ToUpper()
        if ($map.ContainsKey($k)) { $k = $map[$k] } elseif ($k -match '^[A-Z0-9]$') { $k = 'KEY_' + $k }
        $code = $null
        if ($k -notmatch '^\d+$') {
            try { $code = [Enum]::Parse([FlaUI.Core.WindowsAPI.VirtualKeyShort], $k, $true) } catch { }
        }
        if ($null -eq $code) { Fail 'driver' $n ('unknown key ''' + $part + ''' in ''' + $spec + '''') }
        [void]$codes.Add($code)
    }
    if ($script:Win) { try { $script:Win.Focus() } catch { } }
    # always the typed-array overload: a single enum value could bind to Type(string) and type its NAME
    [FlaUI.Core.Input.Keyboard]::TypeSimultaneously([FlaUI.Core.WindowsAPI.VirtualKeyShort[]]($codes.ToArray()))
}

function Do-Expect($a, $n) {
    $t = To-Target $a.target
    $prop = [string]$a.property
    if (Has $a 'matches') {
        try { [void](New-Object System.Text.RegularExpressions.Regex -ArgumentList ([string]$a.matches)) }
        catch { Fail 'driver' $n ('the regular expression ''' + $a.matches + ''' is not valid for .NET: ' + (Clip $_.Exception.Message 120)) }
    }
    $timeout = [double](Prop $a 'timeout_sec' 5)
    $deadline = [DateTime]::UtcNow.AddSeconds($timeout)
    $ok = $false
    $found = $false
    $actual = ''
    while ($true) {
        Check-Deadline $n
        try {
            $el = Find-Element $t 0.3
            if ($el) {
                $found = $true
                $actual = Get-Prop $el $prop
                if ($prop -eq 'exists') { $ok = (Test-Match $true $a) } else { $ok = (Test-Match $actual $a) }
            } else {
                $found = $false
                if ($prop -eq 'exists') { $ok = (Test-Match $false $a) }
            }
        } catch {
            if (Is-Flow $_) { throw }
            $script:LastErr = Clip $_.Exception.Message 160  # a stale element or a busy UI thread: try again until the deadline
            $ok = $false
        }
        if ($ok -or ([DateTime]::UtcNow -ge $deadline)) { break }
        Start-Sleep -Milliseconds 200
    }
    if ($ok) { return }
    Assert-Alive $n
    if (-not $found -and $prop -ne 'exists') {
        Fail 'not_found' $n ('no element with AutomationId/Name ''' + (Label $t) + ''' found within ' + $timeout + 's' + (Err-Hint))
    }
    $got = if ($prop -eq 'exists') { Norm $found } else { Norm $actual }
    Fail 'expectation' $n ('expected `' + (Label $t) + '` ' + $prop + ' ' + (Expectation-Text $a) + ', got ''' + (Clip $got 120) + '''' + (Err-Hint))
}

function Do-ExpectWindow($a, $n) {
    $want = $true
    if (Has $a 'exists') { $want = [bool]$a.exists }
    $timeout = [double](Prop $a 'timeout_sec' 5)
    $title = [string]$a.title
    $match = [string](Prop $a 'match' 'contains')
    if ($want) {
        $w = Find-Window $title ($timeout * 1000) $match
        if (-not $w) {
            Assert-Alive $n
            Fail 'window_not_found' $n ('no window of the application titled ''' + $title + ''' appeared within ' + $timeout + 's')
        }
        return
    }
    $deadline = [DateTime]::UtcNow.AddSeconds($timeout)
    do {
        Check-Deadline $n
        $w = Find-Window $title 200 $match
        if (-not $w) { return }
        Start-Sleep -Milliseconds 200
    } while ([DateTime]::UtcNow -lt $deadline)
    Fail 'expectation' $n ('the window titled ''' + $title + ''' is still open after ' + $timeout + 's')
}

function Run-Action($a, $n) {
    $verb = [string]$a.do
    switch ($verb) {
        'click' { Do-Click (Need-Element $a.target $n) (To-Target $a.target) $false $n }
        'double_click' { Do-Click (Need-Element $a.target $n) (To-Target $a.target) $true $n }
        'type' { Do-Type (Need-Element $a.target $n) ([string]$a.text) $n }
        'select' { Do-Select (Need-Element $a.target $n) ([string]$a.item) $n }
        'check' { Do-Toggle (Need-Element $a.target $n) $true $n }
        'uncheck' { Do-Toggle (Need-Element $a.target $n) $false $n }
        'key' { Do-Keys $a.keys $n }
        'expect' { Do-Expect $a $n }
        'expect_window' { Do-ExpectWindow $a $n }
        'screenshot' { Save-Shot (Prop $a 'name' ('shot-' + $n)) }
        'close_app' { Close-App }
        default { Fail 'driver' $n ('unknown verb ''' + $verb + ''' (the driver implements the closed vocabulary of proofspec.VERBS)') }
    }
}

# ---------------------------------------------------------------- one scenario
function Run-Scenario {
    New-Item -ItemType Directory -Force -Path $Evidence | Out-Null
    $scn = Get-Content -Raw -Encoding UTF8 -LiteralPath $Scenario | ConvertFrom-Json
    $why = Initialize-FlaUi
    if (-not $why) { $why = Test-Desktop }
    if ($why) { Write-Result 'ERROR' 'environment' $why $null; return }
    # own deadline a little before the orchestrator kills the driver: a hang then ends as kind 'timeout' WITH evidence
    $script:TimeoutSec = [double](Prop $scn 'timeout_sec' 180)
    $margin = [Math]::Min(20, [Math]::Max(5, $script:TimeoutSec * 0.15))
    $script:Limit = $script:T0.AddSeconds([Math]::Max($script:TimeoutSec - $margin, $script:TimeoutSec * 0.5))
    $n = 0
    try {
        Start-App $scn
        foreach ($a in @($scn.actions)) {
            $n++
            $script:CurAction = $n
            $script:LastErr = ''
            $t0 = [DateTime]::UtcNow
            $entry = [ordered]@{ n = $n; do = [string]$a.do; target = ''; status = 'PASS'; ms = 0 }
            if (Has $a 'target') { $entry['target'] = (Label (To-Target $a.target)) }
            try {
                Check-Deadline $n
                Snapshot-Tree
                Run-Action $a $n
            } catch {
                $entry['status'] = 'FAIL'
                $entry['message'] = Clip (([string]$_.Exception.Message) -replace '^FLOWFAIL\|[^|]*\|[^|]*\|', '') 200
                $entry['ms'] = [int]([DateTime]::UtcNow - $t0).TotalMilliseconds
                [void]$script:Actions.Add($entry)
                throw
            }
            $entry['ms'] = [int]([DateTime]::UtcNow - $t0).TotalMilliseconds
            [void]$script:Actions.Add($entry)
        }
        if (-not $script:Closed) { Close-App }
        Write-Result 'PASS' '' '' $null
    } catch {
        $m = $_.Exception.Message
        $kind = 'action'
        $at = $n
        if ($m -match '(?s)^FLOWFAIL\|([^|]*)\|([^|]*)\|(.*)$') {
            $kind = $Matches[1]; $at = [int]$Matches[2]; $msg = $Matches[3]
        } elseif ((-not $script:Closed) -and (Test-Exited)) {
            try { $script:ExitCode = $script:Proc.ExitCode } catch { }
            $kind = 'app_exited'
            $msg = 'the application exited with code ' + $script:ExitCode + ' while the scenario was running (' + (Clip $m 120) + ')'
        } else {
            $msg = 'action ' + $n + ' raised an unexpected error: ' + (Clip $m 300)
        }
        Save-Tree $at
        Save-Shot ('fail-' + $at)
        Close-App
        $failed = $null
        if ($at -gt 0) { $failed = $at }
        # a scenario the driver cannot execute (unknown key, bad pattern) is a problem of the proof, not of the application
        if ($kind -eq 'driver') { Write-Result 'ERROR' 'driver' $msg $failed } else { Write-Result 'FAIL' $kind $msg $failed }
    }
}

# ---------------------------------------------------------------- main
$code = 0
try {
    if ($Scenario -eq 'probe') {
        $why = Initialize-FlaUi
        if (-not $why) { $why = Test-Desktop }
        if ($why) {
            Write-Output ('PROBE: FAIL ' + $why)
            $code = 1
        } else {
            $ver = [FlaUI.Core.Application].Assembly.GetName().Version.ToString()
            Write-Output ('PROBE: OK flaui=' + $ver + ' dir=' + $script:FlaUiDir + ' session=' + $env:SESSIONNAME + ' desktop_windows=' + @($script:Desktop.FindAllChildren()).Count + ' ps=' + $PSVersionTable.PSVersion)
        }
    } elseif ((-not $Scenario) -or (-not $ResultPath) -or (-not $Evidence)) {
        Write-Output 'usage: flaui_driver.ps1 SCENARIO.json RESULT.json EVIDENCE_DIR | probe'
        $code = 2
    } else {
        Run-Scenario
    }
} catch {
    if ($Scenario -eq 'probe') {
        # without this the probe would print nothing and exit 0, which `flow doctor` reads as healthy
        Write-Output ('PROBE: FAIL ' + (Clip $_.Exception.Message 300))
        $code = 1
    } else {
        try { Write-Result 'ERROR' 'driver' ('unexpected driver error: ' + (Clip $_.Exception.Message 300) + ' at ' + (Clip $_.ScriptStackTrace 200)) $null } catch { }
        $code = 0
    }
} finally {
    try { Stop-Tree } catch { }
    try { if ($null -ne $script:Automation) { $script:Automation.Dispose() } } catch { }
}
exit $code
