#!/usr/bin/env bash
# Instalador para Linux y macOS. Uso: bash instalar.sh [--url URL] [--modelo ID] [...]
# (bash instalar.sh --help muestra todas las opciones).
# Busca un Python 3.10+ con venv; si no lo hay, descarga uv (sin sudo) y con el un Python propio.
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

python_apto() {
    # Debian/Ubuntu traen python3 sin ensurepip si falta el paquete python3-venv: entonces no sirve.
    "$1" -c 'import sys, venv, ensurepip; sys.exit(sys.version_info < (3, 10))' >/dev/null 2>&1
}

if [ -z "${FORZAR_UV:-}" ]; then
    for py in python3 python; do
        if command -v "$py" >/dev/null 2>&1 && python_apto "$py"; then
            exec "$py" "$DIR/instalar.py" "$@"
        fi
    done
fi

echo "No hay Python 3.10+ con venv disponible: se usara uv para obtener uno (sin permisos de administrador)."
export PATH="$HOME/.local/bin:$PATH"
if ! command -v uv >/dev/null 2>&1; then
    if command -v curl >/dev/null 2>&1; then
        curl -LsSf https://astral.sh/uv/install.sh | env UV_NO_MODIFY_PATH=1 sh
    elif command -v wget >/dev/null 2>&1; then
        wget -qO- https://astral.sh/uv/install.sh | env UV_NO_MODIFY_PATH=1 sh
    else
        echo "ERROR: se necesita curl o wget para descargar uv, o un Python 3.10+ con venv." >&2
        exit 1
    fi
fi
exec uv run --no-project --python 3.12 "$DIR/instalar.py" "$@"
