function Initialize-BuildContext {
    $ErrorActionPreference = 'Stop'
    $python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $python)) {
        python -m venv (Join-Path $PSScriptRoot '.venv')
        if ($LASTEXITCODE -ne 0) { throw 'Python virtual environment creation failed' }
    }
    & $python -X utf8 -m pip install -r (Join-Path $PSScriptRoot 'requirements-test.txt')
    if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed' }
    $workspace = Split-Path -Parent $PSScriptRoot
    $verification = Join-Path $workspace 'work\build-verification'
    $testTemp = Join-Path $verification 'Temp'
    New-Item -ItemType Directory -Path $testTemp -Force | Out-Null
    $previousEnvironment = @{}
    foreach ($name in @('LOCALAPPDATA', 'TEMP', 'TMP', 'PYTHONUTF8')) {
        $previousEnvironment[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
    }
    $env:LOCALAPPDATA = Join-Path $verification 'LocalAppData'
    $env:TEMP = $testTemp
    $env:TMP = $testTemp
    $env:PYTHONUTF8 = '1'
    [pscustomobject]@{
        Python = $python
        Workspace = $workspace
        Verification = $verification
        PreviousEnvironment = $previousEnvironment
    }
}

function Restore-BuildContext($context) {
    foreach ($name in $context.PreviousEnvironment.Keys) {
        [Environment]::SetEnvironmentVariable($name, $context.PreviousEnvironment[$name], 'Process')
    }
}

function Build-PortableApplication($context) {
    $buildWork = Join-Path $context.Workspace 'work\pyinstaller'
    $buildDist = Join-Path $context.Workspace 'work\dist'
    Push-Location $PSScriptRoot
    try {
        & $context.Python -X utf8 (Join-Path $context.Workspace 'scripts\build_native.py')
        if ($LASTEXITCODE -ne 0) { throw 'Native helper build failed' }
        & $context.Python -X utf8 -m PyInstaller --noconfirm --clean --workpath $buildWork --distpath $buildDist 'LC-Lib Conversion Tools.spec'
        if ($LASTEXITCODE -ne 0) { throw 'EXE build failed' }
    } finally {
        Pop-Location
    }
    $latestOutput = Join-Path $context.Workspace 'outputs'
    New-Item -ItemType Directory -Path $latestOutput -Force | Out-Null
    $target = Join-Path $latestOutput 'LC-Lib.Conversion.Tools.exe'
    Copy-Item -LiteralPath (Join-Path $buildDist 'LC-Lib.Conversion.Tools.exe') -Destination $target -Force
    & $context.Python -X utf8 (Join-Path $context.Workspace 'scripts\verify_bundle.py') --exe $target | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Bundle verification failed' }
    Write-Host "Done: latest EXE is in $target"

    $directoryWork = Join-Path $context.Workspace 'work\pyinstaller-directory'
    $directoryDist = Join-Path $context.Workspace 'work\dist-directory'
    Push-Location $PSScriptRoot
    try {
        & $context.Python -X utf8 -m PyInstaller --noconfirm --clean --workpath $directoryWork --distpath $directoryDist 'LC-Lib Conversion Tools-directory.spec'
        if ($LASTEXITCODE -ne 0) { throw 'Directory edition build failed' }
    } finally {
        Pop-Location
    }
    $targetDirectory = Join-Path $latestOutput 'LC-Lib.Conversion.Tools-directory'
    if (Test-Path -LiteralPath $targetDirectory) {
        Remove-Item -LiteralPath $targetDirectory -Recurse -Force
    }
    Copy-Item -LiteralPath (Join-Path $directoryDist 'LC-Lib.Conversion.Tools') -Destination $targetDirectory -Recurse -Force
    $targetZip = Join-Path $latestOutput 'LC-Lib.Conversion.Tools-directory.zip'
    & $context.Python -X utf8 (Join-Path $context.Workspace 'scripts\package_directory.py') --directory $targetDirectory --output $targetZip | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Directory edition packaging failed' }
    & $context.Python -X utf8 (Join-Path $context.Workspace 'scripts\verify_bundle.py') --directory $targetDirectory --directory-zip $targetZip | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Directory edition verification failed' }
    Write-Host "Done: directory edition is in $targetDirectory"
}