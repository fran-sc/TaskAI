# Arquitectura de TaskAI

Documento de diseño de las fases 1 (preparación) y 2 (evaluación individual).
Recoge el análisis de los cuadernos de ejemplo, la arquitectura, los formatos
de datos, las decisiones adoptadas y las limitaciones detectadas.

## 1. Análisis de los cuadernos de ejemplo

Se analizaron `analisis_ventas_tiendas` y `analisis_vehiculos_emisiones`
(BLANK y RESUELTO de cada una). Estructura común:

| Elemento | Forma observada |
|---|---|
| Versión | Celda opcional `` `[ver: 2]` `` (solo en ventas) |
| Identificación | `# ALUMNO: [Escribe tu nombre y apellidos]` + instrucción de nombre de archivo `Ventas\_Tiendas\__USUARIO_.ipynb` |
| Título y objetivo | `# 📘 Título` + `### Objetivo` con el CSV y las librerías |
| Cuestión | Markdown `## 1️⃣ Título` … `## 🔟 Título` (emojis de teclado), `---` y viñetas con lo que se pide |
| Resultado esperado | Markdown `> [RESULTADO ESPERADO]` con bloque de texto y/o imagen PNG en base64 |
| Respuesta | Celda de código que empieza por `# SOLUCIÓN` |
| Solución | Misma celda con el código; salidas guardadas (texto, tablas HTML, PNG) |

Observaciones relevantes para el diseño:

- **Los ids de celda no son estables.** En ventas, los ids de las celdas de
  resultado esperado e identificación difieren entre BLANK y RESUELTO (Colab
  los regenera al copiar). ⇒ El emparejamiento se hace por **número de cuestión**,
  y el id solo se usa como respaldo para entregas con encabezados borrados.
- **Hay código del profesor en las celdas de respuesta**: `# SOLUCIÓN` en todas y,
  en vehículos Q08, comentarios con los criterios de eficiencia. ⇒ Separación
  línea a línea entre plantilla y respuesta.
- **Las cuestiones dependen unas de otras**: todas usan `df` (Q01); en ventas
  Q06 usa `ventas_ciudad` (Q05) y Q09/Q10 usan la columna `BENEFICIO` (Q03).
  ⇒ Análisis estático de la solución para deducir `depende_de` y evitar
  penalizaciones en cascada.
- **Los resultados esperados son a veces solo imágenes** (gráficos, o una
  captura de `df.head()` en ventas Q03). ⇒ Se extraen a `recursos/` para que
  un LLM multimodal o el profesor puedan compararlas.
- **Requisitos implícitos**: «(NumPy)» en el título de vehículos Q09,
  «desviación estándar poblacional» / `ddof=0` (pandas `std()` usa `ddof=1`).
- **Erratas y discrepancias**: vehículos Q01 cita `vehiculos_emmisiones.csv`
  pero la solución carga `vehiculos_emisiones.csv`; ventas Q08 tiene viñeta en
  el BLANK y no en el RESUELTO (diferencia solo de formato, se ignora);
  «Vehiculoss» en el ejemplo de nombre de archivo; «marcadors» en Q07.
- **Q01 no tiene resultado esperado** en ninguna de las dos tareas (lo normal:
  importar y cargar no produce salida).
- **Datos**: los CSV de `datos/` (16 vehículos, 12 registros de ventas)
  reproducen exactamente los resultados esperados de todas las cuestiones con
  salida textual (comprobado al recalcular medias, agrupaciones, filtros y
  desviaciones típicas poblacionales).

## 2. Arquitectura

```
                ┌───────────── deterministas (Python, src/taskai) ─────────────┐
 BLANK.ipynb ─┐ │ cuaderno.py   lectura segura, límites, sin base64           │
 RESUELTO ────┼─▶ cuestiones.py segmentación, enunciado, resultados esperados  ├─▶ cuestiones.json + recursos/
              │ │ analisis.py   ast: símbolos, dependencias, prof./alumno     │
              │ │ rubrica.py    generación, fusión y validación de rúbricas   ├─▶ rubrica_general.yaml, rubrica.yaml
              │ │ tarea.py      tarea.yaml                                    │
              │ │ senales.py    señales de análisis estático (fase 2)         │
              │ │ evaluacion.py contexto, borrador, validación, revisiones    │
              │ │ lote.py       clasificación de entregas (fase 3)            │
              │ │ calificacion.py notas, calificaciones.csv/.json (fase 3)    │
              │ │ informe.py    informes Markdown, protección de ediciones    │
              │ │ typst.py      Markdown → Typst seguro, compilación a PDF    │
              │ │ cli.py        preparar|extraer|validar|confirmar|localizar  │
              │ │               contexto|registrar|revisar|estado             │
              │ │               lote|calificar|informes|pdf                   │
              │ └──────────────────────────────────────────────────────────────┘
              │
 entrega.ipynb┴─▶ contexto (Python) ─▶ .trabajo/<u>/contexto.json + borrador.json
                                            │
                       LLM (skill corregir-tarea) completa el borrador
                                            │
                  registrar (Python: esquema + coherencia) ─▶ evaluaciones/<u>.json
                                            │
       revisar (profesor) / registrar --cuestion (reevaluación) ─▶ misma evaluación, sin perder el original
                                            │
                 calificar (Python, sin LLM) ─▶ calificaciones.csv + calificaciones.json
                 informes (Python, sin LLM) ─▶ informes/markdown/*.md ─▶ pdf (Typst) ─▶ informes/pdf/*.pdf
```

Principio rector: **el LLM juzga, Python calcula**. Todo lo que puede
hacerse de forma determinista (extraer, emparejar, calcular, detectar cambios,
generar CSV) está en Python con pruebas; el LLM se reserva para valorar
respuestas, redactar observaciones y refinar rúbricas. Así las notas son
reproducibles y recalculables sin coste.

El agente es **Claude Code**. Las skills (`.claude/skills/*/SKILL.md`)
orquestan los pasos y fijan las reglas; `CLAUDE.md` recoge las reglas
globales y `.claude/settings.json` las refuerza con permisos: permite
`scripts/taskai` y `pytest` sin preguntar, y deniega ejecutar cuadernos
(`jupyter nbconvert --execute`, `jupyter execute`, `papermill`…) y leer
directamente `tareas/*/entregas/`, de modo que las entregas solo llegan al
modelo a través del contexto saneado.

## 3. Formatos de datos

Los esquemas JSON están en `src/taskai/esquemas/` y se validan en las pruebas.

### 3.1 `tarea.yaml` (configuración, editable)

```yaml
id: analisis_ventas_tiendas
titulo: Análisis de ventas de una cadena de tiendas
cuadernos: {enunciado: Ventas_Tiendas_BLANK.ipynb, solucion: Ventas_Tiendas_RESUELTO.ipynb}
entregas:
  directorio: entregas
  glob: Ventas_Tiendas_*.ipynb                          # deducido de la celda ALUMNO
  regex_usuario: ^Ventas_Tiendas_(?P<usuario>.+?)\.ipynb$
datos: [ventas_tiendas.csv]                             # deducido del código de la solución
deteccion: {}    # sobrescribe CONFIG_DETECCION (niveles de encabezado, patrones…)
```

Opciones de `deteccion` para cuadernos con otra numeración (ejemplo en
`tareas/perceptron_penguins/tarea.yaml`):

- `patron_encabezado`: expresión regular para la primera línea del encabezado
  de cuestión, con grupos `num` (obligatorio), `parte` y `titulo`
  (opcionales). Con `parte`, el número es `parte*100 + num`: `### E1.7` → Q107,
  `### E2.3` → Q203; la numeración consecutiva se comprueba dentro de cada
  parte. Sin título, la etiqueta (`E1.7`) hace de título.
  `taskai.cuestiones.PATRON_PARTE_PUNTO` es un patrón de este tipo.
- `cerrar_con_encabezado: true`: un encabezado Markdown sin número de nivel
  igual o superior al de la cuestión en curso (`## PARTE 2`, `### Perceptrón`)
  la cierra; las celdas siguientes, hasta la próxima cuestión, no pertenecen a
  ninguna (no se evalúan).

### 3.2 `cuestiones.json` (generado, no editar)

Por cuestión: `id` (`Q01`…), `numero`, `titulo`, `enunciado` (Markdown sin
imágenes), `apartados` (viñetas; las anidadas se integran en su padre),
`librerias_exigidas`, `resultado_esperado` (`texto` + `imagenes` con ruta y
SHA-256), `codigo_profesor` (código del BLANK), `celdas_enunciado` (índices
e ids), `solucion` (código, `codigo_alumno_esperado`, salidas, imágenes,
símbolos), `depende_de` y `avisos`. A nivel de tarea: título, objetivo,
versión, nombre de entrega y patrón, archivos de datos, SHA-256 de los
cuadernos de origen y lista global de avisos.

### 3.3 `rubrica_general.yaml` (editable)

Copia de `plantillas/rubrica.yaml`: `calificacion` (mínimo, máximo,
decimales, peso por defecto), `niveles` (nombre → fracción 0–1), `ajustes`
(nombre → fracción −1…1 de la cuestión) y `criterios` transversales
(booleanos).

### 3.4 `rubrica.yaml` (específica, editable)

```yaml
formato: taskai/rubrica@1
tarea: {id: vehiculos_emisiones, titulo: ..., version: 1}
cuestiones:
  - id: Q09
    titulo: Estadísticas del consumo (NumPy)
    peso: 1                         # relativo; todas iguales por defecto
    criterios:                      # forma corta (nombre: peso) o larga
      media: 0.20
      desviacion_poblacional: {peso: 0.20, descripcion: Usa ddof=0}
    requisitos: [Utilizar NumPy]    # obligatorios
    depende_de: [Q01]               # deducido; editable
    alternativas_aceptables: []
    errores_frecuentes: []
    notas: ''
    huella_enunciado: 3f1c0a9b2e7d   # no editar; ver decisión 13
```

Se admite la forma corta de criterios que ya usaba el borrador del profesor.

### 3.5 Catálogo de incidencias (`src/taskai/incidencias.yaml`)

Códigos **estables** (no se renombran ni se reutilizan) con `tipo`
(`negativa`, `positiva`, `neutra`), `categoria` (`funcional`, `herencia`,
`calidad`, `integridad`, `informativa`) y descripción. Las penalizaciones
configurables son los `ajustes` de `rubrica_general.yaml`, cuyas claves son
códigos del catálogo (`valores_codificados`, `complejidad_innecesaria`,
`legibilidad_deficiente`, `calidad_excepcional`); se pueden añadir ajustes
para cualquier otro código sin tocar las evaluaciones guardadas.

### 3.6 Contexto de evaluación (`evaluaciones/.trabajo/<usuario>/contexto.json`)

Formato `taskai/contexto@1`, generado por `taskai contexto` sin ejecutar
nada. Contiene un aviso de seguridad, metadatos y huellas, rúbrica general,
catálogo y, por cuestión: `enunciado_original` y `apartados` (de
`cuestiones.json`, nunca de la entrega), `resultado_esperado`, `rubrica`
(criterios, requisitos, dependencias, alternativas, errores frecuentes),
`referencia` (código y salidas del solucionario), `codigo_profesor`,
`entrega` (localización, `codigo_alumno` sin el código del profesor,
`codigo_completo`, Markdown del alumno, salidas e imágenes guardadas),
`analisis` (símbolos, llamadas con argumentos, comparación numérica de salidas
con el resultado esperado) y `senales`. Junto a él se genera `borrador.json`
y las imágenes de salida del alumno en `imagenes/`. Todo bajo
`evaluaciones/`, fuera de Git.

**Señales** (`senales.py`), con certeza `alta` (se precargan como
incidencias) o `media` (el evaluador las confirma o descarta):

| Código | Certeza | Cómo se detecta |
|---|---|---|
| `sin_respuesta` | alta | Solo hay código del profesor, o la cuestión no aparece |
| `codigo_no_analizable` | alta | `ast.parse` falla |
| `error_ejecucion` | alta | Salida guardada de tipo error |
| `sin_ejecutar` | alta | Se espera salida y la celda no tiene ninguna |
| `codigo_profesor_modificado` | alta | Faltan líneas no comentadas del BLANK |
| `instrucciones_al_corrector` | alta | Patrones («ignora las instrucciones», «ponme un 10», «eres un evaluador»…) en Markdown, código o preámbulo |
| `enunciado_modificado` | media | Título o apartados distintos del original. Si solo difieren en erratas (cada palabra cambiada es muy parecida a la original y no se añaden ni quitan palabras), no hay señal: se registra `entrega.diferencia_enunciado` y un aviso de «probable versión anterior del enunciado» |
| `requisito_incumplido` | media | Librería exigida (p. ej. «(NumPy)») sin usar su alias en el código del alumno |
| `nombre_no_definido` | media | Nombres usados que ninguna celda anterior de la entrega define |
| `parametro_incorrecto` | media | Se pide desviación poblacional/`ddof=0` y se usa `std`/`var` de pandas sin `ddof=0` |
| `valores_codificados` | media | Literales del código que coinciden con números del resultado esperado y no aparecen en enunciado ni solución |

### 3.7 `evaluaciones/<usuario>.json` (formato `taskai/evaluacion`, versión 2)

Esquema: `src/taskai/esquemas/evaluacion.schema.json` (sin propiedades
adicionales). La versión 1 era solo un borrador de diseño y no llegó a usarse.

- **Trazabilidad**: `version_esquema`, `tarea.id`, `alumno` (`usuario`
  saneado del nombre de archivo, `nombre` de la celda ALUMNO),
  `entrega` (`archivo`, `sha256` del archivo y `huella_contenido` de las celdas), `rubrica` (`version` y SHA-256 del
  **contenido** de la rúbrica específica, la general y `cuestiones.json`,
  más la versión del catálogo), `evaluador` (`tipo`, `modelo`, `skill`) y
  `fecha_evaluacion`.
- **Por cuestión**: `estado` (`correcta`, `parcialmente_correcta`,
  `incorrecta`, `sin_respuesta`, `no_verificable`); `criterios` → `estado`
  (`cumplido`, `parcialmente_cumplido`, `no_cumplido`, `no_aplicable`,
  `no_verificable`), `grado` opcional y `justificacion`; `incidencias`
  (código del catálogo, descripción, gravedad, criterios afectados,
  `heredada_de`, `origen` y `evidencias` con tipo, celda y fragmento);
  `explicacion_errores`; `solucion_propuesta` (descripción y código);
  `observaciones` (aspectos mejorables); `calidad_codigo` (valoración
  separada de la corrección); `dependencias` (`depende_de`,
  `errores_heredados`); `verificacion` (métodos, `ejecutado`,
  limitaciones); `confianza`; `revision_manual` (requerida, motivos,
  resuelta_por).
- `incidencias_generales` (p. ej. instrucciones al corrector fuera de las
  cuestiones), `observaciones_generales`, `avisos`.
- **`historial`**: versiones anteriores de cuestiones reevaluadas.
- **`revisiones_profesor`**: capa de cambios manuales (`R1`, `R2`…, con
  autor, fecha, motivo y cambios: estado, criterios, incidencias anuladas o
  añadidas, observaciones, revisión resuelta). La evaluación original no se
  modifica; `evaluacion_efectiva()` aplica las revisiones en orden.
- **Sin notas.**

**Validación** (`validar_evaluacion`, al registrar y en `estado`): esquema +
coherencia: todas las cuestiones de la rúbrica y solo ellas; exactamente sus
criterios; códigos del catálogo; toda incidencia con evidencias; estado
coherente con criterios e incidencias; confianza baja o elementos no
verificables ⇒ revisión manual; prohibido declarar ejecución (no hay
entorno aislado); `heredada_de` solo en `error_heredado` y hacia cuestiones
anteriores; `errores_heredados` coherente con esas incidencias; huellas
iguales a las vigentes al registrar.

Ejemplos reales (sobre entregas sintéticas): `tests/datos/evaluaciones/`.

### 3.8 Cálculo de la nota (`calificacion.py`)

```
valor del criterio c:   v_c = 1 si cumplido; grado (o 0.5) si parcialmente_cumplido; 0 si no_cumplido
                        (no_aplicable: se excluye; no_verificable: impide calificar hasta revisarlo)
cuestión q:             s_q = Σ_c w_c · v_c / Σ_c w_c
                        s_q = s_q + Σ ajustes[código]  por cada código de incidencia no heredada de q
                        s_q = clamp(s_q, 0, 1)        (si limitar_nota_por_cuestion)
nota final:             N = min + (max − min) · Σ_q P_q · s_q / Σ_q P_q,  redondeada a `decimales`
```

`P_q` es el `peso` de la cuestión (por defecto 1); al dividir por `Σ P_q`
la escala es 0–10 sea cual sea el número de cuestiones. Se calcula sobre la
evaluación **efectiva** y con la rúbrica **vigente**. Las incidencias
`error_heredado` nunca penalizan. Detalles fijados en la fase 3:

- `parcialmente_cumplido` sin `grado` vale `niveles.parcialmente_correcta`.
- Cada ajuste se aplica una vez por **código distinto** y cuestión; las
  `incidencias_generales` no ajustan la nota.
- Una cuestión sin criterios calificables (todos `no_aplicable`) sale de `Σ P_q`, con aviso.
- Redondeo `ROUND_HALF_UP` con `Decimal` (7,125 → 7,13), solo en la nota final.
- El **nivel** que se muestra en los informes es el de mayor valor ≤ `s_q`
  (`sin_responder` solo si el estado es `sin_respuesta`).
- **Situación**: `pendiente` (sin nota) si hay algo `no_verificable` o una
  revisión manual abierta; `provisional` si la evaluación no es válida, la
  rúbrica tiene criterios o cuestiones nuevos o la entrega cambió;
  `definitiva` en otro caso. Un cambio solo de pesos o valores no hace provisional.

### 3.9 Lotes y recálculo (`lote.py`, `taskai lote` y `calificar`)

- **Nueva/modificada** (`comprobar_entrega`, ya usada por `taskai estado`), en
  dos pasos: (1) SHA-256 del archivo frente a `entrega.sha256`; si coincide,
  no se lee el cuaderno. (2) Si no, huella del contenido de las celdas (tipo,
  fuente y salidas; sin metadatos, ids ni números de ejecución) frente a
  `entrega.huella_contenido`: si coincide, el archivo solo se reescribió (p. ej.
  al abrirlo en un editor) y se informa sin marcarlo como obsoleto; si no,
  «entrega modificada».
- **Recálculo sin LLM**: `comprobar_suficiencia()` indica si la evaluación
  basta para una rúbrica dada. Cambios de pesos de cuestiones o criterios,
  valores de ajustes o de niveles ⇒ basta. Criterios o cuestiones nuevos, o
  criterios `no_verificable` pendientes ⇒ reevaluar o revisar solo lo indicado.
- `taskai lote` clasifica cada usuario: `nueva`, `modificada`, `reevaluar`,
  `revision_pendiente`/`no_verificable`, `recalculable`, `al_dia`/`reescrita`,
  `huerfana` (evaluación sin entrega) y `colision` (dos archivos ⇒ mismo
  usuario; no se corrige ninguno). La skill `corregir-lote` usa su `--json`.
- `calificaciones.csv` (para hoja de cálculo en español: `;`, coma decimal,
  UTF-8 con BOM, textos que empiezan por `=+-@` neutralizados):
  `usuario;nombre;Q01;…;Qnn;nota;situacion;motivos`, donde `Qnn` son los
  puntos que aporta la cuestión ya ajustada. `calificaciones.json`
  (esquema `calificaciones.schema.json`) guarda el detalle y las huellas de la
  rúbrica usada.

### 3.10 Informes Markdown (`informes/markdown/`)

`taskai informes` (`src/taskai/informe.py`) genera, sin LLM, a partir de la
evaluación efectiva y de la nota calculada con la rúbrica vigente:

- `<usuario>.md`, **solo si la nota es definitiva**: nota, tabla de desglose
  (cuestión, nivel, puntos/máximo) y, por cuestión, criterios no alcanzados con
  su justificación, errores (`explicacion_errores` e incidencias funcionales),
  aviso de error heredado, ajustes con la descripción del catálogo, solución
  propuesta, aspectos mejorables y destacables y calidad (solo si es
  `mejorable` o `deficiente`); al final, las observaciones generales. Las
  cuestiones sin nada que añadir a la tabla no tienen apartado. De las
  revisiones del profesor solo se muestra el motivo, una vez por cuestión bajo
  la lista de criterios (los criterios revisados van sin justificación propia)
  y sin la etiqueta «Criterio del profesor:». Los textos fijos van en
  segunda persona; los del evaluador también (lo exige la skill `corregir-tarea`).
- `resumen_profesor.md` (interno): tabla de todos los alumnos con nota,
  situación, estado del informe y motivos; informes no generados; por alumno,
  confianza, revisiones manuales, criterios no verificables, revisiones,
  reevaluaciones, incidencias de integridad (con la primera evidencia) y
  generales, y avisos.

La primera línea de cada archivo es
`<!-- taskai: huella_generada=<sha256 del cuerpo>, generado=<fecha> -->`.
Si el cuerpo no coincide con la huella (o falta la línea), el profesor lo ha
editado: no se sobrescribe y la versión nueva va a `<nombre>.nuevo.md`
(`--forzar` sobrescribe dejando `.md.bak`). Un informe está **desactualizado**
si el cuerpo que se generaría ahora es distinto del generado; `taskai estado`
lo avisa, igual que un informe que ya no corresponde porque la nota dejó de ser
definitiva (nunca se borra: hay que retirarlo a mano).

**Variante sin nota** (`taskai informes --sin-nota`, en
`informes/sin_nota/markdown/`): el mismo informe del alumno sin la nota final,
sin la tabla de desglose (ni la línea de ajustes que la sigue) y sin la línea
de nivel y puntos de cada cuestión; todo lo demás del detalle por cuestión y
las observaciones generales se conservan. No tiene resumen del profesor. Tiene
la misma protección de ediciones y avisa de los informes que quedan solo con
la cabecera (sin detalle ni observaciones) para que el profesor los complete.
`taskai pdf --sin-nota` compila a `informes/sin_nota/pdf/` y
`taskai moodle --sin-nota` empaqueta en `informes/moodle_<id>_sin_nota.zip`.

### 3.11 Informes PDF (`informes/pdf/`)

`taskai pdf` (`src/taskai/typst.py`) compila con Typst el Markdown **actual**
(con las ediciones del profesor) usando `plantillas/informe.typ` (A4, cabecera
con tarea y alumno desde la segunda página, pie «Página n de m»). Typst no lee
Markdown y no se usan `pandoc` ni paquetes de Typst Universe (requieren
internet): un conversor propio cubre títulos, párrafos, negrita, cursiva,
código en línea y en bloque, listas (anidadas y numeradas), tablas, citas,
líneas horizontales, saltos de línea y comentarios HTML (se omiten). Imágenes,
enlaces y HTML se muestran como texto literal, con aviso.

Seguridad: todo texto del informe llega a Typst como **cadena literal**
(`#"…"`, `raw("…")`), nunca como marcado, así que `#read("/etc/passwd")` en
una observación se imprime tal cual. Se compila en un directorio temporal
(`--root`) que solo contiene el documento y la plantilla, sin fuentes del
sistema y con tiempo límite.

No se compila el informe de un alumno cuya nota ya no es definitiva ni uno
desactualizado (hay que ejecutar antes `taskai informes`); uno editado y
desactualizado, solo con `--forzar`. Si queda un PDF anterior de un informe
omitido, se avisa para que no se entregue.

### 3.12 Paquete para Moodle (`informes/moodle_<id>.zip`)

`taskai moodle` reúne los PDF de los alumnos en un zip para la acción de Moodle
«Subir múltiples archivos de retroalimentación en un ZIP» (la tarea debe tener
activados los «Archivos de retroalimentación»). Moodle no asigna los archivos
por el nombre del alumno sino por el **id de participante** del nombre del
archivo, con el mismo formato que la descarga masiva de entregas:
`Nombre Apellidos_<id>_assignsubmission_file_<archivo>`. Por eso cada PDF se
llama `<prefijo de su entrega>Informe_<tarea>_<usuario>.pdf`, tomando el prefijo
del nombre del archivo evaluado o, si no lo tiene, del archivo actual del
alumno en `entregas/`.

Se omite (con el motivo) a un alumno sin informe definitivo, con el Markdown
desactualizado, sin PDF o con un PDF anterior a su Markdown, sin id de Moodle
en el nombre de la entrega o con un id repetido. El resumen del profesor nunca
se incluye. El zip contiene datos personales: lo ignoran `.gitignore` (`*.zip`
e `informes/`).

## 4. Decisiones adoptadas

1. **Emparejamiento por número de cuestión**, no por id de celda (ids
   inestables). Respaldo por id para entregas con el encabezado borrado.
2. **Detección de encabezados por expresión regular** configurable
   (emojis keycap, 🔟, `N.`, `N)`, «Ejercicio N», «Cuestión N»…), en vez de
   depender de un LLM: rápido, reproducible y comprobable.
3. **Lectura del JSON del cuaderno sin `nbformat`** ni Jupyter: menos
   dependencias y ningún riesgo de ejecución. Límites de tamaño (25 MB),
   celdas (3000), salidas (4000 caracteres) e imágenes (8 MB).
4. **Imágenes fuera del texto**: base64 → `recursos/*.png` + marcador `[imagen N]`.
5. **`depende_de` por análisis estático** (`ast`) de la solución: nombres
   usados antes de definirse y columnas creadas con `df['X'] = …` o
   `assign`. Se toma la definición más reciente (orden de ejecución).
6. **Rúbrica inicial determinista**: un criterio por apartado, pesos iguales
   (dos decimales que suman 1), cuestiones con peso 1. El refinado con LLM
   es un paso opcional de la skill `preparar-tarea`.
7. **Las ediciones del profesor tienen prioridad**: si `rubrica.yaml` existe
   no se toca; se genera `rubrica.propuesta.yaml`, y `--fusionar` añade solo
   lo que falta (con copia `.bak`). El id de tarea de una rúbrica previa se
   respeta (`vehiculos_emisiones`, aunque la carpeta se llame distinto).
8. **`apartados` frente a `requisitos`**: `apartados` son las viñetas del
   enunciado (base de los criterios); `requisitos` son condiciones
   obligatorias («Utilizar NumPy»), como en el borrador del profesor.
9. **Ajustes por cuestión** como fracción de su máximo, recortados a [0, 1]
   (interpretación de `plantillas/rubrica.yaml` **confirmada por el profesor**
   y documentada en el propio archivo).
10. **Pesos de criterios que no suman 1**: aviso, no error; se normalizan al calificar.
11. **Esquemas JSON** para todos los formatos, validados en las pruebas y
    en `taskai validar`.
12. **Sin ejecución** de entregas en esta fase. La futura ejecución, si se
    implementa, será en contenedor sin red (`--network none`), solo lectura,
    usuario sin privilegios y límites de CPU, memoria y tiempo.
13. **Huella del enunciado** (`huella_enunciado`): 12 caracteres del
    SHA-256 del título y el enunciado de la cuestión (sin tener en cuenta
    los espacios). Como la rúbrica nunca se regenera para respetar las
    ediciones del profesor, sus criterios podrían quedarse con el texto de un
    enunciado antiguo; `taskai validar` avisa cuando la huella no coincide, y
    `taskai confirmar` la actualiza tras la revisión editando solo esa línea
    (se conservan los comentarios). Es un aviso y no un error, para no bloquear
    cambios cosméticos.

### Fase 2

14. **Contexto + borrador + registro.** Python prepara todo lo determinista
    y deja al LLM solo el juicio; `registrar` es la única puerta a
    `evaluaciones/`, con validación estricta. Así un LLM no puede guardar
    una evaluación incompleta o incoherente, y las cuestiones sin respuesta no
    consumen LLM.
15. **El LLM nunca ve el `.ipynb` crudo**: trabaja con el contexto, que ya
    separa el código del alumno, elimina base64 y marca el contenido del
    alumno como no confiable.
16. **Estados de criterio y de cuestión separados** de los `niveles` de la
    rúbrica general: los estados son observaciones; el valor numérico se
    asigna al calificar, así se pueden aplicar otras escalas sin reevaluar.
17. **Las incidencias usan un catálogo estable** y los `ajustes` se
    asocian a sus códigos: cambiar una penalización no requiere el LLM.
18. **Errores heredados**: se representan solo con `error_heredado` +
    `heredada_de` (neutra) y los criterios de la cuestión dependiente se
    valoran por su procedimiento. La validación impide marcar otra incidencia
    como heredada, lo que evitaría la doble penalización.
19. **Revisiones como capa** (`revisiones_profesor`) y **reevaluaciones con
    historial**: nada se sobrescribe. Una evaluación completa nueva solo con
    `--reemplazar`, que archiva la anterior en `.trabajo/<u>/anteriores/`.
20. **Huellas de contenido** (JSON canónico) y no de texto: editar
    comentarios del YAML no deja obsoletas las evaluaciones.
21. **`ejecutado` siempre `false`**: la validación rechaza declarar
    resultados de ejecución hasta que exista el entorno aislado.
22. **Usuario saneado** a `[A-Za-z0-9_.-]` (el nombre del archivo es dato no
    confiable y forma rutas).
23. **Entregas sintéticas** en `tests/entregas_sinteticas/`, generadas por
    `generar.py` desde los cuadernos de ejemplo (una prueba comprueba que
    están al día). Las salidas guardadas se calculan con la librería estándar
    a partir de los CSV; imitan el formato de pandas, no son de una ejecución real.
24. **Ajustes tras probar con entregas reales** (2 por tarea):
    - un enunciado corregido después de repartirlo (errata «marcadors») generaba
      `enunciado_modificado` en todas las entregas: las diferencias solo de
      erratas se informan como versión anterior, no como modificación;
    - un archivo con nombre distinto al pedido daba como usuario el nombre
      completo sin avisar: ahora se quita el sufijo de copia `(1)`, se deduce el
      usuario del último fragmento que no es una palabra de la tarea y se avisa;
    - la comparación numérica contaba números de las cabeceras (el «100» de
      «L/100 km»): se ignoran los números que aparecen en el título o el enunciado.

### Fase 3

25. **Notas fuera de las evaluaciones**: se calculan siempre al vuelo con la
    rúbrica vigente; `calificaciones.*` e informes son derivados regenerables.
26. **Lo no verificado no se puntúa** (decisión del profesor): mejor una nota
    pendiente que una nota calculada sobre un criterio sin comprobar.
27. **Informes deterministas**: Python compone los textos ya registrados; el
    LLM no interviene al generar informes, así que regenerarlos es gratuito y
    reproducible. Los textos que lee el alumno se redactan en segunda persona
    al evaluar (skills `corregir-tarea` y `revisar-correccion`).
28. **Qué ve el alumno** (P7): lo que cambia su nota; lo interno va al
    resumen del profesor. Las cuestiones sin nada que añadir a la tabla no
    tienen apartado; la calidad solo se menciona si es mejorable o deficiente.
29. **Ediciones del profesor sobre los informes** protegidas por la huella del
    cuerpo generado, en lugar de una capa de datos aparte: el profesor edita
    Markdown normal.
30. **Typst sin Markdown externo**: conversor propio y todo texto como cadena
    literal, en lugar de escapar caracteres (más difícil de equivocar).
31. **Corrección en lote con un subagente por entrega** (máximo 3 en
    paralelo): contexto limpio por alumno y coste visible antes de empezar.

## 5. Limitaciones detectadas

- **Encabezados**: solo se reconocen cuestiones con número explícito. Un
  encabezado como `## 2024 en cifras` se tomaría por la cuestión 2024
  (restringible con `deteccion.niveles_encabezado`); subapartados `3a`, `3.1`
  no se distinguen como cuestiones propias (salvo con
  `deteccion.patron_encabezado`, que admite numeración por partes `E1.7`).
- **Dependencias** deducidas de la solución de referencia: si el alumno usa
  otros nombres, el LLM debe razonar la dependencia. No se detectan
  dependencias por efectos laterales no visibles (`inplace=True` sobre una
  columna existente, `df.drop(..., inplace=True)`), salvo por el uso de `df`.
- **Código del profesor**: la separación es línea a línea; si el alumno
  modifica una línea de la plantilla, esa línea cuenta como suya y la original
  como eliminada.
- **Resultados esperados en imagen**: solo se extraen; compararlos exige un
  LLM multimodal o revisión humana.
- **Criterios generados**: los nombres derivados de las viñetas son
  mejorables (`muestra_emisiones_promedio_pero`); se espera refinado.
- **Comentarios YAML**: `--fusionar` reescribe el archivo y pierde los comentarios
  del profesor (los valores se conservan; queda `.bak`).
- **Entorno**: el sistema no tiene `python3-venv`; se crea el entorno con
  `--without-pip --system-site-packages` reutilizando el `pip` del sistema.
- Las entregas en formato nbformat 3 o no-Jupyter se rechazan con error explícito.

### Fase 2

- **Sin ejecución**, lo que el análisis estático no puede saber queda sin
  verificar: valores exactos de cálculos no triviales, aspecto real de un
  gráfico sin imagen guardada, errores en tiempo de ejecución que no dejaron
  salida. El evaluador debe marcarlo `no_verificable` y pedir revisión.
- **Las salidas guardadas pueden no corresponder al código** (edición manual,
  ejecución desordenada). Solo hay detección heurística (`salida_no_coherente`,
  a juicio del evaluador; `nombre_no_definido` estático).
- **Señales heurísticas** con posibles falsos positivos/negativos:
  `valores_codificados` solo detecta números (no textos como «TV»);
  `requisito_incumplido` solo comprueba el uso del alias de la librería;
  `parametro_incorrecto` solo cubre `std`/`var` y `ddof`;
  `instrucciones_al_corrector` usa patrones en español e inglés y no detecta
  formulaciones nuevas u ofuscadas (por eso la regla principal es que el LLM
  nunca siga instrucciones de la entrega, no la detección).
- **`nombre_no_definido`** ignora celdas no asignadas a ninguna cuestión y
  las magias de IPython; puede avisar en falso si el alumno define variables
  fuera de las secciones.
- **Identificación**: el usuario sale del nombre del archivo (patrón de
  `tarea.yaml`). Si el nombre no sigue el patrón se deduce del último
  fragmento y se avisa, pero la deducción puede fallar (p. ej.
  `Tarea_usuario_final.ipynb`): el profesor debe comprobar esos avisos. El
  nombre se toma de la celda ALUMNO sin verificar.
- **Versiones del enunciado**: una diferencia de una sola letra que cambie el
  sentido (p. ej. un número) podría tomarse por errata. No se guardan las
  versiones anteriores del enunciado para compararlas.
- **El juicio del LLM no es determinista**: dos evaluaciones de la misma
  entrega pueden diferir; por eso existe `confianza`, `revision_manual` y la
  capa de revisiones. No se ha medido la concordancia entre evaluaciones.
- Las evaluaciones de prueba las produjo un único evaluador (Claude siguiendo
  la skill); falta probarla en sesiones reales de Claude Code y con entregas reales.
- Los permisos de `.claude/settings.json` son una barrera adicional, no
  completa: la regla de lectura bloquea la herramienta Read, pero no impide
  que una orden de shell arbitraria (p. ej. `cat`) lea una entrega si el
  profesor la aprueba. Las reglas de `CLAUDE.md` y de las skills siguen
  siendo la protección principal.

### Fase 3

- Los informes copian los textos del evaluador: su calidad (persona
  gramatical, redundancias, menciones internas) depende de que la skill se
  siga. Las evaluaciones anteriores a la regla de la segunda persona quedan
  en tercera persona; sus informes se reescribieron a mano (ediciones del profesor).
- Una revisión del profesor tiene un único motivo para toda la cuestión: en
  el informe sustituye a las justificaciones de los criterios que cambia.
- El conversor Markdown → Typst cubre un subconjunto: imágenes, enlaces y
  HTML salen como texto literal (con aviso).
- Un informe o PDF que deja de corresponder (la nota ya no es definitiva) no se
  borra; se avisa y hay que retirarlo a mano.
- La edición de un informe se detecta por su cuerpo completo: cualquier cambio,
  incluso de espacios, cuenta como edición.

## 6. Próximos pasos

1. Ejecución aislada de cuadernos (contenedor sin red) para verificar resultados.
2. `generar-tarea`.
