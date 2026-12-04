"""Instala (o desinstala) el MCP del modelo local para Claude Code, a nivel de usuario.

Uso: python instalar.py [--url URL] [--modelo ID] [--contexto N] [--nombre NOMBRE] [--desinstalar]
Normalmente se llama desde instalar.sh (Linux/macOS) o instalar.ps1 (Windows), que eligen el Python.
Solo usa la biblioteca estandar: corre antes de que exista el venv.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path
from typing import NoReturn

RAIZ = Path(__file__).resolve().parent
# Desde el repo los archivos estan en servidor/; desde la copia instalada, junto a este script.
ORIGEN = RAIZ / "servidor" if (RAIZ / "servidor").is_dir() else RAIZ
ARCHIVOS = ("server.py", "requirements.txt", "protocolo.md")
EN_WINDOWS = os.name == "nt"


def fallar(mensaje: str) -> NoReturn:
    print(f"ERROR: {mensaje}", file=sys.stderr)
    sys.exit(1)


def ejecutar(comando: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run([str(parte) for parte in comando], capture_output=True, text=True)


def carpeta_config() -> Path:
    # Claude Code usa CLAUDE_CONFIG_DIR en lugar de ~/.claude si esta definida (por ejemplo, en contenedores).
    propia = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(propia).expanduser() if propia else Path.home() / ".claude"


def archivo_config_json() -> Path:
    # Con CLAUDE_CONFIG_DIR, .claude.json (donde viven los MCP de usuario) tambien se muda a esa carpeta.
    return carpeta_config() / ".claude.json" if os.environ.get("CLAUDE_CONFIG_DIR") else Path.home() / ".claude.json"


def python_del_venv(destino: Path) -> Path:
    if EN_WINDOWS:
        return destino / "venv" / "Scripts" / "python.exe"
    return destino / "venv" / "bin" / "python"


def copiar_archivos(destino: Path) -> None:
    destino.mkdir(parents=True, exist_ok=True)
    fuentes = [ORIGEN / nombre for nombre in ARCHIVOS] + [Path(__file__).resolve()]
    for fuente in fuentes:
        if not fuente.is_file():
            fallar(f"Falta {fuente}. Ejecute el instalador desde la carpeta del repositorio completo.")
        copia = destino / fuente.name
        if fuente.resolve() != copia.resolve():
            shutil.copy2(fuente, copia)


def preparar_venv(destino: Path) -> Path:
    py = python_del_venv(destino)
    if not py.exists() or ejecutar([py, "-c", "import sys"]).returncode != 0:
        # Un venv roto (por ejemplo, de otra version de Python tras actualizar el sistema) se recrea.
        shutil.rmtree(destino / "venv", ignore_errors=True)
        r = ejecutar([sys.executable, "-m", "venv", destino / "venv"])
        if r.returncode != 0:
            fallar(f"No se pudo crear el entorno virtual:\n{r.stderr}")
    r = ejecutar([py, "-m", "pip", "install", "--upgrade", "--quiet", "-r", destino / "requirements.txt"])
    if r.returncode != 0:
        fallar(f"No se pudieron instalar las dependencias:\n{r.stderr}")
    r = ejecutar([py, "-c", "import mcp.server.fastmcp, openai"])
    if r.returncode != 0:
        fallar(f"Las dependencias quedaron instaladas pero no cargan:\n{r.stderr}")
    return py


def buscar_claude() -> str | None:
    en_path = shutil.which("claude")
    if en_path:
        return en_path
    binario = "claude.exe" if EN_WINDOWS else "claude"
    for fijo in (Path.home() / ".claude" / "local" / binario, Path.home() / ".local" / "bin" / binario):
        if fijo.is_file():
            return str(fijo)
    # La extension de VS Code (y sus derivados) trae su propio binario aunque la CLI no este en el PATH.
    encontrados = [
        ruta
        for editor in (".vscode-server", ".vscode", ".vscode-insiders", ".cursor", ".windsurf")
        for ruta in (Path.home() / editor / "extensions").glob(
            f"anthropic.claude-code-*/resources/native-binary/{binario}"
        )
    ]
    if not encontrados:
        return None
    return str(max(encontrados, key=lambda ruta: ruta.stat().st_mtime))


def escribir_json_atomico(ruta: Path, datos: dict) -> None:
    # Escribir a un temporal y reemplazar evita dejar .claude.json a medias si algo se interrumpe.
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=ruta.parent, delete=False) as temporal:
        json.dump(datos, temporal, indent=2, ensure_ascii=False)
    os.replace(temporal.name, ruta)


def leer_config_json() -> dict:
    ruta = archivo_config_json()
    return json.loads(ruta.read_text(encoding="utf-8")) if ruta.is_file() else {}


def registrar_mcp(nombre: str, config: dict) -> str:
    cli = buscar_claude()
    if cli:
        ejecutar([cli, "mcp", "remove", "-s", "user", nombre])
        if ejecutar([cli, "mcp", "add-json", "-s", "user", nombre, json.dumps(config)]).returncode == 0:
            return f"con la CLI de Claude Code ({cli})"
    # Sin CLI (Claude Code aun no instalado o version vieja): se escribe la misma entrada a mano.
    ruta = archivo_config_json()
    datos = leer_config_json()
    if ruta.is_file():
        shutil.copy2(ruta, ruta.with_name(f"{ruta.name}.respaldo-{nombre}"))
    datos.setdefault("mcpServers", {})[nombre] = config
    ruta.parent.mkdir(parents=True, exist_ok=True)
    escribir_json_atomico(ruta, datos)
    return f"editando {ruta} (si Claude Code estaba abierto, cierrelo y abralo de nuevo)"


def quitar_mcp(nombre: str) -> None:
    cli = buscar_claude()
    if cli:
        ejecutar([cli, "mcp", "remove", "-s", "user", nombre])
    datos = leer_config_json()
    if nombre in datos.get("mcpServers", {}):
        del datos["mcpServers"][nombre]
        escribir_json_atomico(archivo_config_json(), datos)


def marcadores(nombre: str) -> tuple[str, str]:
    return f"<!-- {nombre}:inicio -->", f"<!-- {nombre}:fin -->"


def patron_bloque(nombre: str) -> re.Pattern:
    inicio, fin = marcadores(nombre)
    return re.compile(r"\n*" + re.escape(inicio) + r".*?" + re.escape(fin) + r"\n?", re.DOTALL)


def actualizar_claude_md(nombre: str, protocolo: str) -> Path:
    # Las instrucciones van entre marcadores para reemplazarlas al reinstalar sin tocar el resto del archivo.
    ruta = carpeta_config() / "CLAUDE.md"
    texto = ruta.read_text(encoding="utf-8") if ruta.is_file() else ""
    inicio, fin = marcadores(nombre)
    bloque = f"{inicio}\n{protocolo.strip()}\n{fin}\n"
    sin_bloque = patron_bloque(nombre).sub("\n", texto).strip()
    texto = f"{sin_bloque}\n\n{bloque}" if sin_bloque else bloque
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(texto, encoding="utf-8")
    return ruta


def quitar_de_claude_md(nombre: str) -> None:
    ruta = carpeta_config() / "CLAUDE.md"
    if not ruta.is_file():
        return
    texto = patron_bloque(nombre).sub("\n", ruta.read_text(encoding="utf-8")).strip()
    if texto:
        ruta.write_text(texto + "\n", encoding="utf-8")
    else:
        ruta.unlink()


def probar_conexion(url: str, api_key: str) -> None:
    peticion = urllib.request.Request(url.rstrip("/") + "/models", headers={"Authorization": f"Bearer {api_key}"})
    try:
        with urllib.request.urlopen(peticion, timeout=5) as respuesta:
            ids = [modelo.get("id", "?") for modelo in json.load(respuesta).get("data", [])]
    except (OSError, ValueError) as error:
        print(
            f"AVISO: no se pudo conectar con {url} ({error}). El MCP queda instalado; "
            "revise que el servidor del modelo este encendido y accesible desde este equipo."
        )
        return
    print(f"Modelos disponibles: {', '.join(ids) if ids else '(ninguno)'}")


def instalar(args: argparse.Namespace) -> None:
    destino = carpeta_config() / args.nombre
    print(f"[1/5] Copiando archivos a {destino}")
    copiar_archivos(destino)
    print("[2/5] Preparando el entorno virtual y sus dependencias (puede tardar un minuto)")
    py = preparar_venv(destino)
    print(f"[3/5] Registrando el MCP '{args.nombre}' a nivel de usuario")
    config = {
        "type": "stdio",
        "command": str(py),
        "args": [str(destino / "server.py")],
        "env": {
            "LOCAL_QWEN_URL": args.url,
            "LOCAL_QWEN_MODELO": args.modelo,
            "LOCAL_QWEN_API_KEY": args.api_key,
            "LOCAL_QWEN_CONTEXTO": str(args.contexto),
            "LOCAL_QWEN_TIEMPO_LIMITE": str(args.tiempo_limite),
        },
        # Una generacion larga con razonamiento puede tardar minutos sin dar senales de vida.
        "timeout": (args.tiempo_limite + 60) * 1000,
    }
    como = registrar_mcp(args.nombre, config)
    print("[4/5] Agregando las instrucciones de uso al CLAUDE.md de usuario")
    ruta_md = actualizar_claude_md(args.nombre, (destino / "protocolo.md").read_text(encoding="utf-8"))
    print(f"[5/5] Probando la conexion con {args.url}")
    probar_conexion(args.url, args.api_key)
    print(
        f"\nInstalado en: {destino}\nRegistrado {como}\nInstrucciones en: {ruta_md}\n"
        f"Listo. Reinicie Claude Code (en VS Code: Developer: Reload Window) para cargar el MCP '{args.nombre}'."
    )


def desinstalar(args: argparse.Namespace) -> None:
    destino = carpeta_config() / args.nombre
    quitar_mcp(args.nombre)
    quitar_de_claude_md(args.nombre)
    shutil.rmtree(destino, ignore_errors=True)
    print(
        f"Desinstalado: MCP '{args.nombre}', su bloque en {carpeta_config() / 'CLAUDE.md'} y la carpeta {destino}.\n"
        "Reinicie Claude Code para que deje de cargarlo."
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Instala el MCP del modelo local para Claude Code (nivel usuario).")
    parser.add_argument("--url", default=os.environ.get("LOCAL_QWEN_URL") or "http://localhost:1234/v1",
                        help="API compatible con OpenAI, terminada en /v1 (por defecto, LM Studio local).")
    parser.add_argument("--modelo", default=os.environ.get("LOCAL_QWEN_MODELO", ""),
                        help="Id del modelo preferido; vacio = el que este cargado.")
    parser.add_argument("--api-key", default="lm-studio", help="Clave de la API (LM Studio no la revisa).")
    parser.add_argument("--contexto", type=int, default=16384,
                        help="Contexto del modelo si el servidor no lo informa (LM Studio si lo informa).")
    parser.add_argument("--tiempo-limite", type=int, default=1800,
                        help="Segundos maximos por llamada al modelo antes de rendirse.")
    parser.add_argument("--nombre", default="local-qwen", help="Nombre del MCP y de su carpeta.")
    parser.add_argument("--desinstalar", action="store_true", help="Quita el MCP, sus instrucciones y su carpeta.")
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_-]+", args.nombre):
        parser.error("--nombre solo admite letras, numeros, guion y guion bajo.")
    if args.desinstalar:
        desinstalar(args)
    else:
        instalar(args)


if __name__ == "__main__":
    main()
