# claude-modelo-local

**Conecte un modelo de lenguaje que corre en su propia GPU a Claude Code, para que Claude delegue en él la escritura de archivos largos y la lectura de textos grandes, y así gaste menos de su límite de uso.**

Claude actúa como arquitecto y revisor; el modelo local hace el trabajo pesado y barato. Todo se instala con un solo comando, a nivel de usuario, y queda disponible en todos sus proyectos.

📖 La historia completa (cómo medí en qué se va el consumo, qué modelos probé y por qué el reparto quedó así) está en el artículo [**Un modelo local como ayudante de Claude Code: qué conviene delegarle y qué no**](https://medium.com/@mahn10/un-modelo-local-como-ayudante-de-claude-code-qu%C3%A9-conviene-delegarle-y-qu%C3%A9-no-928d74af524b).

> Probado con Claude Code 2.1 (extensión de VS Code y CLI), LM Studio y Qwen3.8 27B en una RTX 3060 de 12 GB, sobre Linux (Arch y Debian en contenedor). El instalador de Windows está escrito pero no se ha probado en una máquina real.

---

## Índice

1. [Por qué](#1-por-qué)
2. [Cómo funciona](#2-cómo-funciona)
3. [Requisitos](#3-requisitos)
4. [Paso 1: preparar el servidor del modelo](#4-paso-1-preparar-el-servidor-del-modelo)
5. [Paso 2: red entre las máquinas](#5-paso-2-red-entre-las-máquinas)
6. [Paso 3: instalar](#6-paso-3-instalar)
7. [Paso 4: comprobar](#7-paso-4-comprobar)
8. [Paso 5: reglas de cada proyecto](#8-paso-5-reglas-de-cada-proyecto)
9. [Uso diario](#9-uso-diario)
10. [Tiempos y límites](#10-tiempos-y-límites)
11. [Qué modelo usar](#11-qué-modelo-usar)
12. [Lecciones aprendidas](#12-lecciones-aprendidas)
13. [Solución de problemas](#13-solución-de-problemas)
14. [Actualizar y desinstalar](#14-actualizar-y-desinstalar)
15. [Instalación manual (sin el script)](#15-instalación-manual-sin-el-script)
16. [Estructura del repositorio](#16-estructura-del-repositorio)

---

## 1. Por qué

Los planes de suscripción de Claude (Pro, Max) tienen un límite de uso por ventana de 5 horas y otro semanal. Al medir en qué se iba ese límite en un proyecto real de varias semanas, el resultado fue:

| Concepto | Parte del consumo |
|---|---|
| Releer el contexto de la conversación en cada mensaje (lectura de caché) | ~55 % |
| Agregar contenido nuevo al contexto (escritura de caché: archivos leídos, salidas de comandos) | ~28 % |
| Texto que genera Claude | ~17 % |
| ...de eso, código escrito en archivos | **~1.5 %** |

Dos conclusiones que guían todo el diseño:

- **Lo caro es lo que entra al contexto**, porque se vuelve a leer en cada mensaje siguiente. Un log de 2000 líneas que Claude lee una vez lo sigue pagando hasta el final de la sesión. Por eso la herramienta más útil es `consultar_local`: el modelo local lee el texto grande y Claude solo recibe una respuesta corta con citas `archivo:línea`.
- **Delegar la escritura de código ahorra poco y puede salir caro.** Solo conviene con archivos nuevos y largos (más de ~150 líneas) y bien definidos. Si hay que corregir lo que escribió el modelo local, cada turno extra relee todo el contexto y la corrección cuesta más de lo que se ahorró.

Por eso el instalador no solo conecta el modelo: también le da a Claude instrucciones sobre **cuándo** usarlo y cuándo no.

## 2. Cómo funciona

```
 Máquina con Claude Code                               Máquina con GPU
┌───────────────────────────────────────┐            ┌──────────────────────────┐
│ Claude Code                            │            │ LM Studio (u Ollama,     │
│   │  lee ~/.claude/CLAUDE.md           │            │ llama.cpp, vLLM...)      │
│   │  (cuándo y cómo delegar)           │            │                          │
│   ▼                                    │  HTTP      │  API compatible con      │
│ MCP "local-qwen" (stdio)               │──────────▶│  OpenAI en :1234/v1      │
│   ~/.claude/local-qwen/server.py       │ (Tailscale │                          │
│   ├─ generar_codigo_local              │  o LAN)    │  Modelo cargado en VRAM  │
│   └─ consultar_local                   │            └──────────────────────────┘
│   │                                    │
│   ▼ lee y escribe solo dentro del      │
│ proyecto abierto (+ ~/.claude/skills)  │
└───────────────────────────────────────┘
```

- **MCP** (Model Context Protocol) es la forma estándar de darle herramientas a Claude Code. Este repo trae un servidor MCP en Python ([`servidor/server.py`](servidor/server.py)) que Claude Code arranca solo, en la carpeta del proyecto abierto.
- El servidor habla con el modelo por la **API compatible con OpenAI**, la que exponen LM Studio, Ollama, llama.cpp y vLLM.
- Claude le pasa **rutas**, no contenido: el servidor lee los archivos del disco y se los manda al modelo, y ese texto nunca entra al contexto de Claude.

### Las dos herramientas

**`generar_codigo_local(tarea, archivo_destino, archivos_referencia, especificacion_arquitectura)`**

- Arma un mensaje con las reglas del proyecto, los archivos de referencia (leídos del disco), la tarea y la especificación, y se lo pasa al modelo.
- Antes de llamarlo, revisa que la petición quepa en el contexto del modelo; si no cabe, la rechaza sin llamarlo.
- No escribe nada si la respuesta se cortó (`finish_reason=length`) o si el modelo respondió solo con la ruta en lugar del código.
- Escribe el archivo conservando el formato del original (BOM, fin de línea CRLF o LF, salto final).
- Si el archivo ya existía, lo respalda en `.claude/mcp-local/respaldos/` y devuelve el **diff**; si es nuevo, devuelve el archivo completo. Así Claude revisa el resultado sin volver a leerlo.

**`consultar_local(pregunta, archivos, lineas_maximas=30)`**

- El modelo lee los archivos (acepta rangos: `ruta:desde-hasta`) con números de línea y responde corto, citando `ruta:línea`.
- Sirve para ubicar algo en logs largos, diffs grandes o varios archivos sin cargarlos en el contexto de Claude.

## 3. Requisitos

| Dónde | Qué | Notas |
|---|---|---|
| Máquina con GPU | [LM Studio](https://lmstudio.ai) (recomendado) u otro servidor compatible con OpenAI | 12 GB de VRAM bastan para un modelo de 27B cuantizado a ~3 bits |
| Máquina con Claude Code | [Claude Code](https://claude.com/claude-code) (CLI o extensión de VS Code) | Puede instalarse después del MCP: el instalador lo deja registrado igual |
| Máquina con Claude Code | Python 3.10 o más nuevo **con `venv`** | **Opcional**: si no está, el instalador descarga [uv](https://docs.astral.sh/uv/) y con él un Python propio, sin pedir permisos de administrador |
| Máquina con Claude Code | `curl` o `wget` (Linux/macOS) | Solo si hace falta descargar uv |
| Entre las dos | Red: misma LAN o [Tailscale](https://tailscale.com) | Pueden ser la misma máquina; entonces se usa `localhost` |

## 4. Paso 1: preparar el servidor del modelo

### Con LM Studio

1. Instale LM Studio y descargue un modelo para código (vea [Qué modelo usar](#11-qué-modelo-usar)).
2. Al cargar el modelo, en **Settings** del modelo:
   - **Context Length:** 32768. Menos contexto deja poco espacio para las referencias; más contexto quizás no quepa en la VRAM.
   - **Flash Attention:** activado.
   - **K Cache / V Cache Quantization:** `Q8_0`. Reduce a la mitad la memoria del contexto con una pérdida de calidad mínima.
   - **GPU Offload:** el máximo de capas que quepa sin desbordar la VRAM (vea abajo).
   - **Keep Model in Memory:** desactivado, para que no ocupe además la RAM del sistema.
3. En la pestaña **Developer**, encienda el servidor y active **Serve on Local Network** para que escuche en la red y no solo en `localhost`. Anote el puerto (1234 por defecto).
4. Compruebe desde la otra máquina:
   ```bash
   curl http://IP-DEL-SERVIDOR:1234/v1/models
   ```
   Debe devolver un JSON con los modelos.

**Cómo saber si cabe en la VRAM:** en Windows, en el Administrador de tareas → Rendimiento → GPU, mire la **memoria compartida de GPU**. Si sube más de ~0.5 GB al cargar el modelo, una parte está en la RAM y la velocidad cae a menos de la mitad. Baje capas de GPU Offload o el contexto.

**Si el modelo es multimodal** (tiene un archivo `mmproj-*.gguf` en su carpeta), sáquelo de ahí si no va a mandar imágenes. Se carga en la VRAM aunque no se use: en una prueba ocupaba 0.9 GB y empujaba el modelo a la memoria compartida.

**Razonamiento (thinking):** los modelos Qwen3 razonan antes de responder. El razonamiento mejora mucho la lectura (`consultar_local`) y poco la escritura, pero cuesta tiempo (vea [Tiempos y límites](#10-tiempos-y-límites)). Para apagarlo en LM Studio, agregue al inicio de la plantilla del prompt (Settings → Prompt Template):
```
{%- set enable_thinking = false %}
```
Desde la API no se puede apagar: `/no_think`, `chat_template_kwargs` y `reasoning_effort` no tuvieron efecto en las pruebas.

### Con Ollama, llama.cpp o vLLM

Sirven igual, porque el servidor solo usa la API compatible con OpenAI. Dos diferencias:

- La URL cambia: Ollama usa `http://IP:11434/v1`, y llama.cpp (`llama-server`) `http://IP:8080/v1`.
- Estos servidores no informan el contexto cargado. Indíquelo al instalar con `--contexto`, con el mismo valor que configuró en el servidor (`num_ctx` en Ollama, `-c` en llama.cpp).

## 5. Paso 2: red entre las máquinas

- **Misma máquina:** use `http://localhost:1234/v1`.
- **Misma red local:** use la IP local del servidor. Abra el puerto en el firewall de la máquina con GPU (en Windows, LM Studio pide permiso la primera vez).
- **Redes distintas:** instale [Tailscale](https://tailscale.com) en las dos máquinas y use la IP `100.x.y.z` del servidor. No hace falta abrir puertos a internet.
- **Claude Code dentro de un contenedor Docker:** el contenedor sale a la red a través del host. Si el host usa `ufw` con `ufw-docker`, el tráfico del contenedor hacia la red de Tailscale se bloquea; permítalo con `sudo ufw route allow out on tailscale0`, o con una regla más específica hacia la IP del servidor.

## 6. Paso 3: instalar

Clone o copie este repositorio en la máquina donde corre Claude Code y ejecute **un** comando:

**Linux y macOS**
```bash
bash instalar.sh --url http://IP-DEL-SERVIDOR:1234/v1 --modelo ID-DEL-MODELO --contexto 32768
```

**Windows (PowerShell)**
```powershell
powershell -ExecutionPolicy Bypass -File instalar.ps1 --url http://IP-DEL-SERVIDOR:1234/v1 --modelo ID-DEL-MODELO --contexto 32768
```

Si no pasa nada, se usa LM Studio en `localhost:1234` y el modelo que esté cargado.

### Opciones

| Opción | Por defecto | Para qué |
|---|---|---|
| `--url` | `http://localhost:1234/v1` | API compatible con OpenAI, terminada en `/v1` |
| `--modelo` | vacío = el que esté cargado | Id exacto del modelo (el que devuelve `/v1/models`). Con LM Studio conviene fijarlo: si no hay nada cargado, LM Studio lo carga solo |
| `--contexto` | `16384` | Contexto del modelo. LM Studio lo informa y este valor solo se usa si no responde; con otros servidores es obligatorio que coincida |
| `--tiempo-limite` | `1800` (30 min) | Segundos máximos por llamada al modelo (vea [Tiempos y límites](#10-tiempos-y-límites)) |
| `--api-key` | `lm-studio` | Solo si su servidor exige clave |
| `--nombre` | `local-qwen` | Nombre del MCP y de su carpeta. Permite instalar dos servidores con modelos distintos |
| `--desinstalar` | | Quita todo lo que se instaló |

### Qué hace el instalador

Los envoltorios (`instalar.sh`, `instalar.ps1`) solo buscan un Python 3.10+ que tenga `venv`. Si no lo encuentran, descargan uv a `~/.local/bin` y obtienen con él un Python 3.12. Después pasan el control a [`instalar.py`](instalar.py), que hace cinco pasos:

1. **Copia** `server.py`, `requirements.txt`, `protocolo.md` y el propio instalador a `~/.claude/<nombre>/`, es decir, `~/.claude/local-qwen/`. Desde ahí funciona todo: **la carpeta del repositorio ya no hace falta** y se puede borrar.
2. **Crea un entorno virtual** en `~/.claude/local-qwen/venv` e instala `mcp` y `openai`. Si ya existe un venv que no funciona (por ejemplo, porque cambió el Python del sistema), lo crea de nuevo.
3. **Registra el MCP a nivel de usuario** con `claude mcp add-json -s user`. Busca la CLI de Claude en el `PATH`, en `~/.claude/local`, en `~/.local/bin` y dentro de las extensiones de VS Code, Cursor y Windsurf. Si no la encuentra, escribe la misma entrada directamente en `~/.claude.json`, con un respaldo previo. La entrada guarda la URL, el modelo, el contexto y el tiempo límite como variables de entorno, y un `timeout` por servidor para Claude Code.
4. **Agrega a `~/.claude/CLAUDE.md`** las instrucciones de uso ([`servidor/protocolo.md`](servidor/protocolo.md)) entre los marcadores `<!-- local-qwen:inicio -->` y `<!-- local-qwen:fin -->`. Claude Code carga ese archivo en todos los proyectos. Lo que ya tuviera el archivo se conserva, y al reinstalar solo se reemplaza el bloque.
5. **Prueba la conexión** y muestra los modelos disponibles. Si el servidor está apagado, solo avisa: la instalación queda hecha.

Se puede ejecutar todas las veces que quiera; para cambiar la URL o el modelo, basta con volver a correrlo con otros valores.

Al terminar, **reinicie Claude Code**. En VS Code: `Ctrl+Shift+P` → **Developer: Reload Window**. Recargar no borra conversaciones, memorias ni configuración.

### Contenedores (devcontainers) y `CLAUDE_CONFIG_DIR`

- Si la variable `CLAUDE_CONFIG_DIR` está definida, Claude Code usa esa carpeta en lugar de `~/.claude` y guarda ahí su `.claude.json`. El instalador hace lo mismo.
- En un devcontainer, `~/.claude` se pierde al reconstruir el contenedor, salvo que la monte desde el host. Hay dos opciones:
  - montar `~/.claude` desde una carpeta del host y definir `CLAUDE_CONFIG_DIR=/home/<usuario>/.claude`, para que `.claude.json` también quede dentro;
  - volver a ejecutar el instalador después de cada reconstrucción (por ejemplo, desde `postCreateCommand`).
- El venv queda ligado al Python con el que se creó. Si la imagen cambia de versión de Python, el instalador lo detecta y lo crea de nuevo.

## 7. Paso 4: comprobar

1. En Claude Code escriba `/mcp`: `local-qwen` debe aparecer como **connected**. Desde la terminal también puede usar `claude mcp list`.
2. Pídale a Claude algo como: *"Usa consultar_local para decirme qué hace el archivo README.md, en una línea"*. La respuesta debe terminar con una nota del estilo `[modelo leyó N tokens de 1 archivo(s)]`.

## 8. Paso 5: reglas de cada proyecto

Lo que se instala es general. Lo propio de cada proyecto vive en el proyecto:

```
<proyecto>/.claude/mcp-local/
├── reglas-qwen.md   # reglas que se le mandan al modelo en cada generar_codigo_local
├── respaldos/       # versiones anteriores de los archivos que el modelo reescribió
└── salidas/         # salidas de comandos para que consultar_local las lea
```

- **`reglas-qwen.md`** es un resumen corto (1500–2000 tokens) de las convenciones del proyecto: lenguaje, arquitectura, estilo y prohibiciones. Parta de [`plantillas/reglas-qwen.ejemplo.md`](plantillas/reglas-qwen.ejemplo.md). Las instrucciones instaladas le piden a Claude que lo cree la primera vez que delegue en un proyecto que no lo tenga, resumiendo el `CLAUDE.md` del proyecto y sus guías.
- Agregue `.claude/mcp-local/` al `.gitignore` del proyecto. Claude también lo hace si falta.
- Las carpetas se crean solo cuando se usan, así que los proyectos donde no se usa el modelo quedan limpios.

## 9. Uso diario

No hace falta pedirle nada especial a Claude: las instrucciones de `~/.claude/CLAUDE.md` le dicen cuándo conviene usar el modelo local. En resumen:

| Situación | Qué hace Claude |
|---|---|
| Archivo **nuevo**, de más de ~150 líneas y bien definido (servicio, repositorio, DTO, pruebas, script) | Diseña el contrato, llama a `generar_codigo_local`, revisa el resultado, lo corrige con ediciones pequeñas y compila |
| Cambio a un archivo existente, o código corto | Lo escribe directamente |
| Log, diff o conjunto de archivos grande, donde `grep` no basta | Guarda la salida en `.claude/mcp-local/salidas/`, la pasa a `consultar_local` y verifica las líneas que cita |
| Proyecto chico, pregunta suelta o diseño todavía abierto | No usa el modelo local |
| El modelo local no responde o da error | Le avisa con el error y escribe el código directamente |

Si quiere forzarlo, pídalo explícitamente: *"delega este archivo en el modelo local"*.

## 10. Tiempos y límites

En el caso probado (modelo denso de 27B, RTX 3060 12 GB, todas las capas en la GPU), el modelo genera unos **20 tokens/s** y lee la entrada a unos **100 tokens/s**. Con razonamiento activado:

| Tarea | Tiempo típico |
|---|---|
| `consultar_local` sobre ~16K tokens | ~3 min |
| Archivo de ~50–100 líneas | 2–7 min |
| Archivo de ~200 líneas con especificación detallada | **más de 10 min** |

Intervienen tres límites de tiempo. Entenderlos evita sorpresas:

1. **Cliente de OpenAI (dentro de `server.py`).** Por defecto corta cada petición a los 10 minutos y **la reintenta sola hasta 2 veces, desde cero**. Con generaciones largas, el modelo trabaja 10 minutos, el cliente corta, manda otra vez la misma petición y el trabajo se pierde. Este repo lo configura sin reintentos y con el tiempo de `--tiempo-limite`.
2. **Claude Code.** Si una herramienta MCP pasa **30 minutos sin responder ni reportar progreso**, la aborta con el mensaje *"sent no response or progress for 1800s"*. Se puede ampliar por servidor con la clave `timeout` (en milisegundos) de su entrada en `.claude.json`, o para todos con la variable `CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT`. El instalador pone `timeout` igual a `--tiempo-limite` más un minuto.
3. **El propio modelo.** Lo limita el contexto: si el razonamiento consume el espacio de la respuesta, esta se corta y el servidor no escribe nada. `server.py` reserva 6000 tokens para razonar, porque se midieron entre 1000 y 4300 por tarea.

Si una tarea va a tardar más de ~15 minutos, conviene dividirla, apagar el razonamiento o usar un modelo más rápido (vea la tabla de la sección siguiente).

## 11. Qué modelo usar

Banco de pruebas propio: 4 tareas de código C#, calificadas al compilar, y 4 de lectura con respuesta exacta, con 3 repeticiones cada una (24 puntos). Hardware: RTX 3060 12 GB, 24 GB de RAM, contexto de 32K.

| Modelo (cuantización) | Razonamiento | Puntos | Duración del banco | Notas |
|---|---|---|---|---|
| **Qwen3.8 27B GSQ-RCO (IQ3_XXS, 10.1 GB)** | sí | **21/24** | 63 min | Código 9/12 (sus fallos son erratas que detecta el compilador), lectura 12/12. **Elegido** |
| Gemma 4 12B QAT (Q4_0) | sí | 18/24 | 60 min | Más rápido por token, pero razona más largo; errores de tipos |
| Qwen3.6 35B-A3B MoE (IQ3_XXS) | sí | 16/24 | 48 min | Lee muy rápido (MoE); escribe peor |
| Qwen3.5 9B (Q6_K) | sí | 13/24 | 43 min | Bueno para leer, flojo para escribir |
| Qwen3.6 35B-A3B MoE (IQ3_XXS) | no | 11/24 | 6 min | Muy rápido, pero no compila |

Conclusiones:

- **Para escribir código importa más el tamaño del modelo que la cuantización.** Un 27B denso a ~3 bits supera a modelos más chicos con más bits.
- **El razonamiento ayuda mucho a leer y poco a escribir.** Si el modelo se usa sobre todo para `consultar_local`, actívelo; si solo genera código y el tiempo importa, se puede apagar.
- Con 12 GB de VRAM, prefiera un modelo que quepa **completo** en la GPU. Desbordar a la memoria compartida reduce la velocidad a menos de la mitad.

## 12. Lecciones aprendidas

- **El modelo copia lo que ve.** Si un archivo de referencia tiene una caché, el modelo agrega una caché. Pase como referencia la interfaz o el contrato que el archivo debe cumplir y archivos de estilo **sin lógica ajena a la tarea**. Incluso nombrar algo en las reglas ("no copies la caché") lo empuja a hacerlo: es mejor no mencionarlo.
- **Sin la interfaz como referencia, cambia las firmas.** Pásela siempre.
- **Siempre hay que revisar y compilar.** Los errores típicos son un `using` olvidado, conversiones de tipo y nombres con erratas.
- **La instrucción de salida va al final del mensaje.** Los modelos siguen mejor la última indicación; por eso el servidor cierra con "responde únicamente con el código completo del archivo X".
- **El prefijo repetido se cachea.** LM Studio guarda el inicio del mensaje (las reglas del proyecto), y el primer token de la segunda llamada bajó de 2.8 s a 0.1 s. Mantenga las reglas al inicio y estables.
- **Medir antes de cambiar de modelo.** Una sola corrida por tarea engaña: haga al menos 3 repeticiones y use las mismas reglas.
- **No vale la pena hacer fine-tuning** para esto: lo que falla es la precisión general del lenguaje, no conocer el proyecto, y eso se corrige con referencias, no con entrenamiento.

## 13. Solución de problemas

| Síntoma | Causa probable | Qué hacer |
|---|---|---|
| `/mcp` no muestra `local-qwen` | Claude Code no se reinició, o tiene otra carpeta de configuración | Recargue la ventana. Revise que `CLAUDE_CONFIG_DIR` sea la misma al instalar y al usar Claude Code |
| `local-qwen` aparece como *failed* | El venv no arranca | Vuelva a correr el instalador (recrea el venv). Para ver el error: `~/.claude/local-qwen/venv/bin/python ~/.claude/local-qwen/server.py` |
| `Connection refused` o `timed out` al llamar | Servidor apagado, sin **Serve on Local Network**, firewall o Tailscale | `curl http://IP:PUERTO/v1/models` desde la máquina de Claude Code. En contenedores, revise las reglas de `ufw-docker` |
| *"sent no response or progress for 1800s"* | La generación pasó del límite de Claude Code | Reinstale con un `--tiempo-limite` mayor, divida la tarea o apague el razonamiento |
| En LM Studio se ve "request 2" y "request 3" con la misma tarea | Reintentos automáticos del cliente (versión vieja del servidor) | Actualice: esta versión no reintenta |
| *"la petición no cabe en el contexto"* | Referencias demasiado grandes | Pase menos referencias o rangos (`ruta:desde-hasta`), o suba el contexto del modelo |
| La respuesta sale cortada y no se escribe el archivo | El razonamiento llenó el contexto | Suba el contexto o apague el razonamiento |
| LM Studio carga un segundo modelo y se satura la memoria | La petición pidió un id distinto al cargado | Fije `--modelo` con el id exacto. El servidor ya prefiere el modelo cargado |
| `ImportError: cannot import name 'FastMCP'` | Se instaló `mcp` 2.x a mano | Use el `requirements.txt` del repo (fija `mcp` 1.x) |
| Windows: `python` abre Microsoft Store | Es el acceso directo de la Store, no un Python real | El instalador lo detecta y usa uv; no hace falta hacer nada |

## 14. Actualizar y desinstalar

- **Actualizar:** traiga la versión nueva del repositorio y vuelva a ejecutar el instalador con las mismas opciones.
- **Cambiar de servidor o de modelo:** ejecute el instalador otra vez con otro `--url` o `--modelo`.
- **Desinstalar:** el instalador dejó una copia de sí mismo en `~/.claude/local-qwen/`. Ejecútela con el Python del sistema, no con el del venv, porque el venv se borra:
  ```bash
  python3 ~/.claude/local-qwen/instalar.py --desinstalar          # Linux/macOS
  py -3 $env:USERPROFILE\.claude\local-qwen\instalar.py --desinstalar   # Windows
  ```
  Quita el registro del MCP, el bloque de `~/.claude/CLAUDE.md` (o el archivo, si queda vacío) y la carpeta `~/.claude/local-qwen`. No toca las carpetas `.claude/mcp-local/` de los proyectos.

## 15. Instalación manual (sin el script)

Para replicarlo a mano, o si lo hace otro asistente:

1. Copie `servidor/server.py`, `servidor/requirements.txt` y `servidor/protocolo.md` a `~/.claude/local-qwen/`.
2. Cree el venv e instale las dependencias:
   ```bash
   python3 -m venv ~/.claude/local-qwen/venv
   ~/.claude/local-qwen/venv/bin/python -m pip install -r ~/.claude/local-qwen/requirements.txt
   ```
3. Registre el MCP a nivel de usuario. En Windows, `command` es `...\venv\Scripts\python.exe`:
   ```bash
   claude mcp add-json -s user local-qwen '{
     "type": "stdio",
     "command": "/home/USUARIO/.claude/local-qwen/venv/bin/python",
     "args": ["/home/USUARIO/.claude/local-qwen/server.py"],
     "env": {
       "LOCAL_QWEN_URL": "http://IP:1234/v1",
       "LOCAL_QWEN_MODELO": "ID-DEL-MODELO",
       "LOCAL_QWEN_API_KEY": "lm-studio",
       "LOCAL_QWEN_CONTEXTO": "32768",
       "LOCAL_QWEN_TIEMPO_LIMITE": "1800"
     },
     "timeout": 1860000
   }'
   ```
   Sin la CLI, agregue ese mismo objeto en `mcpServers.local-qwen` de `~/.claude.json` (o de `$CLAUDE_CONFIG_DIR/.claude.json`).
4. Pegue el contenido de `protocolo.md` en `~/.claude/CLAUDE.md`.
5. Reinicie Claude Code y compruebe con `/mcp`.

**Variables de entorno de `server.py`:**

| Variable | Por defecto | Uso |
|---|---|---|
| `LOCAL_QWEN_URL` | `http://localhost:1234/v1` | API compatible con OpenAI |
| `LOCAL_QWEN_MODELO` | vacío | Modelo preferido; si está vacío, usa el cargado (LM Studio) o el primero de `/v1/models` |
| `LOCAL_QWEN_API_KEY` | `lm-studio` | Clave para el encabezado `Authorization` |
| `LOCAL_QWEN_CONTEXTO` | `16384` | Contexto si el servidor no lo informa |
| `LOCAL_QWEN_TIEMPO_LIMITE` | `1800` | Segundos por llamada al modelo |

El servidor toma como raíz del proyecto la carpeta desde la que Claude Code lo arranca. Solo lee archivos dentro de esa carpeta y de `~/.claude/skills` y `~/.claude/plugins`, solo escribe dentro de la carpeta del proyecto y nunca toca `.git`.

## 16. Estructura del repositorio

```
claude-modelo-local/
├── README.md                        # esta guía
├── ARTICULO.md                      # el artículo (publicado en Medium, enlace al inicio)
├── LICENSE                          # licencia MIT
├── instalar.sh                      # envoltorio Linux/macOS: elige Python o trae uv
├── instalar.ps1                     # envoltorio Windows
├── instalar.py                      # instalador real (solo biblioteca estándar)
├── servidor/
│   ├── server.py                    # servidor MCP (generar_codigo_local, consultar_local)
│   ├── requirements.txt             # mcp 1.x y openai, versiones fijas
│   └── protocolo.md                 # instrucciones para Claude (van a ~/.claude/CLAUDE.md)
└── plantillas/
    └── reglas-qwen.ejemplo.md       # punto de partida para las reglas de cada proyecto
```

## Licencia

[MIT](LICENSE).
