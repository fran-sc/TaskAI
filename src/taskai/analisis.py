"""Análisis estático de código Python de los cuadernos.

Solo se usa :func:`ast.parse`, que analiza sintaxis sin ejecutar nada. Sirve
para:

* deducir qué nombres y columnas define o usa cada cuestión y, con ello, las
  dependencias entre cuestiones (base para no penalizar dos veces un error
  heredado);
* detectar los archivos de datos que carga la solución;
* separar el código proporcionado por el profesor del escrito por el alumno.
"""

from __future__ import annotations

import ast
import builtins
import difflib
import re
from dataclasses import dataclass, field

_IGNORADOS = set(dir(builtins)) | {"display", "get_ipython", "In", "Out", "_", "__", "___"}
_RE_ARCHIVO_DATOS = re.compile(r"""['"]([^'"\n]+\.(?:csv|tsv|xlsx?|json|parquet|txt))['"]""", re.I)


@dataclass
class Simbolos:
    define: set[str] = field(default_factory=set)
    usa: set[str] = field(default_factory=set)  # nombres leídos antes de definirse en el propio código
    columnas_definidas: set[str] = field(default_factory=set)
    cadenas: set[str] = field(default_factory=set)
    importa: set[str] = field(default_factory=set)
    valido: bool = True
    error: str | None = None


def neutralizar_magias(codigo: str) -> str:
    """Sustituye comandos mágicos de IPython (``%``, ``!``) por ``pass``."""
    lineas = []
    for linea in codigo.splitlines():
        sangria = linea[: len(linea) - len(linea.lstrip())]
        lineas.append(f"{sangria}pass" if linea.lstrip()[:1] in ("%", "!") else linea)
    return "\n".join(lineas)


class _Visitante(ast.NodeVisitor):
    """Recorre el código en orden de ejecución aproximado distinguiendo ámbitos."""

    def __init__(self, s: Simbolos):
        self.s = s
        self.ambitos: list[set[str]] = []  # ámbitos locales (funciones, comprensiones)

    # --- utilidades ---
    def _definido(self, nombre: str) -> bool:
        return nombre in self.s.define or any(nombre in a for a in self.ambitos)

    def _guardar(self, nombre: str) -> None:
        (self.ambitos[-1] if self.ambitos else self.s.define).add(nombre)

    # --- nombres ---
    def visit_Name(self, nodo: ast.Name) -> None:
        if isinstance(nodo.ctx, ast.Store):
            self._guardar(nodo.id)
        elif isinstance(nodo.ctx, ast.Load) and nodo.id not in _IGNORADOS and not self._definido(nodo.id):
            self.s.usa.add(nodo.id)

    def visit_Constant(self, nodo: ast.Constant) -> None:
        if isinstance(nodo.value, str) and len(nodo.value) <= 80:
            self.s.cadenas.add(nodo.value)

    # --- asignaciones: primero el valor, luego el destino ---
    def visit_Assign(self, nodo: ast.Assign) -> None:
        self.visit(nodo.value)
        for t in nodo.targets:
            self.visit(t)

    def visit_AnnAssign(self, nodo: ast.AnnAssign) -> None:
        if nodo.value:
            self.visit(nodo.value)
        self.visit(nodo.target)

    def visit_AugAssign(self, nodo: ast.AugAssign) -> None:
        self.visit(nodo.value)
        if isinstance(nodo.target, ast.Name):
            self.visit(ast.Name(id=nodo.target.id, ctx=ast.Load()))
        self.visit(nodo.target)

    def visit_NamedExpr(self, nodo: ast.NamedExpr) -> None:
        self.visit(nodo.value)
        self.visit(nodo.target)

    def visit_Subscript(self, nodo: ast.Subscript) -> None:
        if isinstance(nodo.ctx, ast.Store):
            clave = nodo.slice
            if isinstance(clave, ast.Constant) and isinstance(clave.value, str):
                self.s.columnas_definidas.add(clave.value)
        self.visit(nodo.value)
        self.visit(nodo.slice)

    def visit_Call(self, nodo: ast.Call) -> None:
        # df.assign(NUEVA=...) también crea columnas
        if isinstance(nodo.func, ast.Attribute) and nodo.func.attr == "assign":
            self.s.columnas_definidas.update(k.arg for k in nodo.keywords if k.arg)
        self.generic_visit(nodo)

    def visit_For(self, nodo: ast.For) -> None:
        self.visit(nodo.iter)
        self.visit(nodo.target)
        for n in nodo.body + nodo.orelse:
            self.visit(n)

    visit_AsyncFor = visit_For

    def visit_With(self, nodo: ast.With) -> None:
        for item in nodo.items:
            self.visit(item.context_expr)
            if item.optional_vars is not None:
                self.visit(item.optional_vars)
        for n in nodo.body:
            self.visit(n)

    def visit_ExceptHandler(self, nodo: ast.ExceptHandler) -> None:
        if nodo.type:
            self.visit(nodo.type)
        if nodo.name:
            self._guardar(nodo.name)
        for n in nodo.body:
            self.visit(n)

    # --- importaciones ---
    def visit_Import(self, nodo: ast.Import) -> None:
        for a in nodo.names:
            self.s.importa.add(a.name)
            self._guardar(a.asname or a.name.split(".")[0])

    def visit_ImportFrom(self, nodo: ast.ImportFrom) -> None:
        if nodo.module:
            self.s.importa.add(nodo.module)
        for a in nodo.names:
            if a.name != "*":
                self._guardar(a.asname or a.name)

    # --- ámbitos locales ---
    def _argumentos(self, args: ast.arguments) -> set[str]:
        todos = args.posonlyargs + args.args + args.kwonlyargs
        nombres = {a.arg for a in todos}
        if args.vararg:
            nombres.add(args.vararg.arg)
        if args.kwarg:
            nombres.add(args.kwarg.arg)
        return nombres

    def visit_FunctionDef(self, nodo: ast.FunctionDef) -> None:
        for d in nodo.decorator_list + nodo.args.defaults + [x for x in nodo.args.kw_defaults if x]:
            self.visit(d)
        self._guardar(nodo.name)
        self.ambitos.append(self._argumentos(nodo.args) | {nodo.name})
        for n in nodo.body:
            self.visit(n)
        self.ambitos.pop()

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Lambda(self, nodo: ast.Lambda) -> None:
        self.ambitos.append(self._argumentos(nodo.args))
        self.visit(nodo.body)
        self.ambitos.pop()

    def visit_ClassDef(self, nodo: ast.ClassDef) -> None:
        for b in nodo.bases + nodo.decorator_list:
            self.visit(b)
        self._guardar(nodo.name)
        self.ambitos.append(set())
        for n in nodo.body:
            self.visit(n)
        self.ambitos.pop()

    def _comprension(self, nodo, elementos) -> None:
        self.ambitos.append(set())
        for g in nodo.generators:
            self.visit(g.iter)
            self.visit(g.target)
            for cond in g.ifs:
                self.visit(cond)
        for e in elementos:
            self.visit(e)
        self.ambitos.pop()

    def visit_ListComp(self, nodo):
        self._comprension(nodo, [nodo.elt])

    visit_SetComp = visit_GeneratorExp = visit_ListComp

    def visit_DictComp(self, nodo):
        self._comprension(nodo, [nodo.key, nodo.value])


def analizar_simbolos(codigo: str) -> Simbolos:
    s = Simbolos()
    try:
        arbol = ast.parse(neutralizar_magias(codigo))
    except (SyntaxError, ValueError) as e:
        s.valido = False
        s.error = f"{type(e).__name__}: {getattr(e, 'msg', e)} (línea {getattr(e, 'lineno', '?')})"
        return s
    _Visitante(s).visit(arbol)
    return s


def archivos_de_datos(codigo: str) -> list[str]:
    """Rutas de archivos de datos citadas como literales en el código."""
    vistos: list[str] = []
    for m in _RE_ARCHIVO_DATOS.finditer(codigo):
        if m.group(1) not in vistos:
            vistos.append(m.group(1))
    return vistos


def calcular_dependencias(cuestiones: list[tuple[str, Simbolos]]) -> dict[str, list[str]]:
    """Para cada cuestión, las cuestiones anteriores de las que usa nombres o columnas.

    Se toma la definición más reciente de cada nombre (la que estaría vigente al
    ejecutar el cuaderno en orden).
    """
    dependencias: dict[str, list[str]] = {}
    definidor_nombre: dict[str, str] = {}
    definidor_columna: dict[str, str] = {}
    for qid, s in cuestiones:
        deps: set[str] = set()
        for nombre in s.usa:
            if nombre in definidor_nombre:
                deps.add(definidor_nombre[nombre])
        for cadena in s.cadenas:
            if cadena in definidor_columna and cadena not in s.columnas_definidas:
                deps.add(definidor_columna[cadena])
        deps.discard(qid)
        dependencias[qid] = sorted(deps)
        for nombre in s.define:
            definidor_nombre[nombre] = qid
        for col in s.columnas_definidas:
            definidor_columna[col] = qid
    return dependencias


# ---------------------------------------------------------------------------
# Código del profesor frente a código del alumno
# ---------------------------------------------------------------------------

def _normalizar_linea(linea: str) -> str:
    return re.sub(r"\s+", " ", linea.strip())


def separar_codigo_profesor(plantilla: str, respuesta: str) -> dict:
    """Clasifica cada línea de ``respuesta`` como del profesor o del alumno.

    ``plantilla`` es el código que el profesor dejó en el enunciado (BLANK).
    Las líneas de la respuesta que coinciden, en orden, con la plantilla se
    atribuyen al profesor; el resto, al alumno. Las líneas vacías se ignoran.
    Devuelve también las líneas de la plantilla que el alumno eliminó.
    """
    a = [l for l in plantilla.splitlines() if l.strip()]
    b_orig = [l for l in respuesta.splitlines() if l.strip()]
    an = [_normalizar_linea(l) for l in a]
    bn = [_normalizar_linea(l) for l in b_orig]
    origen = ["alumno"] * len(b_orig)
    eliminadas: list[str] = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, an, bn, autojunk=False).get_opcodes():
        if op == "equal":
            for j in range(j1, j2):
                origen[j] = "profesor"
        if op in ("delete", "replace"):
            eliminadas.extend(a[i1:i2])
    codigo_alumno = "\n".join(l for l, o in zip(b_orig, origen) if o == "alumno")
    return {
        "codigo_alumno": codigo_alumno,
        "lineas_profesor": [l for l, o in zip(b_orig, origen) if o == "profesor"],
        "lineas_profesor_eliminadas": eliminadas,
        "sin_respuesta": not any(
            o == "alumno" and not l.strip().startswith("#") for l, o in zip(b_orig, origen)
        ),
    }


# ---------------------------------------------------------------------------
# Resumen de llamadas y literales (para señales y para el evaluador)
# ---------------------------------------------------------------------------

@dataclass
class Llamada:
    funcion: str  # texto de la expresión llamada, p. ej. "df.groupby" o "np.std"
    metodo: str  # último componente: "groupby", "std"
    argumentos_nombre: dict[str, str]  # argumentos con nombre → texto
    linea: int


def llamadas(codigo: str, maximo: int = 200) -> list[Llamada]:
    """Llamadas a funciones/métodos en orden de aparición (vacío si no analizable)."""
    try:
        arbol = ast.parse(neutralizar_magias(codigo))
    except (SyntaxError, ValueError):
        return []
    resultado = []
    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.Call):
            try:
                texto = ast.unparse(nodo.func)
            except Exception:  # pragma: no cover - ast.unparse es robusto
                continue
            metodo = nodo.func.attr if isinstance(nodo.func, ast.Attribute) else texto
            kw = {k.arg: ast.unparse(k.value)[:60] for k in nodo.keywords if k.arg}
            resultado.append(Llamada(texto[:80], metodo, kw, getattr(nodo, "lineno", 0)))
    resultado.sort(key=lambda l: l.linea)
    return resultado[:maximo]


def literales(codigo: str) -> list[tuple[str, int]]:
    """Literales numéricos y textos (incluidas las partes fijas de f-strings) con su línea."""
    try:
        arbol = ast.parse(neutralizar_magias(codigo))
    except (SyntaxError, ValueError):
        return []
    resultado = []
    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.Constant) and isinstance(nodo.value, (int, float, str)) and not isinstance(nodo.value, bool):
            resultado.append((str(nodo.value), getattr(nodo, "lineno", 0)))
    return resultado


def alias_de_modulo(codigo: str, modulo: str) -> set[str]:
    """Nombres con los que se importa ``modulo`` (``import numpy as np`` → {"np"})."""
    try:
        arbol = ast.parse(neutralizar_magias(codigo))
    except (SyntaxError, ValueError):
        return set()
    alias = set()
    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.Import):
            for a in nodo.names:
                if a.name == modulo or a.name.startswith(modulo + "."):
                    alias.add(a.asname or a.name.split(".")[0])
        elif isinstance(nodo, ast.ImportFrom) and nodo.module and (
                nodo.module == modulo or nodo.module.startswith(modulo + ".")):
            alias.update(a.asname or a.name for a in nodo.names)
    return alias
