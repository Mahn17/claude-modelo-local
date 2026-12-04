# Modelo local (MCP `local-qwen`) en todos los proyectos

El MCP de usuario `local-qwen` conecta un modelo local (LM Studio u otro servidor compatible con OpenAI). Sirve para gastar menos del límite de uso de Claude. Úsalo siempre que convenga, en cualquier proyecto; si no conviene, no lo uses.

## Cuándo conviene
- **`generar_codigo_local`:** solo para **archivos nuevos largos (más de ~150 líneas) y bien definidos** (servicios, repositorios, endpoints, entidades, DTOs, validadores, pruebas unitarias, scripts). Los cambios a archivos existentes y el código corto escríbelos directo: cada turno extra relee todo el contexto, y una sola corrección cuesta más de lo que ahorra delegar.
- **`consultar_local`:** para ubicar o entender algo en mucho texto (varios archivos, un log o un diff largos) cuando `grep` o una lectura corta no bastan. Si `grep` o una lectura corta dan la respuesta exacta, no lo uses: son exactos y más baratos.
- **No lo uses** en proyectos chicos, scripts sueltos, sesiones de solo preguntas ni cuando el diseño todavía no está claro.

## Protocolo de delegación
1. **Tú (arquitecto y revisor):** analizas el requerimiento, exploras el proyecto y diseñas la solución (carpetas, nombres, firmas de interfaces y contratos).
2. **Llamada a `generar_codigo_local`**, un archivo por llamada:
   - `tarea`: qué debe contener o cambiar el archivo.
   - `archivo_destino`: ruta relativa a la raíz del proyecto (la herramienta escribe el archivo; solo puede escribir dentro del proyecto abierto).
   - `archivos_referencia`: rutas que el modelo debe ver (la interfaz o contrato que cumple, archivos parecidos para el estilo y, si aplica, el `SKILL.md` del skill activo en `~/.claude/skills` o `~/.claude/plugins`). El servidor los lee; no copies su contenido en los argumentos. Elige referencias sin lógica ajena a la tarea: el modelo copia lo que ve.
   - `especificacion_arquitectura`: solo contratos o reglas que no estén en esas referencias ni en `reglas-qwen.md`, en pocas líneas.
   - Si responde que la petición no cabe en su contexto, quita referencias o divide la tarea.
3. **Revisión:** la herramienta devuelve el archivo nuevo o el diff (respaldo en `.claude/mcp-local/respaldos`). Revísalo sin reescribirlo completo, corrige con ediciones pequeñas y corre la compilación o las pruebas.
4. **Si falla:** si la herramienta no responde o da error, avisa al usuario con el error y escribe el código directo, sin quedarte esperando.

## Por proyecto
- Las reglas que el servidor manda siempre al modelo están en `<proyecto>/.claude/mcp-local/reglas-qwen.md`: un resumen corto de las reglas del proyecto (CLAUDE.md, AGENTS.md, guías de estilo). La primera vez que delegues en un proyecto que no lo tenga, créalo; si cambian esas fuentes, actualízalo.
- `.claude/mcp-local/` (reglas, respaldos, salidas) debe estar en el `.gitignore` del proyecto; agrégalo si falta.

## Salidas acotadas
Lo que más gasta el límite es lo que entra al contexto, porque se relee en cada mensaje siguiente.
1. Filtra antes de mirar (`grep -n`, `head`, `tail`, `wc -l`, `git diff --stat`), lee archivos por rangos cuando sepas dónde buscar y no vuelques archivos, logs, diffs ni resultados de SQL completos si solo necesitas una parte.
2. Para la salida larga de un comando: `mkdir -p .claude/mcp-local/salidas`, redirígela a `.claude/mcp-local/salidas/<nombre>.txt`, mide con `wc -l` y, si pasa de ~100 líneas, pásale esa ruta a `consultar_local` (acepta `ruta:desde-hasta`); si es más corta, léela directo.
3. Antes de actuar sobre lo que responda `consultar_local`, verifica solo las líneas que cite: puede equivocarse en una condición aunque cite bien la línea.
