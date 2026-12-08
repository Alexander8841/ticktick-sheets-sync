param(
    [string]$Python = "python",
    [string]$Compiler = "ISCC.exe"
)

$ErrorActionPreference = "Stop"
Push-Location (Split-Path -Parent $PSScriptRoot)
try {
    $basePython = & $Python -c "import sys; print(sys.base_prefix)"
    if ($LASTEXITCODE -ne 0) { throw "Could not locate base Python" }
    $opensslPath = Join-Path $basePython "Library\bin"
    $opensslDlls = @("libssl-3-x64.dll", "libcrypto-3-x64.dll")
    $bundleArgs = @()
    # Conda keeps its OpenSSL pair together here. PATH may contain an older DLL with the same name.
    if (Test-Path -LiteralPath (Join-Path $opensslPath $opensslDlls[0])) {
        foreach ($dll in $opensslDlls) {
            $source = Join-Path $opensslPath $dll
            if (!(Test-Path -LiteralPath $source)) { throw "Missing OpenSSL dependency: $source" }
            $bundleArgs += @("--add-binary", "$source;.")
        }
    }
    & $Python -m PyInstaller --noconfirm --clean --windowed --name TickTickSheetsSync --hidden-import pystray._win32 --specpath build @bundleArgs src/desktop.py
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed with exit code $LASTEXITCODE" }
    & $Compiler installer/windows.iss
    if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed with exit code $LASTEXITCODE" }
} finally {
    Pop-Location
}
