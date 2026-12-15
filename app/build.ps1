param(
    [string[]]$Tests = @(),
    [string]$Base = '',
    [switch]$SkipTests
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'build-common.ps1')
$context = Initialize-BuildContext
try {
    if (-not $SkipTests) {
        if ($Tests.Count -eq 0) {
            $selectorArgs = @('-X', 'utf8', (Join-Path $context.Workspace 'scripts\select_regression_tests.py'))
            if ($Base) { $selectorArgs += @('--base', $Base) }
            $raw = & $context.Python @selectorArgs
            if ($LASTEXITCODE -ne 0) { throw 'Targeted test selection failed' }
            $selection = $raw | ConvertFrom-Json
            foreach ($warning in @($selection.warnings)) {
                if ($warning) { Write-Host "Note: $warning" }
            }
            $Tests = @($selection.tests)
            if ($Tests.Count -eq 0) {
                Write-Host 'No uncommitted changes detected; running minimal build checks. Use -Tests or -Base to choose scope.'
                $Tests = @('test_package_layout', 'test_theme', 'test_build_scripts')
            }
            Write-Host ("Targeted regression: {0} test modules: {1}" -f $Tests.Count, ($Tests -join ', '))
        } else {
            $normalized = @()
            foreach ($entry in $Tests) {
                foreach ($name in ($entry -split '[,;]')) {
                    $name = $name.Trim()
                    if (-not $name) { continue }
                    $leaf = [IO.Path]::GetFileName($name)
                    $stem = [IO.Path]::GetFileNameWithoutExtension($leaf)
                    if (-not $stem.StartsWith('test_')) { $stem = 'test_' + $stem }
                    if (-not (Test-Path -LiteralPath (Join-Path $PSScriptRoot "tests\$stem.py"))) {
                        throw "Test module not found: $stem"
                    }
                    $normalized += $stem
                }
            }
            $Tests = @($normalized | Select-Object -Unique)
            Write-Host ("Explicit regression: {0} test modules: {1}" -f $Tests.Count, ($Tests -join ', '))
        }
        Push-Location (Join-Path $PSScriptRoot 'tests')
        try {
            & $context.Python -X utf8 -m unittest @Tests -v
            if ($LASTEXITCODE -ne 0) { throw 'Targeted tests failed' }
        } finally {
            Pop-Location
        }
    } else {
        Write-Host 'Skipping regression tests.'
    }
    Build-PortableApplication $context
} finally {
    Restore-BuildContext $context
}