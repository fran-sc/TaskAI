---
name: generar-tarea
description: (FASE 4, NO IMPLEMENTADA) Genera una tarea nueva (cuadernos BLANK y RESUELTO, datos y rúbrica) con la misma estructura que las tareas existentes. Úsala solo cuando el profesor confirme que la fase 4 está implementada.
---

# generar-tarea — PENDIENTE DE DISEÑO E IMPLEMENTACIÓN

> **Estado:** no implementada. No generes tareas todavía.

## Ideas de partida (a validar con el profesor)

- Tomar como modelo la estructura detectada en `tareas/*/cuestiones.json`:
  celda de identificación del alumno, título y objetivo, cuestiones
  `## N️⃣ Título` con viñetas, celda `> [RESULTADO ESPERADO]` y celda de
  código `# SOLUCIÓN`.
- Generar primero el RESUELTO y su conjunto de datos, ejecutarlo **en un
  entorno aislado** para obtener los resultados esperados reales, y derivar
  el BLANK eliminando las soluciones.
- Comprobar con `taskai preparar` que la tarea generada se extrae sin avisos.
