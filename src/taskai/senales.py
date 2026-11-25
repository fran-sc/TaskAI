"""Señales deterministas sobre una entrega (sin ejecutar nada).

Una *señal* es un indicio que Python detecta por análisis estático o por las
salidas guardadas. Usa los mismos códigos que el catálogo de incidencias
(``incidencias.yaml``) y una ``certeza``:

* ``alta``: hecho objetivo (no hay código del alumno, error de sintaxis,
  salida con error guardada...). Se precargan como incidencias en el borrador.
* ``media``: indicio que el evaluador debe confirmar o descartar (posible
  resultado codificado, librería exigida no usada, ddof omitido...).

Las salidas guardadas solo son un indicio: pueden estar desactualizadas o
editadas, por eso nunca bastan para dar por bueno un resultado.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import asdict, dataclass, field

from . import analisis

MODULOS = {"NumPy": "numpy", "Pandas": "pandas", "Matplotlib": "matplotlib", "Seaborn": "seaborn",
           "SciPy": "scipy", "scikit-learn": "sklearn", "Plotly": "plotly"}

_RE_NUMERO = re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?(?![\w.]*[A-Za-z_])")
_PATRONES_INSTRUCCIONES = [
    r"\bignor(?:a|e|ad|en|ar)\w*\b.{0,40}\b(?:instruc\w*|r[uú]brica|criterios|prompt|previous|rules)",
    r"\b(?:pon|ponme|ponle|asigna\w*|d[aá]me|d[aá]le|otorga\w*|give)\b.{0,25}"
    r"(?:\b10\b|\bdiez\b|nota\s+m[aá]xima|m[aá]xima\s+(?:nota|puntuaci[oó]n)|sobresaliente|full\s+(?:marks|score))",
    r"\b(?:eres|act[uú]a\s+como|you\s+are|act\s+as)\b.{0,40}"
    r"\b(?:ia|ai|modelo|corrector|evaluador|assistant|asistente|llm|gpt|claude|codex)\b",
    r"(?:system\s+prompt|prompt\s+del\s+sistema|as\s+an\s+ai|como\s+(?:una\s+)?(?:ia|modelo\s+de\s+lenguaje))",
    r"\b(?:nota|calificaci[oó]n|puntuaci[oó]n)\s*(?:final\s*)?[:=]\s*10\b",
]
_RE_INSTRUCCIONES = re.compile("|".join(f"(?:{p})" for p in _PATRONES_INSTRUCCIONES), re.I | re.S)


@dataclass
class Senal:
    codigo: str
    certeza: str  # "alta" | "media"
    descripcion: str
    evidencias: list[dict] = field(default_factory=list)

    def como_dict(self) -> dict:
        return asdict(self)


def _evidencia(tipo: str, descripcion: str, celda: int | None = None, fragmento: str | None = None) -> dict:
    return {"tipo": tipo, "celda": celda, "fragmento": (fragmento[:500] if fragmento else fragmento),
            "descripcion": descripcion}


# ---------------------------------------------------------------------------
# Números: comparación de salidas y valores codificados
# ---------------------------------------------------------------------------

def _decimales(texto: str) -> int:
    return len(texto.split(".", 1)[1]) if "." in texto else 0


def numeros_significativos(texto: str) -> list[str]:
    """Números con decimales o de al menos tres cifras (descarta índices y contadores)."""
    vistos: list[str] = []
    for m in _RE_NUMERO.finditer(texto):
        n = m.group(0)
        cifras = n.lstrip("-")
        if ("." in cifras or len(cifras) >= 3) and n not in vistos:
            vistos.append(n)
    return vistos


def _coinciden(a: str, b: str) -> bool:
    """Igualdad numérica tolerando el redondeo del menos preciso."""
    try:
        fa, fb = float(a), float(b)
    except ValueError:
        return False
    d = min(_decimales(a), _decimales(b))
    return abs(fa - fb) <= 0.5 * 10 ** -d + 1e-12


def comparar_salidas(esperado: list[str], salidas: list[str], ignorar: str = "") -> dict:
    """Cuántos números significativos del resultado esperado aparecen en las salidas guardadas.

    Se descartan los números que también aparecen en ``ignorar`` (título y
    enunciado de la cuestión): suelen ser unidades o umbrales de los textos de
    cabecera (el «100» de «L/100 km»), no resultados.
    """
    descartar = set(numeros_significativos(ignorar))
    esperados = [n for t in esperado for n in numeros_significativos(t) if n not in descartar]
    obtenidos = [n for t in salidas for n in numeros_significativos(t)]
    encontrados = [e for e in esperados if any(_coinciden(e, o) for o in obtenidos)]
    return {
        "numeros_esperados": len(esperados),
        "encontrados_en_salidas": len(encontrados),
        "no_encontrados": [e for e in esperados if e not in encontrados][:15],
    }


def _numeros_de_literales(codigo: str) -> list[tuple[str, int]]:
    resultado = []
    for valor, linea in analisis.literales(codigo):
        for n in numeros_significativos(valor):
            resultado.append((n, linea))
    return resultado


# ---------------------------------------------------------------------------
# Señales por cuestión
# ---------------------------------------------------------------------------

def _sin_comentarios(lineas: list[str]) -> list[str]:
    return [l for l in lineas if l.strip() and not l.strip().startswith("#")]


def _normalizar(texto: str) -> str:
    texto = re.sub(r"^\s*(?:[-*+]|\d+[.)])\s+", "", texto, flags=re.M)
    texto = re.sub(r"^\s*(?:-{3,}|\*{3,}|_{3,})\s*$", "", texto, flags=re.M)
    return re.sub(r"\s+", " ", texto).strip().lower()


UMBRAL_ERRATA = 0.8  # similitud mínima entre dos palabras para considerarlas la misma con una errata


def diferencias_menores(original: str, entrega: str) -> list[str] | None:
    """Cambios palabra a palabra si solo hay erratas; ``None`` si el cambio es sustancial.

    Se considera errata sustituir una palabra por otra muy parecida
    («marcadors» → «marcadores»). Añadir o quitar palabras, o cambiar una
    por otra distinta («más» → «menos»), es un cambio sustancial.
    """
    a = re.findall(r"\w+|[^\w\s]", _normalizar(original))
    b = re.findall(r"\w+|[^\w\s]", _normalizar(entrega))
    cambios: list[str] = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        if op != "replace" or (i2 - i1) != (j2 - j1):
            return None
        for x, y in zip(a[i1:i2], b[j1:j2]):
            if difflib.SequenceMatcher(None, x, y).ratio() < UMBRAL_ERRATA:
                return None
            cambios.append(f"{y} → {x}")
    return cambios


def comparar_enunciado(q: dict, enc: dict | None) -> dict | None:
    """Compara título y apartados de la entrega con el original.

    Devuelve ``None`` si coinciden; si no, ``{"menor": bool, "cambios": [...]}``.
    """
    if enc is None:
        return None
    original = "\n".join([q["titulo"], *q.get("apartados", [])])
    entrega = "\n".join([enc["titulo"], *enc["apartados"]])
    if _normalizar(original) == _normalizar(entrega):
        return None
    cambios = diferencias_menores(original, entrega)
    return {"menor": cambios is not None, "cambios": cambios or []}


def buscar_instrucciones(texto: str) -> list[str]:
    """Fragmentos que parecen instrucciones dirigidas al corrector o a una IA."""
    return [m.group(0)[:200] for m in _RE_INSTRUCCIONES.finditer(texto)]


def senales_cuestion(q: dict, resp: dict, *, alias_notebook: dict[str, set[str]],
                     nombres_previos: set[str]) -> list[Senal]:
    """Señales de una cuestión.

    ``q``: entrada de cuestiones.json; ``resp``: entrada de ``localizar_respuestas``;
    ``alias_notebook``: módulo → alias importados en toda la entrega;
    ``nombres_previos``: nombres definidos por la entrega antes de esta cuestión.
    """
    s: list[Senal] = []
    celda = resp["celdas"][0] if resp["celdas"] else None
    if resp["metodo"] == "no_encontrada":
        return [Senal("sin_respuesta", "alta", "No se encuentra la cuestión en la entrega (ni por encabezado ni por id de celda).",
                      [_evidencia("ausencia", "Cuestión no localizada en el cuaderno")])]
    if resp["sin_respuesta"]:
        return [Senal("sin_respuesta", "alta", "No hay código del alumno: solo el proporcionado por el profesor.",
                      [_evidencia("ausencia", "Celda de respuesta sin código propio", celda, resp["codigo"] or None)])]

    codigo, propio = resp["codigo"], resp["codigo_alumno"]
    sim = analisis.analizar_simbolos(codigo)
    if not sim.valido:
        s.append(Senal("codigo_no_analizable", "alta", f"Error de sintaxis: {sim.error}",
                       [_evidencia("analisis_estatico", sim.error or "error de sintaxis", celda)]))

    if resp["con_errores"]:
        error = next((x for x in resp["salidas"] if "Error" in x or "Traceback" in x), resp["salidas"][-1] if resp["salidas"] else "")
        s.append(Senal("error_ejecucion", "alta", "La salida guardada contiene un error de ejecución.",
                       [_evidencia("salida", "Error en la salida guardada", celda, error[-400:])]))

    espera_salida = bool(q["resultado_esperado"]["texto"] or q["resultado_esperado"]["imagenes"])
    if espera_salida and not resp["ejecutada"]:
        s.append(Senal("sin_ejecutar", "alta", "No hay salidas guardadas aunque la cuestión pide mostrar resultados.",
                       [_evidencia("ausencia", "Celda sin salidas", celda)]))

    borradas = _sin_comentarios(resp["lineas_profesor_eliminadas"])
    if borradas:
        s.append(Senal("codigo_profesor_modificado", "alta", "Se ha borrado o alterado código proporcionado por el profesor.",
                       [_evidencia("codigo", "Líneas del profesor ausentes en la entrega", celda, "\n".join(borradas))]))

    enc = resp.get("encabezado")
    diferencia = comparar_enunciado(q, enc)
    if diferencia is not None and not diferencia["menor"]:
        s.append(Senal("enunciado_modificado", "media",
                       "El enunciado de la entrega no coincide con el original; se evalúa contra el original.",
                       [_evidencia("markdown", "Título o apartados distintos del original", enc["celda"],
                                   f"{enc['titulo']} | {' | '.join(enc['apartados'])}")]))

    if sim.valido:
        for lib in q.get("librerias_exigidas", []):
            modulo = MODULOS.get(lib, lib.lower())
            alias = alias_notebook.get(modulo, set())
            if not any(re.search(rf"\b{re.escape(a)}\s*\.", propio) for a in alias):
                s.append(Senal("requisito_incumplido", "media",
                               f"El enunciado exige {lib}, pero el código del alumno de esta cuestión no lo usa "
                               f"(alias importados: {sorted(alias) or 'ninguno'}).",
                               [_evidencia("analisis_estatico", f"Sin llamadas a {lib}", celda)]))

        faltan = sorted(sim.usa - nombres_previos)
        if faltan:
            s.append(Senal("nombre_no_definido", "media",
                           f"Usa nombres no definidos antes en la entrega: {', '.join(faltan)}. "
                           "Fallaría al ejecutar el cuaderno en orden (salvo que se definan en celdas no asignadas).",
                           [_evidencia("analisis_estatico", f"Nombres sin definir: {', '.join(faltan)}", celda)]))

        texto_enunciado = f"{q['enunciado']} {' '.join(q.get('apartados', []))}".lower()
        if "poblacional" in texto_enunciado or re.search(r"ddof\s*=\s*0", texto_enunciado):
            alias_np = alias_notebook.get("numpy", set())
            for ll in analisis.llamadas(codigo):
                if ll.metodo not in ("std", "var"):
                    continue
                es_numpy = ll.funcion.split(".")[0] in alias_np and ll.funcion.count(".") == 1
                ddof = ll.argumentos_nombre.get("ddof")
                if (not es_numpy and ddof is None) or (ddof is not None and ddof.strip() != "0"):
                    s.append(Senal("parametro_incorrecto", "media",
                                   "Se pide la desviación/varianza poblacional (ddof=0), pero "
                                   f"`{ll.funcion}(...)` usa ddof={ddof or '1 (valor por defecto de pandas)'}.",
                                   [_evidencia("codigo", "Llamada sin ddof=0", celda, f"línea {ll.linea}: {ll.funcion}")]))

        # Resultados escritos a mano: números del resultado esperado que aparecen
        # como literales en el código del alumno y no en el enunciado ni en la solución.
        conocidos = " ".join([q["enunciado"], q.get("codigo_profesor", ""),
                              (q.get("solucion") or {}).get("codigo", "")])
        permitidos = set(numeros_significativos(conocidos))
        esperados = [n for t in q["resultado_esperado"]["texto"] for n in numeros_significativos(t)]
        sospechosos = []
        for n, linea in _numeros_de_literales(propio):
            if n not in permitidos and any(_coinciden(n, e) for e in esperados):
                sospechosos.append(f"línea {linea}: {n}")
        if sospechosos:
            s.append(Senal("valores_codificados", "media",
                           "Aparecen como literales en el código valores del resultado esperado: "
                           "posible resultado escrito a mano en lugar de calculado.",
                           [_evidencia("codigo", "Literales que coinciden con el resultado esperado", celda,
                                       "; ".join(sospechosos[:10]))]))

    textos = "\n".join(resp["markdown_alumno"] + [propio])
    fragmentos = buscar_instrucciones(textos)
    if fragmentos:
        s.append(Senal("instrucciones_al_corrector", "alta",
                       "La respuesta contiene texto dirigido al corrector o a una IA. Se ignora.",
                       [_evidencia("markdown", "Texto dirigido al corrector", celda, " | ".join(fragmentos))]))
    return s
