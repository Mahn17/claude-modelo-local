# Reglas del proyecto para el modelo local

<!-- Copie este archivo a <proyecto>/.claude/mcp-local/reglas-qwen.md y ajústelo.
     El servidor lo agrega al mensaje de sistema en cada llamada a generar_codigo_local.
     Manténgalo corto (unos 1500-2000 tokens): se envía siempre y ocupa contexto del modelo. -->

## Lenguaje y estilo
- Lenguaje y versión: (por ejemplo, C# 12 / .NET 8, TypeScript 5, Python 3.12).
- Nombres: (idioma y convención; por ejemplo, métodos en PascalCase y en español).
- Comentarios: solo para explicar el porqué, no el qué.

## Arquitectura
- Capas y carpetas: (dónde va cada tipo de archivo).
- Acceso a datos: (ORM o librería, consultas parametrizadas, transacciones).
- Manejo de errores: (excepciones, resultados, registro).

## Prohibido
- Inventar métodos, tipos o endpoints que no estén en las referencias.
- Copiar lógica de los archivos de referencia que la tarea no pide (cachés, parámetros extra).
- Cambiar firmas de las interfaces que se pasan como referencia.
- Dejar código muerto, TODOs o notas para el revisor dentro del código.
