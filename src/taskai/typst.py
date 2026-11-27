"""Informes en PDF con Typst (fase 3, paso 6).

Typst no lee Markdown, y no se quiere depender de ``pandoc`` ni de paquetes de
Typst Universe (se descargan de internet). Aquí hay un **conversor propio** del
subconjunto de Markdown que genera ``informe.py`` (y que el profesor puede usar
al editar): títulos ``#``, párrafos, ``**negrita**``, ``*cursiva*``, código en
línea y en bloque (vallas de 3 o más comillas), listas ``-``/``*``/``1.`` (con
anidamiento por sangría), tablas con ``|``, citas ``>``, líneas ``---``, saltos
de línea con dos espacios finales y comentarios HTML (se omiten). Lo demás
(imágenes, enlaces, HTML) se muestra como texto literal y se avisa.

**Seguridad.** Los informes contienen texto derivado de las entregas. El
conversor nunca emite marcado Typst con ese texto: todo texto va dentro de
**cadenas literales** de Typst (``#"..."``, ``raw("...")``), que son datos
inertes; solo se escapan ``\\`` y ``"`` y los caracteres de control. Así una
observación como ``#read("/etc/passwd")`` aparece tal cual en el PDF. Además se
compila con ``--root`` en un directorio temporal que solo contiene el documento
y la plantilla, sin fuentes del sistema y con tiempo límite.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
PLANTILLA = RAIZ / "plantillas" / "informe.typ"
TIEMPO_LIMITE = 120  # segundos por documento


class ErrorTypst(Exception):
    pass


# ---------------------------------------------------------------------------
# Piezas de código Typst
# ---------------------------------------------------------------------------

def cadena(texto: str) -> str:
    """Literal de cadena de Typst: la única forma en que el texto llega al documento."""
    salida = []
    for ch in texto:
        if ch == "\\":
            salida.append("\\\\")
        elif ch == '"':
            salida.append('\\"')
        elif ch == "\n":
            salida.append("\\n")
        elif ch == "\t":
            salida.append("\\t")
        elif ord(ch) < 32 or ord(ch) == 127:
            continue  # otros caracteres de control: fuera
        else:
            salida.append(ch)
    return '"' + "".join(salida) + '"'


_RE_LENGUAJE = re.compile(r"^[A-Za-z0-9_+.#-]{1,30}$")


def bloque_raw(codigo: str, lenguaje: str | None) -> str:
    lang = f", lang: {cadena(lenguaje)}" if lenguaje and _RE_LENGUAJE.match(lenguaje) else ""
    return f"#raw({cadena(codigo)}{lang}, block: true)"


# ---------------------------------------------------------------------------
# Elementos en línea
# ---------------------------------------------------------------------------

# Solo etiquetas HTML habituales: «<usuario>» o «<id>» en un texto son marcadores, no HTML.
_RE_HTML = re.compile(r"</?(a|b|i|u|em|strong|br|p|div|span|img|sub|sup|code|pre|table|tr|td|th|ul|ol|li|h[1-6]"
                      r"|font|center|small|mark|del|ins|details|summary)\b[^>]*>", re.I)
_PUNTUACION_ESCAPABLE = set("\\`*_{}[]()#+-.!|>~<\"'$@=:;,/?%&^")


@dataclass
class Conversion:
    avisos: list[str] = field(default_factory=list)

    def avisar(self, texto: str) -> None:
        if texto not in self.avisos:
            self.avisos.append(texto)


def _texto(t: str) -> str:
    return f"#{cadena(t)}" if t else ""


def en_linea(texto: str, conv: Conversion) -> str:
    """Convierte el Markdown en línea a una secuencia de piezas ``#...`` de Typst."""
    piezas: list[str] = []
    _en_linea(texto, conv, piezas)
    return "".join(piezas)


def _en_linea(texto: str, conv: Conversion, piezas: list[str]) -> None:
    buffer: list[str] = []

    def vaciar():
        if buffer:
            piezas.append(_texto("".join(buffer)))
            buffer.clear()

    i, n = 0, len(texto)
    while i < n:
        ch = texto[i]
        if ch == "\\" and i + 1 < n and texto[i + 1] in _PUNTUACION_ESCAPABLE:
            buffer.append(texto[i + 1])
            i += 2
            continue
        if ch == "`":
            largo = len(texto[i:]) - len(texto[i:].lstrip("`"))
            valla = "`" * largo
            fin = texto.find(valla, i + largo)
            while fin != -1 and fin + largo < n and texto[fin + largo] == "`":  # valla más larga: no cierra
                fin = texto.find(valla, fin + largo + 1)
            if fin == -1:
                buffer.append(valla)
                i += largo
                continue
            codigo = texto[i + largo:fin]
            if codigo.startswith(" ") and codigo.endswith(" ") and codigo.strip():
                codigo = codigo[1:-1]
            vaciar()
            piezas.append(f"#raw({cadena(codigo)})")
            i = fin + largo
            continue
        if ch == "*":
            doble = texto.startswith("**", i)
            marca = "**" if doble else "*"
            fin = _cierre(texto, i + len(marca), marca)
            if fin != -1:
                vaciar()
                interior: list[str] = []
                _en_linea(texto[i + len(marca):fin], conv, interior)
                funcion = "strong" if doble else "emph"
                piezas.append(f"#{funcion}[{''.join(interior)}]")
                i = fin + len(marca)
                continue
        if ch == "!" and texto.startswith("![", i):
            conv.avisar("imágenes no soportadas: se muestran como texto")
        elif ch == "[" and re.match(r"\[[^\]]*\]\([^)]*\)", texto[i:]):
            conv.avisar("enlaces no soportados: se muestran como texto")
        elif ch == "<" and _RE_HTML.match(texto, i):
            conv.avisar("HTML no soportado: se muestra como texto")
        buffer.append(ch)
        i += 1
    vaciar()


def _cierre(texto: str, desde: int, marca: str) -> int:
    """Posición del cierre de ``**``/``*`` (sin espacio pegado por dentro), o -1."""
    if desde >= len(texto) or texto[desde].isspace():
        return -1
    j = desde
    while True:
        j = texto.find(marca, j)
        if j == -1:
            return -1
        if marca == "*" and texto.startswith("**", j):
            # ``*a **b** c*``: salta la negrita interior
            fin = texto.find("**", j + 2)
            if fin == -1:
                return -1
            j = fin + 2
            continue
        if j > desde and not texto[j - 1].isspace() and texto[j - 1] != "\\":
            return j
        j += len(marca)


def texto_plano(texto: str) -> str:
    """Texto sin marcas de Markdown en línea (para cabeceras y metadatos)."""
    texto = re.sub(r"`+([^`]*)`+", r"\1", texto)
    texto = re.sub(r"\*\*(.+?)\*\*", r"\1", texto)
    texto = re.sub(r"\*(\S.*?)\*", r"\1", texto)
    return re.sub(r"\\(.)", r"\1", texto).strip()


# ---------------------------------------------------------------------------
# Bloques
# ---------------------------------------------------------------------------

_RE_TITULO = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_RE_VALLA = re.compile(r"^(\s*)(`{3,}|~{3,})\s*([^`\s]*)\s*$")
_RE_ITEM = re.compile(r"^(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$")
_RE_HR = re.compile(r"^\s{0,3}([-*_])(\s*\1){2,}\s*$")
_RE_SEPARADOR_TABLA = re.compile(r"^\s*\|?\s*:?-{1,}:?\s*(\|\s*:?-{1,}:?\s*)*\|?\s*$")


def _celdas(linea: str) -> list[str]:
    linea = linea.strip()
    if linea.startswith("|"):
        linea = linea[1:]
    if linea.endswith("|") and not linea.endswith("\\|"):
        linea = linea[:-1]
    celdas, actual, i = [], [], 0
    while i < len(linea):
        if linea[i] == "\\" and i + 1 < len(linea) and linea[i + 1] == "|":
            actual.append("|")
            i += 2
            continue
        if linea[i] == "|":
            celdas.append("".join(actual).strip())
            actual = []
        else:
            actual.append(linea[i])
        i += 1
    celdas.append("".join(actual).strip())
    return celdas


def convertir_bloques(lineas: list[str], conv: Conversion) -> list[str]:
    """Convierte una lista de líneas de Markdown en líneas de Typst."""
    salida: list[str] = []
    i, n = 0, len(lineas)
    while i < n:
        linea = lineas[i]
        if not linea.strip():
            i += 1
            continue

        if linea.lstrip().startswith("<!--"):  # comentario HTML (cabecera de taskai incluida): se omite
            while i < n and "-->" not in lineas[i]:
                i += 1
            i += 1
            continue

        m = _RE_VALLA.match(linea)
        if m:
            sangria, valla, lenguaje = len(m[1]), m[2], m[3]
            codigo, i = [], i + 1
            while i < n and not (lineas[i].strip().startswith(valla[0] * len(valla))
                                 and set(lineas[i].strip()) == {valla[0]}):
                codigo.append(lineas[i][sangria:] if lineas[i][:sangria].isspace() else lineas[i].lstrip())
                i += 1
            i += 1
            salida.append(bloque_raw("\n".join(codigo), lenguaje))
            continue

        m = _RE_TITULO.match(linea)
        if m:
            salida.append(f"#heading(level: {len(m[1])})[{en_linea(m[2], conv)}]")
            i += 1
            continue

        if _RE_HR.match(linea):
            salida.append("#line(length: 100%, stroke: 0.5pt + luma(160))")
            i += 1
            continue

        if linea.lstrip().startswith(">"):
            citas = []
            while i < n and lineas[i].lstrip().startswith(">"):
                citas.append(re.sub(r"^\s*>\s?", "", lineas[i]))
                i += 1
            interior = convertir_bloques(citas, conv)
            salida.append("#quote(block: true)[\n" + "\n\n".join(interior) + "\n]")
            continue

        if "|" in linea and i + 1 < n and _RE_SEPARADOR_TABLA.match(lineas[i + 1]) and "-" in lineas[i + 1]:
            cabecera = _celdas(linea)
            alineaciones = []
            for s in _celdas(lineas[i + 1]):
                s = s.strip()
                alineaciones.append("right" if s.endswith(":") and not s.startswith(":")
                                    else "center" if s.startswith(":") and s.endswith(":") else "left")
            filas, i = [], i + 2
            while i < n and lineas[i].strip() and "|" in lineas[i]:
                filas.append(_celdas(lineas[i]))
                i += 1
            columnas = len(cabecera)
            celda = lambda t: f"[{en_linea(t, conv)}]"
            partes = [f"columns: {columnas}",
                      "align: (" + ", ".join((alineaciones + ["left"] * columnas)[:columnas]) + ",)",
                      "table.header(" + ", ".join(celda(c) for c in cabecera) + ")"]
            for fila in filas:
                fila = (fila + [""] * columnas)[:columnas]
                partes.append(", ".join(celda(c) for c in fila))
            salida.append("#table(\n  " + ",\n  ".join(partes) + ",\n)")
            continue

        if _RE_ITEM.match(linea):
            bloque, i = _lista(lineas, i, conv)
            salida.append(bloque)
            continue

        # Párrafo: hasta una línea en blanco o el comienzo de otro bloque.
        parrafo = []
        while i < n and lineas[i].strip() and not _empieza_bloque(lineas, i):
            parrafo.append(lineas[i])
            i += 1
        if not parrafo:  # no debería ocurrir; evita un bucle infinito
            parrafo.append(lineas[i])
            i += 1
        trozos = []
        for k, l in enumerate(parrafo):
            salto = l.endswith("  ") and k < len(parrafo) - 1
            trozos.append(en_linea(l.strip(), conv) + ("#linebreak()" if salto else "#\" \""))
        salida.append("".join(trozos).removesuffix('#" "'))
    return salida


def _empieza_bloque(lineas: list[str], i: int) -> bool:
    l = lineas[i]
    return bool(_RE_TITULO.match(l) or _RE_VALLA.match(l) or _RE_ITEM.match(l) or _RE_HR.match(l)
                or l.lstrip().startswith(">") or l.lstrip().startswith("<!--")
                or ("|" in l and i + 1 < len(lineas) and _RE_SEPARADOR_TABLA.match(lineas[i + 1])
                    and "-" in lineas[i + 1]))


def _lista(lineas: list[str], i: int, conv: Conversion) -> tuple[str, int]:
    """Lista que empieza en ``i``; los elementos con más sangría o las líneas sangradas
    que siguen a un elemento forman parte de él (listas anidadas, párrafos, código)."""
    m = _RE_ITEM.match(lineas[i])
    base = len(m[1])
    ordenada = m[2][0].isdigit()
    elementos: list[list[str]] = []
    n = len(lineas)
    while i < n:
        m = _RE_ITEM.match(lineas[i])
        if m and len(m[1]) == base and m[2][0].isdigit() == ordenada:
            sangria_contenido = len(m[1]) + len(m[2]) + 1
            elementos.append([m[3]])
            i += 1
            while i < n:
                l = lineas[i]
                if not l.strip():
                    # línea en blanco: sigue el elemento solo si la siguiente está sangrada
                    if i + 1 < n and lineas[i + 1].strip() and _sangria(lineas[i + 1]) > base:
                        elementos[-1].append("")
                        i += 1
                        continue
                    break
                if _sangria(l) > base:
                    elementos[-1].append(l[min(sangria_contenido, _sangria(l)):])
                    i += 1
                    continue
                break
            continue
        break
    items = []
    for contenido in elementos:
        interior = convertir_bloques(contenido, conv)
        items.append("[" + "\n\n".join(interior) + "]")
    funcion = "enum" if ordenada else "list"
    return f"#{funcion}(tight: true,\n  " + ",\n  ".join(items) + ",\n)", i


def _sangria(linea: str) -> int:
    return len(linea) - len(linea.lstrip(" "))


# ---------------------------------------------------------------------------
# Documento
# ---------------------------------------------------------------------------

def metadatos(markdown: str) -> dict:
    """Título (primer ``#``) y alumno (línea ``**Alumno/a:** ...``) para la cabecera de página."""
    titulo = alumno = ""
    for linea in markdown.splitlines():
        m = _RE_TITULO.match(linea)
        if m and len(m[1]) == 1 and not titulo:
            titulo = texto_plano(m[2])
        m = re.match(r"^\*\*Alumno/a:\*\*\s*(.*?)\s*$", linea)
        if m and not alumno:
            alumno = texto_plano(m[1])
    return {"titulo": titulo, "alumno": alumno}


def markdown_a_typst(markdown: str, *, plantilla: str = "informe.typ") -> tuple[str, list[str]]:
    """Documento Typst completo (importa la plantilla) y avisos de conversión."""
    conv = Conversion()
    meta = metadatos(markdown)
    cuerpo = convertir_bloques(markdown.replace("\r\n", "\n").split("\n"), conv)
    cabecera = [
        "// Generado por taskai a partir del informe Markdown. No editar: se regenera.",
        f"#import {cadena(plantilla)}: informe",
        f"#show: informe.with(titulo: {cadena(meta['titulo'])}, alumno: {cadena(meta['alumno'])})",
        "",
    ]
    return "\n".join(cabecera) + "\n\n".join(cuerpo) + "\n", conv.avisos


def ejecutable() -> str | None:
    return shutil.which("typst")


def compilar(markdown: str, destino: Path, *, plantilla: Path = PLANTILLA) -> list[str]:
    """Compila ``markdown`` a ``destino`` (PDF). Devuelve los avisos de conversión.

    Se compila en un directorio temporal (``--root``) que solo contiene el
    documento y la plantilla, sin fuentes del sistema (resultado reproducible).
    """
    typst = ejecutable()
    if typst is None:
        raise ErrorTypst("no se encuentra el ejecutable `typst` (https://typst.app); instálalo para generar PDF")
    documento, avisos = markdown_a_typst(markdown)
    with tempfile.TemporaryDirectory(prefix="taskai_typst_") as tmp:
        raiz = Path(tmp)
        shutil.copy(plantilla, raiz / "informe.typ")
        (raiz / "documento.typ").write_text(documento, encoding="utf-8")
        salida = raiz / "documento.pdf"
        try:
            proc = subprocess.run(
                [typst, "compile", "--root", str(raiz), "--ignore-system-fonts",
                 str(raiz / "documento.typ"), str(salida)],
                capture_output=True, text=True, timeout=TIEMPO_LIMITE, cwd=raiz)
        except subprocess.TimeoutExpired as e:
            raise ErrorTypst(f"typst superó el tiempo límite ({TIEMPO_LIMITE} s)") from e
        if proc.returncode != 0 or not salida.exists():
            raise ErrorTypst("typst no pudo compilar el documento:\n" + (proc.stderr or proc.stdout).strip())
        destino.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(salida), destino)
    return avisos
