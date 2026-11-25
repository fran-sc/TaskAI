<!--
BORRADOR DE ESTRUCTURA (fase 3, no se usa todavía).
El informe se generará a partir de evaluaciones/<usuario>.json y de las notas
calculadas por Python. Es editable por el profesor antes de pasarlo a PDF con Typst.
Marcadores: {{campo}}; bloques repetidos: {{#cuestiones}} ... {{/cuestiones}}.
-->

# {{tarea.titulo}}

**Alumno/a:** {{entrega.nombre}} ({{entrega.usuario}})
**Nota final:** **{{nota.final}} / {{calificacion.maximo}}**

## Desglose de puntuaciones

| Cuestión | Peso | Nivel | Puntuación |
|---|---:|---|---:|
{{#cuestiones}}| {{id}} {{titulo}} | {{peso}} | {{nivel}} | {{puntuacion}} |
{{/cuestiones}}

{{#ajustes}}
Ajustes aplicados: {{lista}}
{{/ajustes}}

## Detalle por cuestión

{{#cuestiones}}
### {{id}}. {{titulo}} — {{nivel}}

{{#errores}}
**Errores detectados**
- {{.}}
{{/errores}}

{{#error_heredado_de}}
> Parte del resultado arrastra un error de {{.}}; no se ha vuelto a penalizar aquí.
{{/error_heredado_de}}

{{#solucion_propuesta}}
**Solución propuesta**

```python
{{solucion_propuesta}}
```
{{/solucion_propuesta}}

{{#observaciones}}
**Observaciones (mejorable)**
- {{.}}
{{/observaciones}}
{{/cuestiones}}

## Observaciones generales

{{observaciones_generales}}
