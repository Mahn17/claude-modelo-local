# Un modelo local como ayudante de Claude Code: qué conviene delegarle y qué no

*Conecté un modelo que corre en mi propia GPU a Claude Code para gastar menos del límite de uso. Lo que aprendí al medir cambió por completo qué le delego.*

---

Si usa Claude Code con un plan Pro o Max, conoce el aviso: se acabó el límite de esta ventana de 5 horas, o el de la semana. A mí no me pasaba seguido, pero cuando pasaba era muy molesto. Trabajaba en un proyecto de C# y .NET que llevaba varias semanas y tenía una idea que parecía obvia: tengo una RTX 3060 de 12 GB sin hacer nada; si un modelo local escribe el código, Claude solo tiene que revisarlo y gastaré mucho menos.

La idea era casi correcta, pero apuntaba al lugar equivocado. Este artículo cuenta cómo lo descubrí, qué construí al final y qué esperar si lo replica. Todo está en un repositorio que se instala con un solo comando (al final está el enlace).

## Primero, medir

Antes de construir nada, revisé en qué se iba el consumo. Claude Code guarda cada conversación en archivos JSONL con el uso de tokens de cada mensaje, así que lo sumé por concepto en las conversaciones del proyecto:

| Concepto | Parte del consumo |
|---|---|
| Releer el contexto de la conversación en cada mensaje (lectura de caché) | ~55 % |
| Agregar contenido nuevo al contexto (escritura de caché: archivos leídos, salidas de comandos) | ~28 % |
| Texto que genera Claude | ~17 % |
| ...de eso, código escrito en archivos | **~1.5 %** |

El código que Claude escribía en archivos, lo que yo quería delegar, era **el 1.5 %** del consumo. Aunque el modelo local escribiera todo el código gratis, el ahorro sería casi nulo.

Lo caro es otra cosa: **lo que entra al contexto**. Cada mensaje vuelve a leer toda la conversación anterior. Un log de 2000 líneas que Claude lee una vez lo sigue pagando en cada mensaje hasta que termina la sesión. Lo mismo pasa con un diff largo, una consulta SQL que devuelve cientos de filas o cinco archivos abiertos solo para encontrar un método.

Así que el objetivo cambió. Ya no era "que el modelo local escriba el código", sino **"que el texto grande no entre al contexto de Claude"**.

## La idea: Claude diseña, el modelo local hace lo pesado

El reparto final quedó así:

- **Claude** es el arquitecto y el revisor: entiende el requerimiento, explora el proyecto, diseña los contratos y revisa el resultado.
- **El modelo local** lee lo que es grande y escribe lo que es largo y está bien definido.

La pieza que los conecta es un servidor **MCP** (Model Context Protocol), la forma estándar de darle herramientas nuevas a Claude Code. Es un script de Python que Claude Code arranca solo y que habla con el modelo por la API compatible con OpenAI, la que ofrecen LM Studio, Ollama, llama.cpp y vLLM.

```
Claude Code ──(MCP)──▶ server.py ──(HTTP, API de OpenAI)──▶ LM Studio + modelo en la GPU
                          │
                          └─ lee y escribe los archivos del proyecto en el disco
```

El detalle que hace que funcione: **Claude le pasa rutas, no contenido**. El servidor lee los archivos del disco y se los manda al modelo. Ese texto nunca pasa por el contexto de Claude, así que Claude nunca lo paga.

### Dos herramientas

**`consultar_local(pregunta, archivos)`** es la que más ahorra. El modelo lee los archivos con números de línea (acepta rangos como `log.txt:2000-4000`) y responde en pocas líneas, citando `archivo:línea`. Claude recibe 20 líneas en lugar de 2000 y luego verifica solo las líneas citadas.

**`generar_codigo_local(tarea, archivo_destino, archivos_referencia, especificacion)`** escribe un archivo. Junta las reglas del proyecto, los archivos de referencia, la tarea y la especificación, y se lo pasa al modelo. Después escribe el resultado y le devuelve a Claude el diff (o el archivo, si es nuevo). Así Claude no tiene que volver a abrirlo para revisarlo.

Esta segunda herramienta ahorra mucho menos de lo que esperaba, por la razón de arriba: si Claude tiene que corregir lo que escribió el modelo, cada turno extra relee todo el contexto, y una sola corrección puede costar más de lo que se ahorró. Solo conviene con **archivos nuevos, de más de ~150 líneas y bien definidos**: un servicio, un repositorio, DTOs, pruebas o un script.

## El hardware y sus trampas

La máquina con la GPU es distinta de la que usa Claude Code (que además corre dentro de un contenedor Docker). Las uní con [Tailscale](https://tailscale.com), así que no tuve que abrir puertos a internet. El modelo lo sirve [LM Studio](https://lmstudio.ai).

Con 12 GB de VRAM, cada gigabyte cuenta. Lo que aprendí:

- **Que el modelo quepa entero en la GPU importa más que casi todo.** En Windows, el Administrador de tareas muestra la "memoria compartida de GPU". Si sube más de medio gigabyte al cargar el modelo, una parte quedó en la RAM y la velocidad cae a menos de la mitad.
- **La caché del contexto cuantizada a `Q8_0`**, con Flash Attention, usa la mitad de memoria y casi no pierde calidad. Con eso cupo un contexto de 32K tokens.
- **Los modelos multimodales cargan su parte de visión aunque no les mande imágenes.** El archivo `mmproj-*.gguf` ocupaba 0.9 GB y empujaba el modelo a la memoria compartida. Lo saqué de la carpeta y listo.
- **Si Claude Code corre en un contenedor y el host usa `ufw-docker`**, el contenedor no llega a la red de Tailscale aunque el host sí. Se arregla con una regla `ufw route allow` hacia la interfaz `tailscale0`.

## Elegir el modelo: medir, no adivinar

Probé varios modelos a ojo y cada uno parecía bueno o malo según el día. Así que armé un banco de pruebas: 8 tareas sacadas del proyecto real, con 3 repeticiones cada una y siempre con las mismas reglas.

- **4 de escritura**, calificadas al compilar: dos archivos nuevos (un servicio y una clase de acceso a datos con Dapper) y dos cambios a archivos existentes, donde además se revisa que no haya tocado líneas que no debía.
- **4 de lectura con respuesta exacta**: decidir el estado de algo leyendo las reglas en el código, encontrar unos multiplicadores y listar los 19 handlers de una página.

Hardware: RTX 3060 de 12 GB, 24 GB de RAM y contexto de 32K.

| Modelo (cuantización) | Razonamiento | Puntos | Tiempo del banco |
|---|---|---|---|
| **Qwen3.8 27B GSQ-RCO (IQ3_XXS, 10.1 GB)** | sí | **21/24** | 63 min |
| Gemma 4 12B QAT (Q4_0) | sí | 18/24 | 60 min |
| Qwen3.6 35B-A3B MoE (IQ3_XXS) | sí | 16/24 | 48 min |
| Qwen3.5 9B (Q6_K) | sí | 13/24 | 43 min |
| Qwen3.6 35B-A3B MoE (IQ3_XXS) | no | 11/24 | 6 min |

Tres conclusiones me sorprendieron:

1. **Para escribir código pesa más el tamaño del modelo que la cuantización.** Un modelo denso de 27B, comprimido a unos 3 bits, le gana a modelos más chicos con más bits. Además, sus fallos fueron erratas (un `using` olvidado, un nombre mal escrito), que el compilador detecta al instante.
2. **El razonamiento ayuda mucho a leer y poco a escribir.** El mismo modelo MoE con y sin razonamiento: sin él terminó el banco en 6 minutos, pero se equivocó justo en la tarea de lectura que exigía seguir una condición.
3. **Una sola corrida engaña.** Un modelo que acertó una tarea la primera vez la falló en las dos siguientes. Con menos de 3 repeticiones habría elegido mal.

## Los tres relojes

Con razonamiento activado, el modelo elegido genera unos 20 tokens por segundo y lee unos 100. Una consulta sobre 16K tokens tarda unos 3 minutos; un archivo de 200 líneas, más de 10. A esas duraciones aparecen límites de tiempo que no sabía que existían:

1. **El cliente de OpenAI corta cada petición a los 10 minutos y la reintenta sola, desde cero, hasta 2 veces.** Lo descubrí porque LM Studio mostraba "request 2" y "request 3" con la misma tarea: el modelo trabajaba 10 minutos, el cliente se rendía y le volvía a pedir lo mismo. Ahora el servidor usa el cliente sin reintentos y con un tiempo límite configurable.
2. **Claude Code aborta una herramienta MCP que pasa 30 minutos sin responder ni reportar progreso.** Cada servidor puede ampliar ese límite con la clave `timeout` de su configuración, y el instalador la pone.
3. **El contexto del modelo.** Si el razonamiento consume el espacio de la respuesta, el código sale cortado. Medí entre 1000 y 4300 tokens de razonamiento por tarea, así que el servidor reserva 6000 y, si la respuesta se cortó de todos modos, no escribe nada.

Por cierto, en LM Studio el razonamiento de Qwen3 no se puede apagar desde la API: `/no_think`, `chat_template_kwargs` y `reasoning_effort` no tuvieron efecto. Hay que hacerlo en la plantilla del prompt del modelo.

## Lo que el modelo local hace mal, y cómo se compensa

- **Copia lo que ve.** Le pasé como referencia de estilo un archivo que tenía una caché, y el código nuevo salió con una caché que nadie pidió. Peor aún: al escribir en las reglas "no agregues caché", la agregó más veces. Lo que funciona es pasarle referencias **sin lógica ajena a la tarea** y no mencionar lo que no debe hacer.
- **Si no ve la interfaz, cambia las firmas.** Ahora siempre recibe el contrato que debe cumplir.
- **Sigue mejor la última instrucción.** El servidor cierra cada mensaje con "responde únicamente con el código completo del archivo X". Así dejó de responder con explicaciones o, en un caso, solo con la ruta del archivo.
- **El prefijo repetido sale gratis.** LM Studio guarda en caché el inicio del mensaje, que son las reglas del proyecto. En la segunda llamada, el primer token bajó de 2.8 s a 0.1 s. Por eso las reglas van primero y no cambian entre llamadas.
- **Siempre hay que compilar.** Claude revisa el diff, corrige con ediciones pequeñas y compila. Nunca se acepta un archivo sin eso.

¿Y si le hiciera fine-tuning con mi código? Lo pensé y lo descarté: el modelo no falla por no conocer el proyecto, sino por precisión general del lenguaje. Eso se corrige con buenas referencias, no con entrenamiento.

## Enseñarle a Claude cuándo usarlo

Conectar el modelo es la mitad del trabajo. La otra mitad es que Claude sepa **cuándo** conviene usarlo y cuándo no, porque usarlo mal sale más caro que no usarlo.

Para eso, el instalador agrega un protocolo a `~/.claude/CLAUDE.md`, el archivo de instrucciones que Claude Code carga en todos los proyectos. En resumen:

| Situación | Qué hace Claude |
|---|---|
| Archivo nuevo, largo y bien definido | Diseña el contrato, delega, revisa el diff y compila |
| Cambio a un archivo existente o código corto | Lo escribe directo |
| Log, diff o conjunto de archivos grande | Guarda la salida en un archivo y se la pasa a `consultar_local` |
| `grep` o una lectura corta bastan | Los usa: son exactos y más baratos |
| Proyecto chico o diseño todavía abierto | No usa el modelo local |
| El modelo local falla o no responde | Avisa y lo escribe él |

El protocolo también le pide a Claude que filtre antes de mirar (`grep -n`, `head`, `git diff --stat`) y que nunca vuelque archivos completos si solo necesita una parte. Esa regla ahorra incluso cuando no se usa el modelo local.

Lo propio de cada proyecto, como lenguaje, arquitectura y convenciones, vive en un archivo corto dentro del proyecto (`.claude/mcp-local/reglas-qwen.md`) que el servidor le manda al modelo en cada llamada.

## Un comando, en todos los proyectos

Al principio tenía todo configurado a mano dentro de un solo proyecto. Para usarlo en cualquiera, lo empaqueté en un instalador:

```bash
bash instalar.sh --url http://IP-DEL-SERVIDOR:1234/v1 --modelo ID-DEL-MODELO --contexto 32768
```

El instalador hace cinco cosas:

1. Copia el servidor a `~/.claude/local-qwen/`. Después de eso, la carpeta del repositorio ya no hace falta.
2. Crea un entorno virtual de Python con sus dependencias. Si no hay un Python adecuado, descarga [uv](https://docs.astral.sh/uv/) y obtiene uno sin pedir permisos de administrador.
3. Registra el MCP a nivel de usuario, con lo que queda disponible en todos los proyectos.
4. Agrega el protocolo a `~/.claude/CLAUDE.md` entre dos marcadores. Lo que el archivo ya tuviera se conserva.
5. Prueba la conexión con el servidor del modelo.

Se puede volver a ejecutar sin problema, y también sirve para desinstalar.

Una advertencia que aprendí de la peor manera: si Claude Code corre dentro de un devcontainer, **todo esto vive en `~/.claude`, que se pierde al reconstruir el contenedor** salvo que esté montada desde el host. Reconstruí el contenedor antes de montarla y perdí la instalación, junto con varios días de conversaciones. Monte esa carpeta desde el host y defina `CLAUDE_CONFIG_DIR`, o vuelva a correr el instalador después de cada reconstrucción.

## Qué esperar

Siendo honesto sobre los números:

- **No espere que el modelo local escriba su proyecto.** El código en archivos era el 1.5 % del consumo. Delegarlo solo conviene en el caso estrecho de archivos nuevos, largos y bien definidos.
- **La ganancia está en lo que no entra al contexto:** logs, diffs y búsquedas en muchos archivos que el modelo local lee para que Claude no tenga que hacerlo. Ese ahorro se acumula, porque cada token que no entra no se relee en ningún mensaje posterior.
- **Es lento.** Minutos por tarea, no segundos. Funciona mejor para tareas que pueden esperar mientras Claude hace otra cosa, o cuando el límite ya está cerca.
- **No necesita una GPU enorme.** 12 GB alcanzan para un modelo de 27B bien elegido.

## Replíquelo

El repositorio trae el servidor, los instaladores para Linux, macOS y Windows, el protocolo y una plantilla para las reglas de cada proyecto. El README es la guía completa: configuración de LM Studio, red, opciones del instalador, solución de problemas e instalación manual paso a paso, por si la quiere hacer otra persona u otro asistente.

**Repositorio:** https://github.com/mahn17/claude-modelo-local

Si lo prueba con otra GPU u otro modelo, mida con al menos 3 repeticiones antes de sacar conclusiones. A mí me ahorró elegir mal dos veces.
