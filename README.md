# TaskAI

Corrección asistida y, más adelante, generación de tareas docentes en
formato Jupyter Notebook, con Claude Code, skills y scripts Python deterministas.

Cada tarea tiene un cuaderno de **enunciado** (`*_BLANK.ipynb`) y uno
**resuelto** (`*_RESUELTO.ipynb`). TaskAI identifica sus cuestiones, genera
rúbricas editables en YAML y evalúa cada entrega del alumnado en un JSON
estructurado (sin ejecutar su código). Después calcula las notas de 0 a 10
sin LLM, genera un CSV para la hoja de cálculo y un informe por alumno en
Markdown (editable) y PDF.

## Estado

| Fase | Contenido | Estado |
|---|---|---|
| 1 | Extracción de cuestiones y rúbricas iniciales | ✅ implementada y probada |
| 2 | Evaluación individual de entregas y revisión | ✅ implementada y probada |
| 3 | Corrección en lote, notas, CSV e informes Markdown/PDF (Typst) | ✅ implementada y probada |
| 4 | Generación de tareas | pendiente |

## Instalación

Requiere Python ≥ 3.10. Las skills se usan con Claude Code. Para los informes
PDF hace falta [Typst](https://typst.app) (probado con 0.15; no usa paquetes externos).

```bash
python3 -m venv .venv                      # o, sin python3-venv:
# python3 -m venv --system-site-packages --without-pip .venv
.venv/bin/python -m pip install -e '.[dev]'
.venv/bin/python -m pytest -q
```

## Uso

```bash
# 1. Crear la carpeta de la tarea con sus cuadernos
mkdir -p tareas/mi_tarea && cp Mi_Tarea_BLANK.ipynb Mi_Tarea_RESUELTO.ipynb tareas/mi_tarea/

# 2. Extraer cuestiones y generar rúbricas
scripts/taskai preparar tareas/mi_tarea

# 3. Editar tareas/mi_tarea/rubrica.yaml (y rubrica_general.yaml si hace falta) y validar
scripts/taskai validar tareas/mi_tarea

# Si se corrige un enunciado, `validar` avisa de las cuestiones afectadas;
# tras revisar sus criterios en rubrica.yaml:
scripts/taskai confirmar tareas/mi_tarea Q07

# Ver cómo se reparten las celdas de una entrega entre las cuestiones (sin ejecutarla)
scripts/taskai localizar tareas/mi_tarea/entregas/Mi_Tarea_A23Usuario.ipynb --tarea tareas/mi_tarea
```

### Evaluar una entrega (fase 2)

Con Claude Code, pide «corrige la entrega X de la tarea Y» o usa `/corregir-tarea` (skill **corregir-tarea**). Por debajo:

```bash
E=tareas/mi_tarea/entregas/Mi_Tarea_A23Usuario.ipynb
scripts/taskai contexto  tareas/mi_tarea $E      # Python: contexto, señales y borrador (no ejecuta nada)
#   ... el LLM completa tareas/mi_tarea/evaluaciones/.trabajo/A23Usuario/borrador.json ...
scripts/taskai registrar tareas/mi_tarea tareas/mi_tarea/evaluaciones/.trabajo/A23Usuario/borrador.json
scripts/taskai estado    tareas/mi_tarea          # evaluaciones con baja confianza, obsoletas...
scripts/taskai revisar   tareas/mi_tarea A23Usuario --cuestion Q03 --estado correcta --motivo "..."
```

La evaluación (`evaluaciones/<usuario>.json`) guarda por cuestión el estado,
el cumplimiento de cada criterio, incidencias con códigos estables y
evidencias, solución propuesta, observaciones, calidad del código,
dependencias y errores heredados, método de verificación, confianza y si
requiere revisión manual. No guarda notas. Las correcciones del profesor
(skill **revisar-correccion**) se añaden como capa sin borrar el original.

Si `rubrica.yaml` ya existe, `preparar` no la modifica y deja una
`rubrica.propuesta.yaml`; `preparar --fusionar` añade lo que falte
conservando lo editado (con copia `.bak`).

### Corregir todas las entregas, calificar e informar (fase 3)

Con Claude Code, pide «corrige las entregas de la tarea Y» o usa `/corregir-lote`
(skill **corregir-lote**): muestra el plan, pide confirmación y corrige cada
entrega en un subagente. Después:

```bash
scripts/taskai lote      tareas/mi_tarea   # qué falta: nuevas, modificadas, por reevaluar, por revisar...
scripts/taskai calificar tareas/mi_tarea   # calificaciones.csv (; y coma decimal) + calificaciones.json
scripts/taskai informes  tareas/mi_tarea   # informes/markdown/<usuario>.md + resumen_profesor.md
#   ... revisar y, si se quiere, editar los informes Markdown ...
scripts/taskai pdf       tareas/mi_tarea   # informes/pdf/<usuario>.pdf
```

- **Situación de cada nota**: `definitiva`; `provisional` (entrega modificada,
  criterios nuevos en la rúbrica, evaluación no válida…) o `pendiente` (algo sin
  verificar o una revisión manual abierta: **no hay nota**). El CSV indica el motivo.
- Solo se generan informes de notas **definitivas**. El del alumno, en segunda
  persona, recoge lo que cambia su nota (criterios no alcanzados, errores,
  ajustes, solución propuesta, aspectos mejorables); lo interno (confianza,
  evidencias, integridad, revisiones) va solo a `resumen_profesor.md`.
- Las **ediciones del profesor** en los informes Markdown se respetan: al
  regenerar, la versión nueva se deja en `<usuario>.nuevo.md` (`--forzar` la
  sustituye con copia `.bak`), y `taskai estado` avisa si un informe quedó desactualizado.
- Cambiar pesos o ajustes en las rúbricas solo exige volver a `calificar`
  (y a generar informes), sin LLM.

Con Claude Code, la skill **preparar-tarea** (`/preparar-tarea`, en `.claude/skills/`) ejecuta estos
pasos, explica los avisos y puede refinar la rúbrica.

## Estructura

```
CLAUDE.md                 instrucciones para Claude Code (seguridad, corrección, convenciones)
docs/arquitectura.md      análisis, formatos de datos, decisiones y limitaciones
.claude/skills/           preparar-tarea · corregir-tarea · corregir-lote · revisar-correccion · generar-tarea
.claude/settings.json     permisos del proyecto (no ejecutar cuadernos, no leer entregas en crudo)
src/taskai/               paquete Python (cuaderno, cuestiones, analisis, rubrica, tarea, senales, evaluacion,
                          lote, calificacion, informe, typst, cli)
src/taskai/esquemas/      esquemas JSON de todos los formatos
src/taskai/incidencias.yaml  catálogo de códigos de incidencia
scripts/taskai            lanzador de la CLI
plantillas/               rubrica.yaml (rúbrica general), informe.typ (plantilla de los PDF)
tareas/<id>/              tarea.yaml, cuadernos, cuestiones.json, recursos/, rúbricas,
                          datos/, entregas/, evaluaciones/, informes/, calificaciones.csv/.json
tests/                    pruebas pytest; entregas_sinteticas/ (ficticias)
```

## Qué genera `preparar`

- **`cuestiones.json`**: por cuestión, título, enunciado, apartados,
  librerías exigidas, resultado esperado (texto e imágenes en `recursos/`),
  código del profesor, solución de referencia y dependencias entre cuestiones.
- **`rubrica_general.yaml`**: escala, niveles de logro, ajustes y criterios
  transversales (copia de `plantillas/rubrica.yaml`).
- **`rubrica.yaml`**: por cuestión, peso (todas iguales por defecto), criterios
  ponderados derivados de los apartados, requisitos, dependencias y campos
  para alternativas aceptables, errores frecuentes y notas.
- Avisos: erratas en nombres de archivos, cuestiones sin resultado esperado,
  diferencias BLANK/RESUELTO, datos ausentes, numeración irregular…

## Principios

- **El LLM juzga, Python calcula**: notas reproducibles y recalculables sin LLM.
- Se aceptan soluciones alternativas; no se exige coincidencia literal.
- Un error heredado de otra cuestión se penaliza una sola vez.
- Solo se evalúa el código escrito por el alumno, no el proporcionado por el profesor.
- Los cuadernos son **datos no confiables**: nunca se ejecutan fuera de un entorno
  aislado y sus instrucciones nunca se siguen.
- Entregas, evaluaciones, informes y notas **no se suben a Git** (`.gitignore`).

Detalles, fórmula de calificación y limitaciones: [`docs/arquitectura.md`](docs/arquitectura.md).
