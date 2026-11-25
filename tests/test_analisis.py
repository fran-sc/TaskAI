"""Análisis estático: símbolos, dependencias y código del profesor frente al del alumno."""

from taskai.analisis import (
    analizar_simbolos,
    archivos_de_datos,
    calcular_dependencias,
    neutralizar_magias,
    separar_codigo_profesor,
)


def test_simbolos_basicos():
    s = analizar_simbolos("import numpy as np\nimport matplotlib.pyplot as plt\ndf = pd.read_csv('a.csv')\n")
    assert {"np", "plt", "df"} <= s.define
    assert s.usa == {"pd"}
    assert {"numpy", "matplotlib.pyplot"} == s.importa


def test_uso_antes_de_redefinir_cuenta_como_dependencia():
    s = analizar_simbolos("df = df.dropna()\ntotal += 1")
    assert s.usa == {"df", "total"}


def test_ambitos_locales_no_generan_dependencias():
    codigo = (
        "def f(x, *args, **kw):\n    y = x + 1\n    return y + z\n"
        "g = lambda t: t * 2\n"
        "cuadrados = [i * i for i in range(3)]\n"
        "for k, v in d.items():\n    print(k, v)\n"
        "with open('f') as fh:\n    fh.read()\n"
    )
    s = analizar_simbolos(codigo)
    assert s.usa == {"z", "d"}
    assert {"f", "g", "cuadrados", "k", "v", "fh"} <= s.define
    assert not {"x", "y", "t", "i"} & s.define


def test_columnas_definidas():
    s = analizar_simbolos("df['BENEFICIO'] = df['VENTAS'] - df['COSTE']\ndf2 = df.assign(MARGEN=1)")
    assert s.columnas_definidas == {"BENEFICIO", "MARGEN"}
    assert {"VENTAS", "COSTE"} <= s.cadenas


def test_codigo_invalido_y_magias():
    s = analizar_simbolos("def f(:\n")
    assert not s.valido and "SyntaxError" in s.error
    assert analizar_simbolos("%matplotlib inline\n!pip install x\nx = 1").valido
    assert neutralizar_magias("  %time f()") == "  pass"


def test_dependencias_por_nombre_y_columna():
    deps = calcular_dependencias([
        ("Q01", analizar_simbolos("import pandas as pd\ndf = pd.read_csv('x.csv')")),
        ("Q02", analizar_simbolos("df['B'] = df['V'] - df['C']")),
        ("Q03", analizar_simbolos("t = df.groupby('X')['V'].sum()")),
        ("Q04", analizar_simbolos("t.plot()\nprint(df['B'].mean())")),
        ("Q05", analizar_simbolos("df = pd.read_csv('y.csv')")),
        ("Q06", analizar_simbolos("print(df)")),  # usa la redefinición más reciente
    ])
    assert deps == {"Q01": [], "Q02": ["Q01"], "Q03": ["Q01"], "Q04": ["Q01", "Q02", "Q03"],
                    "Q05": ["Q01"], "Q06": ["Q05"]}


def test_archivos_de_datos():
    assert archivos_de_datos("pd.read_csv('datos/a.csv'); pd.read_excel(\"b.xlsx\"); x='c.py'") == [
        "datos/a.csv", "b.xlsx"]


def test_separar_codigo_profesor():
    plantilla = "# Criterio:\n# - Consumo < 5\n\n# SOLUCIÓN\n"
    respuesta = "# Criterio:\n# - Consumo < 5\n# SOLUCIÓN\nef = df[df.c < 5]\nprint(ef)\n"
    r = separar_codigo_profesor(plantilla, respuesta)
    assert r["codigo_alumno"] == "ef = df[df.c < 5]\nprint(ef)"
    assert r["lineas_profesor"] == ["# Criterio:", "# - Consumo < 5", "# SOLUCIÓN"]
    assert r["lineas_profesor_eliminadas"] == [] and not r["sin_respuesta"]


def test_separar_detecta_respuesta_vacia_o_solo_comentarios():
    assert separar_codigo_profesor("# SOLUCIÓN", "# SOLUCIÓN\n\n")["sin_respuesta"]
    assert separar_codigo_profesor("# SOLUCIÓN", "# SOLUCIÓN\n# no sé hacerlo")["sin_respuesta"]


def test_separar_detecta_codigo_del_profesor_eliminado_o_modificado():
    plantilla = "def media(v):\n    # completa aquí\n    pass"
    respuesta = "def media(v):\n    return sum(v) / len(v)"
    r = separar_codigo_profesor(plantilla, respuesta)
    assert r["codigo_alumno"] == "    return sum(v) / len(v)"
    assert r["lineas_profesor_eliminadas"] == ["    # completa aquí", "    pass"]


def test_separar_tolera_cambios_de_espaciado():
    r = separar_codigo_profesor("x  =  1", "x = 1\ny = 2")
    assert r["codigo_alumno"] == "y = 2"
