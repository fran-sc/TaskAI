"""Procesamiento por lotes: clasificación de entregas y evaluaciones (sin LLM)."""

import json
import shutil

from conftest import EVALUACIONES, SINTETICAS, VENTAS
from taskai import lote as lotem
from taskai.cuaderno import cargar_cuaderno
from taskai.cli import main


def _tarea_con(tarea_preparada, entregas, evaluaciones):
    tarea = tarea_preparada(VENTAS, "ventas")
    (tarea.directorio / "entregas").mkdir()
    (tarea.directorio / "evaluaciones").mkdir(exist_ok=True)
    for caso in entregas:
        shutil.copy(SINTETICAS / f"Ventas_Tiendas_{caso}.ipynb", tarea.directorio / "entregas")
    for caso in evaluaciones:
        shutil.copy(EVALUACIONES / "ventas" / f"{caso}.json", tarea.directorio / "evaluaciones")
    return tarea


def _por_usuario(plan):
    return {e["usuario"]: e for e in plan["elementos"]}


def test_clasificacion(tarea_preparada):
    tarea = _tarea_con(tarea_preparada,
                       entregas=["S01Completa", "S03Alternativa", "S04Parcial", "S06Mejorable", "S07Cascada",
                                 "S08Manipulacion"],
                       evaluaciones=["S01Completa", "S04Parcial", "S05ErrorCalculo", "S07Cascada", "S08Manipulacion"])
    ent = tarea.directorio / "entregas"
    # S04 cambia una respuesta
    s04 = ent / "Ventas_Tiendas_S04Parcial.ipynb"
    s04.write_text(s04.read_text(encoding="utf-8").replace("ALUMNO: ", "ALUMNO: Otra ", 1), encoding="utf-8")
    # S07 se reescribe con otro formato (mismo contenido); su evaluación guarda la huella del contenido
    s07 = ent / "Ventas_Tiendas_S07Cascada.ipynb"
    ruta_ev = tarea.directorio / "evaluaciones" / "S07Cascada.json"
    ev = json.loads(ruta_ev.read_text(encoding="utf-8"))
    ev["entrega"]["huella_contenido"] = cargar_cuaderno(s07).huella_contenido
    ruta_ev.write_text(json.dumps(ev, ensure_ascii=False), encoding="utf-8")
    s07.write_text(json.dumps(json.loads(s07.read_text(encoding="utf-8")), indent=4), encoding="utf-8")
    # S06 descargado dos veces
    shutil.copy(ent / "Ventas_Tiendas_S06Mejorable.ipynb", ent / "Ventas_Tiendas_S06Mejorable (1).ipynb")
    # zip descomprimido sin -j y otros archivos
    (ent / "carpeta").mkdir()
    shutil.copy(SINTETICAS / "Ventas_Tiendas_S02Vacia.ipynb", ent / "carpeta")
    (ent / "notas.txt").write_text("x", encoding="utf-8")
    (ent / "entregas.zip").write_bytes(b"PK")

    plan = lotem.clasificar(tarea)
    e = _por_usuario(plan)
    assert e["S01Completa"]["situacion"] == "al_dia"
    assert e["S03Alternativa"]["situacion"] == "nueva" and not e["S03Alternativa"]["evaluacion"]
    assert e["S04Parcial"]["situacion"] == "modificada"
    assert e["S05ErrorCalculo"]["situacion"] == "huerfana" and e["S05ErrorCalculo"]["archivos"] == []
    assert e["S07Cascada"]["situacion"] == "al_dia"
    assert "archivo reescrito sin cambios en las respuestas" in e["S07Cascada"]["detalles"]
    assert e["S08Manipulacion"]["situacion"] == "revision"
    assert e["S08Manipulacion"]["cuestiones"] == ["Q01", "Q05", "Q06", "Q08"]
    # la copia «(1)» da el mismo usuario ⇒ colisión: no se corrige ninguna de las dos
    assert e["S06Mejorable"]["situacion"] == "colision" and len(e["S06Mejorable"]["archivos"]) == 2
    assert plan["para_corregir"] == 2  # S03 nueva y S04 modificada
    assert any("subcarpetas" in a for a in plan["avisos"])
    assert any("no son .ipynb" in a for a in plan["avisos"])
    assert not any(".zip" in a for a in plan["avisos"])  # ya hay cuadernos descomprimidos
    # orden por prioridad
    assert [x["situacion"] for x in plan["elementos"]][:2] == ["colision", "nueva"]


def test_rubrica_cambiada(tarea_preparada):
    tarea = _tarea_con(tarea_preparada, ["S01Completa", "S07Cascada"], ["S01Completa", "S07Cascada"])
    # solo pesos ⇒ recalculable
    texto = tarea.ruta_rubrica.read_text(encoding="utf-8")
    tarea.ruta_rubrica.write_text(texto.replace("peso: 1\n", "peso: 2\n", 1), encoding="utf-8")
    e = _por_usuario(lotem.clasificar(tarea))
    assert {x["situacion"] for x in e.values()} == {"recalculable"}
    assert "evaluada con otra versión de: especifica_sha256" in e["S01Completa"]["detalles"]

    # criterio nuevo en Q09 ⇒ reevaluar solo Q09 (no «no_valida»)
    texto = tarea.ruta_rubrica.read_text(encoding="utf-8")
    texto = texto.replace("      calcula_media:", "      redondea_resultados:\n        peso: 0.1\n"
                                                  "        descripcion: Redondea\n      calcula_media:", 1)
    tarea.ruta_rubrica.write_text(texto, encoding="utf-8")
    plan = lotem.clasificar(tarea)
    e = _por_usuario(plan)
    assert e["S01Completa"]["situacion"] == "reevaluar" and e["S01Completa"]["cuestiones"] == ["Q09"]
    assert e["S01Completa"]["otras_situaciones"] == []
    assert plan["para_corregir"] == 2


def test_evaluacion_corrupta(tarea_preparada):
    tarea = _tarea_con(tarea_preparada, ["S01Completa"], [])
    (tarea.directorio / "evaluaciones" / "S01Completa.json").write_text("{", encoding="utf-8")
    e = _por_usuario(lotem.clasificar(tarea))
    assert e["S01Completa"]["situacion"] == "no_valida"


def test_cli_lote(tarea_preparada, capsys):
    tarea = _tarea_con(tarea_preparada, ["S01Completa", "S03Alternativa"], ["S01Completa"])
    d = str(tarea.directorio)
    capsys.readouterr()
    assert main(["lote", d]) == 0
    salida = capsys.readouterr().out
    assert "S03Alternativa" in salida and "nueva" in salida and "→ corregir" in salida
    assert "1 nueva, 1 al_dia; requieren al evaluador: 1" in salida
    assert main(["lote", d, "--estricto"]) == 1

    capsys.readouterr()
    assert main(["lote", d, "--json"]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["formato"] == "taskai/lote@1" and plan["resumen"] == {"nueva": 1, "al_dia": 1}

    shutil.copy(EVALUACIONES / "ventas" / "S03Alternativa.json", tarea.directorio / "evaluaciones")
    assert main(["lote", d, "--estricto"]) == 0


def test_sin_entregas(tarea_preparada, capsys):
    tarea = tarea_preparada(VENTAS, "ventas")
    capsys.readouterr()
    assert main(["lote", str(tarea.directorio)]) == 0
    assert "no hay entregas" in capsys.readouterr().out


def test_zip_sin_descomprimir(tarea_preparada):
    tarea = _tarea_con(tarea_preparada, [], [])
    (tarea.directorio / "entregas" / "entregas.zip").write_bytes(b"PK")
    assert any("unzip -j" in a for a in lotem.clasificar(tarea)["avisos"])


def test_nombres_de_moodle(tarea_preparada):
    tarea = _tarea_con(tarea_preparada, [], [])
    origen = SINTETICAS / "Ventas_Tiendas_S01Completa.ipynb"
    shutil.copy(origen, tarea.directorio / "entregas" /
                "Nombre Ficticio Uno_2100001_assignsubmission_file_Ventas_Tiendas_a26ficticio.ipynb")
    e = lotem.clasificar(tarea)["elementos"]
    assert [(x["usuario"], x["detalles"]) for x in e] == [("a26ficticio", [])]


def test_entrega_renombrada_se_localiza_por_usuario(tarea_preparada):
    """La misma entrega descargada de nuevo con el prefijo de Moodle sigue siendo la evaluada."""
    from taskai import calificacion as cal
    from taskai import evaluacion as evm

    tarea = _tarea_con(tarea_preparada, ["S01Completa"], ["S01Completa"])
    ent = tarea.directorio / "entregas"
    nuevo = ent / "Nombre Ficticio_123_assignsubmission_file_Ventas_Tiendas_S01Completa.ipynb"
    (ent / "Ventas_Tiendas_S01Completa.ipynb").rename(nuevo)
    assert evm.ruta_entrega(tarea, "Ventas_Tiendas_S01Completa.ipynb", "S01Completa") == nuevo
    assert evm.ruta_entrega(tarea, "Ventas_Tiendas_S01Completa.ipynb").name == "Ventas_Tiendas_S01Completa.ipynb"
    [r] = cal.calificar_tarea(tarea)
    assert not any("ya no está" in a for a in r["avisos"])
    # con dos archivos del mismo usuario no se elige ninguno
    shutil.copy(nuevo, ent / "Ventas_Tiendas_S01Completa (1).ipynb")
    [r] = cal.calificar_tarea(tarea)
    assert any("ya no está" in a for a in r["avisos"])
