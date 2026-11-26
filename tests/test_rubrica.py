"""Generación, fusión y validación de rúbricas."""

import jsonschema
import pytest
import yaml

from conftest import RAIZ
from taskai import rubrica as rub


def _datos(n=3, apartados=None):
    return {
        "tarea": {"titulo": "T"},
        "cuestiones": [
            {"id": f"Q{i:02d}", "titulo": f"C{i}", "apartados": (apartados or {}).get(i, [f"Haz {i}a", f"Haz {i}b"]),
             "librerias_exigidas": ["NumPy"] if i == n else [], "depende_de": ["Q01"] if i > 1 else []}
            for i in range(1, n + 1)
        ],
    }


@pytest.mark.parametrize("n", [1, 2, 3, 4, 6, 7, 9])
def test_pesos_equitativos_suman_uno(n):
    pesos = rub.pesos_equitativos(n)
    assert len(pesos) == n and round(sum(pesos), 10) == 1


def test_generacion_basica():
    r = rub.generar_rubrica_especifica(_datos(), "t1")
    assert r["tarea"]["id"] == "t1"
    assert [q["peso"] for q in r["cuestiones"]] == [1, 1, 1]  # mismo peso salvo indicación expresa
    q3 = r["cuestiones"][2]
    assert q3["requisitos"] == ["Utilizar NumPy"]
    assert q3["depende_de"] == ["Q01"]
    assert sum(c["peso"] for c in q3["criterios"].values()) == pytest.approx(1)
    assert rub.validar_rubrica_especifica(r, _datos()) == ([], [])


def test_cuestion_sin_apartados_tiene_criterio_unico():
    r = rub.generar_rubrica_especifica(_datos(1, {1: []}), "t")
    assert list(r["cuestiones"][0]["criterios"]) == ["resolucion"]


def test_criterios_con_nombres_repetidos():
    c = rub.criterios_desde_apartados(["Muestra la leyenda", "Muestra la leyenda"])
    assert list(c) == ["muestra_leyenda", "muestra_leyenda_2"]


def test_normalizar_criterios_forma_corta_y_larga():
    c = rub.normalizar_criterios({"a": 0.3, "b": {"peso": 0.7, "descripcion": "B"}})
    assert c == {"a": {"peso": 0.3, "descripcion": None}, "b": {"peso": 0.7, "descripcion": "B"}}


def test_fusion_conserva_ediciones_del_profesor():
    existente = {
        "tarea": {"id": "propio", "titulo": "Mi título"},
        "cuestiones": [
            {"id": "Q02", "titulo": "Editado", "peso": 2, "criterios": {"x": 0.4, "y": 0.6}, "extra": "mío"},
            {"id": "Q09", "titulo": "Ya no existe"},
        ],
    }
    fusion, cambios = rub.fusionar_rubrica(existente, rub.generar_rubrica_especifica(_datos(), "generado"))
    assert fusion["tarea"]["id"] == "propio" and fusion["tarea"]["titulo"] == "Mi título"
    ids = [q["id"] for q in fusion["cuestiones"]]
    assert ids == ["Q01", "Q02", "Q03", "Q09"]
    q2 = fusion["cuestiones"][1]
    assert q2["peso"] == 2 and q2["criterios"] == {"x": 0.4, "y": 0.6} and q2["extra"] == "mío"
    assert q2["depende_de"] == ["Q01"]  # clave que faltaba, añadida
    assert "Q01: cuestión añadida" in cambios
    assert any("Q09" in c and "se conserva" in c for c in cambios)


def test_fusion_idempotente():
    generada = rub.generar_rubrica_especifica(_datos(), "t")
    _, cambios = rub.fusionar_rubrica(generada, generada)
    assert cambios == []


def test_validacion_detecta_errores():
    r = rub.generar_rubrica_especifica(_datos(), "t")
    r["cuestiones"][1]["depende_de"] = ["Q03"]  # dependencia hacia delante
    r["cuestiones"][2]["criterios"] = {"a": 0.5, "b": 0.2}
    r["cuestiones"].append({"id": "Q04"})
    errores, avisos = rub.validar_rubrica_especifica(r, _datos())
    assert any("Q02: depende de Q03" in e for e in errores)
    assert any("Q04: está en la rúbrica pero no en el cuaderno" in e for e in errores)
    assert any("Q03: los pesos de los criterios suman 0.70" in a for a in avisos)


def test_validacion_esquema():
    errores, _ = rub.validar_rubrica_especifica({"tarea": {}, "cuestiones": [{"id": "1", "peso": -1}]})
    assert errores  # falta tarea.id, id con formato incorrecto, peso negativo
    assert len(errores) >= 3


def test_validacion_cuestion_faltante_y_duplicada():
    r = rub.generar_rubrica_especifica(_datos(), "t")
    r["cuestiones"][2] = dict(r["cuestiones"][1])
    errores, _ = rub.validar_rubrica_especifica(r, _datos())
    assert any("Q02: id de cuestión duplicado" in e for e in errores)
    assert any("Q03: está en el cuaderno pero no en la rúbrica" in e for e in errores)


def test_plantilla_rubrica_general_valida():
    general = rub.cargar_yaml(RAIZ / "plantillas" / "rubrica.yaml")
    assert rub.validar_rubrica_general(general) == []
    assert general["calificacion"]["minimo"] == 0 and general["calificacion"]["maximo"] == 10


def test_rubrica_general_invalida():
    errores = rub.validar_rubrica_general({"calificacion": {"minimo": 10, "maximo": 0},
                                           "niveles": {"a": 1, "b": 1.5}})
    assert errores
    assert rub.validar_rubrica_general({"calificacion": {"minimo": 10, "maximo": 0},
                                        "niveles": {"a": 1, "b": 0}}) == [
        "calificacion: 'minimo' debe ser menor que 'maximo'"]


def test_volcado_yaml_legible_y_reversible():
    r = rub.generar_rubrica_especifica(_datos(), "t")
    texto = rub.volcar_yaml(r, "Cabecera\nlínea 2")
    assert texto.startswith("# Cabecera\n# línea 2\n")
    assert "&id" not in texto and "*id" not in texto  # sin anclas YAML
    assert yaml.safe_load(texto) == r


@pytest.mark.parametrize("nombre", ["rubrica", "rubrica_general", "cuestiones", "evaluacion", "tarea", "calificaciones"])
def test_esquemas_son_validos(nombre):
    jsonschema.Draft202012Validator.check_schema(rub.esquema(nombre))


# --- huella del enunciado ---------------------------------------------------

def test_huella_ignora_espacios_y_detecta_cambios():
    q = {"titulo": "Gráfico", "enunciado": "- Establece marcadors"}
    assert rub.huella_enunciado(q) == rub.huella_enunciado({"titulo": "Gráfico ", "enunciado": "-  Establece marcadors\n"})
    assert rub.huella_enunciado(q) != rub.huella_enunciado({**q, "enunciado": "- Establece marcadores"})
    assert len(rub.huella_enunciado(q)) == 12


def test_validacion_avisa_de_enunciado_cambiado_y_huella_ausente():
    datos = _datos()
    r = rub.generar_rubrica_especifica(datos, "t")
    datos["cuestiones"][1]["enunciado"] = "texto corregido"
    del r["cuestiones"][2]["huella_enunciado"]
    errores, avisos = rub.validar_rubrica_especifica(r, datos)
    assert errores == []
    assert any(a.startswith("Q02: el enunciado ha cambiado") for a in avisos)
    assert any(a.startswith("Q03: sin huella_enunciado") for a in avisos)
    assert not any(a.startswith("Q01") for a in avisos)


def test_confirmar_huellas_conserva_comentarios():
    texto = ("# comentario del profesor\ncuestiones:\n  - id: Q01\n    huella_enunciado: aaaaaaaaaaaa  # no tocar\n"
             "  - id: Q02\n    peso: 2  # importante\n    huella_enunciado: bbbbbbbbbbbb\n  - id: Q03\n    peso: 1\n")
    nuevo, sin_clave = rub.confirmar_huellas(texto, {"Q02": "cccccccccccc", "Q03": "dddddddddddd"})
    assert sin_clave == ["Q03"]
    assert "huella_enunciado: aaaaaaaaaaaa  # no tocar" in nuevo
    assert "huella_enunciado: cccccccccccc\n" in nuevo
    assert "# comentario del profesor" in nuevo and "peso: 2  # importante" in nuevo
