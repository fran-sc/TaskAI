"""Flujo completo de `taskai preparar`, `validar` y `localizar` sobre copias de las tareas reales."""

import json

import yaml

from conftest import VEHICULOS, VENTAS
from taskai.cli import main
from taskai.rubrica import cargar_yaml, errores_esquema


def test_preparar_tarea_nueva(copia_tarea, capsys):
    d = copia_tarea(VENTAS)
    assert main(["preparar", str(d)]) == 0
    salida = capsys.readouterr().out
    assert "Q06  Ventas totales por ciudad (gráfico)" in salida and "← Q01, Q05" in salida
    assert "falta el archivo de datos datos/ventas_tiendas.csv" in salida

    config = cargar_yaml(d / "tarea.yaml")
    assert config["id"] == "analisis_ventas_tiendas"
    assert config["cuadernos"] == {"enunciado": "Ventas_Tiendas_BLANK.ipynb", "solucion": "Ventas_Tiendas_RESUELTO.ipynb"}
    assert config["entregas"]["glob"] == "Ventas_Tiendas_*.ipynb"
    assert errores_esquema(config, "tarea") == []

    datos = json.loads((d / "cuestiones.json").read_text(encoding="utf-8"))
    assert len(datos["cuestiones"]) == 10
    for q in datos["cuestiones"]:
        for img in q["resultado_esperado"]["imagenes"]:
            assert (d / img["ruta"]).is_file()

    rubrica = cargar_yaml(d / "rubrica.yaml")
    assert [q["id"] for q in rubrica["cuestiones"]] == [f"Q{i:02d}" for i in range(1, 11)]
    assert (d / "rubrica_general.yaml").read_text(encoding="utf-8").startswith("# Plantilla de RÚBRICA GENERAL")

    assert main(["validar", str(d)]) == 0


def test_preparar_es_idempotente(copia_tarea, capsys):
    d = copia_tarea(VENTAS)
    main(["preparar", str(d)])
    rubrica = (d / "rubrica.yaml").read_text(encoding="utf-8")
    config = (d / "tarea.yaml").read_text(encoding="utf-8")
    capsys.readouterr()
    assert main(["preparar", str(d)]) == 0
    assert "rubrica.yaml ya está al día" in capsys.readouterr().out
    assert (d / "rubrica.yaml").read_text(encoding="utf-8") == rubrica
    assert (d / "tarea.yaml").read_text(encoding="utf-8") == config


def test_rubrica_existente_no_se_pisa_sin_fusionar(copia_tarea, capsys):
    d = copia_tarea(VEHICULOS, con_borrador=True)
    original = (d / "rubrica.yaml").read_text(encoding="utf-8")
    codigo = main(["preparar", str(d)])
    assert (d / "rubrica.yaml").read_text(encoding="utf-8") == original
    assert (d / "rubrica.propuesta.yaml").exists()
    assert codigo == 1  # la rúbrica parcial no cubre todas las cuestiones
    assert "Q04: está en el cuaderno pero no en la rúbrica" in capsys.readouterr().err


def test_preparar_fusionar_respeta_borrador_del_profesor(copia_tarea):
    d = copia_tarea(VEHICULOS, con_borrador=True)
    borrador = yaml.safe_load((d / "rubrica.yaml").read_text(encoding="utf-8"))
    assert main(["preparar", str(d), "--fusionar"]) == 0
    assert (d / "rubrica.yaml.bak").exists()
    fusion = cargar_yaml(d / "rubrica.yaml")
    assert fusion["tarea"]["id"] == borrador["tarea"]["id"] == "vehiculos_emisiones"
    assert cargar_yaml(d / "tarea.yaml")["id"] == "vehiculos_emisiones"
    por_id = {q["id"]: q for q in fusion["cuestiones"]}
    assert len(por_id) == 10
    for q in borrador["cuestiones"]:
        for clave, valor in q.items():
            assert por_id[q["id"]][clave] == valor
    assert por_id["Q09"]["requisitos"] == ["Utilizar NumPy"]


def test_localizar(copia_tarea, capsys):
    d = copia_tarea(VENTAS)
    main(["preparar", str(d)])
    capsys.readouterr()
    assert main(["localizar", str(d / "Ventas_Tiendas_RESUELTO.ipynb"), "--tarea", str(d)]) == 0
    r = json.loads(capsys.readouterr().out)
    assert len(r["cuestiones"]) == 10


def test_errores_controlados(tmp_path, capsys):
    assert main(["validar", str(tmp_path / "no_existe")]) == 2
    (tmp_path / "vacia").mkdir()
    assert main(["preparar", str(tmp_path / "vacia")]) == 2
    assert "no se encuentra el cuaderno de enunciado" in capsys.readouterr().err


def test_enunciado_modificado_se_avisa_y_se_confirma(copia_tarea, capsys):
    d = copia_tarea(VEHICULOS)
    assert main(["preparar", str(d)]) == 0
    # el profesor añade un comentario y luego corrige el enunciado de Q07
    rubrica = (d / "rubrica.yaml").read_text(encoding="utf-8") + "# comentario final del profesor\n"
    (d / "rubrica.yaml").write_text(rubrica, encoding="utf-8")
    blank = d / "Analisis_vehiculos_emisiones_BLANK.ipynb"
    nb = json.loads(blank.read_text(encoding="utf-8"))
    for c in nb["cells"]:
        if "## 7" in "".join(c["source"]):
            c["source"] = "".join(c["source"]).replace("diferenciados", "diferenciados y una leyenda")
    blank.write_text(json.dumps(nb, ensure_ascii=False), encoding="utf-8")
    capsys.readouterr()

    assert main(["extraer", str(d)]) == 0
    assert main(["validar", str(d)]) == 0  # es un aviso, no un error
    salida = capsys.readouterr().out
    assert "Q07: el enunciado ha cambiado" in salida
    assert "Q06: el enunciado ha cambiado" not in salida

    assert main(["confirmar", str(d), "Q07"]) == 0
    assert "confirmadas: Q07" in capsys.readouterr().out
    assert "# comentario final del profesor" in (d / "rubrica.yaml").read_text(encoding="utf-8")
    main(["validar", str(d)])
    assert "ha cambiado" not in capsys.readouterr().out
    assert main(["confirmar", str(d)]) == 0
    assert "nada que confirmar" in capsys.readouterr().out
    assert main(["confirmar", str(d), "Q99"]) == 2


def test_confirmar_anade_huella_a_rubricas_antiguas(copia_tarea, capsys):
    d = copia_tarea(VEHICULOS, con_borrador=True)
    main(["preparar", str(d)])  # rúbrica parcial sin huellas
    capsys.readouterr()
    assert main(["confirmar", str(d), "Q02"]) == 0
    assert "YAML reescrito" in capsys.readouterr().out
    q02 = next(q for q in cargar_yaml(d / "rubrica.yaml")["cuestiones"] if q["id"] == "Q02")
    assert len(q02["huella_enunciado"]) == 12 and q02["criterios"]["primeras_filas"] == 0.3
