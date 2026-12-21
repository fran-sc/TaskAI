"""Interfaz de línea de órdenes de TaskAI.

Órdenes de la fase 1 (preparación):

* ``preparar <tarea>``  crea tarea.yaml si falta, extrae las cuestiones y
  genera las rúbricas general y específica.
* ``extraer <tarea>``   solo regenera cuestiones.json y recursos/.
* ``validar <tarea>``   valida tarea.yaml, rúbricas y su coherencia con el cuaderno.
* ``confirmar <tarea> [Qnn ...]``  marca como revisadas las cuestiones cuyo
  enunciado cambió (actualiza ``huella_enunciado`` en rubrica.yaml).
* ``localizar <cuaderno> --tarea <tarea>``  muestra qué celdas de una entrega
  corresponden a cada cuestión (sin ejecutar nada).

Órdenes de la fase 2 (evaluación individual; nunca ejecutan la entrega):

* ``contexto <tarea> <entrega>``  genera contexto.json y borrador.json en
  evaluaciones/.trabajo/<usuario>/ para el evaluador.
* ``registrar <tarea> <evaluacion.json> [--cuestion Qnn --motivo M]``  valida y
  guarda la evaluación (o reevalúa una cuestión conservando la anterior).
* ``revisar <tarea> <usuario> --cuestion Qnn ... --motivo M``  registra una
  modificación manual del profesor sin perder la evaluación original.
* ``estado <tarea> [--usuario U [--json]]``  resume las evaluaciones: validez,
  obsolescencia, confianza baja, revisiones pendientes, integridad.

Órdenes de la fase 3 (calificación e informes; sin LLM):

* ``lote <tarea> [--json] [--estricto]``  clasifica las entregas (nuevas, modificadas,
  por reevaluar, pendientes de revisión, recalculables, al día, huérfanas, colisiones).
* ``calificar <tarea> [--json] [--estricto]``  calcula las notas con la rúbrica
  vigente y escribe calificaciones.csv y calificaciones.json en la tarea.
* ``informes <tarea> [--usuario U] [--forzar] [--sin-nota]``  genera informes/markdown/<usuario>.md
  (solo notas definitivas) y resumen_profesor.md, sin sobrescribir ediciones del profesor.
  Con ``--sin-nota``, la variante sin nota final, tabla ni nivel y puntos por
  cuestión, en informes/sin_nota/markdown/ (sin resumen del profesor).
* ``pdf <tarea> [--usuario U] [--forzar] [--sin-nota]``  compila con Typst los informes Markdown
  actuales (con las ediciones del profesor) a informes/pdf/ (o informes/sin_nota/pdf/).
* ``moodle <tarea> [--salida Z] [--estricto] [--sin-nota]``  zip de los PDF para Moodle.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

from . import calificacion as calm
from . import evaluacion as evm
from . import informe as infm
from . import lote as lotem
from . import rubrica as rub
from .cuaderno import CuadernoInvalido, cargar_cuaderno
from .cuestiones import extraer_cuestiones, localizar_respuestas
from .tarea import ErrorTarea, Tarea, cargar_tarea, guardar_config
from .typst import ErrorTypst

RAIZ = Path(__file__).resolve().parents[2]
PLANTILLA_GENERAL = RAIZ / "plantillas" / "rubrica.yaml"

CABECERA_RUBRICA = """Rúbrica ESPECÍFICA de la tarea {id}.
Generada por `taskai preparar` y pensada para editarse a mano.
- peso: peso relativo de la cuestión (por defecto, todas iguales).
- criterios: nombre -> {{peso, descripcion}} o nombre -> peso. Los pesos de
  cada cuestión deberían sumar 1 (si no, se normalizan al calificar).
- requisitos: condiciones obligatorias (p. ej. «Utilizar NumPy»).
- depende_de: cuestiones de las que hereda resultados; un error heredado
  solo se penaliza en la cuestión de origen.
- alternativas_aceptables / errores_frecuentes / notas: indicaciones para el corrector.
- huella_enunciado: NO editar. Identifica el enunciado con el que se revisó la
  cuestión; si el enunciado cambia, `taskai validar` avisa. Tras revisar los
  criterios, `taskai confirmar <tarea> <Qnn>` la actualiza.
Al volver a ejecutar `taskai preparar --fusionar` se conservan los cambios
(pero no los comentarios) y se guarda una copia .bak."""


def _escribir_json(ruta: Path, datos: dict) -> None:
    ruta.write_text(json.dumps(datos, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _extraer(tarea: Tarea) -> dict:
    enunciado = cargar_cuaderno(tarea.ruta_enunciado)
    solucion = cargar_cuaderno(tarea.ruta_solucion) if tarea.ruta_solucion else None
    if tarea.dir_recursos.exists():
        shutil.rmtree(tarea.dir_recursos)
    datos = extraer_cuestiones(enunciado, solucion, config=tarea.deteccion,
                               dir_recursos=tarea.dir_recursos, base_rutas=tarea.directorio)
    for archivo in datos["tarea"]["archivos_datos"]:
        if not (tarea.dir_datos / Path(archivo).name).exists():
            datos["avisos"].append(f"falta el archivo de datos datos/{Path(archivo).name}")
    errores = rub.errores_esquema(datos, "cuestiones")
    if errores:  # error de programación: el extractor no cumple su propio formato
        raise RuntimeError("cuestiones.json no cumple el esquema: " + "; ".join(errores))
    _escribir_json(tarea.ruta_cuestiones, datos)
    return datos


def _completar_config(tarea: Tarea, datos: dict) -> bool:
    """Rellena en tarea.yaml lo deducido del cuaderno, sin pisar valores existentes."""
    cambiado = False
    if not tarea.config.get("titulo") and datos["tarea"]["titulo"]:
        tarea.config["titulo"] = datos["tarea"]["titulo"]
        cambiado = True
    patron = datos["tarea"]["patron_entrega"]
    entregas = tarea.config.setdefault("entregas", {})
    if patron and entregas.get("glob") in (None, "*.ipynb") and not entregas.get("regex_usuario"):
        entregas["glob"] = patron["glob"]
        entregas["regex_usuario"] = patron["regex_usuario"]
        cambiado = True
    if not tarea.config.get("datos") and datos["tarea"]["archivos_datos"]:
        tarea.config["datos"] = [Path(a).name for a in datos["tarea"]["archivos_datos"]]
        cambiado = True
    return cambiado


def _rubricas(tarea: Tarea, datos: dict, *, fusionar: bool) -> list[str]:
    mensajes = []
    if not tarea.ruta_rubrica_general.exists():
        shutil.copyfile(PLANTILLA_GENERAL, tarea.ruta_rubrica_general)
        mensajes.append(f"creada {tarea.ruta_rubrica_general.name} (copia de plantillas/rubrica.yaml)")
    general = rub.cargar_yaml(tarea.ruta_rubrica_general)
    peso = (general.get("calificacion") or {}).get("peso_por_defecto", 1)
    generada = rub.generar_rubrica_especifica(datos, tarea.id, peso_por_defecto=peso)
    cabecera = CABECERA_RUBRICA.format(id=tarea.id)

    if not tarea.ruta_rubrica.exists():
        tarea.ruta_rubrica.write_text(rub.volcar_yaml(generada, cabecera), encoding="utf-8")
        mensajes.append(f"creada {tarea.ruta_rubrica.name} con {len(generada['cuestiones'])} cuestiones")
        return mensajes

    existente = rub.cargar_yaml(tarea.ruta_rubrica)
    fusion, cambios = rub.fusionar_rubrica(existente, generada)
    if not cambios:
        mensajes.append(f"{tarea.ruta_rubrica.name} ya está al día")
        return mensajes
    if fusionar:
        shutil.copyfile(tarea.ruta_rubrica, tarea.ruta_rubrica.with_suffix(".yaml.bak"))
        tarea.ruta_rubrica.write_text(rub.volcar_yaml(fusion, cabecera), encoding="utf-8")
        mensajes.append(f"fusionada {tarea.ruta_rubrica.name} ({len(cambios)} cambios; copia en rubrica.yaml.bak)")
    else:
        propuesta = tarea.directorio / "rubrica.propuesta.yaml"
        propuesta.write_text(rub.volcar_yaml(fusion, cabecera), encoding="utf-8")
        mensajes.append(f"{tarea.ruta_rubrica.name} existe y no se modifica; propuesta con {len(cambios)} "
                        f"cambios en {propuesta.name} (usa --fusionar para aplicarla)")
    mensajes += [f"  · {c}" for c in cambios]
    return mensajes


def _validar(tarea: Tarea) -> tuple[list[str], list[str]]:
    errores: list[str] = []
    avisos: list[str] = []
    datos = json.loads(tarea.ruta_cuestiones.read_text(encoding="utf-8")) if tarea.ruta_cuestiones.exists() else None
    if datos is None:
        errores.append("falta cuestiones.json (ejecuta `taskai extraer`)")
    if tarea.ruta_rubrica_general.exists():
        errores += [f"rubrica_general.yaml: {e}" for e in rub.validar_rubrica_general(rub.cargar_yaml(tarea.ruta_rubrica_general))]
    else:
        errores.append("falta rubrica_general.yaml")
    if tarea.ruta_rubrica.exists():
        e, a = rub.validar_rubrica_especifica(rub.cargar_yaml(tarea.ruta_rubrica), datos)
        errores += [f"rubrica.yaml: {x}" for x in e]
        avisos += [f"rubrica.yaml: {x}" for x in a]
    else:
        errores.append("falta rubrica.yaml")
    return errores, avisos


def _imprimir_resumen(datos: dict) -> None:
    print(f"Tarea: {datos['tarea']['titulo']}  ({len(datos['cuestiones'])} cuestiones)")
    for q in datos["cuestiones"]:
        deps = f"  ← {', '.join(q['depende_de'])}" if q["depende_de"] else ""
        print(f"  {q['id']}  {q['titulo']}  [{len(q['apartados'])} apartados]{deps}")


def _informar(errores: list[str], avisos: list[str]) -> int:
    for a in avisos:
        print(f"AVISO: {a}")
    for e in errores:
        print(f"ERROR: {e}", file=sys.stderr)
    return 1 if errores else 0


def orden_preparar(args) -> int:
    tarea, creada = cargar_tarea(args.tarea, crear_config=True)
    datos = _extraer(tarea)
    if _completar_config(tarea, datos) or creada:
        guardar_config(tarea)
        print(f"{'creada' if creada else 'actualizada'} tarea.yaml")
    print(f"generado cuestiones.json")
    _imprimir_resumen(datos)
    for m in _rubricas(tarea, datos, fusionar=args.fusionar):
        print(m)
    errores, avisos = _validar(tarea)
    return _informar(errores, [*datos["avisos"], *avisos])


def orden_extraer(args) -> int:
    tarea, _ = cargar_tarea(args.tarea)
    datos = _extraer(tarea)
    _imprimir_resumen(datos)
    return _informar([], datos["avisos"])


def orden_validar(args) -> int:
    tarea, _ = cargar_tarea(args.tarea)
    errores, avisos = _validar(tarea)
    if not errores:
        print("rúbricas válidas y coherentes con cuestiones.json")
    return _informar(errores, avisos)


def orden_confirmar(args) -> int:
    tarea, _ = cargar_tarea(args.tarea)
    if not tarea.ruta_cuestiones.exists() or not tarea.ruta_rubrica.exists():
        raise ErrorTarea("faltan cuestiones.json o rubrica.yaml (ejecuta `taskai preparar`)")
    datos = json.loads(tarea.ruta_cuestiones.read_text(encoding="utf-8"))
    actuales = {q["id"]: rub.huella_enunciado(q) for q in datos["cuestiones"]}
    rubrica = rub.cargar_yaml(tarea.ruta_rubrica)
    guardadas = {q.get("id"): q.get("huella_enunciado") for q in rubrica.get("cuestiones") or []}
    desconocidas = [q for q in args.cuestiones if q not in actuales or q not in guardadas]
    if desconocidas:
        raise ErrorTarea(f"cuestiones inexistentes en cuestiones.json o rubrica.yaml: {desconocidas}")
    ids = args.cuestiones or [q for q in guardadas if q in actuales]
    cambios = {q: actuales[q] for q in ids if guardadas.get(q) != actuales[q]}
    if not cambios:
        print("nada que confirmar: las huellas ya coinciden con el enunciado")
        return 0
    texto, sin_clave = rub.confirmar_huellas(tarea.ruta_rubrica.read_text(encoding="utf-8"), cambios)
    if sin_clave:  # rúbricas antiguas sin la clave: se añade reescribiendo el YAML
        datos_yaml = rub.cargar_yaml_texto(texto)
        for q in datos_yaml["cuestiones"]:
            if q.get("id") in sin_clave:
                q["huella_enunciado"] = cambios[q["id"]]
        shutil.copyfile(tarea.ruta_rubrica, tarea.ruta_rubrica.with_suffix(".yaml.bak"))
        texto = rub.volcar_yaml(datos_yaml, CABECERA_RUBRICA.format(id=tarea.id))
        print("añadida la clave huella_enunciado (YAML reescrito; copia en rubrica.yaml.bak)")
    tarea.ruta_rubrica.write_text(texto, encoding="utf-8")
    print(f"confirmadas: {', '.join(sorted(cambios))}")
    return 0


def orden_localizar(args) -> int:
    tarea, _ = cargar_tarea(args.tarea)
    if not tarea.ruta_cuestiones.exists():
        raise ErrorTarea("falta cuestiones.json (ejecuta `taskai preparar`)")
    datos = json.loads(tarea.ruta_cuestiones.read_text(encoding="utf-8"))
    resultado = localizar_respuestas(cargar_cuaderno(args.cuaderno), datos, tarea.deteccion)
    print(json.dumps(resultado, ensure_ascii=False, indent=2))
    return 0


# ---------------------------------------------------------------------------
# Fase 2: evaluación individual
# ---------------------------------------------------------------------------

def _cargar_base(tarea: Tarea) -> tuple[dict, dict, dict]:
    if not tarea.ruta_cuestiones.exists() or not tarea.ruta_rubrica.exists():
        raise ErrorTarea("faltan cuestiones.json o rubrica.yaml (ejecuta `taskai preparar`)")
    datos = json.loads(tarea.ruta_cuestiones.read_text(encoding="utf-8"))
    return datos, rub.cargar_yaml(tarea.ruta_rubrica), evm.huellas_tarea(tarea)


def _leer_json(ruta: Path) -> dict:
    try:
        return json.loads(Path(ruta).read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ErrorTarea(f"{ruta}: JSON no válido: {e}") from e


def orden_contexto(args) -> int:
    tarea, _ = cargar_tarea(args.tarea)
    contexto, borrador = evm.generar_contexto(tarea, Path(args.entrega))
    usuario = contexto["alumno"]["usuario"]
    rutas = evm.rutas_alumno(tarea, usuario)
    rutas["trabajo"].mkdir(parents=True, exist_ok=True)
    _escribir_json(rutas["contexto"], contexto)
    if rutas["borrador"].exists() and not args.forzar:
        previo = _leer_json(rutas["borrador"])
        if previo.get("entrega", {}).get("sha256") == borrador["entrega"]["sha256"] and \
                len(evm.campos_pendientes(previo)) < len(evm.campos_pendientes(borrador)):
            print(f"se conserva el borrador en curso {rutas['borrador']} (usa --forzar para regenerarlo)")
        else:
            _escribir_json(rutas["borrador"], borrador)
    else:
        _escribir_json(rutas["borrador"], borrador)

    print(f"Alumno: {usuario} ({contexto['alumno']['nombre'] or 'sin nombre'})  entrega {contexto['entrega']['archivo']}")
    for q in contexto["cuestiones"]:
        marcas = ", ".join(f"{s['codigo']}[{s['certeza']}]" for s in q["senales"]) or "-"
        print(f"  {q['id']}  {q['entrega']['localizacion']:<13} señales: {marcas}")
    for i in contexto["incidencias_generales_detectadas"]:
        print(f"  GENERAL  {i['codigo']}")
    for a in contexto["avisos"]:
        print(f"AVISO: {a}")
    pendientes = evm.campos_pendientes(_leer_json(rutas["borrador"]))  # el que queda en disco
    print(f"contexto: {rutas['contexto']}")
    print(f"borrador: {rutas['borrador']}  ({len(pendientes)} campos por completar)")
    if rutas["evaluacion"].exists():
        print(f"AVISO: ya existe {rutas['evaluacion'].name}; registrar otra requerirá --reemplazar")
    return 0


def orden_registrar(args) -> int:
    tarea, _ = cargar_tarea(args.tarea)
    datos, especifica, huellas = _cargar_base(tarea)
    entrada = _leer_json(Path(args.archivo))

    if args.cuestion:  # reevaluación de una cuestión
        if not args.motivo:
            raise ErrorTarea("--cuestion requiere --motivo")
        usuario = (entrada.get("alumno") or {}).get("usuario") or args.usuario
        if not usuario:
            raise ErrorTarea("indica --usuario o pasa una evaluación completa")
        rutas = evm.rutas_alumno(tarea, evm.usuario_de_archivo(usuario, None))
        if not rutas["evaluacion"].exists():
            raise ErrorTarea(f"no existe {rutas['evaluacion']}")
        actual = _leer_json(rutas["evaluacion"])
        nueva = next((q for q in entrada.get("cuestiones", []) if q.get("id") == args.cuestion), None) \
            if "cuestiones" in entrada else entrada
        if not nueva or nueva.get("id") != args.cuestion:
            raise ErrorTarea(f"el archivo no contiene la cuestión {args.cuestion}")
        pend = evm.campos_pendientes({"cuestiones": [nueva], "fecha_evaluacion": "x"})
        if pend:
            raise ErrorTarea("campos pendientes: " + ", ".join(pend))
        ev = evm.reemplazar_cuestion(actual, nueva, args.motivo, entrada.get("evaluador"))
        if any(r["cuestion"] == args.cuestion for r in actual.get("revisiones_profesor", [])):
            print(f"AVISO: hay revisiones del profesor sobre {args.cuestion} que se siguen aplicando; revísalas")
    else:
        pend = evm.campos_pendientes({**entrada, "fecha_evaluacion": "x"})
        if pend:
            raise ErrorTarea(f"el borrador tiene {len(pend)} campos pendientes: " + ", ".join(pend[:20]))
        ev = entrada
        ev["fecha_evaluacion"] = evm.ahora()
        usuario = (ev.get("alumno") or {}).get("usuario", "")
        if usuario != evm.usuario_de_archivo(usuario, None):
            raise ErrorTarea(f"usuario no válido: {usuario!r}")
        rutas = evm.rutas_alumno(tarea, usuario)
        if not rutas["contexto"].exists():
            raise ErrorTarea(f"no hay contexto para {usuario}: ejecuta `taskai contexto` primero")
        ctx = _leer_json(rutas["contexto"])
        if ctx["entrega"]["sha256"] != (ev.get("entrega") or {}).get("sha256"):
            raise ErrorTarea("la huella de la entrega no coincide con la del contexto generado")
        if rutas["evaluacion"].exists():
            if not args.reemplazar:
                raise ErrorTarea(f"ya existe {rutas['evaluacion']}; usa --reemplazar (se archiva la anterior) "
                                 "o `registrar --cuestion` para reevaluar una cuestión")
            rutas["anteriores"].mkdir(parents=True, exist_ok=True)
            destino = rutas["anteriores"] / f"{evm.ahora().replace(':', '')}.json"
            shutil.copyfile(rutas["evaluacion"], destino)
            print(f"evaluación anterior archivada en {destino}")

    errores, avisos = evm.validar_evaluacion(ev, especifica, datos, huellas=huellas)
    errores += [a for a in avisos if "difiere de la actual" in a]  # al registrar, la rúbrica debe ser la vigente
    avisos = [a for a in avisos if "difiere de la actual" not in a]
    if errores:
        return _informar(errores, avisos)
    _escribir_json(rutas["evaluacion"], ev)
    print(f"registrada {rutas['evaluacion']}")
    return _informar([], avisos)


def _criterio_arg(texto: str) -> tuple[str, dict]:
    nombre, _, valor = texto.partition("=")
    estado, _, grado = valor.partition(":")
    if not nombre or not estado:
        raise ErrorTarea(f"--criterio debe ser nombre=estado[:grado]: {texto!r}")
    return nombre, {"estado": estado, **({"grado": float(grado)} if grado else {})}


def orden_revisar(args) -> int:
    tarea, _ = cargar_tarea(args.tarea)
    datos, especifica, _ = _cargar_base(tarea)
    rutas = evm.rutas_alumno(tarea, evm.usuario_de_archivo(args.usuario, None))
    if not rutas["evaluacion"].exists():
        raise ErrorTarea(f"no existe {rutas['evaluacion']}")
    ev = _leer_json(rutas["evaluacion"])
    cambios: dict = {}
    if args.estado:
        cambios["estado"] = args.estado
    if args.criterio:
        cambios["criterios"] = dict(_criterio_arg(c) for c in args.criterio)
    if args.anular:
        cambios["incidencias_anuladas"] = args.anular
    if args.anadir:
        cambios["incidencias_anadidas"] = []
        for texto in args.anadir:
            codigo, _, descripcion = texto.partition(":")
            cambios["incidencias_anadidas"].append({
                "codigo": codigo.strip(), "descripcion": descripcion.strip() or args.motivo, "gravedad": None,
                "criterios_afectados": [], "heredada_de": None, "origen": "profesor",
                "evidencias": [{"tipo": "revision_profesor", "celda": None, "fragmento": None,
                                "descripcion": args.motivo}]})
    if args.observacion:
        cambios["observaciones_anadidas"] = args.observacion
    if args.explicacion:
        cambios["explicacion_errores"] = args.explicacion
    if args.solucion or args.solucion_codigo:
        cambios["solucion_propuesta"] = {"descripcion": args.solucion or "Solución propuesta por el profesor.",
                                         "codigo": args.solucion_codigo}
    if args.resolver:
        cambios["revision_resuelta"] = True
    nuevo = evm.anadir_revision(ev, args.cuestion, cambios, args.motivo, args.autor)
    errores, _ = evm.validar_evaluacion(nuevo, especifica, datos)
    _, avisos = evm.validar_evaluacion(evm.evaluacion_efectiva(nuevo), especifica, datos, estricto=False)
    if errores:
        return _informar(errores, [])
    _escribir_json(rutas["evaluacion"], nuevo)
    print(f"registrada la revisión {nuevo['revisiones_profesor'][-1]['id']} en {rutas['evaluacion'].name} "
          "(la evaluación original se conserva)")
    return _informar([], avisos)


def orden_estado(args) -> int:
    tarea, _ = cargar_tarea(args.tarea)
    datos, especifica, huellas = _cargar_base(tarea)
    base = tarea.directorio / "evaluaciones"
    if args.usuario:
        rutas = evm.rutas_alumno(tarea, evm.usuario_de_archivo(args.usuario, None))
        if not rutas["evaluacion"].exists():
            raise ErrorTarea(f"no existe {rutas['evaluacion']}")
        archivos = [rutas["evaluacion"]]
    else:
        archivos = sorted(base.glob("*.json"))
    if not archivos:
        print("no hay evaluaciones registradas")
        return 0
    hay_problemas = False
    for ruta in archivos:
        ev = _leer_json(ruta)
        if args.usuario and args.json:
            print(json.dumps(evm.evaluacion_efectiva(ev), ensure_ascii=False, indent=2))
            return 0
        r = evm.resumen(ev, especifica, datos, huellas,
                        evm.comprobar_entrega(ev, evm.ruta_entrega(tarea, ev["entrega"]["archivo"], ev["alumno"]["usuario"])))
        marcas = []
        if not r["valida"]:
            marcas.append(f"NO VÁLIDA ({len(r['errores'])} errores)")
        if r["obsoleta"]:
            tipo = ("corregir de nuevo" if "entrega modificada" in r["obsoleta"]
                    else "reevaluar" if any("no verificable" not in f for f in r["insuficiente_para_calificar"])
                    else "recalculable")
            marcas.append(f"obsoleta ({tipo}): " + ", ".join(r["obsoleta"]))

        if r["confianza_baja"]:
            marcas.append("confianza baja: " + ", ".join(r["confianza_baja"]))
        if r["revision_pendiente"]:
            marcas.append("revisión pendiente: " + ", ".join(r["revision_pendiente"]))
        if r["integridad"]:
            marcas.append("integridad: " + ", ".join(r["integridad"]))
        if r["insuficiente_para_calificar"]:
            marcas.append(f"faltan datos para calificar ({len(r['insuficiente_para_calificar'])})")
        if (infm.dir_markdown(tarea) / f"{r['usuario']}.md").exists():
            est = infm.estado_informe(tarea, ev)
            if est in ("desactualizado", "editado_desactualizado", "no_corresponde"):
                marcas.append(f"informe: {RESULTADOS_INFORME[est]}")
        hay_problemas |= bool(marcas)
        if r["entrega"] == "reescrita":  # informativo: no requiere atención
            marcas.append("archivo reescrito sin cambios en las respuestas")
        extra = f"  [{r['revisiones']} revisiones, {r['reevaluaciones']} reevaluaciones]"
        print(f"{r['usuario']:<24} {'; '.join(marcas) or 'OK'}{extra}")
        if args.usuario:
            for e in r["errores"]:
                print(f"  ERROR: {e}")
            for f in r["insuficiente_para_calificar"]:
                print(f"  falta: {f}")
    return 1 if hay_problemas and args.estricto else 0


def orden_lote(args) -> int:
    tarea, _ = cargar_tarea(args.tarea)
    _cargar_base(tarea)
    plan = lotem.clasificar(tarea)
    if args.json:
        print(json.dumps(plan, ensure_ascii=False, indent=2))
    else:
        for e in plan["elementos"]:
            extra = f" [{', '.join(e['cuestiones'])}]" if e["cuestiones"] else ""
            otras = f" (también: {', '.join(e['otras_situaciones'])})" if e["otras_situaciones"] else ""
            print(f"{e['usuario']:<24} {e['situacion']:<13}{extra}{otras} → {e['accion']}")
            for a in e["archivos"] if e["situacion"] == "colision" else []:
                print(f"    archivo: {a}")
            for d in e["detalles"]:
                print(f"    {d}")
        for a in plan["avisos"]:
            print(f"AVISO: {a}")
        if not plan["elementos"]:
            print(f"no hay entregas en {plan['directorio_entregas']} ni evaluaciones")
        else:
            print(", ".join(f"{v} {k}" for k, v in plan["resumen"].items())
                  + f"; requieren al evaluador: {plan['para_corregir']}")
    trabajo = any(e["situacion"] not in ("al_dia", "recalculable") for e in plan["elementos"])
    return 1 if args.estricto and trabajo else 0


def orden_calificar(args) -> int:
    tarea, _ = cargar_tarea(args.tarea)
    _cargar_base(tarea)  # comprueba que la tarea está preparada
    errores_general = rub.validar_rubrica_general(rub.cargar_yaml(tarea.ruta_rubrica_general))
    if errores_general:
        raise ErrorTarea("rubrica_general.yaml no válida: " + "; ".join(errores_general))
    califs = calm.calificar_tarea(tarea)
    if not califs:
        print("no hay evaluaciones registradas")
        return 0
    doc = calm.documento(tarea, califs)
    _escribir_json(tarea.directorio / "calificaciones.json", doc)
    calm.escribir_csv(doc, tarea.directorio / "calificaciones.csv")
    if args.json:
        print(json.dumps(doc, ensure_ascii=False, indent=2))
        return 0

    dec = doc["decimales"]
    for r in califs:
        nota = calm.numero(r["nota"], dec) or "—"
        print(f"{r['usuario']:<24} {nota:>6}  {r['situacion']}")
        for m in r["motivos"]:
            print(f"    motivo: {m}")
        for a in r["avisos"]:
            print(f"    aviso: {a}")
    cuenta = {s: sum(r["situacion"] == s for r in califs) for s in ("definitiva", "provisional", "pendiente")}
    definitivas = [r["nota"] for r in califs if r["situacion"] == "definitiva"]
    media = f"; media de las definitivas: {calm.numero(sum(definitivas) / len(definitivas), dec)}" if definitivas else ""
    print(f"{len(califs)} evaluaciones: {cuenta['definitiva']} definitivas, {cuenta['provisional']} provisionales, "
          f"{cuenta['pendiente']} pendientes{media}")
    print(f"escrito: {tarea.directorio / 'calificaciones.csv'} y calificaciones.json")
    return 1 if args.estricto and cuenta["definitiva"] < len(califs) else 0


RESULTADOS_INFORME = {
    "creado": "creado", "actualizado": "actualizado", "sin_cambios": "sin cambios",
    "editado": "editado por el profesor, sin novedades",
    "conservado": "editado por el profesor: versión nueva en .nuevo.md", "forzado": "sobrescrito (copia .bak)",
    "no_generado": "no generado", "al_dia": "al día", "desactualizado": "desactualizado",
    "editado_desactualizado": "editado y desactualizado", "no_existe": "no existe",
    "no_corresponde": "existe pero la nota ya no es definitiva",
}


def orden_informes(args) -> int:
    tarea, _ = cargar_tarea(args.tarea)
    _cargar_base(tarea)
    errores_general = rub.validar_rubrica_general(rub.cargar_yaml(tarea.ruta_rubrica_general))
    if errores_general:
        raise ErrorTarea("rubrica_general.yaml no válida: " + "; ".join(errores_general))
    usuario = evm.usuario_de_archivo(args.usuario, None) if args.usuario else None
    r = infm.generar_informes(tarea, usuario=usuario, forzar=args.forzar, sin_nota=args.sin_nota)
    if not r["alumnos"]:
        print("no hay evaluaciones registradas")
        return 0
    for a in r["alumnos"]:
        print(f"{a['usuario']:<24} {a['situacion']:<12} {RESULTADOS_INFORME.get(a['resultado'], a['resultado'])}")
    if r["resumen"]:
        print(f"{infm.ARCHIVO_RESUMEN}: {RESULTADOS_INFORME.get(r['resumen'], r['resumen'])}")
    for a in r["avisos"]:
        print(f"AVISO: {a}")
    print(f"directorio: {infm.dir_markdown(tarea, args.sin_nota)}")
    return 0


def orden_pdf(args) -> int:
    tarea, _ = cargar_tarea(args.tarea)
    usuario = evm.usuario_de_archivo(args.usuario, None) if args.usuario else None
    r = infm.generar_pdfs(tarea, usuario=usuario, forzar=args.forzar, sin_nota=args.sin_nota)
    if not r["documentos"]:
        print(f"no hay informes Markdown (ejecuta `taskai informes{' --sin-nota' * args.sin_nota}`)")
        return 0
    for d in r["documentos"]:
        print(f"{d['nombre']:<24} {d['resultado']}" + (f": {d['motivo']}" if d["motivo"] else ""))
        for a in d["avisos"]:
            print(f"    aviso: {a}")
    for a in r["avisos"]:
        print(f"AVISO: {a}")
    generados = sum(d["resultado"] == "generado" for d in r["documentos"])
    print(f"{generados} PDF en {infm.dir_pdf(tarea, args.sin_nota)}")
    return 0


def orden_moodle(args) -> int:
    tarea, _ = cargar_tarea(args.tarea)
    r = infm.empaquetar_moodle(tarea, Path(args.salida) if args.salida else None, sin_nota=args.sin_nota)
    for i in r["incluidos"]:
        print(f"{i['usuario']:<24} {i['id']:>10}  {i['archivo']}")
    for o in r["omitidos"]:
        print(f"{o['usuario']:<24} OMITIDO: {o['motivo']}")
    if r["ruta"]:
        print(f"{len(r['incluidos'])} informes en {r['ruta']}"
              + (f"; {len(r['omitidos'])} omitidos" if r["omitidos"] else ""))
        print("súbelo en Moodle: tarea → Ver todos los envíos → Acción sobre las calificaciones → "
              "«Subir múltiples archivos de retroalimentación en un ZIP» "
              "(requiere «Archivos de retroalimentación» activado en la tarea)")
    else:
        print("no hay ningún informe listo para empaquetar")
    return 1 if args.estricto and r["omitidos"] else 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="taskai", description="Corrección asistida de tareas en Jupyter")
    sub = p.add_subparsers(dest="orden", required=True)

    s = sub.add_parser("preparar", help="extrae cuestiones y genera rúbricas")
    s.add_argument("tarea", help="carpeta de la tarea (tareas/<id>)")
    s.add_argument("--fusionar", action="store_true",
                   help="si rubrica.yaml existe, añadirle lo que falte (con copia .bak)")
    s.set_defaults(func=orden_preparar)

    s = sub.add_parser("extraer", help="regenera cuestiones.json y recursos/")
    s.add_argument("tarea")
    s.set_defaults(func=orden_extraer)

    s = sub.add_parser("validar", help="valida rúbricas y configuración")
    s.add_argument("tarea")
    s.set_defaults(func=orden_validar)

    s = sub.add_parser("confirmar", help="marca como revisadas cuestiones cuyo enunciado cambió")
    s.add_argument("tarea")
    s.add_argument("cuestiones", nargs="*", metavar="Qnn", help="por defecto, todas las que difieran")
    s.set_defaults(func=orden_confirmar)

    s = sub.add_parser("localizar", help="asigna las celdas de una entrega a las cuestiones")
    s.add_argument("cuaderno")
    s.add_argument("--tarea", required=True)
    s.set_defaults(func=orden_localizar)

    s = sub.add_parser("contexto", help="prepara contexto y borrador para evaluar una entrega")
    s.add_argument("tarea")
    s.add_argument("entrega", help="cuaderno .ipynb del alumno")
    s.add_argument("--forzar", action="store_true", help="regenerar el borrador aunque esté en curso")
    s.set_defaults(func=orden_contexto)

    s = sub.add_parser("registrar", help="valida y guarda una evaluación")
    s.add_argument("tarea")
    s.add_argument("archivo", help="borrador completado (o fragmento con una cuestión si se usa --cuestion)")
    s.add_argument("--cuestion", metavar="Qnn", help="reevaluar solo esta cuestión (guarda la anterior en historial)")
    s.add_argument("--usuario", help="usuario, si el archivo es solo una cuestión")
    s.add_argument("--motivo", help="motivo de la reevaluación")
    s.add_argument("--reemplazar", action="store_true", help="sustituir una evaluación completa existente (se archiva)")
    s.set_defaults(func=orden_registrar)

    s = sub.add_parser("revisar", help="registra una modificación manual del profesor")
    s.add_argument("tarea")
    s.add_argument("usuario")
    s.add_argument("--cuestion", required=True, metavar="Qnn")
    s.add_argument("--motivo", required=True)
    s.add_argument("--autor", default="profesor")
    s.add_argument("--estado", choices=["correcta", "parcialmente_correcta", "incorrecta", "sin_respuesta", "no_verificable"])
    s.add_argument("--criterio", action="append", metavar="NOMBRE=ESTADO[:GRADO]")
    s.add_argument("--anular", action="append", metavar="CODIGO", help="anula las incidencias con ese código")
    s.add_argument("--anadir", action="append", metavar="CODIGO:DESCRIPCION", help="añade una incidencia")
    s.add_argument("--observacion", action="append")
    s.add_argument("--explicacion", help="sustituye explicacion_errores")
    s.add_argument("--solucion", help="descripción de la solución propuesta (la sustituye)")
    s.add_argument("--solucion-codigo", dest="solucion_codigo", help="código de la solución propuesta")
    s.add_argument("--resolver", action="store_true", help="marca resuelta la revisión manual pendiente")
    s.set_defaults(func=orden_revisar)

    s = sub.add_parser("estado", help="resume las evaluaciones registradas")
    s.add_argument("tarea")
    s.add_argument("--usuario")
    s.add_argument("--json", action="store_true", help="con --usuario: imprime la evaluación efectiva")
    s.add_argument("--estricto", action="store_true", help="código de salida 1 si alguna requiere atención")
    s.set_defaults(func=orden_estado)

    s = sub.add_parser("lote", help="clasifica las entregas: qué hay que corregir, revisar o recalcular")
    s.add_argument("tarea")
    s.add_argument("--json", action="store_true", help="plan en JSON (para la skill corregir-lote)")
    s.add_argument("--estricto", action="store_true", help="código de salida 1 si queda trabajo")
    s.set_defaults(func=orden_lote)

    s = sub.add_parser("calificar", help="calcula las notas y escribe calificaciones.csv/.json")
    s.add_argument("tarea")
    s.add_argument("--json", action="store_true", help="imprime además calificaciones.json")
    s.add_argument("--estricto", action="store_true", help="código de salida 1 si alguna no es definitiva")
    s.set_defaults(func=orden_calificar)

    s = sub.add_parser("informes", help="genera los informes Markdown (alumnos con nota definitiva y profesor)")
    s.add_argument("tarea")
    s.add_argument("--usuario", help="solo el informe de este alumno (el resumen se regenera igualmente)")
    s.add_argument("--forzar", action="store_true",
                   help="sobrescribir informes editados por el profesor (deja copia .bak)")
    s.add_argument("--sin-nota", action="store_true",
                   help="variante sin nota final, tabla de cuestiones ni nivel y puntos (informes/sin_nota/)")
    s.set_defaults(func=orden_informes)

    s = sub.add_parser("pdf", help="compila con Typst los informes Markdown a PDF")
    s.add_argument("tarea")
    s.add_argument("--usuario", help="solo el informe de este alumno")
    s.add_argument("--forzar", action="store_true",
                   help="compilar también informes editados aunque haya una versión nueva sin revisar")
    s.add_argument("--sin-nota", action="store_true", help="compilar la variante sin nota (informes/sin_nota/)")
    s.set_defaults(func=orden_pdf)

    s = sub.add_parser("moodle", help="empaqueta los PDF de los alumnos en un zip para subirlo a Moodle")
    s.add_argument("tarea")
    s.add_argument("--salida", help="ruta del zip (por defecto informes/moodle_<id>.zip "
                                    "o moodle_<id>_sin_nota.zip)")
    s.add_argument("--sin-nota", action="store_true", help="empaquetar los PDF de la variante sin nota")
    s.add_argument("--estricto", action="store_true", help="código de salida 1 si se omite algún alumno")
    s.set_defaults(func=orden_moodle)

    args = p.parse_args(argv)
    try:
        return args.func(args)
    except (ErrorTarea, evm.ErrorEvaluacion, CuadernoInvalido, ErrorTypst, FileNotFoundError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
