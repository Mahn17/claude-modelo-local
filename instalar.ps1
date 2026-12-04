# Instalador para Windows. Uso: powershell -ExecutionPolicy Bypass -File instalar.ps1 [--url URL] [--modelo ID] [...]
# Busca un Python 3.10+ con venv; si no lo hay, descarga uv (sin permisos de administrador) y con el un Python propio.
$ErrorActionPreference = 'Stop'
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
$script = Join-Path $dir 'instalar.py'
$prueba = 'import sys, venv, ensurepip; sys.exit(sys.version_info < (3, 10))'

function Probar-Python([string[]]$comando) {
    # "python" puede ser el acceso directo de Microsoft Store, que no ejecuta nada: por eso se prueba de verdad.
    try {
        $exe = $comando[0]; $resto = @($comando | Select-Object -Skip 1)
        & $exe @resto -c $prueba *> $null
        return $LASTEXITCODE -eq 0
    } catch { return $false }
}

if (-not $env:FORZAR_UV) {
    foreach ($candidato in @(@('py', '-3'), @('python'), @('python3'))) {
        if ((Get-Command $candidato[0] -ErrorAction SilentlyContinue) -and (Probar-Python $candidato)) {
            $exe = $candidato[0]; $resto = @($candidato | Select-Object -Skip 1)
            & $exe @resto $script @args
            exit $LASTEXITCODE
        }
    }
}

Write-Host 'No hay Python 3.10+ con venv disponible: se usara uv para obtener uno (sin permisos de administrador).'
$env:Path = "$env:USERPROFILE\.local\bin;$env:Path"
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    $env:UV_NO_MODIFY_PATH = '1'
    Invoke-RestMethod https://astral.sh/uv/install.ps1 | Invoke-Expression
}
& uv run --no-project --python 3.12 $script @args
exit $LASTEXITCODE
