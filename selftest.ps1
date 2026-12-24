$PSNativeCommandUseErrorActionPreference = $false
if ($PSScriptRoot) {
    Push-Location -LiteralPath $PSScriptRoot
}
try {
    $candidates = @(
        @{ Exe = 'py'; Pre = @('-3') },
        @{ Exe = 'python'; Pre = @() },
        @{ Exe = 'python3'; Pre = @() }
    )
    $exe = $null
    $pre = @()
    foreach ($c in $candidates) {
        if (-not (Get-Command $c.Exe -ErrorAction SilentlyContinue)) {
            continue
        }
        $p = $c.Pre
        try {
            & $c.Exe @p -c 'import sys; sys.exit(0 if sys.version_info[0] == 3 else 1)' 2>$null
        } catch {
            continue
        }
        if ($LASTEXITCODE -eq 0) {
            $exe = $c.Exe
            $pre = $c.Pre
            break
        }
    }
    if (-not $exe) {
        Write-Error 'Python 3 not found'
        exit 1
    }
    & $exe @pre -u -m unittest discover -s selftest -v
    if ($null -eq $LASTEXITCODE) {
        exit 1
    }
    exit $LASTEXITCODE
} finally {
    if ($PSScriptRoot) {
        Pop-Location
    }
}
