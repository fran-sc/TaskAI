"""Lectura segura de cuadernos Jupyter (.ipynb).

Todo cuaderno se trata como **dato no confiable**:

* Nunca se ejecuta ni se importa nada de su contenido; solo se analiza el JSON.
* Se limita el tamaño del archivo, el número de celdas y la longitud de las
  salidas para evitar agotamiento de memoria o de contexto del LLM.
* Las imágenes incrustadas (base64) se separan del texto y se sustituyen por
  marcadores ``[imagen N]`` para que el texto que llegue a un LLM sea legible
  y acotado.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

TAMANO_MAXIMO_BYTES = 25 * 1024 * 1024
MAX_CELDAS = 3000
MAX_TEXTO_SALIDA = 4000
MAX_BYTES_IMAGEN = 8 * 1024 * 1024

MIME_IMAGEN = ("image/png", "image/jpeg", "image/gif", "image/svg+xml", "image/webp")
EXTENSIONES = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/gif": "gif",
    "image/svg+xml": "svg",
    "image/webp": "webp",
}

_RE_IMAGEN_MD = re.compile(r"!\[[^\]]*\]\(\s*(?P<url>data:[^)\s]+|attachment:[^)\s]+)[^)]*\)")
_RE_DATA_URI = re.compile(r"data:(?P<mime>image/[A-Za-z0-9.+-]+);base64,(?P<b64>[A-Za-z0-9+/=]+)")
_RE_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


class CuadernoInvalido(ValueError):
    """El archivo no es un cuaderno Jupyter válido o supera los límites."""


@dataclass
class Imagen:
    mime: str
    datos: bytes = field(repr=False)
    origen: str  # "markdown", "adjunto" o "salida"

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.datos).hexdigest()

    @property
    def extension(self) -> str:
        return EXTENSIONES.get(self.mime, "bin")


@dataclass
class Celda:
    indice: int
    id: str | None
    tipo: str  # "markdown", "code" o "raw"
    fuente: str  # texto con las imágenes sustituidas por marcadores
    salidas: list[str] = field(default_factory=list)
    imagenes: list[Imagen] = field(default_factory=list)
    tiene_error: bool = False

    @property
    def es_codigo(self) -> bool:
        return self.tipo == "code"

    @property
    def es_markdown(self) -> bool:
        return self.tipo == "markdown"

    @property
    def vacia(self) -> bool:
        return not self.fuente.strip()


@dataclass
class Cuaderno:
    ruta: Path | None
    sha256: str
    celdas: list[Celda]
    lenguaje: str | None = None
    avisos: list[str] = field(default_factory=list)
    huella_contenido: str = ""


def _texto(valor) -> str:
    if valor is None:
        return ""
    if isinstance(valor, list):
        return "".join(str(v) for v in valor)
    return str(valor)


def _decodificar(b64: str) -> bytes | None:
    limpio = re.sub(r"\s+", "", b64)
    if len(limpio) * 3 // 4 > MAX_BYTES_IMAGEN:
        return None
    try:
        return base64.b64decode(limpio, validate=True)
    except (binascii.Error, ValueError):
        return None


def _truncar(texto: str, limite: int = MAX_TEXTO_SALIDA) -> str:
    if len(texto) <= limite:
        return texto
    return texto[:limite] + f"\n[... salida truncada: {len(texto) - limite} caracteres omitidos]"


def _procesar_markdown(fuente: str, adjuntos: dict, imagenes: list[Imagen], avisos: list[str]) -> str:
    """Sustituye imágenes incrustadas por marcadores y las guarda en ``imagenes``."""

    def registrar(mime: str, datos: bytes | None, origen: str) -> str:
        if datos is None:
            avisos.append("imagen incrustada ilegible o demasiado grande")
            return "[imagen ilegible]"
        imagenes.append(Imagen(mime=mime, datos=datos, origen=origen))
        return f"[imagen {len(imagenes)}]"

    def sustituir_md(m: re.Match) -> str:
        url = m.group("url")
        if url.startswith("attachment:"):
            nombre = url.split(":", 1)[1]
            adjunto = adjuntos.get(nombre) if isinstance(adjuntos, dict) else None
            if isinstance(adjunto, dict):
                for mime in MIME_IMAGEN:
                    if mime in adjunto:
                        return registrar(mime, _decodificar(_texto(adjunto[mime])), "adjunto")
            return "[imagen adjunta no encontrada]"
        d = _RE_DATA_URI.match(url)
        if not d:
            return "[imagen no soportada]"
        return registrar(d.group("mime"), _decodificar(d.group("b64")), "markdown")

    fuente = _RE_IMAGEN_MD.sub(sustituir_md, fuente)
    # data URIs que no estén en sintaxis Markdown (p. ej. <img src="data:...">)
    return _RE_DATA_URI.sub(lambda d: registrar(d.group("mime"), _decodificar(d.group("b64")), "markdown"), fuente)


def _procesar_salidas(salidas: list, celda: Celda) -> None:
    for salida in salidas:
        if not isinstance(salida, dict):
            continue
        tipo = salida.get("output_type")
        if tipo == "stream":
            celda.salidas.append(_truncar(_texto(salida.get("text"))))
        elif tipo in ("execute_result", "display_data"):
            datos = salida.get("data") or {}
            if not isinstance(datos, dict):
                continue
            for mime in MIME_IMAGEN:
                if mime in datos:
                    contenido = _texto(datos[mime])
                    binario = contenido.encode() if mime == "image/svg+xml" else _decodificar(contenido)
                    if binario is not None:
                        celda.imagenes.append(Imagen(mime=mime, datos=binario, origen="salida"))
                    break
            else:
                if "text/plain" in datos:
                    celda.salidas.append(_truncar(_texto(datos["text/plain"])))
        elif tipo == "error":
            celda.tiene_error = True
            traza = _RE_ANSI.sub("", "\n".join(_texto(t) for t in salida.get("traceback") or []))
            resumen = f"{_texto(salida.get('ename'))}: {_texto(salida.get('evalue'))}"
            celda.salidas.append(_truncar(traza or resumen))


_CAMPOS_SALIDA = ("output_type", "name", "text", "data", "ename", "evalue", "traceback")


def huella_contenido(nb: dict) -> str:
    """SHA-256 de lo que escribió y ejecutó el alumno: tipo, fuente y salidas de cada celda.

    Ignora metadatos del cuaderno y de las celdas, ids de celda, números de
    ejecución y metadatos de las salidas: es lo que suele reescribir un editor
    (Jupyter, VS Code, Colab) al abrir y guardar un cuaderno sin cambiar respuestas.
    """
    celdas = []
    for c in nb.get("cells", []):
        if not isinstance(c, dict):
            continue
        salidas = []
        for o in c.get("outputs") or []:
            if not isinstance(o, dict):
                continue
            salida = {}
            for k in _CAMPOS_SALIDA:
                if k not in o:
                    continue
                v = o[k]
                if k == "data" and isinstance(v, dict):
                    v = {m: _texto(d) for m, d in v.items()}
                elif k in ("text", "traceback"):
                    v = _texto(v) if k == "text" else [_texto(t) for t in (v or [])]
                salida[k] = v
            salidas.append(salida)
        celdas.append([c.get("cell_type"), _texto(c.get("source")), salidas,
                       sorted((c.get("attachments") or {}).items()) if isinstance(c.get("attachments"), dict) else []])
    canonico = json.dumps(celdas, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonico.encode("utf-8")).hexdigest()


def leer_cuaderno(contenido: bytes, ruta: Path | None = None, *, tamano_maximo: int = TAMANO_MAXIMO_BYTES) -> Cuaderno:
    """Analiza los bytes de un .ipynb sin ejecutar nada."""
    if len(contenido) > tamano_maximo:
        raise CuadernoInvalido(f"el cuaderno ocupa {len(contenido)} bytes (máximo {tamano_maximo})")
    try:
        nb = json.loads(contenido.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise CuadernoInvalido(f"no es un JSON válido: {e}") from e
    if not isinstance(nb, dict) or not isinstance(nb.get("cells"), list):
        raise CuadernoInvalido("falta la lista 'cells' (¿formato nbformat 3 o archivo no Jupyter?)")
    if nb.get("nbformat") != 4:
        raise CuadernoInvalido(f"versión nbformat no soportada: {nb.get('nbformat')!r} (se requiere 4)")
    if len(nb["cells"]) > MAX_CELDAS:
        raise CuadernoInvalido(f"demasiadas celdas ({len(nb['cells'])})")

    avisos: list[str] = []
    celdas: list[Celda] = []
    for i, c in enumerate(nb["cells"]):
        if not isinstance(c, dict):
            avisos.append(f"celda {i} ignorada: estructura no válida")
            continue
        tipo = c.get("cell_type")
        tipo = tipo if tipo in ("markdown", "code", "raw") else "raw"
        cid = c.get("id") if isinstance(c.get("id"), str) else None
        celda = Celda(indice=i, id=cid, tipo=tipo, fuente="")
        fuente = _texto(c.get("source"))
        if tipo == "markdown":
            fuente = _procesar_markdown(fuente, c.get("attachments") or {}, celda.imagenes, avisos)
        else:
            # el código no debería contener imágenes, pero se neutralizan igualmente
            fuente = _RE_DATA_URI.sub("[datos base64 omitidos]", fuente)
        celda.fuente = fuente
        if tipo == "code" and isinstance(c.get("outputs"), list):
            _procesar_salidas(c["outputs"], celda)
        celdas.append(celda)

    meta = nb.get("metadata") if isinstance(nb.get("metadata"), dict) else {}
    lenguaje = (meta.get("language_info") or {}).get("name") if isinstance(meta.get("language_info"), dict) else None
    return Cuaderno(
        ruta=ruta,
        sha256=hashlib.sha256(contenido).hexdigest(),
        celdas=celdas,
        lenguaje=lenguaje,
        huella_contenido=huella_contenido(nb),
        avisos=avisos,
    )


def cargar_cuaderno(ruta: str | Path, *, tamano_maximo: int = TAMANO_MAXIMO_BYTES) -> Cuaderno:
    ruta = Path(ruta)
    tam = ruta.stat().st_size
    if tam > tamano_maximo:
        raise CuadernoInvalido(f"{ruta.name}: {tam} bytes (máximo {tamano_maximo})")
    return leer_cuaderno(ruta.read_bytes(), ruta, tamano_maximo=tamano_maximo)
