"""Detección y extracción de cuestiones."""

import pytest

from conftest import VEHICULOS, VENTAS, bytes_de, code, cuaderno, md
from taskai.cuaderno import cargar_cuaderno, leer_cuaderno
from taskai.cuestiones import (
    PATRON_PARTE_PUNTO,
    detectar_encabezado,
    extraer_apartados,
    extraer_cuestiones,
    librerias_exigidas,
    patron_entrega,
    segmentar,
)
from taskai.rubrica import errores_esquema


@pytest.mark.parametrize("texto, esperado", [
    ("## 1️⃣ Importación de datos", (1, "Importación de datos")),
    ("## 9️⃣ Estadísticas (NumPy)\n---\n- x", (9, "Estadísticas (NumPy)")),
    ("## 🔟 Ventas/Beneficios por ciudad", (10, "Ventas/Beneficios por ciudad")),
    ("## 1️⃣2️⃣ Doce", (12, "Doce")),
    ("## 1⃣ Sin selector de variación", (1, "Sin selector de variación")),
    ("### 3. Tercera", (3, "Tercera")),
    ("## 4) Cuarta", (4, "Cuarta")),
    ("## Ejercicio 5: Quinta", (5, "Quinta")),
    ("## Cuestión 6 - Sexta", (6, "Sexta")),
    ("\n\n## 7 - **Séptima**", (7, "Séptima")),
])
def test_detecta_encabezados(texto, esperado):
    assert detectar_encabezado(texto) == esperado


@pytest.mark.parametrize("texto", [
    "# 🚗 Análisis de consumo y emisiones",
    "# ALUMNO: [Escribe tu nombre]",
    "> [RESULTADO ESPERADO]",
    "Texto 1. normal",
    "## Objetivo",
])
def test_no_detecta_falsos_encabezados(texto):
    assert detectar_encabezado(texto) is None


def test_niveles_de_encabezado_configurables():
    assert detectar_encabezado("# 1. Introducción", niveles=[2]) is None
    assert detectar_encabezado("## 1. Introducción", niveles=[2]) == (1, "Introducción")


def test_apartados_con_vinetas_anidadas():
    texto = ("- Saca un listado de los vehículos más eficientes\n- Criterios de eficiencia:\n"
             "  - Consumo < 5 L/100km\n  - Emisiones < 100 g/km")
    assert extraer_apartados(texto) == [
        "Saca un listado de los vehículos más eficientes",
        "Criterios de eficiencia: Consumo < 5 L/100km; Emisiones < 100 g/km",
    ]


def test_apartados_sin_vinetas():
    assert extraer_apartados("Encuentra la categoría\ncon más clientes") == ["Encuentra la categoría con más clientes"]
    assert extraer_apartados("") == []


def test_librerias_exigidas():
    assert librerias_exigidas("Estadísticas del consumo (NumPy)", "", ["NumPy", "Pandas"]) == ["NumPy"]
    assert librerias_exigidas("Gráfico", "Represéntalo utilizando Matplotlib", ["Matplotlib"]) == ["Matplotlib"]
    assert librerias_exigidas("Gráfico", "Represéntalo como prefieras", ["Matplotlib"]) == []


def test_patron_entrega():
    p = patron_entrega("Ventas_Tiendas_USUARIO.ipynb")
    assert p["glob"] == "Ventas_Tiendas_*.ipynb"
    import re
    assert re.match(p["regex_usuario"], "Ventas_Tiendas_A23PedroRM.ipynb")["usuario"] == "A23PedroRM"
    assert patron_entrega(None) is None


# --- cuadernos reales -------------------------------------------------------

def _extraer(carpeta, tmp_path=None):
    e = cargar_cuaderno(next(carpeta.glob("*BLANK.ipynb")))
    s = cargar_cuaderno(next(carpeta.glob("*RESUELTO.ipynb")))
    return extraer_cuestiones(e, s, dir_recursos=tmp_path, base_rutas=tmp_path)


@pytest.fixture(scope="module")
def ventas():
    return _extraer(VENTAS)


@pytest.fixture(scope="module")
def vehiculos():
    return _extraer(VEHICULOS)


def test_ventas_estructura_basica(ventas):
    assert [q["id"] for q in ventas["cuestiones"]] == [f"Q{i:02d}" for i in range(1, 11)]
    assert ventas["tarea"]["titulo"] == "Análisis de ventas de una cadena de tiendas"
    assert ventas["tarea"]["version"] == "2"
    assert ventas["tarea"]["nombre_entrega"] == "Ventas_Tiendas_USUARIO.ipynb"
    assert ventas["tarea"]["archivos_datos"] == ["ventas_tiendas.csv"]
    assert ventas["preambulo"]["celda_identificacion"]["indice"] == 1
    assert errores_esquema(ventas, "cuestiones") == []


def test_ventas_dependencias(ventas):
    deps = {q["id"]: q["depende_de"] for q in ventas["cuestiones"]}
    assert deps["Q01"] == []
    assert deps["Q06"] == ["Q01", "Q05"]  # usa ventas_ciudad
    assert deps["Q09"] == ["Q01", "Q03"]  # usa la columna BENEFICIO
    assert deps["Q10"] == ["Q01", "Q03"]


def test_ventas_resultado_esperado(ventas):
    q05 = ventas["cuestiones"][4]
    assert "Barcelona    115500" in q05["resultado_esperado"]["texto"][0]
    q06 = ventas["cuestiones"][5]
    assert q06["resultado_esperado"]["texto"] == []
    assert len(q06["resultado_esperado"]["imagenes"]) == 1
    assert len(q06["solucion"]["imagenes"]) == 1


def test_ventas_emparejamiento_no_depende_de_ids(ventas):
    # en ventas los ids de celda difieren entre BLANK y RESUELTO, pero todas las cuestiones tienen solución
    assert all(q["solucion"] is not None for q in ventas["cuestiones"])
    assert not any("no aparece en la solución" in a for a in ventas["avisos"])


def test_vehiculos_codigo_profesor_y_solucion(vehiculos):
    q08 = vehiculos["cuestiones"][7]
    assert q08["codigo_profesor"].startswith("# Criterio de eficiencia:")
    alumno = q08["solucion"]["codigo_alumno_esperado"]
    assert "eficientes = df[" in alumno and "Criterio de eficiencia" not in alumno
    assert q08["apartados"][1].startswith("Criterios de eficiencia:")


def test_vehiculos_librerias_y_avisos(vehiculos):
    q09 = vehiculos["cuestiones"][8]
    assert q09["librerias_exigidas"] == ["NumPy"]
    # errata del enunciado: cita vehiculos_emmisiones.csv
    assert any("vehiculos_emmisiones.csv" in a for a in vehiculos["avisos"])
    assert any("Q01: sin celda de resultado esperado" == a for a in vehiculos["avisos"])


def test_recursos_se_guardan_con_rutas_relativas(tmp_path):
    datos = _extraer(VEHICULOS, tmp_path)
    q05 = datos["cuestiones"][4]
    ruta = q05["resultado_esperado"]["imagenes"][0]["ruta"]
    assert ruta == "Q05_esperado_1.png"
    assert (tmp_path / ruta).read_bytes().startswith(b"\x89PNG")


def test_no_hay_base64_en_la_extraccion(ventas, vehiculos):
    import json
    for d in (ventas, vehiculos):
        assert "base64," not in json.dumps(d)


# --- casos sintéticos -------------------------------------------------------

def test_avisos_numeracion_y_cuestiones_huerfanas():
    blank = leer_cuaderno(bytes_de(cuaderno([md("## 1. A"), code("# SOLUCIÓN"), md("## 3. C"), code("")])))
    sol = leer_cuaderno(bytes_de(cuaderno([md("## 1. A distinta"), code("x = 1"), md("## 4. D"), code("y = 2")])))
    datos = extraer_cuestiones(blank, sol)
    avisos = " | ".join(datos["avisos"])
    assert "numeración no es consecutiva" in avisos
    assert "Q04: aparece en la solución pero no en el enunciado" in avisos
    assert "Q03: no aparece en la solución" in avisos
    assert "Q01: el título difiere" in avisos


def test_sin_cuestiones_detectadas():
    datos = extraer_cuestiones(leer_cuaderno(bytes_de(cuaderno([md("# Título"), code("x=1")]))))
    assert datos["cuestiones"] == []
    assert any("no se ha detectado ninguna cuestión" in a for a in datos["avisos"])


def test_segmentar_preambulo_y_secciones():
    nb = leer_cuaderno(bytes_de(cuaderno([md("# Título"), md("## 1. A"), code("a"), md("nota"), md("## 2. B")])))
    pre, secs = segmentar(nb)
    assert [c.indice for c in pre] == [0]
    assert [(s.numero, [c.indice for c in s.celdas]) for s in secs] == [(1, [2, 3]), (2, [])]


# --- Numeración por partes («### E1.7») y cierre por encabezados sin número ---

@pytest.mark.parametrize("texto, esperado", [
    ("### E1.1\n---\n- Carga", (101, "E1.1")),
    ("### E2.6 Frontera", (206, "Frontera")),
    ("## E1.12: Doce", (112, "Doce")),
])
def test_patron_encabezado_por_partes(texto, esperado):
    assert detectar_encabezado(texto, patron=PATRON_PARTE_PUNTO) == esperado


@pytest.mark.parametrize("texto", ["### Perceptrón", "## PARTE 2 - CLASIFICADOR", "### 3. Tercera"])
def test_patron_encabezado_por_partes_no_detecta(texto):
    assert detectar_encabezado(texto, patron=PATRON_PARTE_PUNTO) is None


def test_patron_encabezado_respeta_niveles():
    assert detectar_encabezado("# E1.1", niveles=[3], patron=PATRON_PARTE_PUNTO) is None


CFG_PARTES = {"patron_encabezado": PATRON_PARTE_PUNTO, "cerrar_con_encabezado": True}


def test_segmentar_cierra_con_encabezado_sin_numero():
    nb = leer_cuaderno(bytes_de(cuaderno([
        md("### E1.1"), code("a"),                  # 0, 1
        md("## PARTE 2"), md("### Perceptrón"),     # 2, 3: cierran E1.1
        code("class P: pass"),                      # 4: fuera de toda cuestión
        md("### E2.1\n---\n- B"), md("#### Nota"),  # 5, 6: nivel inferior, no cierra
        code("b"),                                  # 7
    ])))
    pre, secs = segmentar(nb, CFG_PARTES)
    assert [c.indice for c in pre] == [2, 3, 4]
    assert [(s.numero, [c.indice for c in s.celdas]) for s in secs] == [(101, [1]), (201, [6, 7])]


def test_segmentar_sin_cierre_por_defecto():
    nb = leer_cuaderno(bytes_de(cuaderno([md("## 1. A"), md("## Otra sección"), code("x")])))
    _, secs = segmentar(nb)
    assert [c.indice for c in secs[0].celdas] == [1, 2]


def test_extraer_por_partes_apartados_en_celda_siguiente_y_avisos():
    nb = leer_cuaderno(bytes_de(cuaderno([
        md("### E1.1\n---\n- Uno"), code("# SOLUCIÓN"),
        md("### E1.2\n---"), md("- Dos\n- Tres"), code("# SOLUCIÓN"),
        md("### E2.2\n---\n- Cuatro"), code("# SOLUCIÓN"),
    ])))
    datos = extraer_cuestiones(nb, config=CFG_PARTES)
    assert [q["id"] for q in datos["cuestiones"]] == ["Q101", "Q102", "Q202"]
    assert datos["cuestiones"][1]["apartados"] == ["Dos", "Tres"]
    assert any("parte 2 no es consecutiva" in a for a in datos["avisos"])
    assert not any("parte 1" in a for a in datos["avisos"])
