"""Carpeta de tarea y su configuración (``tarea.yaml``).

Estructura de ``tareas/<id>/``::

    tarea.yaml               configuración (versionada)
    *_BLANK.ipynb            enunciado (versionado)
    *_RESUELTO.ipynb         solucionario (versionado)
    cuestiones.json          extracción automática (generado, versionado)
    recursos/                imágenes de resultados esperados y soluciones (generado)
    rubrica_general.yaml     rúbrica general de la tarea (editable)
    rubrica.yaml             rúbrica específica (editable)
    datos/                   archivos de datos que usa el cuaderno
    entregas/                cuadernos del alumnado          (NO versionado)
    evaluaciones/            JSON de evaluación por alumno   (NO versionado)
    informes/markdown|pdf    informes individuales           (NO versionado)
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from . import rubrica as rub

PATRONES_ENUNCIADO = ("*BLANK*.ipynb", "*blank*.ipynb", "*ENUNCIADO*.ipynb", "*enunciado*.ipynb")
PATRONES_SOLUCION = ("*RESUELTO*.ipynb", "*resuelto*.ipynb", "*SOLUCION*.ipynb", "*solucion*.ipynb")


class ErrorTarea(Exception):
    pass


def _buscar(directorio: Path, patrones: tuple[str, ...]) -> Path | None:
    encontrados = sorted({p for patron in patrones for p in directorio.glob(patron) if p.is_file()})
    if len(encontrados) > 1:
        raise ErrorTarea(f"varios cuadernos candidatos en {directorio}: {[p.name for p in encontrados]}; "
                         "indícalo en tarea.yaml → cuadernos")
    return encontrados[0] if encontrados else None


@dataclass
class Tarea:
    directorio: Path
    config: dict

    @property
    def id(self) -> str:
        return self.config["id"]

    @property
    def ruta_enunciado(self) -> Path:
        return self.directorio / self.config["cuadernos"]["enunciado"]

    @property
    def ruta_solucion(self) -> Path | None:
        nombre = self.config["cuadernos"].get("solucion")
        return self.directorio / nombre if nombre else None

    @property
    def deteccion(self) -> dict:
        return self.config.get("deteccion") or {}

    # rutas de artefactos
    ruta_config = property(lambda self: self.directorio / "tarea.yaml")
    ruta_cuestiones = property(lambda self: self.directorio / "cuestiones.json")
    ruta_rubrica = property(lambda self: self.directorio / "rubrica.yaml")
    ruta_rubrica_general = property(lambda self: self.directorio / "rubrica_general.yaml")
    dir_recursos = property(lambda self: self.directorio / "recursos")
    dir_datos = property(lambda self: self.directorio / "datos")


def config_por_defecto(directorio: Path) -> dict:
    enunciado = _buscar(directorio, PATRONES_ENUNCIADO)
    if enunciado is None:
        raise ErrorTarea(f"no se encuentra el cuaderno de enunciado (*_BLANK.ipynb) en {directorio}")
    solucion = _buscar(directorio, PATRONES_SOLUCION)
    tarea_id = directorio.name
    # respetar el id de una rúbrica previa escrita por el profesor
    if (directorio / "rubrica.yaml").exists():
        previa = rub.cargar_yaml(directorio / "rubrica.yaml")
        tarea_id = (previa.get("tarea") or {}).get("id") or tarea_id
    return {
        "id": re.sub(r"[^A-Za-z0-9_.-]", "_", tarea_id),
        "titulo": None,
        "cuadernos": {"enunciado": enunciado.name, "solucion": solucion.name if solucion else None},
        "entregas": {"directorio": "entregas", "glob": "*.ipynb", "regex_usuario": None},
        "datos": [],
        "deteccion": {},
    }


def cargar_tarea(directorio: str | Path, *, crear_config: bool = False) -> tuple[Tarea, bool]:
    """Carga ``tarea.yaml``; si no existe y ``crear_config``, la genera. Devuelve (tarea, creada)."""
    directorio = Path(directorio).resolve()
    if not directorio.is_dir():
        raise ErrorTarea(f"no existe la carpeta de tarea {directorio}")
    ruta = directorio / "tarea.yaml"
    creada = False
    if ruta.exists():
        config = rub.cargar_yaml(ruta)
    elif crear_config:
        config = config_por_defecto(directorio)
        creada = True
    else:
        raise ErrorTarea(f"falta {ruta}; ejecuta primero `taskai preparar {directorio}`")
    errores = rub.errores_esquema(config, "tarea")
    if errores:
        raise ErrorTarea("tarea.yaml no válido:\n  " + "\n  ".join(errores))
    tarea = Tarea(directorio, config)
    if not tarea.ruta_enunciado.exists():
        raise ErrorTarea(f"no existe el enunciado {tarea.ruta_enunciado}")
    if tarea.ruta_solucion and not tarea.ruta_solucion.exists():
        raise ErrorTarea(f"no existe el solucionario {tarea.ruta_solucion}")
    return tarea, creada


def guardar_config(tarea: Tarea) -> None:
    cabecera = (f"Configuración de la tarea {tarea.id}.\n"
                "Generado por `taskai preparar`; puede editarse a mano.\n"
                "deteccion: sobrescribe los patrones de taskai.cuestiones.CONFIG_DETECCION.")
    tarea.ruta_config.write_text(rub.volcar_yaml(tarea.config, cabecera), encoding="utf-8")
