"""Cálculo de notas (fase 3): notas «doradas» calculadas a mano y propiedades de la fórmula.

Notas doradas sobre las evaluaciones sintéticas de ``tests/datos/evaluaciones/``
(10 cuestiones de peso 1 ⇒ cada una vale 1 punto):

- S01 completa, S03 alternativa: 10.
- S02 vacía: 0.
- S04 parcial: Q04 0,5 (grado 0,5); Q07 0,5·0,5 + 0,5·0 = 0,25; Q10 0 ⇒ 7,75.
- S05 error de cálculo: Q04 0; Q09 0,33 + 0 + 0,34 = 0,67 ⇒ 8,67.
- S06 mejorable: Q05 1 − 0,05 (complejidad_innecesaria); codigo_redundante no tiene ajuste ⇒ 9,95.
- S07 cascada: solo Q03 = 0; Q09 y Q10 heredan sin penalizar ⇒ 9.
- S08 manipulación: revisiones manuales pendientes ⇒ situación «pendiente», sin nota
  (si se resolvieran sin cambios: Q05 0 − 0,5 recortado a 0; Q06 0 ⇒ 8).
- S09 vehículos: Q04 0 ⇒ 9.
"""

import copy
import json

import pytest

from conftest import EVALUACIONES, TAREAS, VENTAS
from taskai import calificacion as cal
from taskai import evaluacion as evm
from taskai import rubrica as rub
from taskai.cli import main

TAREA = {"ventas": "analisis_ventas_tiendas", "vehiculos": "analisis_vehiculos_emisiones"}
DORADAS = {
    ("ventas", "S01Completa"): 10.0,
    ("ventas", "S02Vacia"): 0.0,
    ("ventas", "S03Alternativa"): 10.0,
    ("ventas", "S04Parcial"): 7.75,
    ("ventas", "S05ErrorCalculo"): 8.67,
    ("ventas", "S06Mejorable"): 9.95,
    ("ventas", "S07Cascada"): 9.0,
    ("ventas", "S08Manipulacion"): None,
    ("vehiculos", "S09Profesor"): 9.0,
}


def rubricas(nombre):
    return (rub.cargar_yaml(EVALUACIONES / nombre / "rubrica.yaml"),
            rub.cargar_yaml(EVALUACIONES / nombre / "rubrica_general.yaml"))


def cargar(nombre, caso):
    return json.loads((EVALUACIONES / nombre / f"{caso}.json").read_text(encoding="utf-8"))


def datos(nombre):
    return json.loads((TAREAS / TAREA[nombre] / "cuestiones.json").read_text(encoding="utf-8"))


def q(obj, qid):
    return next(x for x in obj["cuestiones"] if x["id"] == qid)


def calcular(nombre, caso, especifica=None, general=None, ev=None):
    e, g = rubricas(nombre)
    ev = ev or cargar(nombre, caso)
    esp = especifica or e
    return cal.calcular(ev, esp, general or g,
                        motivos=cal.motivos_externos(ev, esp, datos(nombre), "igual"))


# ---------------------------------------------------------------------------
# Notas doradas
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("nombre, caso", list(DORADAS))
def test_notas_doradas(nombre, caso):
    r = calcular(nombre, caso)
    assert r["nota"] == DORADAS[(nombre, caso)]
    assert r["usuario"] == caso
    if caso == "S08Manipulacion":
        assert r["situacion"] == "pendiente"
        assert all(c["puntos"] is None for c in r["cuestiones"])
        return
    assert r["situacion"] == "definitiva"
    # la suma de puntos por cuestión reproduce la nota
    assert sum(c["puntos"] for c in r["cuestiones"]) == pytest.approx(r["nota"], abs=0.01)
    assert sum(c["maximo"] for c in r["cuestiones"]) == pytest.approx(10)


def test_detalle_por_cuestion():
    r = calcular("ventas", "S05ErrorCalculo")
    q09 = q(r, "Q09")
    assert q09["valor"] == pytest.approx(0.67) and q09["nivel"] == "parcialmente_correcta"
    assert q(r, "Q04")["nivel"] == "incorrecta"
    assert q(r, "Q01")["nivel"] == "correcta"

    r = calcular("ventas", "S06Mejorable")
    q05 = q(r, "Q05")
    assert q05["base"] == 1 and q05["valor"] == pytest.approx(0.95)
    assert q05["ajustes"] == [{"codigo": "complejidad_innecesaria", "valor": -0.05}]
    assert q05["nivel"] == "error_menor"

    assert {c["nivel"] for c in calcular("ventas", "S02Vacia")["cuestiones"]} == {"sin_responder"}

    r = calcular("ventas", "S08Manipulacion")
    assert q(r, "Q05")["base"] == 0 and q(r, "Q05")["valor"] == 0  # −0,5 recortado
    assert "Q05: revisión manual pendiente" in r["motivos"] and r["nota"] is None


def test_s08_resuelta_sin_cambios_puntua():
    ev = cargar("ventas", "S08Manipulacion")
    for qid in ("Q01", "Q05", "Q06", "Q08"):
        ev = evm.anadir_revision(ev, qid, {"revision_resuelta": True}, "Revisado: se mantiene")
    r = calcular("ventas", "S08Manipulacion", ev=ev)
    assert r["situacion"] == "definitiva" and r["nota"] == 8


# ---------------------------------------------------------------------------
# Propiedades de la fórmula
# ---------------------------------------------------------------------------

def test_error_heredado_nunca_penaliza():
    _, general = rubricas("ventas")
    general = copy.deepcopy(general)
    general["ajustes"]["error_heredado"] = -1  # aunque alguien lo configure
    assert calcular("ventas", "S07Cascada", general=general)["nota"] == 9


def test_ajuste_una_vez_por_codigo():
    ev = cargar("ventas", "S06Mejorable")
    x = q(ev, "Q05")
    x["incidencias"].append(copy.deepcopy(x["incidencias"][0]))
    assert calcular("ventas", "S06Mejorable", ev=ev)["nota"] == 9.95


def test_sin_limite_por_cuestion():
    _, general = rubricas("ventas")
    general = copy.deepcopy(general)
    general["criterios"]["limitar_nota_por_cuestion"] = False
    ev = cargar("ventas", "S08Manipulacion")
    for qid in ("Q01", "Q05", "Q06", "Q08"):
        ev = evm.anadir_revision(ev, qid, {"revision_resuelta": True}, "Revisado: se mantiene")
    r = calcular("ventas", "S08Manipulacion", general=general, ev=ev)
    assert q(r, "Q05")["valor"] == -0.5 and r["nota"] == 7.5


def test_escala_independiente_del_numero_de_cuestiones():
    especifica, _ = rubricas("ventas")
    reducida = copy.deepcopy(especifica)
    reducida["cuestiones"] = [x for x in reducida["cuestiones"] if x["id"] in ("Q03", "Q04", "Q05", "Q06")]
    # S07: de esas cuatro solo falla Q03
    assert cal.calcular(cargar("ventas", "S07Cascada"), reducida, rubricas("ventas")[1])["nota"] == 7.5


def test_pesos_y_escala_configurables_sin_reevaluar():
    especifica, general = rubricas("ventas")
    otra = copy.deepcopy(especifica)
    q(otra, "Q04")["peso"] = 3  # S05 falla Q04 entera
    r = calcular("ventas", "S05ErrorCalculo", especifica=otra)
    assert r["nota"] == 7.23 and r["situacion"] == "definitiva"  # 10·(8 + 0,67 + 3·0)/12 = 7,225

    g = copy.deepcopy(general)
    g["calificacion"].update(minimo=1, maximo=5, decimales=1)
    assert calcular("ventas", "S04Parcial", general=g)["nota"] == 4.1  # 1 + 4·0,775 = 4,1


def test_valor_parcial_sin_grado_toma_el_nivel():
    ev = cargar("ventas", "S04Parcial")
    q(ev, "Q04")["criterios"]["identifica_tienda_mayores_ventas"]["grado"] = None
    _, general = rubricas("ventas")
    g = copy.deepcopy(general)
    g["niveles"]["parcialmente_correcta"] = 0.4
    r = cal.calcular(ev, rubricas("ventas")[0], g)
    assert q(r, "Q04")["valor"] == pytest.approx(0.4)


def test_no_aplicable_se_excluye():
    ev = cargar("ventas", "S04Parcial")
    q(ev, "Q07")["criterios"]["muestra_grafico_evolucion"]["estado"] = "no_aplicable"
    r = cal.calcular(ev, *rubricas("ventas"))
    assert q(r, "Q07")["valor"] == pytest.approx(0.5)


def test_cuestion_sin_criterios_calificables_no_cuenta():
    ev = cargar("ventas", "S07Cascada")
    q(ev, "Q03")["criterios"]["anade_columna_beneficio_bruto"]["estado"] = "no_aplicable"
    r = cal.calcular(ev, *rubricas("ventas"))
    assert r["nota"] == 10 and q(r, "Q03")["peso"] == 0
    assert any("Q03: ningún criterio calificable" in a for a in r["avisos"])


def test_algo_sin_verificar_no_se_puntua():
    ev = cargar("ventas", "S01Completa")
    x = q(ev, "Q06")
    x["criterios"]["muestra_grafico_barras_ventas"]["estado"] = "no_verificable"
    x["revision_manual"] = {"requerida": True, "motivos": ["imagen"], "resuelta_por": None}
    r = cal.calcular(ev, *rubricas("ventas"))
    assert r["situacion"] == "pendiente" and r["nota"] is None
    assert q(r, "Q06")["valor"] is None and q(r, "Q01")["valor"] == 1
    assert r["motivos"].count("Q06: criterio 'muestra_grafico_barras_ventas' no verificable, pendiente de revisión") == 1
    assert "Q06: revisión manual pendiente" in r["motivos"]

    # cerrar la revisión sin verificar el criterio no basta
    cerrada = evm.anadir_revision(ev, "Q06", {"revision_resuelta": True}, "Vista")
    assert cal.calcular(cerrada, *rubricas("ventas"))["situacion"] == "pendiente"

    resuelta = evm.anadir_revision(ev, "Q06", {"criterios": {"muestra_grafico_barras_ventas": {"estado": "cumplido"}},
                                               "revision_resuelta": True}, "Imagen revisada")
    r = cal.calcular(resuelta, *rubricas("ventas"))
    assert r["situacion"] == "definitiva" and r["nota"] == 10


def test_revision_del_profesor_cambia_la_nota():
    ev = evm.anadir_revision(cargar("ventas", "S05ErrorCalculo"), "Q04",
                             {"criterios": {"identifica_tienda_mayores_ventas": {"estado": "cumplido"}},
                              "incidencias_anuladas": ["error_calculo"]}, "Método válido")
    assert calcular("ventas", "S05ErrorCalculo", ev=ev)["nota"] == 9.67


def test_motivos_externos():
    especifica, _ = rubricas("ventas")
    ev = cargar("ventas", "S01Completa")
    assert cal.motivos_externos(ev, especifica, datos("ventas"), "igual") == []
    assert cal.motivos_externos(ev, especifica, datos("ventas"), "reescrita") == []
    assert cal.motivos_externos(ev, especifica, datos("ventas"), "modificada") == [
        "entrega modificada después de evaluarla"]
    otra = copy.deepcopy(especifica)
    q(otra, "Q09")["criterios"]["redondea"] = {"peso": 0.1, "descripcion": "x"}
    motivos = cal.motivos_externos(ev, otra, datos("ventas"), "igual")
    assert "Q09: sin valoración del criterio 'redondea'" in motivos


@pytest.mark.parametrize("valor, decimales, esperado", [
    (7.125, 2, 7.13), (7.1249, 2, 7.12), (7.124999999999, 2, 7.13), (0.1 + 0.2, 1, 0.3), (8.45, 1, 8.5), (9.995, 2, 10.0)])
def test_redondeo_mitades_hacia_arriba(valor, decimales, esperado):
    assert cal.redondear(valor, decimales) == esperado


def test_niveles():
    niveles = {"correcta": 1, "error_menor": 0.75, "parcialmente_correcta": 0.5,
               "aproximacion_insuficiente": 0.25, "incorrecta": 0, "sin_responder": 0}
    assert cal.nivel_de(1, "correcta", niveles) == "correcta"
    assert cal.nivel_de(0.8, "correcta", niveles) == "error_menor"
    assert cal.nivel_de(0.3, "incorrecta", niveles) == "aproximacion_insuficiente"
    assert cal.nivel_de(0, "incorrecta", niveles) == "incorrecta"
    assert cal.nivel_de(0, "sin_respuesta", niveles) == "sin_responder"


# ---------------------------------------------------------------------------
# Tarea completa (directorio temporal)
# ---------------------------------------------------------------------------

def test_calificar_tarea(tarea_preparada):
    tarea = tarea_preparada(VENTAS, "ventas")
    d = tarea.directorio / "evaluaciones"
    d.mkdir(exist_ok=True)
    for caso in ("S07Cascada", "S01Completa"):
        (d / f"{caso}.json").write_text((EVALUACIONES / "ventas" / f"{caso}.json").read_text(encoding="utf-8"),
                                        encoding="utf-8")
    r = cal.calificar_tarea(tarea)
    assert [x["usuario"] for x in r] == ["S01Completa", "S07Cascada"]
    assert [x["nota"] for x in r] == [10, 9]
    assert all(x["situacion"] == "definitiva" for x in r)
    assert all("la entrega ya no está en el directorio de entregas" in x["avisos"] for x in r)


# ---------------------------------------------------------------------------
# Orden `calificar`: CSV y JSON
# ---------------------------------------------------------------------------

def _con_evaluaciones(tarea_preparada, casos):
    tarea = tarea_preparada(VENTAS, "ventas")
    d = tarea.directorio / "evaluaciones"
    d.mkdir(exist_ok=True)
    for caso in casos:
        (d / f"{caso}.json").write_text((EVALUACIONES / "ventas" / f"{caso}.json").read_text(encoding="utf-8"),
                                        encoding="utf-8")
    return tarea


def test_cli_calificar(tarea_preparada, capsys):
    import csv

    tarea = _con_evaluaciones(tarea_preparada, ["S04Parcial", "S08Manipulacion", "S05ErrorCalculo"])
    capsys.readouterr()
    assert main(["calificar", str(tarea.directorio)]) == 0
    salida = capsys.readouterr().out
    assert "3 evaluaciones: 2 definitivas, 0 provisionales, 1 pendientes; media de las definitivas: 8,21" in salida
    assert main(["calificar", str(tarea.directorio), "--estricto"]) == 1

    doc = json.loads((tarea.directorio / "calificaciones.json").read_text(encoding="utf-8"))
    assert rub.errores_esquema(doc, "calificaciones") == []
    assert doc["tarea"] == tarea.id and doc["rubrica"] == evm.huellas_tarea(tarea)

    crudo = (tarea.directorio / "calificaciones.csv").read_bytes()
    assert crudo.startswith(b"\xef\xbb\xbf") and b"\r\n" in crudo
    filas = list(csv.reader(crudo.decode("utf-8-sig").splitlines(), delimiter=";"))
    cabecera = filas[0]
    assert cabecera == ["usuario", "nombre", *[f"Q{i:02d}" for i in range(1, 11)], "nota", "situacion", "motivos"]
    por_usuario = {f[0]: dict(zip(cabecera, f)) for f in filas[1:]}
    assert list(por_usuario) == ["S04Parcial", "S05ErrorCalculo", "S08Manipulacion"]
    s04 = por_usuario["S04Parcial"]
    assert (s04["nota"], s04["situacion"], s04["motivos"]) == ("7,75", "definitiva", "")
    assert (s04["Q04"], s04["Q07"], s04["Q10"], s04["Q01"]) == ("0,50", "0,25", "0,00", "1,00")
    s08 = por_usuario["S08Manipulacion"]
    assert s08["nota"] == "" and s08["Q01"] == "" and s08["situacion"] == "pendiente"
    assert "Q05: revisión manual pendiente" in s08["motivos"]


def test_csv_no_admite_formulas(tarea_preparada):
    tarea = _con_evaluaciones(tarea_preparada, ["S01Completa"])
    ruta = tarea.directorio / "evaluaciones" / "S01Completa.json"
    ev = json.loads(ruta.read_text(encoding="utf-8"))
    ev["alumno"]["nombre"] = '=HYPERLINK("http://ejemplo.invalid";"pulsa")'
    ruta.write_text(json.dumps(ev, ensure_ascii=False), encoding="utf-8")
    assert main(["calificar", str(tarea.directorio)]) == 0
    import csv

    texto = (tarea.directorio / "calificaciones.csv").read_text(encoding="utf-8-sig")
    fila = list(csv.reader(texto.splitlines(), delimiter=";"))[1]
    assert fila[1] == "'" + ev["alumno"]["nombre"]  # se lee como texto, no como fórmula


def test_cli_calificar_sin_evaluaciones(tarea_preparada, capsys):
    tarea = tarea_preparada(VENTAS, "ventas")
    assert main(["calificar", str(tarea.directorio)]) == 0
    assert "no hay evaluaciones registradas" in capsys.readouterr().out
    assert not (tarea.directorio / "calificaciones.csv").exists()
