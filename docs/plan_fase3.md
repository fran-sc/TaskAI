# Plan de la fase 3: lotes, calificación e informes

Estado: **implementada** (pasos 1–8). P1–P7 aplicadas (P7 confirmada por el
profesor). Probada con las entregas reales de las dos tareas: 26 informes
generados; los textos de las evaluaciones previas se pasaron a segunda
persona editando los informes. El documento de referencia es ahora
`docs/arquitectura.md` (§3.8–3.11, decisiones 25–31).
Parte del diseño ya fijado en `docs/arquitectura.md` (§3.8 fórmula, §3.9 lotes).

## 1. Alcance

| Bloque | Entregable |
|---|---|
| Lotes | `taskai lote` (clasifica entregas y evaluaciones) + skill `corregir-lote` |
| Calificación | `taskai calificar` → `calificaciones.csv` + `calificaciones.json` (sin LLM) |
| Informes | `taskai informes` → `informes/markdown/<usuario>.md` + `resumen_profesor.md` |
| PDF | `taskai pdf` → `informes/pdf/<usuario>.pdf` con Typst (sin paquetes externos) |

Fuera de alcance: ejecución aislada de cuadernos, generación de tareas (fase 4),
envío de informes o notas a plataformas externas.

## 2. Decisiones confirmadas por el profesor

1. **Lo que está sin verificar no se puntúa**: si hay algún criterio o
   cuestión `no_verificable` (aunque la revisión se haya cerrado) o una
   revisión manual sin resolver, la situación es **PENDIENTE** y no hay nota.
   Otros asuntos (entrega modificada, criterios nuevos en la rúbrica,
   evaluación no válida) dan nota **PROVISIONAL**. En ambos casos el CSV
   indica el motivo y **no se genera el informe del alumno**.
2. **Informe para el alumno + resumen aparte para el profesor** (confianza,
   evidencias, revisiones, reevaluaciones, integridad, avisos de identificación).
3. **Lote completo**: detección del trabajo pendiente y corrección en serie con una skill.
4. **CSV para hoja de cálculo en español**: separador `;`, decimal `,`, UTF-8 con BOM.

## 3. Decisiones propuestas (a confirmar)

- **P1. Papel de `niveles`** (`rubrica_general.yaml`). La fórmula de §3.8 trabaja
  con criterios, no con niveles. Propuesta: (a) un criterio
  `parcialmente_cumplido` sin `grado` vale `niveles.parcialmente_correcta`
  (hoy 0.50, igual que en §3.8); (b) en los informes la cuestión se etiqueta con
  el nivel de mayor valor ≤ `s_q` («Error menor» para 0.80); `sin_responder`
  se usa solo si el estado es `sin_respuesta`. Cambiar los valores no exige reevaluar.
- **P2. Qué es «provisional»**. Lo es si hay: evaluación no válida,
  `comprobar_suficiencia` no vacía (criterios/cuestiones nuevos) o entrega
  `modificada` (lo no verificado es «pendiente», decisión 1). **No** lo es una evaluación «obsoleta» solo porque cambiaron
  pesos o valores de ajustes: eso es exactamente lo que §3.9 permite recalcular
  sin LLM. `taskai estado` pasará a distinguir «obsoleta (recalculable)» de
  «obsoleta (reevaluar)».
- **P4. Ajustes**: una vez por **código distinto** y cuestión (dos evidencias de
  `valores_codificados` en Q05 restan una sola vez). Las `incidencias_generales`
  no ajustan la nota (no hay ajustes de tarea). Aviso: con
  `limitar_nota_por_cuestion: true`, `calidad_excepcional` no sube una cuestión
  que ya vale 1; es coherente con la interpretación confirmada (decisión 9).
- **P5. Cuestión con todos los criterios `no_aplicable`**: se excluye del
  denominador `Σ P_q` y se avisa.
- **P6. Redondeo**: `Decimal` con `ROUND_HALF_UP` (el `round()` de Python
  redondea 7,125 a 7,12).
- **P7 (confirmada). Qué ve el alumno**: todo lo que **cambia su nota** (incluida una
  incidencia de integridad si tiene ajuste) aparece en su informe con la
  descripción del catálogo. Lo que no cambia la nota y es interno (confianza,
  evidencias, señales, `instrucciones_al_corrector` sin ajuste) va solo al resumen del profesor.

## 4. Diseño

### 4.1 `src/taskai/calificacion.py` (nuevo)

```python
calcular(ev_efectiva, especifica, general, catalogo) -> Calificacion
#   por cuestión: s_q, puntos (aporte a la nota), máximo, nivel, ajustes aplicados,
#   criterios excluidos; total: nota redondeada (None si pendiente),
#   situacion (definitiva | provisional | pendiente), motivos[]
calificar_tarea(tarea) -> list[Calificacion]       # todas las evaluaciones
escribir_csv(califs, ruta) / escribir_json(califs, ruta)
```

- Siempre sobre `evaluacion_efectiva()` y con la rúbrica **vigente**.
- Puntos de la cuestión: `(max−min) · P_q/ΣP · s_q`; la suma coincide con la
  nota salvo redondeo (la nota se redondea al final, no por cuestión).

**`calificaciones.csv`** (para el profesor; ordenado por usuario):

```
usuario;nombre;Q01;…;Q10;nota;situacion;motivos
a00ficticio;Nombre Ficticio;1,00;…;0,75;8,40;definitiva;
```

`Qnn` = puntos aportados por la cuestión ya ajustada. **`calificaciones.json`**:
detalle completo (s_q, ajustes, niveles, huellas de rúbrica usadas, fecha)
para informes y depuración. Ambos fuera de Git (añadir
`tareas/*/calificaciones*.json` al `.gitignore`).

### 4.2 `src/taskai/lote.py` (nuevo) y `taskai lote`

Recorre `entregas/` con el `glob` de `tarea.yaml` y `evaluaciones/*.json`, y
clasifica cada usuario:

| Situación | Acción |
|---|---|
| `nueva` (sin evaluación) | corregir |
| `modificada` (contenido distinto) | corregir con `--reemplazar` |
| `reevaluar` (`comprobar_suficiencia` señala cuestiones) | `registrar --cuestion` solo esas |
| `revision_pendiente` / `no_verificable` | profesor (`revisar-correccion`) |
| `recalculable` (huellas distintas pero suficiente) | nada: `calificar` |
| `al_dia` / `reescrita` | nada |
| `huerfana` (evaluación sin entrega) | avisar |
| `colision` (dos archivos ⇒ mismo usuario) | avisar y no corregir ninguno |

`--json` para la skill. Código de salida 1 con `--estricto` si queda trabajo.

**Skill `corregir-lote`**: ejecuta `taskai lote --json`, muestra el plan y el
número de entregas al profesor y, tras su confirmación, corrige cada entrega
`nueva`/`modificada` con el procedimiento de `corregir-tarea` **en un
subagente por entrega** (contexto limpio; el contenido de un alumno no
contamina la corrección de otro), con un máximo de 3 en paralelo. Las
cuestiones a `reevaluar` siguen el paso de reevaluación de
`revisar-correccion`. Al terminar: `taskai estado` y lista de lo que requiere
al profesor. No califica por su cuenta: sugiere `taskai calificar`.

### 4.3 `src/taskai/informe.py` (nuevo) y `taskai informes`

Generación **determinista** en Python a partir de la evaluación efectiva y
`calificaciones.json`; el LLM no interviene (los textos ya están en la
evaluación). Sustituye al antiguo borrador con marcadores `plantillas/informe.md` (retirado).

**Informe del alumno** (`informes/markdown/<usuario>.md`):
encabezado (tarea, nombre, usuario, fecha) → nota → tabla de desglose
(cuestión, peso, nivel, puntos/máximo) → por cuestión: nivel, criterios no
cumplidos con su justificación, errores (`explicacion_errores` + incidencias
negativas), nota de error heredado («no se ha vuelto a penalizar aquí»),
ajustes aplicados, solución propuesta (descripción + código), aspectos
mejorables y calidad del código → observaciones generales.

**Resumen del profesor** (`informes/markdown/resumen_profesor.md`): tabla de
todos los alumnos (nota, situación, motivos), y por alumno: confianza por
cuestión, revisiones y reevaluaciones, incidencias de integridad y generales,
avisos de identificación, informes no generados por ser provisionales o pendientes.

**Ediciones del profesor**: cada informe lleva un comentario inicial
`<!-- taskai: huella_generada=…, generado=… -->`. (Implementado sin
`huella_evaluacion`: el informe está desactualizado si el cuerpo que se
generaría ahora difiere de `huella_generada`, lo que cubre cambios de la
evaluación, de la rúbrica y de la nota.) Al regenerar:
- cuerpo sin editar ⇒ se sobrescribe;
- editado ⇒ no se toca; se escribe `<usuario>.nuevo.md` y se avisa
  (`--forzar` sobrescribe dejando `.bak`);
- `taskai estado` avisa de informes desactualizados (la evaluación o la nota cambiaron).

### 4.4 `src/taskai/typst.py` (nuevo) y `taskai pdf`

- Typst está instalado (`/usr/local/bin/typst`, 0.15.1), pero Typst no lee
  Markdown por sí mismo: haría falta `pandoc` (no instalado) o un paquete de
  Typst Universe como `cmarker` (se descarga de internet la primera vez; no hay
  ninguno en caché). Propuesta: un
  **conversor propio Markdown → Typst** del subconjunto que genera
  `informe.py` (títulos, párrafos, negrita/cursiva, código en línea y en
  bloque, listas, tablas, citas, líneas horizontales). Lo no soportado se
  emite como texto literal con aviso.
- **Seguridad**: los informes contienen texto derivado de la entrega. Todo
  texto se **escapa** (`# $ @ < > * _ \` [ ] \\`) para que no pueda ejecutar
  funciones de Typst (p. ej. `#read(...)`); el código va en bloques `raw`.
  Se compila con `typst compile --root <directorio temporal>` que solo contiene
  el `.typ` y la plantilla.
- (Implementado con un enfoque más estricto que escapar caracteres: el
  conversor nunca emite marcado con texto del informe; todo texto va en
  **cadenas literales** de Typst (`#"…"`, `raw("…")`), que son inertes. Se
  compila con `--ignore-system-fonts` y tiempo límite. No se compila un informe
  cuya nota ya no es definitiva ni uno desactualizado; si está editado y
  desactualizado, solo con `--forzar`. También se genera `resumen_profesor.pdf`.)
- Plantilla `plantillas/informe.typ`: A4, cabecera con tarea y alumno, pie con
  página, tablas y código legibles. Se lee el Markdown **actual** (con las
  ediciones del profesor). Sin informe Markdown ⇒ no hay PDF.

### 4.5 Órdenes nuevas

```bash
scripts/taskai lote      tareas/<id> [--json] [--estricto]
scripts/taskai calificar tareas/<id> [--json]            # CSV + JSON + resumen en consola
scripts/taskai informes  tareas/<id> [--usuario U] [--forzar]
scripts/taskai pdf       tareas/<id> [--usuario U]
```

## 5. Pruebas

- Notas «doradas» de las evaluaciones sintéticas de `tests/datos/evaluaciones/`
  (S01 completa = 10; S02 vacía = 0; S07 cascada sin doble penalización;
  S08 manipulación; S09 con revisiones del profesor), calculadas a mano.
- Propiedades: escala 0–10 con cualquier número de cuestiones; cambiar pesos
  o ajustes recalcula sin tocar evaluaciones; `error_heredado` nunca penaliza;
  `ROUND_HALF_UP`.
- Lote: casos nueva, modificada, reescrita, recalculable, reevaluar, huérfana,
  colisión (con entregas sintéticas en directorios temporales).
- Informes: no se generan si es provisional o pendiente; protección de ediciones; el
  informe del alumno no contiene confianza ni evidencias.
- Typst: escape de caracteres e intento de inyección (`#read("/etc/passwd")`
  en una observación) que debe aparecer como texto; compilación real marcada
  `skipif` si no hay `typst`.
- Solo datos ficticios en pruebas y documentación.

## 6. Orden de implementación

1. `calificacion.py` + pruebas doradas.
2. `taskai calificar` (CSV/JSON) y `.gitignore`.
3. `lote.py`, `taskai lote` y distinción «recalculable/reevaluar» en `estado`.
4. Skill `corregir-lote`.
5. `informe.py` + `taskai informes` (alumno y resumen del profesor).
6. `typst.py`, `plantillas/informe.typ` y `taskai pdf`.
7. Documentación: `arquitectura.md` (formatos y decisiones), `CLAUDE.md`
   (órdenes y estado de fases), skills `revisar-correccion` y `corregir-tarea`.
8. Prueba en local con las entregas reales de las dos tareas (sin copiar
   nada de ellas a pruebas ni documentación) y ajustes.

## 7. Riesgos y limitaciones previstas

- El conversor Markdown → Typst solo cubre un subconjunto: si el profesor
  usa Markdown más rico al editar, puede verse como texto literal (se avisa).
- Los informes reflejan el juicio del LLM ya registrado; su calidad depende
  de que el profesor haya resuelto las revisiones (por eso los provisionales y pendientes no se generan).
- La corrección en lote multiplica el coste de LLM: la skill pide
  confirmación indicando cuántas entregas va a corregir.
