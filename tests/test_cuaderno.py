"""Lectura segura de cuadernos: límites, formato y neutralización de imágenes."""

import base64

import pytest

from conftest import VENTAS, bytes_de, code, cuaderno, md
from taskai.cuaderno import CuadernoInvalido, cargar_cuaderno, leer_cuaderno

PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 32).decode()


def test_carga_cuaderno_real():
    nb = cargar_cuaderno(next(VENTAS.glob("*RESUELTO.ipynb")))
    assert len(nb.celdas) == 32
    assert len(nb.sha256) == 64
    # ningún texto conserva datos base64
    assert all("base64," not in c.fuente for c in nb.celdas)


def test_rechaza_json_invalido():
    with pytest.raises(CuadernoInvalido):
        leer_cuaderno(b"{no es json")


def test_rechaza_nbformat_antiguo():
    with pytest.raises(CuadernoInvalido):
        leer_cuaderno(bytes_de({"nbformat": 3, "worksheets": [], "cells": []}))


def test_rechaza_estructura_sin_celdas():
    with pytest.raises(CuadernoInvalido):
        leer_cuaderno(b'{"nbformat": 4}')


def test_rechaza_cuaderno_demasiado_grande():
    datos = bytes_de(cuaderno([md("x" * 5000)]))
    with pytest.raises(CuadernoInvalido):
        leer_cuaderno(datos, tamano_maximo=1000)


def test_imagenes_markdown_y_adjuntos_se_sustituyen_por_marcadores():
    celda_adjunto = md("![a](attachment:img.png)")
    celda_adjunto["attachments"] = {"img.png": {"image/png": PNG}}
    nb = leer_cuaderno(bytes_de(cuaderno([
        md(f"Texto ![g](data:image/png;base64,{PNG}) fin"),
        celda_adjunto,
        md('<img src="data:image/png;base64,' + PNG + '">'),
    ])))
    assert nb.celdas[0].fuente == "Texto [imagen 1] fin"
    assert nb.celdas[1].fuente == "[imagen 1]"
    assert "base64" not in nb.celdas[2].fuente
    assert [c.imagenes[0].origen for c in nb.celdas] == ["markdown", "adjunto", "markdown"]


def test_salidas_texto_imagen_y_error():
    salidas = [
        {"output_type": "stream", "name": "stdout", "text": ["hola\n"]},
        {"output_type": "display_data", "data": {"image/png": PNG, "text/plain": "<Figure>"}},
        {"output_type": "execute_result", "data": {"text/plain": "42"}, "execution_count": 1},
        {"output_type": "error", "ename": "NameError", "evalue": "x", "traceback": ["\x1b[31mNameError\x1b[0m: x"]},
    ]
    c = leer_cuaderno(bytes_de(cuaderno([code("print('hola')", outputs=salidas)]))).celdas[0]
    assert c.salidas == ["hola\n", "42", "NameError: x"]
    assert len(c.imagenes) == 1 and c.tiene_error


def test_salidas_largas_se_truncan():
    salida = {"output_type": "stream", "name": "stdout", "text": "a" * 50_000}
    c = leer_cuaderno(bytes_de(cuaderno([code("x", outputs=[salida])]))).celdas[0]
    assert len(c.salidas[0]) < 5000 and "truncada" in c.salidas[0]


def test_celdas_mal_formadas_no_rompen_la_lectura():
    nb = leer_cuaderno(bytes_de(cuaderno(["no soy una celda", {"cell_type": "rara", "source": 3}, md("ok")])))
    assert [c.tipo for c in nb.celdas] == ["raw", "markdown"]
    assert nb.avisos


def _variante(**cambios):
    nb = cuaderno([md("# Título", id="a1"),
                   code("x = 1\nprint(x)", id="b2", outputs=[{"output_type": "stream", "name": "stdout", "text": "1\n"}])])
    for f in cambios.get("mutar", []):
        f(nb)
    return leer_cuaderno(bytes_de(nb))


def test_huella_contenido_ignora_lo_que_reescribe_un_editor():
    base = _variante()
    reescrito = _variante(mutar=[
        lambda nb: nb["metadata"].update(kernelspec={"name": "python3"}, colab={"provenance": []}),
        lambda nb: nb["cells"][1].update(execution_count=7, id="otro", metadata={"collapsed": True}),
        lambda nb: nb["cells"][1]["outputs"][0].update(metadata={"x": 1}),
        lambda nb: nb.update(nbformat_minor=4),
    ])
    assert reescrito.sha256 != base.sha256
    assert reescrito.huella_contenido == base.huella_contenido


@pytest.mark.parametrize("mutar", [
    lambda nb: nb["cells"][1].update(source="x = 2\nprint(x)"),
    lambda nb: nb["cells"][1]["outputs"][0].update(text="2\n"),
    lambda nb: nb["cells"][1].update(outputs=[]),
    lambda nb: nb["cells"].append({"cell_type": "markdown", "metadata": {}, "source": "nota"}),
])
def test_huella_contenido_detecta_cambios_en_respuestas(mutar):
    assert _variante(mutar=[mutar]).huella_contenido != _variante().huella_contenido
