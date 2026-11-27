"""Cálculo de notas a partir de las evaluaciones (fase 3).

Determinista y sin LLM: la evaluación guarda observaciones (estados de
criterios e incidencias del catálogo) y aquí se convierten en notas con la
rúbrica **vigente** (`docs/arquitectura.md` §3.8 y `docs/plan_fase3.md` §3):

```
v_c = 1 (cumplido) · grado o niveles.parcialmente_correcta (parcial) · 0 (no_cumplido)
      no_aplicable se excluye
s_q = Σ w_c·v_c / Σ w_c  +  Σ ajustes[código]   (una vez por código distinto, nunca heredado)
s_q = clamp(s_q, 0, 1)                         (si limitar_nota_por_cuestion)
N   = min + (max − min) · Σ P_q·s_q / Σ P_q     (ROUND_HALF_UP a `decimales`)
```

Situaciones: ``definitiva``; ``provisional`` (nota calculada, pero hay motivos
externos: entrega modificada, criterios nuevos en la rúbrica, evaluación no
válida…); ``pendiente`` (algo está sin verificar: criterio o cuestión
``no_verificable`` o revisión manual sin resolver ⇒ **no se puntúa**: nota ``None``).
Una cuestión sin ningún criterio calificable queda fuera de ``Σ P_q`` (con aviso).
Las notas nunca se guardan en ``evaluaciones/``.
"""

from __future__ import annotations

import csv
import json
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from . import evaluacion as evm
from . import rubrica as rub
from .tarea import Tarea

FORMATO = "taskai/calificaciones@1"
CODIGO_HEREDADO = "error_heredado"
NIVEL_SIN_RESPUESTA = "sin_responder"
VALOR_PARCIAL_POR_DEFECTO = 0.5
_EPS = 1e-9


def redondear(valor: float, decimales: int) -> float:
    """Redondeo «escolar» (mitades hacia arriba), insensible al ruido de coma flotante."""
    d = Decimal(f"{valor:.9f}").quantize(Decimal(1).scaleb(-decimales), rounding=ROUND_HALF_UP)
    return float(d)


def nivel_de(valor: float | None, estado: str | None, niveles: dict) -> str | None:
    """Nivel de mayor valor que no supera ``valor``; ``sin_responder`` solo si no hay respuesta."""
    if estado == "sin_respuesta" and NIVEL_SIN_RESPUESTA in niveles:
        return NIVEL_SIN_RESPUESTA
    if valor is None:
        return None
    candidatos = [(v, n) for n, v in niveles.items() if n != NIVEL_SIN_RESPUESTA and v <= valor + _EPS]
    if not candidatos:
        return None
    mejor = max(v for v, _ in candidatos)
    return next(n for v, n in candidatos if v == mejor)  # en empate, el primero declarado


def _anadir(lista: list[str], texto: str) -> None:
    if texto not in lista:
        lista.append(texto)


def calificar_cuestion(q: dict | None, q_rub: dict, general: dict, motivos: list[str], avisos: list[str],
                       pendientes: list[str] | None = None) -> dict:
    """Valor ``s_q`` (0–1) de una cuestión de la evaluación efectiva.

    Rellena ``motivos`` (provisionalidad), ``avisos`` y ``pendientes`` (sin verificar:
    la cuestión no se puntúa y su ``valor`` queda en ``None``).
    """
    pendientes = [] if pendientes is None else pendientes
    qid = q_rub["id"]
    niveles = general.get("niveles") or {}
    ajustes_conf = general.get("ajustes") or {}
    limitar = (general.get("criterios") or {}).get("limitar_nota_por_cuestion", True)
    parcial = niveles.get("parcialmente_correcta", VALOR_PARCIAL_POR_DEFECTO)
    peso = q_rub.get("peso")
    if peso is None:
        peso = (general.get("calificacion") or {}).get("peso_por_defecto", 1)
    res = {"id": qid, "titulo": q_rub.get("titulo"), "peso": float(peso), "estado": None, "base": None,
           "ajustes": [], "valor": None, "nivel": None, "excluidos": []}
    if q is None:
        _anadir(motivos, f"{qid}: no evaluada")
        res["valor"] = 0.0
        return res
    res["estado"] = q.get("estado")
    sin_verificar = False
    if q.get("estado") == "no_verificable":
        _anadir(pendientes, f"{qid}: cuestión no verificable")
        sin_verificar = True

    suma_w = suma_v = 0.0
    for nombre, c in rub.normalizar_criterios(q_rub.get("criterios")).items():
        w = c.get("peso")
        w = 1.0 if w is None else float(w)
        valoracion = q["criterios"].get(nombre)
        estado = (valoracion or {}).get("estado")
        if estado is None:
            _anadir(motivos, f"{qid}: sin valoración del criterio '{nombre}'")
            res["excluidos"].append(nombre)
            continue
        if estado == "no_aplicable":
            continue
        if estado == "no_verificable":
            res["excluidos"].append(nombre)
            _anadir(pendientes, f"{qid}: criterio '{nombre}' no verificable, pendiente de revisión")
            sin_verificar = True
            continue
        if estado == "cumplido":
            v = 1.0
        elif estado == "parcialmente_cumplido":
            grado = valoracion.get("grado")
            v = parcial if grado is None else float(grado)
        else:
            v = 0.0
        suma_w += w
        suma_v += w * v

    if sin_verificar:
        return res
    if suma_w <= _EPS:
        _anadir(avisos, f"{qid}: ningún criterio calificable; la cuestión no cuenta en la nota")
        res["peso"] = 0.0
        return res

    base = suma_v / suma_w
    codigos = []
    for i in q["incidencias"]:
        if i["codigo"] == CODIGO_HEREDADO or i.get("heredada_de"):
            continue
        if i["codigo"] in ajustes_conf and i["codigo"] not in codigos:
            codigos.append(i["codigo"])
    res["ajustes"] = [{"codigo": c, "valor": float(ajustes_conf[c])} for c in codigos]
    valor = base + sum(a["valor"] for a in res["ajustes"])
    if limitar:
        valor = min(1.0, max(0.0, valor))
    res["base"] = base
    res["valor"] = valor
    res["nivel"] = nivel_de(valor, res["estado"], niveles)
    return res


def calcular(ev: dict, especifica: dict, general: dict, *, motivos: list[str] | None = None) -> dict:
    """Nota de una evaluación (se aplican antes las revisiones del profesor).

    ``motivos`` permite añadir causas externas de provisionalidad (evaluación no
    válida, entrega modificada…). Si algo está sin verificar, la situación es
    ``pendiente`` y no hay nota; si no, ``provisional`` cuando hay algún motivo.
    """
    ef = evm.evaluacion_efectiva(ev)
    cal = general.get("calificacion") or {}
    minimo, maximo = float(cal.get("minimo", 0)), float(cal.get("maximo", 10))
    decimales = int(cal.get("decimales", 2))
    motivos = list(motivos or [])
    avisos: list[str] = []
    pendientes: list[str] = []
    por_id = {q["id"]: q for q in ef["cuestiones"]}

    cuestiones = [calificar_cuestion(por_id.get(q_rub["id"]), q_rub, general, motivos, avisos, pendientes)
                  for q_rub in especifica["cuestiones"]]
    for q in ef["cuestiones"]:
        if q["revision_manual"]["requerida"]:
            _anadir(pendientes, f"{q['id']}: revisión manual pendiente")
    motivos = [m for m in motivos if m not in pendientes]  # comprobar_suficiencia repite los no verificables

    suma_p = sum(c["peso"] for c in cuestiones)
    nota = None
    if pendientes:
        for c in cuestiones:
            c["maximo"] = c["puntos"] = None
    elif suma_p > _EPS:
        escala = maximo - minimo
        for c in cuestiones:
            c["maximo"] = redondear(escala * c["peso"] / suma_p, 4)
            c["puntos"] = redondear(escala * c["peso"] / suma_p * (c["valor"] or 0.0), 4)
        nota = redondear(minimo + escala * sum(c["peso"] * (c["valor"] or 0.0) for c in cuestiones) / suma_p,
                         decimales)
    else:
        _anadir(motivos, "ninguna cuestión calificable")
        for c in cuestiones:
            c["maximo"] = c["puntos"] = 0.0

    return {
        "usuario": ef["alumno"]["usuario"],
        "nombre": ef["alumno"].get("nombre"),
        "nota": nota,
        "minimo": minimo,
        "maximo": maximo,
        "situacion": "pendiente" if pendientes else "provisional" if motivos else "definitiva",
        "motivos": pendientes + motivos,
        "avisos": avisos,
        "cuestiones": cuestiones,
    }


def motivos_externos(ev: dict, especifica: dict, datos: dict, estado_entrega: str | None) -> list[str]:
    """Causas de provisionalidad que no dependen del cálculo: validez, suficiencia y entrega."""
    motivos: list[str] = []
    errores, _ = evm.validar_evaluacion(ev, especifica, datos)
    if errores:
        _anadir(motivos, f"evaluación no válida ({len(errores)} errores)")
    for f in evm.comprobar_suficiencia(ev, especifica):
        _anadir(motivos, f)
    if estado_entrega == "modificada":
        _anadir(motivos, "entrega modificada después de evaluarla")
    return motivos


def calificar_tarea(tarea: Tarea) -> list[dict]:
    """Califica todas las evaluaciones registradas de la tarea, ordenadas por usuario."""
    datos = json.loads(tarea.ruta_cuestiones.read_text(encoding="utf-8"))
    especifica = rub.cargar_yaml(tarea.ruta_rubrica)
    general = rub.cargar_yaml(tarea.ruta_rubrica_general)
    resultado = [calificar_evaluacion(tarea, ev, especifica, general, datos) for ev in cargar_evaluaciones(tarea)]
    return sorted(resultado, key=lambda r: r["usuario"])


def cargar_evaluaciones(tarea: Tarea) -> list[dict]:
    """Evaluaciones registradas de la tarea, en orden de archivo."""
    return [json.loads(Path(ruta).read_text(encoding="utf-8"))
            for ruta in sorted((tarea.directorio / "evaluaciones").glob("*.json"))]


def calificar_evaluacion(tarea: Tarea, ev: dict, especifica: dict, general: dict, datos: dict) -> dict:
    """Nota de una evaluación registrada, con los motivos externos (validez, suficiencia, entrega)."""
    estado = evm.comprobar_entrega(ev, evm.ruta_entrega(tarea, ev["entrega"]["archivo"], ev["alumno"]["usuario"]))
    r = calcular(ev, especifica, general, motivos=motivos_externos(ev, especifica, datos, estado))
    if estado is None:
        r["avisos"].append("la entrega ya no está en el directorio de entregas")
    return r


# ---------------------------------------------------------------------------
# Salidas: calificaciones.json y calificaciones.csv
# ---------------------------------------------------------------------------

def documento(tarea: Tarea, calificaciones: list[dict]) -> dict:
    """Contenido de ``calificaciones.json``: detalle completo y huellas de la rúbrica usada."""
    general = rub.cargar_yaml(tarea.ruta_rubrica_general)
    return {
        "formato": FORMATO,
        "tarea": tarea.id,
        "fecha": evm.ahora(),
        "rubrica": evm.huellas_tarea(tarea),
        "decimales": int((general.get("calificacion") or {}).get("decimales", 2)),
        "calificaciones": calificaciones,
    }


_INICIO_FORMULA = ("=", "+", "-", "@", "\t", "\r")


def _celda_texto(texto: str | None) -> str:
    """Texto seguro para una hoja de cálculo: el nombre lo escribe el alumno y no debe
    poder colar una fórmula (``=HIPERVINCULO(...)``)."""
    texto = (texto or "").replace("\n", " ").replace("\r", " ")
    return "'" + texto if texto.startswith(_INICIO_FORMULA) else texto


def numero(valor: float | None, decimales: int) -> str:
    """Número con coma decimal (hoja de cálculo en español); vacío si no hay valor."""
    if valor is None:
        return ""
    return f"{redondear(valor, decimales):.{decimales}f}".replace(".", ",")


def escribir_csv(doc: dict, ruta: Path) -> None:
    """``calificaciones.csv`` para LibreOffice/Excel en español: ``;``, coma decimal, UTF-8 con BOM.

    Columnas: usuario, nombre, puntos aportados por cada cuestión (ya con ajustes),
    nota, situación y motivos. Las entregas pendientes no tienen puntos ni nota.
    """
    dec = doc["decimales"]
    califs = doc["calificaciones"]
    ids = [c["id"] for c in califs[0]["cuestiones"]] if califs else []
    with open(ruta, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";", quoting=csv.QUOTE_MINIMAL, lineterminator="\r\n")
        w.writerow(["usuario", "nombre", *ids, "nota", "situacion", "motivos"])
        for r in califs:
            por_id = {c["id"]: c for c in r["cuestiones"]}
            w.writerow([_celda_texto(r["usuario"]), _celda_texto(r["nombre"]),
                        *(numero(por_id[i]["puntos"], dec) if i in por_id else "" for i in ids),
                        numero(r["nota"], dec), r["situacion"], _celda_texto(" | ".join(r["motivos"]))])
