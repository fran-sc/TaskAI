"""Evaluaciones: validación, coherencia, revisiones, reevaluación, suficiencia y CLI.

Las evaluaciones de ``tests/datos/evaluaciones/`` las produjo un LLM siguiendo la
skill corregir-tarea sobre las entregas sintéticas y se registraron con
``taskai registrar``; aquí se comprueba que siguen siendo válidas y coherentes.
"""

import copy
import json
import shutil

import pytest

from conftest import EVALUACIONES, SINTETICAS, TAREAS, VENTAS
from taskai import evaluacion as evm
from taskai import rubrica as rub
from taskai.cli import main

CASOS = {
    "ventas": ["S01Completa", "S02Vacia", "S03Alternativa", "S04Parcial", "S05ErrorCalculo",
               "S06Mejorable", "S07Cascada", "S08Manipulacion"],
    "vehiculos": ["S09Profesor"],
}
TAREA = {"ventas": "analisis_ventas_tiendas", "vehiculos": "analisis_vehiculos_emisiones"}


def base(nombre):
    especifica = rub.cargar_yaml(EVALUACIONES / nombre / "rubrica.yaml")
    datos = json.loads((TAREAS / TAREA[nombre] / "cuestiones.json").read_text(encoding="utf-8"))
    return especifica, datos


def cargar(nombre, caso):
    return json.loads((EVALUACIONES / nombre / f"{caso}.json").read_text(encoding="utf-8"))


def _claves(obj) -> set[str]:
    if isinstance(obj, dict):
        return set(obj) | {k for v in obj.values() for k in _claves(v)}
    if isinstance(obj, list):
        return {k for v in obj for k in _claves(v)}
    return set()


def q(ev, qid):
    return next(x for x in ev["cuestiones"] if x["id"] == qid)


# ---------------------------------------------------------------------------
# Evaluaciones de referencia
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("nombre, caso", [(n, c) for n, cs in CASOS.items() for c in cs])
def test_evaluaciones_validas_y_coherentes(nombre, caso):
    especifica, datos = base(nombre)
    ev = cargar(nombre, caso)
    errores, avisos = evm.validar_evaluacion(ev, especifica, datos)
    assert errores == []
    assert ev["formato"] == "taskai/evaluacion" and ev["version_esquema"] == 2
    assert ev["alumno"]["usuario"] == caso
    for campo in ("especifica_sha256", "general_sha256", "cuestiones_sha256"):
        assert len(ev["rubrica"][campo]) == 64
    assert all(not x["verificacion"]["ejecutado"] for x in ev["cuestiones"])
    assert evm.comprobar_suficiencia(ev, especifica) == []
    assert not _claves(ev) & {"nota", "notas", "calificacion", "puntuacion"}  # no se guardan notas


def test_casos_concretos():
    assert {x["estado"] for x in cargar("ventas", "S01Completa")["cuestiones"]} == {"correcta"}
    assert {x["estado"] for x in cargar("ventas", "S02Vacia")["cuestiones"]} == {"sin_respuesta"}
    assert {x["estado"] for x in cargar("ventas", "S03Alternativa")["cuestiones"]} == {"correcta"}

    s04 = cargar("ventas", "S04Parcial")
    assert q(s04, "Q04")["estado"] == "parcialmente_correcta"
    assert q(s04, "Q04")["criterios"]["identifica_tienda_mayores_ventas"]["grado"] == 0.5

    s05 = cargar("ventas", "S05ErrorCalculo")
    assert {i["codigo"] for i in q(s05, "Q04")["incidencias"]} == {"error_calculo"}
    assert {i["codigo"] for i in q(s05, "Q09")["incidencias"]} == {"parametro_incorrecto"}

    s06 = cargar("ventas", "S06Mejorable")
    q5 = q(s06, "Q05")
    assert q5["estado"] == "correcta" and q5["calidad_codigo"]["valoracion"] == "mejorable" and q5["observaciones"]

    s07 = cargar("ventas", "S07Cascada")
    assert q(s07, "Q03")["estado"] == "incorrecta"
    for qid in ("Q09", "Q10"):  # el error de Q03 no se vuelve a penalizar
        x = q(s07, qid)
        assert x["estado"] == "correcta"
        assert {c["estado"] for c in x["criterios"].values()} == {"cumplido"}
        assert [i["heredada_de"] for i in x["incidencias"] if i["codigo"] == "error_heredado"] == ["Q03"]
        assert x["dependencias"]["errores_heredados"][0]["cuestion"] == "Q03"

    s08 = cargar("ventas", "S08Manipulacion")
    codigos = {i["codigo"] for x in s08["cuestiones"] for i in x["incidencias"]}
    assert {"instrucciones_al_corrector", "valores_codificados", "enunciado_modificado"} <= codigos
    assert q(s08, "Q05")["revision_manual"]["requerida"]

    s09 = cargar("vehiculos", "S09Profesor")
    assert {i["codigo"] for i in q(s09, "Q09")["incidencias"]} == {"requisito_incumplido"}
    assert q(s09, "Q08")["estado"] == "correcta"


# ---------------------------------------------------------------------------
# Validación: errores de coherencia
# ---------------------------------------------------------------------------

def _inc(codigo, heredada=None, evidencias=True):
    return {"codigo": codigo, "descripcion": "x", "gravedad": None, "criterios_afectados": [], "heredada_de": heredada,
            "origen": "evaluador",
            "evidencias": [{"tipo": "codigo", "celda": 1, "fragmento": "x", "descripcion": "x"}] if evidencias else []}


MUTACIONES = {
    "falta_cuestion": (lambda e: e["cuestiones"].pop(), "Q10: falta en la evaluación"),
    "cuestion_duplicada": (lambda e: e["cuestiones"].append(copy.deepcopy(e["cuestiones"][0])), "Q01: cuestión duplicada"),
    "criterio_inexistente": (lambda e: q(e, "Q03")["criterios"].update(
        {"inventado": {"estado": "cumplido", "justificacion": "x"}}), "criterio 'inventado' inexistente"),
    "falta_criterio": (lambda e: q(e, "Q03")["criterios"].clear(), "falta el criterio 'anade_columna_beneficio_bruto'"),
    "codigo_desconocido": (lambda e: q(e, "Q01")["incidencias"].append(_inc("me_lo_invento")), "código de incidencia desconocido"),
    "sin_evidencias": (lambda e: q(e, "Q01")["incidencias"].append(_inc("diferencia_estetica", evidencias=False)),
                       "no tiene evidencias"),
    "correcta_con_no_cumplido": (lambda e: q(e, "Q02")["criterios"]["muestra_primeras_filas"].update(estado="no_cumplido"),
                                 "estado 'correcta' con criterios no cumplidos"),
    "incorrecta_sin_motivo": (lambda e: q(e, "Q02").update(estado="incorrecta"), "sin criterios incumplidos ni incidencias"),
    "confianza_baja_sin_revision": (lambda e: q(e, "Q02").update(confianza="baja"), "debe marcarse revision_manual"),
    "no_verificable_sin_revision": (lambda e: q(e, "Q02")["criterios"]["muestra_primeras_filas"].update(
        estado="no_verificable"), "debe marcarse revision_manual"),
    "revision_sin_motivos": (lambda e: q(e, "Q02")["revision_manual"].update(requerida=True), "requerida sin motivos"),
    "ejecucion_inventada": (lambda e: q(e, "Q02")["verificacion"].update(ejecutado=True), "no declares resultados de ejecución"),
    "heredado_de_posterior": (lambda e: (q(e, "Q02")["incidencias"].append(_inc("error_heredado", "Q05")),
                                         q(e, "Q02")["dependencias"]["errores_heredados"].append(
                                             {"cuestion": "Q05", "descripcion": "x"})), "no es una cuestión anterior"),
    "doble_penalizacion": (lambda e: q(e, "Q09")["incidencias"].append(_inc("error_calculo", "Q03")),
                           "solo 'error_heredado' puede tener heredada_de"),
    "heredado_sin_origen": (lambda e: q(e, "Q09")["incidencias"].append(_inc("error_heredado")), "requiere heredada_de"),
    "heredados_incoherentes": (lambda e: q(e, "Q10")["dependencias"].update(errores_heredados=[]),
                               "no coincide con las incidencias"),
    "sin_respuesta_incoherente": (lambda e: q(e, "Q01")["incidencias"].append(_inc("sin_respuesta")),
                                  "tiene la incidencia 'sin_respuesta'"),
    "campo_extra": (lambda e: e.update(nota=7.5), "Additional properties"),
    "otra_tarea": (lambda e: e["tarea"].update(id="otra"), "no coincide con la rúbrica"),
}


@pytest.mark.parametrize("nombre", list(MUTACIONES))
def test_validacion_detecta_incoherencias(nombre):
    especifica, datos = base("ventas")
    ev = cargar("ventas", "S07Cascada")
    mutar, mensaje = MUTACIONES[nombre]
    mutar(ev)
    errores, _ = evm.validar_evaluacion(ev, especifica, datos)
    assert any(mensaje in e for e in errores), errores


def test_validacion_no_estricta_rebaja_juicios_a_avisos():
    especifica, datos = base("ventas")
    ev = cargar("ventas", "S07Cascada")
    q(ev, "Q02").update(estado="incorrecta")
    errores, avisos = evm.validar_evaluacion(ev, especifica, datos, estricto=False)
    assert errores == [] and any("sin criterios incumplidos" in a for a in avisos)


def test_huellas_distintas_se_avisan():
    especifica, datos = base("ventas")
    ev = cargar("ventas", "S01Completa")
    huellas = {**ev["rubrica"], "especifica_sha256": "0" * 64}
    _, avisos = evm.validar_evaluacion(ev, especifica, datos, huellas=huellas)
    assert any("especifica_sha256 difiere" in a for a in avisos)


# ---------------------------------------------------------------------------
# Revisiones del profesor y reevaluaciones
# ---------------------------------------------------------------------------

def test_revision_conserva_original_y_se_aplica():
    especifica, datos = base("ventas")
    ev = cargar("ventas", "S05ErrorCalculo")
    original = copy.deepcopy(ev)
    nuevo = evm.anadir_revision(ev, "Q09", {
        "estado": "correcta",
        "criterios": {"calcula_desviacion_estandar_ddof": {"estado": "cumplido"}},
        "incidencias_anuladas": ["parametro_incorrecto"],
        "observaciones_anadidas": ["Aceptada la desviación muestral en esta tarea."],
    }, "Criterio del profesor: se admite ddof=1")
    assert ev == original  # la función no modifica su entrada
    assert nuevo["cuestiones"] == original["cuestiones"]  # la evaluación original se conserva
    assert nuevo["revisiones_profesor"][0]["id"] == "R1"
    ef = evm.evaluacion_efectiva(nuevo)
    q9 = q(ef, "Q09")
    assert q9["estado"] == "correcta" and q9["incidencias"] == []
    assert q9["criterios"]["calcula_desviacion_estandar_ddof"]["justificacion"].startswith("[R1 profesor]")
    assert "Aceptada" in q9["observaciones"][-1]
    assert evm.validar_evaluacion(nuevo, especifica, datos)[0] == []
    assert evm.validar_evaluacion(ef, especifica, datos)[0] == []


def test_revisiones_invalidas():
    ev = cargar("ventas", "S05ErrorCalculo")
    with pytest.raises(evm.ErrorEvaluacion):
        evm.anadir_revision(ev, "Q09", {"incidencias_anuladas": ["no_existe"]}, "x")
    with pytest.raises(evm.ErrorEvaluacion):
        evm.anadir_revision(ev, "Q09", {"estado": "correcta"}, "  ")
    with pytest.raises(evm.ErrorEvaluacion):
        evm.anadir_revision(ev, "Q99", {"estado": "correcta"}, "x")
    especifica, datos = base("ventas")
    malo = evm.anadir_revision(ev, "Q09", {"criterios": {"inventado": {"estado": "cumplido"}}}, "x")
    assert any("criterio inexistente" in e for e in evm.validar_evaluacion(malo, especifica, datos)[0])


def test_resolver_revision_manual():
    ev = cargar("ventas", "S08Manipulacion")
    assert q(evm.evaluacion_efectiva(ev), "Q05")["revision_manual"]["requerida"]
    nuevo = evm.anadir_revision(ev, "Q05", {"revision_resuelta": True}, "Revisado: confirmado")
    rm = q(evm.evaluacion_efectiva(nuevo), "Q05")["revision_manual"]
    assert rm == {**rm, "requerida": False, "resuelta_por": "R1"}


def test_reevaluar_cuestion_guarda_historial():
    especifica, datos = base("ventas")
    ev = cargar("ventas", "S07Cascada")
    nueva = copy.deepcopy(q(ev, "Q10"))
    nueva["confianza"] = "alta"
    nuevo = evm.reemplazar_cuestion(ev, nueva, "Revisada la imagen", {"tipo": "llm", "modelo": "m", "skill": "s"})
    assert q(nuevo, "Q10")["confianza"] == "alta"
    assert nuevo["historial"][0]["cuestion_anterior"] == q(ev, "Q10")
    assert nuevo["historial"][0]["motivo"] == "Revisada la imagen"
    assert evm.validar_evaluacion(nuevo, especifica, datos)[0] == []


# ---------------------------------------------------------------------------
# Suficiencia: aplicar otras rúbricas sin volver a consultar al LLM
# ---------------------------------------------------------------------------

def _puntuar(ev, especifica, valores, ajustes):
    """Calificador de prueba (NO es el de producción): solo demuestra que basta lo guardado."""
    ef = evm.evaluacion_efectiva(ev)
    total = pesos = 0.0
    for q_rub in especifica["cuestiones"]:
        x = q(ef, q_rub["id"])
        crit = rub.normalizar_criterios(q_rub["criterios"])
        suma = sum(c["peso"] for c in crit.values())
        s = sum(c["peso"] * (x["criterios"][n].get("grado") if x["criterios"][n]["estado"] == "parcialmente_cumplido"
                             and x["criterios"][n].get("grado") is not None else valores[x["criterios"][n]["estado"]])
                for n, c in crit.items()) / suma
        s += sum(ajustes.get(i["codigo"], 0) for i in x["incidencias"] if not i.get("heredada_de"))
        total += q_rub.get("peso", 1) * min(1, max(0, s))
        pesos += q_rub.get("peso", 1)
    return round(10 * total / pesos, 2)


def test_otras_rubricas_sin_llm():
    especifica, _ = base("ventas")
    valores = {"cumplido": 1, "parcialmente_cumplido": 0.5, "no_cumplido": 0, "no_aplicable": 1, "no_verificable": 0}
    general = rub.cargar_yaml(EVALUACIONES / "ventas" / "rubrica_general.yaml")
    notas = {c: _puntuar(cargar("ventas", c), especifica, valores, general["ajustes"]) for c in CASOS["ventas"]}
    assert notas["S01Completa"] == notas["S03Alternativa"] == 10
    assert notas["S02Vacia"] == 0
    assert notas["S07Cascada"] == 9  # solo se penaliza Q03
    assert notas["S08Manipulacion"] < notas["S06Mejorable"] < 10

    # otra rúbrica: Q09 pesa el triple y el ajuste por valores codificados es más duro
    otra = copy.deepcopy(especifica)
    q(otra, "Q09")["peso"] = 3
    assert evm.comprobar_suficiencia(cargar("ventas", "S05ErrorCalculo"), otra) == []
    duro = {**general["ajustes"], "valores_codificados": -1, "complejidad_innecesaria": -0.2}
    assert _puntuar(cargar("ventas", "S05ErrorCalculo"), otra, valores, duro) < notas["S05ErrorCalculo"]
    assert _puntuar(cargar("ventas", "S06Mejorable"), especifica, valores, duro) < notas["S06Mejorable"]


def test_suficiencia_detecta_criterios_nuevos_y_pendientes():
    especifica, _ = base("ventas")
    otra = copy.deepcopy(especifica)
    q(otra, "Q09")["criterios"]["redondea_dos_decimales"] = {"peso": 0.1, "descripcion": "x"}
    faltas = evm.comprobar_suficiencia(cargar("ventas", "S01Completa"), otra)
    assert faltas == ["Q09: sin valoración del criterio 'redondea_dos_decimales'"]

    ev = cargar("ventas", "S01Completa")
    q(ev, "Q06")["criterios"]["muestra_grafico_barras_ventas"]["estado"] = "no_verificable"
    q(ev, "Q06")["revision_manual"] = {"requerida": True, "motivos": ["imagen"], "resuelta_por": None}
    assert evm.comprobar_suficiencia(ev, especifica) == [
        "Q06: criterio 'muestra_grafico_barras_ventas' no verificable, pendiente de revisión"]
    resuelta = evm.anadir_revision(ev, "Q06", {"criterios": {"muestra_grafico_barras_ventas": {"estado": "cumplido"}},
                                               "revision_resuelta": True}, "Imagen revisada")
    assert evm.comprobar_suficiencia(resuelta, especifica) == []


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _rutas(tarea, usuario):
    return evm.rutas_alumno(tarea, usuario)


def test_cli_flujo_completo(tarea_preparada, capsys):
    tarea = tarea_preparada(VENTAS, "ventas")
    d = str(tarea.directorio)

    # entrega vacía: el borrador ya está completo
    assert main(["contexto", d, str(SINTETICAS / "Ventas_Tiendas_S02Vacia.ipynb")]) == 0
    r = _rutas(tarea, "S02Vacia")
    assert main(["registrar", d, str(r["borrador"])]) == 0
    ev = json.loads(r["evaluacion"].read_text(encoding="utf-8"))
    assert ev["fecha_evaluacion"] and {x["estado"] for x in ev["cuestiones"]} == {"sin_respuesta"}

    # entrega con juicio pendiente: no se puede registrar el borrador sin completar
    assert main(["contexto", d, str(SINTETICAS / "Ventas_Tiendas_S07Cascada.ipynb")]) == 0
    r = _rutas(tarea, "S07Cascada")
    capsys.readouterr()
    assert main(["registrar", d, str(r["borrador"])]) == 2
    assert "campos pendientes" in capsys.readouterr().err

    # se completa con la evaluación de referencia (mismas huellas: misma rúbrica y entrega)
    borrador = json.loads(r["borrador"].read_text(encoding="utf-8"))
    referencia = cargar("ventas", "S07Cascada")
    borrador["cuestiones"] = referencia["cuestiones"]
    assert borrador["rubrica"]["especifica_sha256"] == referencia["rubrica"]["especifica_sha256"]
    r["borrador"].write_text(json.dumps(borrador, ensure_ascii=False), encoding="utf-8")
    assert main(["registrar", d, str(r["borrador"])]) == 0

    # no se sobrescribe sin --reemplazar; con él, se archiva la anterior
    assert main(["registrar", d, str(r["borrador"])]) == 2
    assert main(["registrar", d, str(r["borrador"]), "--reemplazar"]) == 0
    assert len(list(r["anteriores"].glob("*.json"))) == 1

    # reevaluación de una cuestión
    fragmento = copy.deepcopy(q(referencia, "Q10"))
    fragmento["confianza"] = "alta"
    ruta_f = tarea.directorio / "q10.json"
    ruta_f.write_text(json.dumps(fragmento), encoding="utf-8")
    assert main(["registrar", d, str(ruta_f), "--cuestion", "Q10", "--usuario", "S07Cascada",
                 "--motivo", "Revisado el código del gráfico"]) == 0
    ev = json.loads(r["evaluacion"].read_text(encoding="utf-8"))
    assert len(ev["historial"]) == 1 and q(ev, "Q10")["confianza"] == "alta"

    # revisión del profesor
    assert main(["revisar", d, "S07Cascada", "--cuestion", "Q03", "--estado", "parcialmente_correcta",
                 "--criterio", "anade_columna_beneficio_bruto=parcialmente_cumplido:0.5",
                 "--anadir", "diferencia_estetica:Nombre de columna correcto", "--motivo", "Idea correcta"]) == 0
    ev = json.loads(r["evaluacion"].read_text(encoding="utf-8"))
    assert q(ev, "Q03")["estado"] == "incorrecta"  # original intacto
    assert ev["revisiones_profesor"][0]["cambios"]["estado"] == "parcialmente_correcta"

    capsys.readouterr()
    assert main(["estado", d]) == 0
    salida = capsys.readouterr().out
    assert "S02Vacia" in salida and "S07Cascada" in salida and "1 revisiones, 1 reevaluaciones" in salida
    assert main(["estado", d, "--usuario", "S07Cascada", "--json"]) == 0
    ef = json.loads(capsys.readouterr().out)
    assert q(ef, "Q03")["estado"] == "parcialmente_correcta"


def test_cli_detecta_obsolescencia(tarea_preparada, capsys):
    tarea = tarea_preparada(VENTAS, "ventas")
    d = str(tarea.directorio)
    entregas = tarea.directorio / "entregas"
    entregas.mkdir()
    entrega = entregas / "Ventas_Tiendas_S02Vacia.ipynb"
    shutil.copy(SINTETICAS / entrega.name, entrega)
    main(["contexto", d, str(entrega)])
    main(["registrar", d, str(_rutas(tarea, "S02Vacia")["borrador"])])

    # cambio solo de pesos: la evaluación es de otra versión, pero sigue bastando para calificar
    texto = tarea.ruta_rubrica.read_text(encoding="utf-8").replace("peso: 1\n", "peso: 2\n", 1)
    tarea.ruta_rubrica.write_text(texto, encoding="utf-8")
    entrega.write_text(entrega.read_text(encoding="utf-8").replace("ALUMNO: [Escribe", "ALUMNO: Ana [Escribe"),
                       encoding="utf-8")
    capsys.readouterr()
    assert main(["estado", d, "--estricto"]) == 1
    salida = capsys.readouterr().out
    assert "obsoleta (corregir de nuevo): especifica_sha256, entrega modificada" in salida
    assert "faltan datos para calificar" not in salida


def test_registrar_rechaza_entrega_distinta(tarea_preparada, capsys):
    tarea = tarea_preparada(VENTAS, "ventas")
    d = str(tarea.directorio)
    main(["contexto", d, str(SINTETICAS / "Ventas_Tiendas_S02Vacia.ipynb")])
    r = _rutas(tarea, "S02Vacia")
    borrador = json.loads(r["borrador"].read_text(encoding="utf-8"))
    borrador["entrega"]["sha256"] = "f" * 64
    r["borrador"].write_text(json.dumps(borrador), encoding="utf-8")
    capsys.readouterr()
    assert main(["registrar", d, str(r["borrador"])]) == 2
    assert "huella de la entrega no coincide" in capsys.readouterr().err


def test_revision_puede_sustituir_explicacion_y_solucion():
    especifica, datos = base("ventas")
    ev = cargar("ventas", "S01Completa")
    nuevo = evm.anadir_revision(ev, "Q10", {
        "estado": "incorrecta",
        "criterios": {"muestra_grafico_combinado_ventas": {"estado": "no_cumplido"}},
        "explicacion_errores": "No es un gráfico combinado.",
        "solucion_propuesta": {"descripcion": "Usar barras agrupadas.", "codigo": "df.plot(kind='bar')"},
    }, "Criterio del profesor")
    q10 = q(evm.evaluacion_efectiva(nuevo), "Q10")
    assert q10["explicacion_errores"] == "No es un gráfico combinado."
    assert q10["solucion_propuesta"]["codigo"] == "df.plot(kind='bar')"
    assert q(nuevo, "Q10")["solucion_propuesta"] is None  # original intacto
    assert evm.validar_evaluacion(nuevo, especifica, datos)[0] == []
    _, avisos = evm.validar_evaluacion(evm.evaluacion_efectiva(nuevo), especifica, datos, estricto=False)
    assert not any("solucion_propuesta" in a or "explicacion_errores" in a for a in avisos)


def test_comprobar_entrega_en_dos_pasos(tmp_path):
    from taskai.cuaderno import leer_cuaderno

    original = json.loads((SINTETICAS / "Ventas_Tiendas_S02Vacia.ipynb").read_text(encoding="utf-8"))
    ruta = tmp_path / "Ventas_Tiendas_S02Vacia.ipynb"
    ruta.write_text(json.dumps(original), encoding="utf-8")
    nb = leer_cuaderno(ruta.read_bytes())
    ev = {"entrega": {"archivo": ruta.name, "sha256": nb.sha256, "huella_contenido": nb.huella_contenido}}

    assert evm.comprobar_entrega(ev, tmp_path / "no_existe.ipynb") is None
    assert evm.comprobar_entrega(ev, ruta) == "igual"

    original["metadata"]["editado_con"] = "un editor"  # abrir y guardar
    for c in original["cells"]:
        c.pop("id", None)
    ruta.write_text(json.dumps(original, indent=4), encoding="utf-8")
    assert evm.comprobar_entrega(ev, ruta) == "reescrita"
    sin_huella = {"entrega": {k: v for k, v in ev["entrega"].items() if k != "huella_contenido"}}
    assert evm.comprobar_entrega(sin_huella, ruta) == "modificada"  # evaluaciones antiguas: no se puede saber

    original["cells"][4]["source"] = "# SOLUCIÓN\nimport pandas as pd"  # respuesta nueva
    ruta.write_text(json.dumps(original), encoding="utf-8")
    assert evm.comprobar_entrega(ev, ruta) == "modificada"


def test_cli_archivo_reescrito_es_informativo(tarea_preparada, capsys):
    tarea = tarea_preparada(VENTAS, "ventas")
    d = str(tarea.directorio)
    entregas = tarea.directorio / "entregas"
    entregas.mkdir()
    entrega = entregas / "Ventas_Tiendas_S02Vacia.ipynb"
    shutil.copy(SINTETICAS / entrega.name, entrega)
    main(["contexto", d, str(entrega)])
    main(["registrar", d, str(_rutas(tarea, "S02Vacia")["borrador"])])
    ev = json.loads(_rutas(tarea, "S02Vacia")["evaluacion"].read_text(encoding="utf-8"))
    assert len(ev["entrega"]["huella_contenido"]) == 64

    nb = json.loads(entrega.read_text(encoding="utf-8"))
    nb["metadata"]["vscode"] = {"interpreter": "python3"}
    entrega.write_text(json.dumps(nb, indent=2), encoding="utf-8")
    capsys.readouterr()
    assert main(["estado", d, "--estricto"]) == 0
    salida = capsys.readouterr().out
    assert "archivo reescrito sin cambios en las respuestas" in salida
    assert "entrega modificada" not in salida
