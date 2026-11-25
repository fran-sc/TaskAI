import json
import shutil
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
TAREAS = RAIZ / "tareas"
VENTAS = TAREAS / "analisis_ventas_tiendas"
VEHICULOS = TAREAS / "analisis_vehiculos_emisiones"
DATOS = Path(__file__).resolve().parent / "datos"


def cuaderno(celdas: list[dict]) -> dict:
    """Cuaderno nbformat 4 mínimo a partir de una lista de celdas."""
    return {"nbformat": 4, "nbformat_minor": 5, "metadata": {}, "cells": celdas}


def md(texto: str, id: str | None = None) -> dict:
    c = {"cell_type": "markdown", "metadata": {}, "source": texto}
    if id:
        c["id"] = id
    return c


def code(texto: str, id: str | None = None, outputs: list | None = None) -> dict:
    c = {"cell_type": "code", "metadata": {}, "source": texto, "outputs": outputs or [], "execution_count": None}
    if id:
        c["id"] = id
    return c


def bytes_de(nb: dict) -> bytes:
    return json.dumps(nb, ensure_ascii=False).encode("utf-8")


@pytest.fixture
def copia_tarea(tmp_path):
    """Copia los cuadernos de una tarea real a un directorio temporal.

    Con ``con_borrador`` añade el borrador de rúbrica parcial que escribió el
    profesor para vehículos (4 cuestiones), para probar la fusión.
    """

    def _copiar(origen: Path, con_borrador: bool = False) -> Path:
        destino = tmp_path / origen.name
        destino.mkdir()
        for f in origen.glob("*.ipynb"):
            shutil.copy(f, destino / f.name)
        if con_borrador:
            shutil.copy(DATOS / "rubrica_borrador_vehiculos.yaml", destino / "rubrica.yaml")
        return destino

    return _copiar


SINTETICAS = Path(__file__).resolve().parent / "entregas_sinteticas"
EVALUACIONES = DATOS / "evaluaciones"


@pytest.fixture
def tarea_preparada(copia_tarea):
    """Copia de una tarea real preparada (cuestiones.json, rúbricas) con sus CSV de datos.

    Usa la instantánea de rúbricas de ``tests/datos/evaluaciones/<nombre>/`` con la que se
    hicieron las evaluaciones de prueba, para no depender de ediciones de las rúbricas reales.
    """
    from taskai.cli import main
    from taskai.tarea import cargar_tarea

    def _preparar(origen: Path, instantanea: str):
        d = copia_tarea(origen)
        (d / "datos").mkdir()
        for f in (origen / "datos").glob("*.csv"):
            shutil.copy(f, d / "datos" / f.name)
        for nombre in ("rubrica.yaml", "rubrica_general.yaml"):
            shutil.copy(EVALUACIONES / instantanea / nombre, d / nombre)
        assert main(["preparar", str(d)]) == 0
        return cargar_tarea(d)[0]

    return _preparar
