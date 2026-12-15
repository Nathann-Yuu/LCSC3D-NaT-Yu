param(
    [switch]$SkipTests
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'build-common.ps1')
$context = Initialize-BuildContext
try {
    if (-not $SkipTests) {
        Write-Host 'Running the full pre-release regression suite...'
        Push-Location $PSScriptRoot
        try {
            & $context.Python -X utf8 -m unittest discover -s tests -v
            if ($LASTEXITCODE -ne 0) { throw 'Full test suite failed' }
        } finally {
            Pop-Location
        }
    } else {
        Write-Host 'Skipping the full regression suite.'
    }
    Build-PortableApplication $context
} finally {
    Restore-BuildContext $context
}