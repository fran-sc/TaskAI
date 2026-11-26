"""Procesamiento por lotes (fase 3): qué hay que hacer con cada entrega de una tarea.

Determinista y sin LLM: compara las entregas de ``entregas/`` con las
evaluaciones de ``evaluaciones/`` y clasifica a cada alumno en una situación
con su acción. No ejecuta ni corrige nada: la skill ``corregir-lote`` usa
este plan para corregir solo lo necesario.

| Situación            | Acción                                                         |
|----------------------|----------------------------------------------------------------|
| ``colision``         | varios archivos dan el mismo usuario: el profesor decide       |
| ``nueva``            | corregir (``contexto`` + ``registrar``)                        |
| ``modificada``       | corregir de nuevo (``registrar --reemplazar``)                 |
| ``no_valida``        | revisar la evaluación (``estado --usuario``)                   |
| ``reevaluar``        | la rúbrica tiene criterios/cuestiones nuevos: ``registrar --cuestion`` |
| ``revision``         | revisión manual o ``no_verificable`` pendiente: el profesor    |
| ``recalculable``     | rúbrica cambiada pero basta lo guardado: solo ``calificar``    |
| ``al_dia``           | nada                                                           |
| ``huerfana``         | evaluación sin entrega en ``entregas/``: avisar                |

El orden de la tabla es la prioridad cuando se dan varias a la vez; las demás
quedan en ``detalles``.
"""

from __future__ import annotations

import json
from pathlib import Path

from . import evaluacion as evm
from . import rubrica as rub
from .cuaderno import CuadernoInvalido
from .tarea import Tarea

FORMATO = "taskai/lote@1"
PRIORIDAD = ["colision", "nueva", "modificada", "no_valida", "reevaluar", "revision", "recalculable", "al_dia",
             "huerfana"]
ACCIONES = {
    "colision": "el profesor decide qué archivo es el bueno (deja uno solo en entregas/)",
    "nueva": "corregir",
    "modificada": "corregir de nuevo (registrar --reemplazar)",
    "no_valida": "revisar la evaluación (taskai estado --usuario)",
    "reevaluar": "reevaluar las cuestiones indicadas (registrar --cuestion)",
    "revision": "revisión del profesor (skill revisar-correccion)",
    "recalculable": "nada: basta con taskai calificar",
    "al_dia": "nada",
    "huerfana": "comprobar: la evaluación no tiene entrega",
}
# situaciones que requieren al evaluador (LLM)
PARA_CORREGIR = {"nueva", "modificada", "reevaluar"}


def directorio_entregas(tarea: Tarea) -> Path:
    return tarea.directorio / ((tarea.config.get("entregas") or {}).get("directorio") or "entregas")


def _es_reevaluacion(falta: str) -> bool:
    """Líneas de ``comprobar_suficiencia`` que piden al evaluador (no al profesor)."""
    return "no verificable" not in falta


def _cuestiones_de(faltas: list[str]) -> list[str]:
    return sorted({f.split(":", 1)[0] for f in faltas if f[:1] == "Q"})


def clasificar(tarea: Tarea) -> dict:
    """Plan del lote: una entrada por usuario (y por archivo en las colisiones)."""
    datos = json.loads(tarea.ruta_cuestiones.read_text(encoding="utf-8"))
    especifica = rub.cargar_yaml(tarea.ruta_rubrica)
    huellas = evm.huellas_tarea(tarea)
    dir_entregas = directorio_entregas(tarea)
    avisos: list[str] = []

    archivos = sorted(p for p in dir_entregas.glob("*.ipynb") if p.is_file()) if dir_entregas.is_dir() else []
    anidados = [p for p in dir_entregas.rglob("*.ipynb")
                if p.parent != dir_entregas and ".ipynb_checkpoints" not in p.parts] if dir_entregas.is_dir() else []
    if anidados:
        avisos.append(f"{len(anidados)} cuadernos en subcarpetas de {dir_entregas.name}/ no se procesan "
                      "(¿descomprimir con `unzip -j`?)")
    if dir_entregas.is_dir():
        otros = [p.name for p in dir_entregas.iterdir()
                 if p.is_file() and p.suffix != ".ipynb" and p.name != ".gitkeep" and p.suffix != ".zip"]
        if otros:
            avisos.append(f"{len(otros)} archivos que no son .ipynb en {dir_entregas.name}/ se ignoran")
        zips = [p for p in dir_entregas.iterdir() if p.is_file() and p.suffix.lower() == ".zip"]
        if zips and not archivos:
            avisos.append(f"{len(zips)} archivo(s) .zip en {dir_entregas.name}/: descomprímelos con "
                          "`unzip -j <archivo>.zip '*.ipynb'` (no se procesan comprimidos)")

    por_usuario: dict[str, list[tuple[Path, str | None]]] = {}
    for ruta in archivos:
        usuario, aviso = evm.usuario_de_entrega(tarea, ruta.name)
        por_usuario.setdefault(usuario, []).append((ruta, aviso))

    evaluaciones = {p.stem: p for p in sorted((tarea.directorio / "evaluaciones").glob("*.json"))}
    elementos = []

    for usuario, lista in sorted(por_usuario.items()):
        if len(lista) > 1:
            elementos.append(_elemento(usuario, "colision", [r.name for r, _ in lista],
                                       [f"{len(lista)} archivos para el mismo usuario"]
                                       + [a for _, a in lista if a], tiene_evaluacion=usuario in evaluaciones))
            continue
        ruta, aviso = lista[0]
        detalles = [aviso] if aviso else []
        ruta_ev = evaluaciones.get(usuario)
        if ruta_ev is None:
            elementos.append(_elemento(usuario, "nueva", [ruta.name], detalles))
            continue
        try:
            ev = json.loads(ruta_ev.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            elementos.append(_elemento(usuario, "no_valida", [ruta.name], detalles + [f"JSON no válido: {e}"], True))
            continue
        try:
            estado_entrega = evm.comprobar_entrega(ev, ruta)
        except (CuadernoInvalido, KeyError) as e:
            elementos.append(_elemento(usuario, "no_valida", [ruta.name], detalles + [f"no se puede comparar: {e}"],
                                       True))
            continue
        if ev["entrega"]["archivo"] != ruta.name:
            detalles.append(f"evaluada con el archivo «{ev['entrega']['archivo']}»")
        elementos.append(_situacion_evaluada(usuario, ruta.name, ev, estado_entrega, especifica, datos, huellas,
                                             detalles))

    for usuario, ruta_ev in evaluaciones.items():
        if usuario not in por_usuario:
            elementos.append(_elemento(usuario, "huerfana", [], [f"{ruta_ev.name} sin entrega en {dir_entregas.name}/"],
                                       True))

    elementos.sort(key=lambda e: (PRIORIDAD.index(e["situacion"]), e["usuario"]))
    resumen = {s: sum(e["situacion"] == s for e in elementos) for s in PRIORIDAD}
    return {
        "formato": FORMATO,
        "tarea": tarea.id,
        "directorio_entregas": str(dir_entregas),
        "resumen": {k: v for k, v in resumen.items() if v},
        "para_corregir": sum(e["situacion"] in PARA_CORREGIR for e in elementos),
        "avisos": avisos,
        "elementos": elementos,
    }


def _elemento(usuario: str, situacion: str, archivos: list[str], detalles: list[str],
              tiene_evaluacion: bool = False, cuestiones: list[str] | None = None,
              otras: list[str] | None = None) -> dict:
    return {
        "usuario": usuario,
        "situacion": situacion,
        "accion": ACCIONES[situacion],
        "archivos": archivos,
        "evaluacion": tiene_evaluacion,
        "cuestiones": cuestiones or [],
        "otras_situaciones": otras or [],
        "detalles": detalles,
    }


def _situacion_evaluada(usuario: str, archivo: str, ev: dict, estado_entrega: str | None, especifica: dict,
                        datos: dict, huellas: dict, detalles: list[str]) -> dict:
    situaciones: list[str] = []
    cuestiones: list[str] = []
    if estado_entrega == "modificada":
        situaciones.append("modificada")
    elif estado_entrega == "reescrita":
        detalles.append("archivo reescrito sin cambios en las respuestas")

    errores, _ = evm.validar_evaluacion(ev, especifica, datos)
    faltas = evm.comprobar_suficiencia(ev, especifica)
    reevaluar = [f for f in faltas if _es_reevaluacion(f)]
    # una rúbrica con cuestiones o criterios nuevos invalida también la evaluación: es «reevaluar», no «no_valida»
    errores_propios = [e for e in errores if not any(e.startswith(c + ":") for c in _cuestiones_de(reevaluar))]
    if errores_propios:
        situaciones.append("no_valida")
        detalles.extend(errores_propios[:5] + ([f"… y {len(errores_propios) - 5} errores más"]
                                               if len(errores_propios) > 5 else []))
    if reevaluar:
        situaciones.append("reevaluar")
        cuestiones = _cuestiones_de(reevaluar)
        detalles.extend(reevaluar)

    ef = evm.evaluacion_efectiva(ev)
    pendientes = [q["id"] for q in ef["cuestiones"]
                  if q["revision_manual"]["requerida"] or q["estado"] == "no_verificable"
                  or any(c["estado"] == "no_verificable" for c in q["criterios"].values())]
    if pendientes:
        situaciones.append("revision")
        detalles.append("sin verificar o con revisión pendiente: " + ", ".join(pendientes))
        cuestiones = cuestiones or pendientes

    cambiadas = [k for k, v in huellas.items() if ev["rubrica"].get(k) != v]
    if cambiadas and not reevaluar:
        situaciones.append("recalculable")
    if cambiadas:
        detalles.append("evaluada con otra versión de: " + ", ".join(cambiadas))
    if not situaciones:
        situaciones.append("al_dia")

    situaciones.sort(key=PRIORIDAD.index)
    principal = situaciones[0]
    return _elemento(usuario, principal, [archivo], detalles, True, cuestiones, situaciones[1:])
