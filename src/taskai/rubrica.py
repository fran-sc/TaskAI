"""Generación, fusión y validación de rúbricas.

* **Rúbrica general** (``rubrica_general.yaml``): niveles de logro, ajustes,
  escala y criterios transversales. Se copia de ``plantillas/rubrica.yaml``.
* **Rúbrica específica** (``rubrica.yaml``): una entrada por cuestión con su
  peso, criterios ponderados, requisitos obligatorios, dependencias y notas.

La generación inicial es determinista (sin LLM): un criterio por apartado del
enunciado, todos con el mismo peso, y todas las cuestiones con el peso por
defecto. La skill ``preparar-tarea`` puede refinarla después con un LLM, y el
profesor siempre puede editarla a mano.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from pathlib import Path

import jsonschema
import yaml

from .cuestiones import slug

FORMATO_RUBRICA = "taskai/rubrica@1"
DIR_ESQUEMAS = Path(__file__).parent / "esquemas"
TOLERANCIA_PESOS = 0.011


# ---------------------------------------------------------------------------
# YAML
# ---------------------------------------------------------------------------

class _Volcador(yaml.SafeDumper):
    """Indenta las listas dentro de los mapas y evita anclas/alias."""

    def increase_indent(self, flow=False, indentless=False):
        return super().increase_indent(flow, False)

    def ignore_aliases(self, data):
        return True


def _str_multilinea(dumper, valor: str):
    estilo = "|" if "\n" in valor else None
    return dumper.represent_scalar("tag:yaml.org,2002:str", valor, style=estilo)


_Volcador.add_representer(str, _str_multilinea)


def volcar_yaml(datos, cabecera: str | None = None) -> str:
    cuerpo = yaml.dump(datos, Dumper=_Volcador, allow_unicode=True, sort_keys=False, width=100)
    if cabecera:
        cuerpo = "".join(f"# {l}\n".replace("# \n", "#\n") for l in cabecera.splitlines()) + "\n" + cuerpo
    return cuerpo


def cargar_yaml(ruta: Path) -> dict:
    with open(ruta, encoding="utf-8") as f:
        datos = yaml.safe_load(f)
    return datos if datos is not None else {}


def cargar_yaml_texto(texto: str) -> dict:
    datos = yaml.safe_load(texto)
    return datos if datos is not None else {}


def esquema(nombre: str) -> dict:
    return json.loads((DIR_ESQUEMAS / f"{nombre}.schema.json").read_text(encoding="utf-8"))


def errores_esquema(datos, nombre: str) -> list[str]:
    validador = jsonschema.Draft202012Validator(esquema(nombre))
    errores = []
    for e in sorted(validador.iter_errors(datos), key=lambda e: list(e.absolute_path)):
        ruta = "/".join(str(p) for p in e.absolute_path) or "(raíz)"
        errores.append(f"{ruta}: {e.message}")
    return errores


# ---------------------------------------------------------------------------
# Criterios
# ---------------------------------------------------------------------------

def normalizar_criterios(criterios) -> dict[str, dict]:
    """Acepta la forma corta ``nombre: peso`` y la larga ``nombre: {peso, descripcion}``."""
    if not criterios:
        return {}
    resultado = {}
    for nombre, valor in criterios.items():
        if isinstance(valor, (int, float)) and not isinstance(valor, bool):
            resultado[str(nombre)] = {"peso": float(valor), "descripcion": None}
        elif isinstance(valor, dict):
            resultado[str(nombre)] = {"peso": valor.get("peso"), "descripcion": valor.get("descripcion"), **{
                k: v for k, v in valor.items() if k not in ("peso", "descripcion")}}
        else:
            resultado[str(nombre)] = {"peso": valor, "descripcion": None}
    return resultado


def pesos_equitativos(n: int) -> list[float]:
    """``n`` pesos con dos decimales que suman exactamente 1."""
    if n <= 0:
        return []
    base = round(1 / n, 2)
    return [base] * (n - 1) + [round(1 - base * (n - 1), 2)]


def criterios_desde_apartados(apartados: list[str]) -> dict[str, dict]:
    if not apartados:
        return {"resolucion": {"peso": 1.0, "descripcion": "Resuelve correctamente la cuestión"}}
    criterios: dict[str, dict] = {}
    for texto, peso in zip(apartados, pesos_equitativos(len(apartados))):
        clave = base = slug(texto)
        n = 2
        while clave in criterios:
            clave, n = f"{base}_{n}", n + 1
        criterios[clave] = {"peso": peso, "descripcion": texto}
    return criterios


# ---------------------------------------------------------------------------
# Huella del enunciado
# ---------------------------------------------------------------------------

def huella_enunciado(cuestion: dict) -> str:
    """Huella corta del título y el enunciado de una cuestión de ``cuestiones.json``.

    Se guarda en la rúbrica para detectar enunciados modificados después de
    generar o revisar sus criterios. Ignora diferencias de espacios.
    """
    texto = f"{cuestion.get('titulo', '')}\n{cuestion.get('enunciado', '')}"
    return hashlib.sha256(re.sub(r"\s+", " ", texto).strip().encode("utf-8")).hexdigest()[:12]


def confirmar_huellas(texto_yaml: str, huellas: dict[str, str]) -> tuple[str, list[str]]:
    """Sustituye ``huella_enunciado`` de las cuestiones indicadas editando el texto.

    Trabaja sobre el texto YAML para conservar los comentarios del profesor.
    Devuelve el texto nuevo y los ids de las cuestiones sin esa clave (que el
    llamador debe resolver de otro modo).
    """
    lineas = texto_yaml.splitlines(keepends=True)
    actual: str | None = None
    hechas: set[str] = set()
    for i, linea in enumerate(lineas):
        if m := re.match(r"^\s*-\s+id:\s*['\"]?(Q\d+)['\"]?\s*$", linea):
            actual = m.group(1)
        elif actual in huellas and (m := re.match(r"^(\s*huella_enunciado:\s*)\S*(.*?)(\r?\n)?$", linea)):
            lineas[i] = f"{m.group(1)}{huellas[actual]}{m.group(2)}{m.group(3) or ''}"
            hechas.add(actual)
    return "".join(lineas), sorted(set(huellas) - hechas)


# ---------------------------------------------------------------------------
# Generación y fusión
# ---------------------------------------------------------------------------

def generar_rubrica_especifica(datos_cuestiones: dict, tarea_id: str, *, peso_por_defecto: float = 1) -> dict:
    tarea = datos_cuestiones.get("tarea", {})
    cuestiones = []
    for q in datos_cuestiones["cuestiones"]:
        cuestiones.append({
            "id": q["id"],
            "titulo": q["titulo"],
            "peso": peso_por_defecto,
            "criterios": criterios_desde_apartados(q.get("apartados", [])),
            "requisitos": [f"Utilizar {lib}" for lib in q.get("librerias_exigidas", [])],
            "depende_de": list(q.get("depende_de", [])),
            "alternativas_aceptables": [],
            "errores_frecuentes": [],
            "notas": "",
            "huella_enunciado": huella_enunciado(q),
        })
    return {
        "formato": FORMATO_RUBRICA,
        "tarea": {"id": tarea_id, "titulo": tarea.get("titulo"), "version": 1},
        "cuestiones": cuestiones,
    }


def fusionar_rubrica(existente: dict, generada: dict) -> tuple[dict, list[str]]:
    """Combina una rúbrica editada por el profesor con una recién generada.

    Lo que ya existe tiene prioridad: solo se añaden claves y cuestiones que
    faltan. Las cuestiones que ya no existen se conservan y se informa.
    """
    cambios: list[str] = []
    resultado = copy.deepcopy(existente) if existente else {}
    resultado.setdefault("formato", generada["formato"])
    tarea = resultado.setdefault("tarea", {})
    for k, v in generada["tarea"].items():
        if k not in tarea:
            tarea[k] = v
            cambios.append(f"tarea.{k}: añadido")

    previas = {q.get("id"): q for q in resultado.get("cuestiones") or [] if isinstance(q, dict)}
    nuevas = []
    for qg in generada["cuestiones"]:
        qe = previas.pop(qg["id"], None)
        if qe is None:
            nuevas.append(copy.deepcopy(qg))
            cambios.append(f"{qg['id']}: cuestión añadida")
            continue
        fusion = {}
        for k in qg:
            if k in qe:
                fusion[k] = qe[k]
            else:
                fusion[k] = copy.deepcopy(qg[k])
                cambios.append(f"{qg['id']}.{k}: añadido")
        for k in qe:  # claves propias del profesor
            fusion.setdefault(k, qe[k])
        nuevas.append(fusion)
    for qid, qe in previas.items():
        nuevas.append(qe)
        cambios.append(f"{qid}: no existe en el cuaderno, se conserva para revisión")
    resultado["cuestiones"] = nuevas
    # orden de claves estable: formato, tarea, cuestiones, resto
    orden = {k: resultado[k] for k in ("formato", "tarea", "cuestiones") if k in resultado}
    orden.update({k: v for k, v in resultado.items() if k not in orden})
    return orden, cambios


# ---------------------------------------------------------------------------
# Validación
# ---------------------------------------------------------------------------

def validar_rubrica_especifica(rubrica: dict, datos_cuestiones: dict | None = None) -> tuple[list[str], list[str]]:
    """Devuelve ``(errores, avisos)``."""
    errores = errores_esquema(rubrica, "rubrica")
    avisos: list[str] = []
    if errores:
        return errores, avisos
    ids = [q["id"] for q in rubrica["cuestiones"]]
    for qid in sorted({i for i in ids if ids.count(i) > 1}):
        errores.append(f"{qid}: id de cuestión duplicado")
    if sum(float(q.get("peso", 1)) for q in rubrica["cuestiones"]) <= 0:
        errores.append("la suma de pesos de las cuestiones debe ser positiva")
    anteriores: set[str] = set()
    for q in rubrica["cuestiones"]:
        criterios = normalizar_criterios(q.get("criterios"))
        if criterios:
            suma = sum(c["peso"] for c in criterios.values())
            if abs(suma - 1) > TOLERANCIA_PESOS:
                avisos.append(f"{q['id']}: los pesos de los criterios suman {suma:.2f}; "
                              "se normalizarán proporcionalmente al calificar")
        for d in q.get("depende_de") or []:
            if d not in anteriores:
                errores.append(f"{q['id']}: depende de {d}, que no es una cuestión anterior")
        anteriores.add(q["id"])
    if datos_cuestiones is not None:
        actuales = {q["id"]: huella_enunciado(q) for q in datos_cuestiones["cuestiones"]}
        for q in rubrica["cuestiones"]:
            if q["id"] not in actuales:
                continue
            guardada = q.get("huella_enunciado")
            if not guardada:
                avisos.append(f"{q['id']}: sin huella_enunciado; tras revisar sus criterios, "
                              f"ejecuta `taskai confirmar <tarea> {q['id']}`")
            elif guardada != actuales[q["id"]]:
                avisos.append(f"{q['id']}: el enunciado ha cambiado desde que se generó o revisó la rúbrica; "
                              f"revisa sus criterios y ejecuta `taskai confirmar <tarea> {q['id']}`")
        esperadas = [q["id"] for q in datos_cuestiones["cuestiones"]]
        for qid in esperadas:
            if qid not in ids:
                errores.append(f"{qid}: está en el cuaderno pero no en la rúbrica")
        for qid in ids:
            if qid not in esperadas:
                errores.append(f"{qid}: está en la rúbrica pero no en el cuaderno")
    return errores, avisos


def validar_rubrica_general(rubrica: dict) -> list[str]:
    errores = errores_esquema(rubrica, "rubrica_general")
    if errores:
        return errores
    cal = rubrica["calificacion"]
    if cal["minimo"] >= cal["maximo"]:
        errores.append("calificacion: 'minimo' debe ser menor que 'maximo'")
    return errores
