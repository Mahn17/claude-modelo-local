import codecs
import difflib
import json
import os
import re
import urllib.request
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from openai import OpenAI, OpenAIError

# Configuracion por variables de entorno (el instalador las guarda en el registro del MCP).
# LOCAL_QWEN_URL: API compatible con OpenAI (LM Studio, Ollama, llama.cpp, vLLM...), terminada en /v1.
# LOCAL_QWEN_MODELO: id del modelo preferido; vacio = el que este cargado.
BASE_URL = os.environ.get("LOCAL_QWEN_URL") or "http://localhost:1234/v1"
MODEL_ID = os.environ.get("LOCAL_QWEN_MODELO", "")
API_KEY = os.environ.get("LOCAL_QWEN_API_KEY") or "lm-studio"
# Sin limite, una generacion trabada deja a Claude esperando hasta que Claude Code corta el MCP (sin explicar por que).
TIEMPO_LIMITE = float(os.environ.get("LOCAL_QWEN_TIEMPO_LIMITE") or 1800)

# El servidor es de usuario (sirve a todos los proyectos): Claude Code lo arranca en la carpeta del
# proyecto abierto, y esa es la raiz. Reglas, respaldos y salidas son de cada proyecto.
REPO_ROOT = Path.cwd().resolve()
CARPETA_PROYECTO = REPO_ROOT / ".claude" / "mcp-local"
CARPETA_RESPALDOS = CARPETA_PROYECTO / "respaldos"
ARCHIVO_REGLAS = CARPETA_PROYECTO / "reglas-qwen.md"
# Ahi Claude deja la salida de un comando (.claude/mcp-local/salidas, la crea con mkdir -p al usarla)
# para que consultar_local la lea sin pasar por su contexto. No se crea al arrancar: el servidor se
# abre en todos los proyectos y solo los que lo usan deben tener la carpeta.

# Las referencias se pueden leer del repo y de los skills instalados; solo se escribe en el repo.
CARPETA_CLAUDE = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude").resolve()
RAICES_LECTURA = (REPO_ROOT, CARPETA_CLAUDE / "skills", CARPETA_CLAUDE / "plugins")

# Estimacion conservadora: el codigo ronda 3.5-4 caracteres por token.
# Contexto si el servidor no lo informa (solo LM Studio lo dice); debe ser el contexto cargado del modelo.
CONTEXTO_POR_DEFECTO = int(os.environ.get("LOCAL_QWEN_CONTEXTO") or 16384)
CARACTERES_POR_TOKEN = 3.0
# El modelo razona antes de responder y ese razonamiento ocupa el mismo contexto (medido: entre
# 1000 y 4300 tokens por tarea). Si se queda corta, la respuesta se corta y no se escribe nada.
RESERVA_RAZONAMIENTO = 6000
SALIDA_MINIMA = 1500

PROMPT_SISTEMA = (
    "Eres un desarrollador senior experto. "
    "Implementa exactamente lo que solicita el arquitecto de software siguiendo al pie de la letra "
    "las reglas, arquitectura, convenciones y codigo de referencia proporcionados. "
    "Devuelve codigo limpio, completo y listo para usar, sin omitir fragmentos con '// TODO'."
)
INSTRUCCION_ARCHIVO = (
    " Tu respuesta se guarda tal cual en el archivo destino: devuelve unicamente el contenido "
    "completo de ese archivo, sin explicaciones y sin bloques de markdown."
)

PROMPT_LECTOR = (
    "Lees archivos por un arquitecto de software y le respondes corto. "
    "Responde en español solo lo que se pregunta, en {lineas} lineas como maximo y solo las necesarias, "
    "sin introducciones ni frases de relleno. "
    "Cita cada dato con ruta:linea usando el numero que va al inicio de cada linea. "
    "Si algo no aparece en los archivos, dilo; nunca lo inventes ni lo supongas."
)

mcp = FastMCP("LocalQwenCoder")
# Sin reintentos: un reintento repite una generacion de minutos y triplica la espera.
client = OpenAI(base_url=BASE_URL, api_key=API_KEY, timeout=TIEMPO_LIMITE, max_retries=0)


def resolver_ruta(ruta: str, raices: tuple[Path, ...] = (REPO_ROOT,)) -> Path:
    completa = (REPO_ROOT / Path(ruta).expanduser()).resolve()
    if not any(completa.is_relative_to(raiz) for raiz in raices):
        raise ValueError(f"La ruta '{ruta}' esta fuera de las carpetas permitidas.")
    return completa


def leer_texto(ruta: Path) -> str:
    return ruta.read_text(encoding="utf-8-sig")


def modelo_cargado() -> tuple[str, int]:
    # Con varias cuantizaciones descargadas el id lleva sufijo (qwen...@iq3_xxs). Se usa la que este cargada
    # para que LM Studio no cargue otra al recibir la peticion y se sature la memoria del equipo.
    url = f"{BASE_URL.removesuffix('/v1')}/api/v0/models"
    try:
        with urllib.request.urlopen(url, timeout=5) as respuesta:
            modelos = json.load(respuesta).get("data", [])
    except (OSError, ValueError):
        return modelo_de_api_openai(), CONTEXTO_POR_DEFECTO
    cargados = [m for m in modelos if m.get("state") == "loaded" and m.get("type") in ("llm", "vlm")]
    # Primero el modelo configurado; si no esta cargado, el modelo de texto que si lo este (para comparar modelos).
    cargados.sort(key=lambda m: str(m.get("id", "")).split("@")[0] != MODEL_ID)
    if cargados:
        return cargados[0]["id"], int(cargados[0].get("loaded_context_length") or CONTEXTO_POR_DEFECTO)
    # Nada cargado: LM Studio carga al vuelo el modelo que se pida (con su configuracion predeterminada).
    descargados = [m["id"] for m in modelos if m.get("type") in ("llm", "vlm")]
    return MODEL_ID or (descargados[0] if descargados else ""), CONTEXTO_POR_DEFECTO


def modelo_de_api_openai() -> str:
    # Servidores que no son LM Studio (sin /api/v0): el modelo configurado o el primero que liste /v1/models.
    if MODEL_ID:
        return MODEL_ID
    try:
        ids = [m.id for m in client.models.list().data]
    except OpenAIError:
        ids = []
    return ids[0] if ids else ""


def estimar_tokens(texto: str) -> int:
    return int(len(texto) / CARACTERES_POR_TOKEN) + 1


def leer_con_numeros(ruta: str) -> str:
    # Acepta "ruta:desde-hasta" para leer solo un rango de lineas.
    rango = re.fullmatch(r"(.+):(\d+)-(\d+)", ruta)
    archivo, desde, hasta = (rango.group(1), int(rango.group(2)), int(rango.group(3))) if rango else (ruta, 1, None)
    lineas = leer_texto(resolver_ruta(archivo, RAICES_LECTURA)).splitlines()
    fin = len(lineas) if hasta is None else min(hasta, len(lineas))
    return "\n".join(f"{n}: {lineas[n - 1]}" for n in range(max(desde, 1), fin + 1))


def armar_mensaje(
    tarea: str,
    especificacion: str,
    referencias: list[tuple[str, str]],
    ruta_destino: str,
    contenido_actual: str | None,
) -> str:
    # La instruccion de salida va al final: sin razonamiento, Qwen sigue mejor la ultima indicacion.
    partes = [f"ARCHIVO DE REFERENCIA: {ruta}\n{contenido}" for ruta, contenido in referencias]
    partes.append(f"TAREA A IMPLEMENTAR:\n{tarea}")
    if especificacion:
        partes.append(f"ESPECIFICACION Y REGLAS A SEGUIR:\n{especificacion}")
    if ruta_destino and contenido_actual is not None:
        partes.append(f"CONTENIDO ACTUAL DE {ruta_destino}:\n{contenido_actual}")
    if ruta_destino:
        cambios = " con todos los cambios aplicados" if contenido_actual is not None else ""
        partes.append(
            f"Responde unicamente con el codigo completo del archivo {ruta_destino}{cambios}, listo para guardarse."
        )
    return "\n\n".join(partes)


def extraer_codigo(respuesta: str) -> str:
    texto = re.sub(r"<think>.*?</think>", "", respuesta, flags=re.DOTALL).strip()
    if not texto.startswith("```"):
        return texto
    lineas = texto.splitlines()[1:]
    cierre = next((i for i, linea in enumerate(lineas) if linea.strip() == "```"), len(lineas))
    return "\n".join(lineas[:cierre])


def respaldar(destino: Path) -> Path:
    CARPETA_RESPALDOS.mkdir(parents=True, exist_ok=True)
    respaldo = CARPETA_RESPALDOS / "__".join(destino.relative_to(REPO_ROOT).parts)
    respaldo.write_bytes(destino.read_bytes())
    return respaldo


def escribir_conservando_formato(destino: Path, contenido: str) -> None:
    # Conserva BOM, fin de linea y salto final del archivo original para no ensuciar el diff.
    crudo = destino.read_bytes() if destino.exists() else b""
    texto = contenido.replace("\r\n", "\n").rstrip("\n")
    if not crudo or crudo.endswith(b"\n"):
        texto += "\n"
    if b"\r\n" in crudo:
        texto = texto.replace("\n", "\r\n")
    bom = codecs.BOM_UTF8 if crudo.startswith(codecs.BOM_UTF8) else b""
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_bytes(bom + texto.encode("utf-8"))


def diferencias(ruta: str, anterior: str, nuevo: str) -> str:
    def lineas(texto: str) -> list[str]:
        return (texto if texto.endswith("\n") else texto + "\n").splitlines(keepends=True)

    return "".join(difflib.unified_diff(lineas(anterior), lineas(nuevo), f"{ruta} (anterior)", ruta))


@mcp.tool()
def generar_codigo_local(
    tarea: str,
    archivo_destino: str = "",
    archivos_referencia: list[str] | None = None,
    especificacion_arquitectura: str = "",
) -> str:
    """
    Delega a Qwen (modelo local en la RTX 3060) la escritura de codigo: implementaciones,
    refactorizaciones o pruebas unitarias.

    archivo_destino: ruta relativa al repositorio. El resultado se escribe ahi y la herramienta
    devuelve el archivo nuevo completo o, si ya existia, el diff contra la version anterior
    (respaldada en .claude/mcp-local/respaldos).
    archivos_referencia: rutas que el servidor lee y le pasa a Qwen (estilo, interfaces, el
    SKILL.md que aplique). Relativas al repositorio, o en ~/.claude/skills y ~/.claude/plugins.
    No pegar codigo en los argumentos.
    especificacion_arquitectura: solo contratos o reglas que no esten en esos archivos.
    Las reglas generales del proyecto (.claude/mcp-local/reglas-qwen.md) se envian siempre.
    Sin archivo_destino devuelve el texto generado sin escribir nada.
    Si la peticion no cabe en el contexto de Qwen, devuelve ERROR sin llamar al modelo.
    """
    try:
        referencias = [
            (ruta, leer_texto(resolver_ruta(ruta, RAICES_LECTURA))) for ruta in archivos_referencia or []
        ]
        reglas = leer_texto(ARCHIVO_REGLAS) if ARCHIVO_REGLAS.is_file() else ""
        destino = resolver_ruta(archivo_destino) if archivo_destino else None
        if destino is not None and ".git" in destino.relative_to(REPO_ROOT).parts:
            raise ValueError("No se puede escribir dentro de .git.")
        contenido_actual = leer_texto(destino) if destino is not None and destino.is_file() else None
    except (ValueError, OSError) as error:
        return f"ERROR: {error}"

    ruta_destino = str(destino.relative_to(REPO_ROOT)) if destino is not None else ""
    sistema = PROMPT_SISTEMA + (INSTRUCCION_ARCHIVO if destino is not None else "")
    if reglas:
        sistema += f"\n\n{reglas}"
    mensaje = armar_mensaje(tarea, especificacion_arquitectura, referencias, ruta_destino, contenido_actual)

    modelo, contexto = modelo_cargado()
    entrada = estimar_tokens(sistema + mensaje)
    salida = max(SALIDA_MINIMA, estimar_tokens(contenido_actual or "") * 12 // 10)
    necesarios = entrada + salida + RESERVA_RAZONAMIENTO
    if necesarios > contexto:
        return (
            f"ERROR: la peticion necesita unos {necesarios} tokens (entrada {entrada}, salida {salida}, "
            f"razonamiento {RESERVA_RAZONAMIENTO}) y Qwen tiene cargado un contexto de {contexto}. "
            "Quita referencias, divide la tarea o aumenta el contexto del modelo en LM Studio."
        )

    try:
        respuesta = client.chat.completions.create(
            model=modelo,
            messages=[{"role": "system", "content": sistema}, {"role": "user", "content": mensaje}],
            temperature=0.15,
            max_tokens=contexto - entrada,
        )
    except OpenAIError as error:
        return f"ERROR: no se pudo consultar a Qwen: {error}"

    eleccion = respuesta.choices[0]
    uso = (
        f"{modelo} uso {respuesta.usage.prompt_tokens} tokens de entrada y "
        f"{respuesta.usage.completion_tokens} de salida, contexto {contexto}"
        if respuesta.usage
        else f"{modelo}, contexto {contexto}"
    )
    if eleccion.finish_reason == "length":
        return f"ERROR: la respuesta de Qwen se corto por el limite de contexto ({uso}); no se escribio nada."

    texto = eleccion.message.content or ""
    if destino is None:
        return texto

    codigo = extraer_codigo(texto)
    if not codigo.strip() or codigo.strip() in (ruta_destino, destino.name):
        return f"ERROR: Qwen no devolvio el codigo del archivo ({uso}); no se escribio nada. Respuesta: {texto[:200]}"

    if contenido_actual is None:
        escribir_conservando_formato(destino, codigo)
        return f"Escrito {ruta_destino} (nuevo, {len(codigo.splitlines())} lineas; {uso}).\n\n{codigo}"

    respaldo = respaldar(destino)
    escribir_conservando_formato(destino, codigo)
    cambios = diferencias(ruta_destino, contenido_actual, codigo) or "(sin cambios)"
    return (
        f"Escrito {ruta_destino} (reemplazado; respaldo en {respaldo.relative_to(REPO_ROOT)}; {uso}).\n\n"
        f"{cambios}"
    )


@mcp.tool()
def consultar_local(pregunta: str, archivos: list[str], lineas_maximas: int = 30) -> str:
    """
    Qwen lee archivos y responde corto, para que su contenido no entre al contexto de Claude.
    Sirve para ubicar o entender algo en mucho texto (varios archivos, un log o un diff largos)
    cuando grep o una lectura corta no bastan.

    archivos: rutas relativas al repositorio (o en ~/.claude/skills y ~/.claude/plugins); se puede
    limitar a un rango con "ruta:desde-hasta". Para la salida de un comando, redirigirla antes a
    .claude/mcp-local/salidas/<nombre>.txt (mkdir -p antes) y pasar esa ruta.
    La respuesta cita ruta:linea; verificar solo esas lineas antes de actuar.
    Si no cabe en el contexto de Qwen, devuelve ERROR con el tamano de cada archivo.
    """
    try:
        contenidos = [(ruta, leer_con_numeros(ruta)) for ruta in archivos]
    except (ValueError, OSError) as error:
        return f"ERROR: {error}"
    if not contenidos:
        return "ERROR: no se indico ningun archivo."

    sistema = PROMPT_LECTOR.format(lineas=lineas_maximas)
    mensaje = "\n\n".join(f"ARCHIVO: {ruta}\n{contenido}" for ruta, contenido in contenidos)
    mensaje += f"\n\nPREGUNTA:\n{pregunta}"

    modelo, contexto = modelo_cargado()
    entrada = estimar_tokens(sistema + mensaje)
    salida = lineas_maximas * 40
    necesarios = entrada + salida + RESERVA_RAZONAMIENTO
    if necesarios > contexto:
        tamanos = ", ".join(f"{ruta} ~{estimar_tokens(contenido)}" for ruta, contenido in contenidos)
        return (
            f"ERROR: la consulta necesita unos {necesarios} tokens y Qwen tiene cargado un contexto de {contexto}. "
            f"Tamano por archivo: {tamanos}. Divide la consulta o usa rangos ruta:desde-hasta."
        )

    try:
        respuesta = client.chat.completions.create(
            model=modelo,
            messages=[{"role": "system", "content": sistema}, {"role": "user", "content": mensaje}],
            temperature=0.1,
            # Todo el contexto libre: un modelo que razona largo no debe cortarse antes de contestar.
            max_tokens=contexto - entrada,
        )
    except OpenAIError as error:
        return f"ERROR: no se pudo consultar a Qwen: {error}"

    eleccion = respuesta.choices[0]
    texto = re.sub(r"<think>.*?</think>", "", eleccion.message.content or "", flags=re.DOTALL).strip()
    leidos = respuesta.usage.prompt_tokens if respuesta.usage else entrada
    corte = "; respuesta cortada por el limite de lineas" if eleccion.finish_reason == "length" else ""
    return f"{texto}\n\n[{modelo} leyo {leidos} tokens de {len(contenidos)} archivo(s){corte}]"


if __name__ == "__main__":
    mcp.run()
