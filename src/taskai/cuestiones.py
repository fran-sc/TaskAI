"""Identificación de cuestiones en cuadernos de tareas.

Una *cuestión* empieza en una celda Markdown cuya primera línea es un
encabezado numerado y termina justo antes del siguiente encabezado numerado.
Se reconocen, entre otros:

* ``## 1️⃣ Título``, ``## 🔟 Título``, ``## 1️⃣1️⃣ Título`` (emojis de teclado)
* ``## 3. Título``, ``### 4) Título``
* ``## Ejercicio 5: Título``, ``## Cuestión 6 - Título``

Dentro de cada sección se distinguen:

* la celda de encabezado con el enunciado (viñetas → apartados);
* celdas de *resultado esperado* (``> [RESULTADO ESPERADO]``);
* celdas de código (en el BLANK: código del profesor; en el RESUELTO: solución;
  en una entrega: respuesta del alumno);
* otras celdas Markdown (instrucciones adicionales o notas del alumno).

El emparejamiento BLANK↔RESUELTO↔entrega se hace por **número de cuestión**,
no por id de celda, porque los ids no son estables entre copias (Colab los
regenera).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from . import analisis
from .cuaderno import Celda, Cuaderno

FORMATO_CUESTIONES = "taskai/cuestiones@1"

CONFIG_DETECCION = {
    "niveles_encabezado": [1, 2, 3, 4],
    "patron_resultado_esperado": r"^\s*>?\s*\[\s*RESULTADO\s+ESPERADO\s*\]",
    "patron_identificacion": r"^\s*#*\s*ALUMNO\s*:",
    "patron_version": r"\[\s*ver(?:si[oó]n)?\s*:\s*([^\]\s]+)\s*\]",
    "marcador_solucion": "# SOLUCIÓN",
    "librerias": ["NumPy", "Pandas", "Matplotlib", "Seaborn", "SciPy", "scikit-learn", "Plotly"],
    # Patrón alternativo de encabezado de cuestión (opcional). Se aplica a la
    # primera línea no vacía de la celda; grupos con nombre: ``num``
    # (obligatorio), ``parte`` y ``titulo`` (opcionales). Con ``parte`` el
    # número es parte*100 + num: «### E1.7» → 107 → Q107.
    "patron_encabezado": None,
    # Si es verdadero, un encabezado Markdown no numerado de nivel igual o
    # superior al de la cuestión en curso (p. ej. «## PARTE 2») la cierra; las
    # celdas siguientes, hasta la próxima cuestión, no pertenecen a ninguna.
    "cerrar_con_encabezado": False,
}

# Encabezado propuesto para numeración «E<parte>.<n>»: ``patron_encabezado``
# en tarea.yaml puede copiarlo.
PATRON_PARTE_PUNTO = r"^\s*#{1,6}\s*[A-Za-z]{0,3}\s*(?P<parte>\d+)\.(?P<num>\d+)\b[\s.:)\-–—]*(?P<titulo>.*)$"

_KEYCAP = "(?:[0-9]️?⃣)+"
_RE_ENCABEZADO = re.compile(
    r"^\s*(?P<almohadillas>#{1,6})\s*"
    r"(?:"
    rf"(?P<keycap>{_KEYCAP})"
    r"|(?P<diez>\U0001F51F)"
    r"|(?:(?:ejercicio|cuesti[oó]n|pregunta|actividad|apartado|tarea)\s+(?P<palabra>\d+))"
    r"|(?P<num>\d+)(?=[.)\-:ºª°]|\s)"
    r")"
    r"[\s.:)\-–—ºª°]*(?P<titulo>.*)$",
    re.IGNORECASE,
)
_RE_VINETA = re.compile(r"^(?P<sangria>\s*)(?:[-*+]|\d+[.)])\s+(?P<texto>.+)$")
_RE_SEPARADOR = re.compile(r"^\s*(?:-{3,}|\*{3,}|_{3,})\s*$")
_RE_BLOQUE_CODIGO = re.compile(r"```[^\n]*\n(.*?)```", re.S)


_RE_TITULO_MD = re.compile(r"^\s*(?P<almohadillas>#{1,6})\s")


def nivel_encabezado(texto: str) -> int | None:
    """Nivel (1–6) si la primera línea no vacía es un encabezado Markdown."""
    primera = next((l for l in texto.splitlines() if l.strip()), "")
    m = _RE_TITULO_MD.match(primera)
    return len(m.group("almohadillas")) if m else None


def detectar_encabezado(
    texto: str, niveles: list[int] | None = None, patron: str | None = None
) -> tuple[int, str] | None:
    """Devuelve ``(numero, titulo)`` si la primera línea no vacía es un encabezado numerado.

    Con ``patron`` (véase ``CONFIG_DETECCION["patron_encabezado"]``) se usa ese
    patrón en lugar del predeterminado.
    """
    primera = next((l for l in texto.splitlines() if l.strip()), "")
    if patron:
        return _detectar_con_patron(primera, niveles, patron)
    m = _RE_ENCABEZADO.match(primera)
    if not m:
        return None
    if niveles and len(m.group("almohadillas")) not in niveles:
        return None
    if m.group("keycap"):
        numero = int(re.sub(r"\D", "", m.group("keycap")))
    elif m.group("diez"):
        numero = 10
    else:
        numero = int(m.group("palabra") or m.group("num"))
    titulo = m.group("titulo").strip().strip("*_ ").strip()
    return numero, titulo


def _detectar_con_patron(primera: str, niveles: list[int] | None, patron: str) -> tuple[int, str] | None:
    m = re.match(patron, primera, re.IGNORECASE)
    if not m:
        return None
    nivel = nivel_encabezado(primera)
    if niveles and nivel is not None and nivel not in niveles:
        return None
    grupos = m.groupdict()
    numero = int(grupos["num"])
    if grupos.get("parte"):
        numero += int(grupos["parte"]) * 100
    titulo = (grupos.get("titulo") or "").strip().strip("*_ ").strip()
    if not titulo:  # «### E1.1» sin título: la etiqueta hace de título
        titulo = re.sub(r"^\s*#+\s*", "", primera).strip().strip("*_ ").strip()
    return numero, titulo


def id_cuestion(numero: int) -> str:
    return f"Q{numero:02d}"


@dataclass
class Seccion:
    numero: int
    titulo: str
    encabezado: Celda
    celdas: list[Celda] = field(default_factory=list)

    @property
    def id(self) -> str:
        return id_cuestion(self.numero)


def segmentar(cuaderno: Cuaderno, config: dict | None = None) -> tuple[list[Celda], list[Seccion]]:
    """Divide el cuaderno en preámbulo y secciones de cuestión."""
    cfg = {**CONFIG_DETECCION, **(config or {})}
    preambulo: list[Celda] = []
    secciones: list[Seccion] = []
    abierta = False
    for celda in cuaderno.celdas:
        det = (detectar_encabezado(celda.fuente, cfg["niveles_encabezado"], cfg.get("patron_encabezado"))
               if celda.es_markdown else None)
        if det:
            secciones.append(Seccion(numero=det[0], titulo=det[1], encabezado=celda))
            abierta = True
            continue
        if abierta and cfg.get("cerrar_con_encabezado") and celda.es_markdown:
            nivel = nivel_encabezado(celda.fuente)
            nivel_q = nivel_encabezado(secciones[-1].encabezado.fuente)
            if nivel is not None and (nivel_q is None or nivel <= nivel_q):
                abierta = False
        if abierta:
            secciones[-1].celdas.append(celda)
        else:
            # Antes de la primera cuestión o entre cuestiones cerradas: no se evalúa.
            preambulo.append(celda)
    return preambulo, secciones


# ---------------------------------------------------------------------------
# Análisis del enunciado
# ---------------------------------------------------------------------------

def cuerpo_enunciado(celda: Celda) -> str:
    """Texto de la celda de encabezado sin la línea de título ni separadores."""
    lineas = celda.fuente.splitlines()
    while lineas and not lineas[0].strip():
        lineas.pop(0)
    cuerpo = [l for l in lineas[1:] if not _RE_SEPARADOR.match(l)]
    return "\n".join(cuerpo).strip()


def extraer_apartados(texto: str) -> list[str]:
    """Convierte las viñetas del enunciado en apartados.

    Las viñetas anidadas se integran en su viñeta padre. Si no hay viñetas,
    cada párrafo no vacío es un apartado.
    """
    apartados: list[str] = []
    sangria_padre: int | None = None
    hay_vinetas = False
    for linea in texto.splitlines():
        m = _RE_VINETA.match(linea)
        if not m:
            continue
        hay_vinetas = True
        sangria = len(m.group("sangria").expandtabs(4))
        contenido = m.group("texto").strip()
        if apartados and sangria_padre is not None and sangria > sangria_padre:
            separador = " " if apartados[-1].endswith(":") else "; "
            apartados[-1] = f"{apartados[-1]}{separador}{contenido}"
        else:
            apartados.append(contenido)
            sangria_padre = sangria
    if not hay_vinetas:
        apartados = [p.strip() for p in re.split(r"\n\s*\n", texto) if p.strip()]
        apartados = [re.sub(r"\s*\n\s*", " ", p) for p in apartados]
    return apartados


def librerias_exigidas(titulo: str, cuerpo: str, librerias: list[str]) -> list[str]:
    """Librerías cuyo uso se exige expresamente en la cuestión.

    Se consideran exigidas si aparecen entre paréntesis en el título, p. ej.
    ``Estadísticas (NumPy)``, o tras «usando/utilizando/con/mediante».
    """
    encontradas = []
    for lib in librerias:
        l = re.escape(lib)
        if re.search(rf"\([^)]*\b{l}\b[^)]*\)", titulo, re.I) or re.search(
            rf"\b(?:usando|utilizando|mediante|con)\s+(?:la\s+librer[ií]a\s+)?\**{l}\b", f"{titulo}\n{cuerpo}", re.I
        ):
            encontradas.append(lib)
    return encontradas


def _normalizar(texto: str) -> str:
    texto = re.sub(r"^\s*(?:[-*+]|\d+[.)])\s+", "", texto, flags=re.M)
    return re.sub(r"\s+", " ", texto).strip().lower()


def _es_resultado_esperado(celda: Celda, cfg: dict) -> bool:
    return celda.es_markdown and re.match(cfg["patron_resultado_esperado"], celda.fuente, re.I) is not None


def _bloques_texto(celda: Celda, cfg: dict) -> list[str]:
    bloques = [b.rstrip() for b in _RE_BLOQUE_CODIGO.findall(celda.fuente)]
    if bloques:
        return bloques
    resto = re.sub(cfg["patron_resultado_esperado"], "", celda.fuente, count=1, flags=re.I)
    resto = "\n".join(l for l in resto.splitlines() if not _RE_SEPARADOR.match(l))
    resto = re.sub(r"\[imagen[^\]]*\]", "", resto).strip()
    return [resto] if resto else []


# ---------------------------------------------------------------------------
# Imágenes y preámbulo
# ---------------------------------------------------------------------------

def _guardar_imagenes(celdas: list[Celda], prefijo: str, dir_recursos: Path | None, base: Path | None) -> list[dict]:
    resultado = []
    n = 0
    for celda in celdas:
        for img in celda.imagenes:
            n += 1
            entrada = {"sha256": img.sha256, "mime": img.mime, "celda": celda.indice}
            if dir_recursos is not None:
                dir_recursos.mkdir(parents=True, exist_ok=True)
                destino = dir_recursos / f"{prefijo}_{n}.{img.extension}"
                destino.write_bytes(img.datos)
                entrada["ruta"] = (destino.relative_to(base) if base else destino).as_posix()
            resultado.append(entrada)
    return resultado


def _desescapar_markdown(texto: str) -> str:
    texto = texto.replace("\\_", "\x00").replace("\\*", "\x01")
    texto = texto.replace("**", "").replace("__", "")
    texto = re.sub(r"_([A-ZÁÉÍÓÚÑ]+)_", r"\1", texto)  # cursiva: _USUARIO_
    return texto.replace("\x00", "_").replace("\x01", "*")


def analizar_preambulo(celdas: list[Celda], cfg: dict) -> dict:
    info: dict = {"titulo": None, "objetivo": None, "version": None, "celda_identificacion": None,
                  "nombre_entrega": None}
    for celda in celdas:
        if not celda.es_markdown:
            continue
        texto = celda.fuente
        if info["version"] is None and (m := re.search(cfg["patron_version"], texto, re.I)):
            info["version"] = m.group(1)
        if re.match(cfg["patron_identificacion"], texto, re.I):
            info["celda_identificacion"] = {"indice": celda.indice, "id": celda.id}
            if m := re.search(r"guárda(?:lo|la)?\s+como\s+\**(.+?\.ipynb)", texto, re.I):
                info["nombre_entrega"] = _desescapar_markdown(m.group(1)).strip("* ")
            continue
        if info["titulo"] is None and (m := re.match(r"^\s*#\s+(.+)$", texto, re.M)):
            info["titulo"] = re.sub(r"^[^\w¿¡]+", "", m.group(1)).strip()
            if m := re.search(r"objetivo\s*\n+(.+)", texto, re.I | re.S):
                info["objetivo"] = re.sub(r"\s+", " ", m.group(1)).strip()
    return info


def patron_entrega(nombre_entrega: str | None) -> dict | None:
    """Del nombre indicado al alumno (``Ventas_Tiendas_USUARIO.ipynb``) deduce el patrón."""
    if not nombre_entrega or "USUARIO" not in nombre_entrega:
        return None
    prefijo, sufijo = nombre_entrega.split("USUARIO", 1)
    return {
        "glob": f"{prefijo}*{sufijo}",
        "regex_usuario": f"^{re.escape(prefijo)}(?P<usuario>.+?){re.escape(sufijo)}$",
    }


# ---------------------------------------------------------------------------
# Extracción de cuestiones (BLANK + RESUELTO → cuestiones.json)
# ---------------------------------------------------------------------------

def _codigo(celdas: list[Celda]) -> str:
    return "\n\n".join(c.fuente.rstrip() for c in celdas if c.es_codigo)


def _avisos_numeracion(secciones: list[Seccion], nombre: str, por_partes: bool = False) -> list[str]:
    avisos = []
    numeros = [s.numero for s in secciones]
    duplicados = sorted({n for n in numeros if numeros.count(n) > 1})
    if duplicados:
        avisos.append(f"{nombre}: números de cuestión duplicados {duplicados}")
    if por_partes and numeros and all(n >= 100 for n in numeros):
        partes: dict[int, list[int]] = {}
        for n in numeros:
            partes.setdefault(n // 100, []).append(n % 100)
        for parte, nums in partes.items():
            if nums != list(range(1, len(nums) + 1)):
                avisos.append(f"{nombre}: la numeración de la parte {parte} no es consecutiva desde 1: {nums}")
    elif numeros and numeros != list(range(1, len(numeros) + 1)):
        avisos.append(f"{nombre}: la numeración no es consecutiva desde 1: {numeros}")
    return avisos


def extraer_cuestiones(
    enunciado: Cuaderno,
    solucion: Cuaderno | None = None,
    *,
    config: dict | None = None,
    dir_recursos: Path | None = None,
    base_rutas: Path | None = None,
) -> dict:
    """Construye la estructura de ``cuestiones.json`` a partir de BLANK y RESUELTO."""
    cfg = {**CONFIG_DETECCION, **(config or {})}
    pre_e, sec_e = segmentar(enunciado, cfg)
    pre_s, sec_s = segmentar(solucion, cfg) if solucion else ([], [])
    avisos: list[str] = list(enunciado.avisos) + (list(solucion.avisos) if solucion else [])
    por_partes = bool(cfg.get("patron_encabezado"))
    avisos += _avisos_numeracion(sec_e, "enunciado", por_partes)
    if solucion:
        avisos += _avisos_numeracion(sec_s, "solución", por_partes)
    if not sec_e:
        avisos.append("no se ha detectado ninguna cuestión en el enunciado; revisa 'deteccion' en tarea.yaml")

    por_num_s = {s.numero: s for s in sec_s}
    nums_e = {s.numero for s in sec_e}
    for s in sec_s:
        if s.numero not in nums_e:
            avisos.append(f"{s.id}: aparece en la solución pero no en el enunciado")

    cuestiones = []
    simbolos = []
    archivos: list[str] = []
    vistos: set[int] = set()
    for se in sec_e:
        if se.numero in vistos:
            continue
        vistos.add(se.numero)
        ss = por_num_s.get(se.numero)
        q_avisos: list[str] = []
        cuerpo = cuerpo_enunciado(se.encabezado)
        md_extra = [c.fuente.strip() for c in se.celdas
                    if c.es_markdown and not _es_resultado_esperado(c, cfg) and not c.vacia]
        texto_enunciado = "\n\n".join([cuerpo, *md_extra]).strip()

        esperado_e = [c for c in se.celdas if _es_resultado_esperado(c, cfg)]
        esperado = esperado_e or ([c for c in ss.celdas if _es_resultado_esperado(c, cfg)] if ss else [])
        if not esperado:
            q_avisos.append("sin celda de resultado esperado")

        codigo_profesor = _codigo(se.celdas)
        if not any(c.es_codigo for c in se.celdas):
            q_avisos.append("el enunciado no tiene celda de código para la respuesta")

        entrada = {
            "id": se.id,
            "numero": se.numero,
            "titulo": se.titulo,
            "enunciado": texto_enunciado,
            # Si la celda del encabezado solo tiene el título, el enunciado está en las siguientes.
            "apartados": extraer_apartados(cuerpo) if cuerpo else extraer_apartados(texto_enunciado),
            "librerias_exigidas": librerias_exigidas(se.titulo, texto_enunciado, cfg["librerias"]),
            "resultado_esperado": {
                "texto": [b for c in esperado for b in _bloques_texto(c, cfg)],
                "imagenes": _guardar_imagenes(esperado, f"{se.id}_esperado", dir_recursos, base_rutas),
            },
            "codigo_profesor": codigo_profesor,
            "celdas_enunciado": {
                "encabezado": {"indice": se.encabezado.indice, "id": se.encabezado.id},
                "codigo": [{"indice": c.indice, "id": c.id} for c in se.celdas if c.es_codigo],
            },
            "solucion": None,
            "depende_de": [],
            "avisos": q_avisos,
        }

        if ss is None:
            if solucion:
                q_avisos.append("no aparece en la solución")
        else:
            if _normalizar(ss.titulo) != _normalizar(se.titulo):
                q_avisos.append(f"el título difiere en la solución: «{ss.titulo}»")
            if _normalizar(cuerpo_enunciado(ss.encabezado)) != _normalizar(cuerpo):
                q_avisos.append("el texto del enunciado difiere entre BLANK y RESUELTO")
            celdas_codigo = [c for c in ss.celdas if c.es_codigo]
            codigo_sol = _codigo(ss.celdas)
            sim = analisis.analizar_simbolos(codigo_sol)
            if not sim.valido:
                q_avisos.append(f"la solución no se puede analizar sintácticamente: {sim.error}")
            simbolos.append((se.id, sim))
            for a in analisis.archivos_de_datos(codigo_sol):
                if a not in archivos:
                    archivos.append(a)
            entrada["solucion"] = {
                "codigo": codigo_sol,
                "codigo_alumno_esperado": analisis.separar_codigo_profesor(codigo_profesor, codigo_sol)["codigo_alumno"],
                "salidas": [s for c in celdas_codigo for s in c.salidas],
                "imagenes": _guardar_imagenes(celdas_codigo, f"{se.id}_solucion", dir_recursos, base_rutas),
                "con_errores": any(c.tiene_error for c in celdas_codigo),
                "sin_salidas": not any(c.salidas or c.imagenes for c in celdas_codigo),
                "simbolos": {
                    "define": sorted(sim.define),
                    "usa": sorted(sim.usa),
                    "columnas_definidas": sorted(sim.columnas_definidas),
                    "importa": sorted(sim.importa),
                },
            }
            if entrada["solucion"]["con_errores"]:
                q_avisos.append("la solución guardada contiene errores de ejecución")
        cuestiones.append(entrada)

    deps = analisis.calcular_dependencias(simbolos)
    for q in cuestiones:
        q["depende_de"] = deps.get(q["id"], [])
        if archivos:
            for citado in analisis.archivos_de_datos(q["enunciado"].replace("`", "'")):
                if citado not in archivos:
                    q["avisos"].append(f"el enunciado cita «{citado}», pero la solución carga {archivos}")

    info = analizar_preambulo(pre_e, cfg)
    return {
        "formato": FORMATO_CUESTIONES,
        "tarea": {
            "titulo": info["titulo"],
            "objetivo": info["objetivo"],
            "version": info["version"],
            "nombre_entrega": info["nombre_entrega"],
            "patron_entrega": patron_entrega(info["nombre_entrega"]),
            "archivos_datos": archivos,
        },
        "origen": {
            "enunciado": {"archivo": enunciado.ruta.name if enunciado.ruta else None, "sha256": enunciado.sha256},
            "solucion": ({"archivo": solucion.ruta.name if solucion.ruta else None, "sha256": solucion.sha256}
                         if solucion else None),
        },
        "preambulo": {"celda_identificacion": info["celda_identificacion"]},
        "cuestiones": cuestiones,
        "avisos": avisos + [f"{q['id']}: {a}" for q in cuestiones for a in q["avisos"]],
    }


# ---------------------------------------------------------------------------
# Localización de respuestas en una entrega
# ---------------------------------------------------------------------------

def localizar_respuestas(entrega: Cuaderno, datos_cuestiones: dict, config: dict | None = None) -> dict:
    """Asigna las celdas de una entrega a las cuestiones de ``cuestiones.json``.

    Estrategia: (1) por número de encabezado; (2) si el alumno borró o alteró
    el encabezado, por id de las celdas de código del enunciado (Colab suele
    conservarlos). El código se separa en aportación del profesor y del alumno.
    El resultado no contiene imágenes, solo su número.
    """
    cfg = {**CONFIG_DETECCION, **(config or {})}
    preambulo, secciones = segmentar(entrega, cfg)
    por_num: dict[int, Seccion] = {}
    for s in secciones:
        por_num.setdefault(s.numero, s)
    por_id = {c.id: c for c in entrega.celdas if c.id}
    asignadas: set[int] = {c.indice for c in preambulo}

    resultado = []
    for q in datos_cuestiones["cuestiones"]:
        seccion = por_num.get(q["numero"])
        encabezado = None
        if seccion is not None:
            metodo = "encabezado"
            celdas = seccion.celdas
            asignadas.add(seccion.encabezado.indice)
            encabezado = {"celda": seccion.encabezado.indice, "titulo": seccion.titulo,
                          "apartados": extraer_apartados(cuerpo_enunciado(seccion.encabezado))}
        else:
            ids = [c["id"] for c in q["celdas_enunciado"]["codigo"] if c.get("id")]
            celdas = [por_id[i] for i in ids if i in por_id]
            metodo = "id_celda" if celdas else "no_encontrada"
        asignadas.update(c.indice for c in celdas)
        codigo_celdas = [c for c in celdas if c.es_codigo]
        codigo = _codigo(codigo_celdas)
        sep = analisis.separar_codigo_profesor(q.get("codigo_profesor", ""), codigo)
        resultado.append({
            "id": q["id"],
            "metodo": metodo,
            "encabezado": encabezado,
            "celdas": [c.indice for c in celdas],
            "codigo": codigo,
            "codigo_alumno": sep["codigo_alumno"],
            "lineas_profesor_eliminadas": sep["lineas_profesor_eliminadas"],
            "sin_respuesta": sep["sin_respuesta"],
            "markdown_alumno": [c.fuente for c in celdas
                                if c.es_markdown and not _es_resultado_esperado(c, cfg) and not c.vacia],
            "salidas": [s for c in codigo_celdas for s in c.salidas],
            "num_imagenes_salida": sum(len(c.imagenes) for c in codigo_celdas),
            "con_errores": any(c.tiene_error for c in codigo_celdas),
            "ejecutada": any(c.salidas or c.imagenes for c in codigo_celdas),
        })

    sin_asignar = [c.indice for c in entrega.celdas if c.indice not in asignadas and not c.vacia]
    numeros_q = {q["numero"] for q in datos_cuestiones["cuestiones"]}
    extra = sorted(n for n in por_num if n not in numeros_q)
    identificacion = None
    for c in preambulo:
        if c.es_markdown and re.match(cfg["patron_identificacion"], c.fuente, re.I):
            identificacion = c.fuente.splitlines()[0]
    return {
        "sha256": entrega.sha256,
        "identificacion": identificacion,
        "cuestiones": resultado,
        "celdas_sin_asignar": sin_asignar,
        "encabezados_desconocidos": extra,
        "avisos": list(entrega.avisos),
    }


def slug(texto: str, max_palabras: int = 4, max_len: int = 40) -> str:
    """Identificador ASCII en minúsculas a partir de un texto."""
    vacias = {"el", "la", "los", "las", "de", "del", "a", "al", "y", "o", "e", "en", "por", "para", "con",
              "un", "una", "unos", "unas", "su", "sus", "que", "lo", "se", "cada", "sobre"}
    ascii_ = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode().lower()
    palabras: list[str] = []
    for p in re.findall(r"[a-z0-9]+", ascii_):
        if p not in vacias and p not in palabras:
            palabras.append(p)
    return "_".join(palabras[:max_palabras])[:max_len].strip("_") or "criterio"
