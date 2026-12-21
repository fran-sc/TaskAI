"""Informes en Markdown (fase 3): uno por alumno y un resumen para el profesor.

Generación **determinista** y sin LLM: los textos ya están en la evaluación
(redactados por el evaluador o por el profesor) y las notas se calculan con
``calificacion.calcular`` sobre la rúbrica vigente (las mismas que escribe
``taskai calificar``).

Qué ve cada uno (``docs/plan_fase3.md``, decisión P7):

* **Informe del alumno** (``informes/markdown/<usuario>.md``): nota, desglose,
  criterios no alcanzados, errores, errores heredados, ajustes (todo lo que
  cambia la nota, con la descripción del catálogo), solución propuesta, aspectos
  mejorables y observaciones generales. Solo se genera si la situación es
  ``definitiva``.
* **Variante sin nota** (``sin_nota=True``, en ``informes/sin_nota/markdown/``):
  el mismo informe sin la nota final, sin la tabla de cuestiones y sin el nivel
  y los puntos de cada cuestión; el resto del detalle y las observaciones se
  conservan. Tiene sus propios PDF (``informes/sin_nota/pdf/``) y su propio zip
  de Moodle (``informes/moodle_<id>_sin_nota.zip``); no lleva resumen del profesor.
* **Resumen del profesor** (``informes/markdown/resumen_profesor.md``): todos los
  alumnos, con lo interno: confianza, revisiones manuales, revisiones y
  reevaluaciones, integridad, incidencias generales, avisos e informes no generados.

Protección de las ediciones del profesor: la primera línea de cada archivo es
``<!-- taskai: huella_generada=<sha256 del cuerpo>, generado=<fecha> -->``.
Si el cuerpo ya no coincide con la huella, el profesor lo ha editado y no se
sobrescribe (se escribe ``<nombre>.nuevo.md``), salvo con ``forzar`` (copia ``.bak``).
Un informe está desactualizado si el cuerpo que se generaría ahora es distinto
del que se generó (cambió la evaluación, la rúbrica o la nota).
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from pathlib import Path

from . import calificacion as calm
from . import evaluacion as evm
from . import rubrica as rub
from .tarea import Tarea

ARCHIVO_RESUMEN = "resumen_profesor.md"
_RE_CABECERA = re.compile(r"^<!-- taskai: huella_generada=(?P<huella>[0-9a-f]{64})(?:, generado=(?P<fecha>[^ ]*))? -->$")
_RE_JUSTIF_PROFESOR = re.compile(r"^\[(?P<rev>R\d+) profesor\] (?P<motivo>.*?)(?: \(antes: [a-z_]+\))?$", re.S)
# Etiqueta que el profesor antepone a veces a su motivo; al alumno no le aporta nada.
_RE_ETIQUETA_MOTIVO = re.compile(r"^\s*criterio del profesor\s*[:.\-–—]\s*", re.I)

ETIQUETAS_NIVEL = {
    "correcta": "Correcta",
    "error_menor": "Error menor",
    "parcialmente_correcta": "Parcialmente correcta",
    "aproximacion_insuficiente": "Aproximación insuficiente",
    "incorrecta": "Incorrecta",
    "sin_responder": "Sin responder",
}
ETIQUETAS_SITUACION = {"definitiva": "definitiva", "provisional": "provisional", "pendiente": "pendiente"}
# Solo se menciona la calidad claramente mejorable; lo destacable llega por incidencias positivas.
ETIQUETAS_CALIDAD = {"mejorable": "mejorable", "deficiente": "deficiente"}


# ---------------------------------------------------------------------------
# Utilidades de Markdown
# ---------------------------------------------------------------------------

def humanizar(nombre: str) -> str:
    """``anade_columna_beneficio`` → «Anade columna beneficio»."""
    texto = nombre.replace("_", " ").strip()
    return texto[:1].upper() + texto[1:]


def etiqueta_nivel(nivel: str | None) -> str:
    if nivel is None:
        return "—"
    return ETIQUETAS_NIVEL.get(nivel, humanizar(nivel))


def _celda(texto) -> str:
    """Texto seguro dentro de una celda de tabla: sin saltos de línea ni ``|``."""
    return " ".join(str(texto if texto is not None else "").split()).replace("|", "\\|")


def _item(texto: str) -> str:
    """Elemento de lista; las líneas siguientes se sangran para seguir dentro del elemento."""
    lineas = str(texto).strip().splitlines() or [""]
    return "- " + "\n  ".join(l.rstrip() for l in lineas)


def _parrafo(texto: str) -> str:
    return "\n".join(l.rstrip() for l in str(texto).strip().splitlines())


def _bloque_codigo(codigo: str, lenguaje: str = "python") -> str:
    """Bloque de código con una valla más larga que cualquier secuencia de comillas del código."""
    largo = max([3] + [len(m) + 1 for m in re.findall(r"`{3,}", codigo)])
    valla = "`" * largo
    return f"{valla}{lenguaje}\n{codigo.rstrip()}\n{valla}"


def _codigo_en_linea(texto: str, maximo: int = 200) -> str:
    texto = " ⏎ ".join(l.strip() for l in str(texto).strip().splitlines())
    if len(texto) > maximo:
        texto = texto[:maximo] + "…"
    largo = max([0] + [len(m) for m in re.findall(r"`+", texto)]) + 1
    valla = "`" * largo
    relleno = " " if texto.startswith("`") or texto.endswith("`") else ""
    return f"{valla}{relleno}{texto}{relleno}{valla}"


def _porcentaje(valor: float) -> str:
    signo = "+" if valor > 0 else "−" if valor < 0 else ""
    return f"{signo}{calm.numero(abs(valor) * 100, 0)} %"


def _fecha(iso: str | None) -> str:
    """``2026-11-25T10:36:20+00:00`` → ``25/11/2026``."""
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", iso or "")
    return f"{m[3]}/{m[2]}/{m[1]}" if m else (iso or "")


def ultima_fecha(ev: dict) -> str | None:
    """Fecha del último cambio de la evaluación (evaluación, reevaluaciones o revisiones)."""
    fechas = [ev.get("fecha_evaluacion")] + [h.get("fecha") for h in ev.get("historial", [])] \
        + [r.get("fecha") for r in ev.get("revisiones_profesor", [])]
    fechas = [f for f in fechas if f]
    return max(fechas) if fechas else None


def huella(texto: str) -> str:
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Informe del alumno
# ---------------------------------------------------------------------------

def _info_catalogo(codigo: str) -> dict:
    return evm.catalogo()["incidencias"].get(codigo, {})


def _revision_de(justificacion: str) -> tuple[str, str] | None:
    """``(Rn, motivo)`` si la justificación procede de una revisión del profesor.

    ``evaluacion_efectiva`` la guarda como ``[Rn profesor] motivo (antes: estado)``.
    """
    m = _RE_JUSTIF_PROFESOR.match(justificacion or "")
    return (m["rev"], m["motivo"]) if m else None


def motivo_para_alumno(motivo: str) -> str:
    """Motivo de una revisión tal como lo lee el alumno: sin «Criterio del profesor:», con mayúscula y punto."""
    texto = _RE_ETIQUETA_MOTIVO.sub("", _parrafo(motivo)).strip()
    if not texto:
        return ""
    texto = texto[:1].upper() + texto[1:]
    return texto if texto[-1] in ".!?…" else texto + "."


def _seccion_cuestion(q: dict | None, c: dict, q_rub: dict, dec: int, *, sin_nota: bool = False) -> list[str]:
    """Bloque de una cuestión del informe del alumno; vacío si no hay nada que añadir a la tabla.

    Los textos fijos van en segunda persona: el informe se dirige al alumno.
    Con ``sin_nota`` se omite la línea de nivel y puntos.
    """
    titulo = c.get("titulo") or q_rub.get("titulo") or ""
    out = [f"### {c['id']}. {titulo}" if titulo else f"### {c['id']}", ""]
    if sin_nota:
        pass
    elif c["peso"] <= 0:
        out += [f"**Nivel:** {etiqueta_nivel(c['nivel'])} · Esta cuestión no cuenta en la nota.", ""]
    else:
        out += [f"**Nivel:** {etiqueta_nivel(c['nivel'])} · **Puntos:** "
                f"{calm.numero(c['puntos'], dec)} / {calm.numero(c['maximo'], dec)}", ""]
    if q is None:
        return out + ["No se ha evaluado esta cuestión.", ""]
    contenido: list[str] = []

    criterios_rub = rub.normalizar_criterios(q_rub.get("criterios"))
    no_superados = []
    motivos_profesor: list[str] = []  # un motivo de revisión vale para toda la cuestión: se muestra una vez
    for nombre, v in q["criterios"].items():
        if v["estado"] not in evm.ESTADOS_NO_SUPERADO:
            continue
        desc = (criterios_rub.get(nombre) or {}).get("descripcion") or humanizar(nombre)
        parcial = " (cumplido en parte)" if v["estado"] == "parcialmente_cumplido" else ""
        revision = _revision_de(v["justificacion"])
        if revision:
            motivo = motivo_para_alumno(revision[1])
            if motivo and motivo not in motivos_profesor:
                motivos_profesor.append(motivo)
            no_superados.append(_item(f"*{_parrafo(desc)}*{parcial}"))
        else:
            no_superados.append(_item(f"*{_parrafo(desc)}*{parcial}: {v['justificacion']}"))
    if no_superados and q["estado"] != "sin_respuesta":
        contenido += ["**Criterios no alcanzados**", "", *no_superados, ""]
        contenido += [m for motivo in motivos_profesor for m in (motivo, "")]

    errores = [i for i in q["incidencias"]
               if _info_catalogo(i["codigo"]).get("tipo") == "negativa"
               and _info_catalogo(i["codigo"]).get("categoria") == "funcional"
               and not i.get("heredada_de") and i["codigo"] != "sin_respuesta"]
    if errores or (q.get("explicacion_errores") and q["estado"] != "correcta"):
        contenido += ["**Errores detectados**", ""]
        if q.get("explicacion_errores"):
            contenido += [_parrafo(q["explicacion_errores"]), ""]
        if errores:
            contenido += [_item(i["descripcion"]) for i in errores] + [""]
    elif q.get("explicacion_errores"):  # cuestión correcta: suele aclarar un error heredado
        contenido += [_parrafo(q["explicacion_errores"]), ""]

    for h in q["dependencias"]["errores_heredados"]:
        contenido += [f"> Parte de tu resultado arrastra un error de {h['cuestion']} "
                      f"({_parrafo(h['descripcion']).rstrip('.')}); no se te vuelve a penalizar aquí.", ""]

    if c["ajustes"]:
        contenido += ["**Ajustes aplicados**", ""]
        for a in c["ajustes"]:
            info = _info_catalogo(a["codigo"])
            texto = f"{humanizar(a['codigo'])} ({_porcentaje(a['valor'])} del valor de la cuestión)"
            contenido.append(_item(f"{texto}: {info['descripcion']}" if info.get("descripcion") else texto))
        contenido.append("")

    sol = q.get("solucion_propuesta")
    if sol:
        contenido += ["**Solución propuesta**", "", _parrafo(sol["descripcion"]), ""]
        if sol.get("codigo"):
            contenido += [_bloque_codigo(sol["codigo"]), ""]

    mejorables = list(q["observaciones"])
    mejorables += [i["descripcion"] for i in q["incidencias"]
                   if _info_catalogo(i["codigo"]).get("categoria") == "calidad"
                   and _info_catalogo(i["codigo"]).get("tipo") == "negativa"]
    calidad = q["calidad_codigo"]
    mejorables += [t for t in calidad.get("comentarios") or [] if t not in mejorables]
    if mejorables:
        contenido += ["**Aspectos mejorables**", "", *[_item(t) for t in dict.fromkeys(mejorables)], ""]
    destacables = [i["descripcion"] for i in q["incidencias"]
                   if _info_catalogo(i["codigo"]).get("tipo") == "positiva"]
    if destacables:
        contenido += ["**Aspectos destacables**", "", *[_item(t) for t in dict.fromkeys(destacables)], ""]
    if calidad["valoracion"] in ETIQUETAS_CALIDAD and q["estado"] != "sin_respuesta":
        contenido += [f"**Calidad del código:** {ETIQUETAS_CALIDAD[calidad['valoracion']]}.", ""]

    return out + contenido if contenido else []


def informe_alumno(ev: dict, calif: dict, especifica: dict, decimales: int, titulo_tarea: str,
                   *, sin_nota: bool = False) -> str:
    """Cuerpo Markdown del informe de un alumno (sin la línea de cabecera de taskai).

    Con ``sin_nota`` no lleva nota final, tabla de cuestiones, resumen de ajustes
    ni nivel y puntos por cuestión.
    """
    ef = evm.evaluacion_efectiva(ev)
    por_id = {q["id"]: q for q in ef["cuestiones"]}
    rub_por_id = {q["id"]: q for q in especifica["cuestiones"]}
    dec = decimales
    nombre = calif.get("nombre")
    alumno = f"{nombre} ({calif['usuario']})" if nombre else calif["usuario"]
    out = [f"# {titulo_tarea}", "",
           f"**Alumno/a:** {_celda(alumno)}  ",
           f"**Fecha de corrección:** {_fecha(ultima_fecha(ev))}", ""]
    if not sin_nota:
        out += _tabla_notas(calif, dec)

    detalle = []
    for c in calif["cuestiones"]:
        detalle += _seccion_cuestion(por_id.get(c["id"]), c, rub_por_id.get(c["id"], {}), dec, sin_nota=sin_nota)
    if detalle:  # solo las cuestiones con algo que añadir a la tabla
        out += ["## Detalle por cuestión", "", *detalle]

    if ef.get("observaciones_generales"):
        out += ["## Observaciones generales", "", _parrafo(ef["observaciones_generales"]), ""]
    return "\n".join(out).rstrip() + "\n"


def _tabla_notas(calif: dict, dec: int) -> list[str]:
    """Nota final, tabla de cuestiones y resumen de ajustes del informe del alumno."""
    out = [f"## Nota final: {calm.numero(calif['nota'], dec)} / {calm.numero(calif['maximo'], dec)}", "",
           "| Cuestión | Nivel | Puntos |", "|---|---|---:|"]
    for c in calif["cuestiones"]:
        puntos = ("no cuenta" if c["peso"] <= 0
                  else f"{calm.numero(c['puntos'], dec)} / {calm.numero(c['maximo'], dec)}")
        out.append(f"| {c['id']}. {_celda(c.get('titulo'))} | {etiqueta_nivel(c['nivel'])} | {puntos} |")
    out.append("")
    ajustes = [f"{c['id']}: {humanizar(a['codigo']).lower()} ({_porcentaje(a['valor'])})"
               for c in calif["cuestiones"] for a in c["ajustes"]]
    if ajustes:
        out += ["Ajustes aplicados: " + "; ".join(ajustes) + ".", ""]
    return out


# ---------------------------------------------------------------------------
# Resumen del profesor
# ---------------------------------------------------------------------------

def _detalle_profesor(ev: dict, calif: dict, estado_inf: str, dec: int) -> list[str]:
    ef = evm.evaluacion_efectiva(ev)
    nombre = calif.get("nombre")
    out = [f"### {calif['usuario']}" + (f" — {_celda(nombre)}" if nombre else ""), ""]
    nota = calm.numero(calif["nota"], dec) or "sin nota"
    out.append(f"- **Nota:** {nota} ({calif['situacion']}); informe: {estado_inf}")
    ev_por = ev.get("evaluador") or {}
    out.append(f"- **Evaluación:** {_fecha(ev.get('fecha_evaluacion'))}, {ev_por.get('tipo', '?')}"
               + (f" ({ev_por['modelo']})" if ev_por.get("modelo") else "")
               + f"; última modificación {_fecha(ultima_fecha(ev))}")
    for a in calif["avisos"]:
        out.append(_item(f"Aviso de calificación: {a}"))
    for a in ev.get("avisos", []):
        out.append(_item(f"Aviso de la entrega: {a}"))

    confianza = {nivel: [q["id"] for q in ef["cuestiones"] if q["confianza"] == nivel] for nivel in ("media", "baja")}
    if confianza["media"] or confianza["baja"]:
        partes = [f"{n}: {', '.join(ids)}" for n, ids in confianza.items() if ids]
        out.append(_item("Confianza no alta — " + "; ".join(partes)))
    else:
        out.append(_item("Confianza alta en todas las cuestiones"))

    for q in ef["cuestiones"]:
        rm = q["revision_manual"]
        if rm["requerida"]:
            out.append(_item(f"{q['id']}: revisión manual PENDIENTE — " + "; ".join(rm["motivos"] or ["sin motivo"])))
        elif rm.get("resuelta_por"):
            out.append(_item(f"{q['id']}: revisión manual resuelta en {rm['resuelta_por']}"))
        for nombre_c, v in q["criterios"].items():
            if v["estado"] == "no_verificable":
                out.append(_item(f"{q['id']}: criterio «{nombre_c}» no verificable — {v['justificacion']}"))

    for r in ev.get("revisiones_profesor", []):
        out.append(_item(f"Revisión {r['id']} ({_fecha(r['fecha'])}, {r['autor']}) en {r['cuestion']}: {r['motivo']}"))
    for h in ev.get("historial", []):
        out.append(_item(f"Reevaluación de {h['cuestion_anterior']['id']} ({_fecha(h['fecha'])}): {h['motivo']}"))

    integridad = [(q["id"], i) for q in ef["cuestiones"] for i in q["incidencias"]
                  if _info_catalogo(i["codigo"]).get("categoria") == "integridad"]
    integridad += [("general", i) for i in ef.get("incidencias_generales", [])]
    for donde, i in integridad:
        texto = f"Incidencia {i['codigo']} ({donde}): {i['descripcion']}"
        frags = [e["fragmento"] for e in i.get("evidencias", []) if e.get("fragmento")]
        if frags:
            texto += " — evidencia: " + _codigo_en_linea(frags[0])
        out.append(_item(texto))
    return out + [""]


def resumen_profesor(entradas: list[dict], titulo_tarea: str, decimales: int) -> str:
    """Cuerpo Markdown del resumen del profesor. ``entradas``: ``{ev, calif, informe}`` por alumno."""
    dec = decimales
    out = [f"# Resumen de corrección — {titulo_tarea}", "",
           "Documento interno para el profesor: **no se entrega al alumnado**.", "",
           "| Usuario | Nombre | Nota | Situación | Informe | Motivos |", "|---|---|---:|---|---|---|"]
    for e in entradas:
        c = e["calif"]
        out.append(f"| {c['usuario']} | {_celda(c.get('nombre'))} | {calm.numero(c['nota'], dec) or '—'} | "
                   f"{c['situacion']} | {e['informe']} | {_celda('; '.join(c['motivos']))} |")
    out.append("")
    cuenta = {s: sum(e["calif"]["situacion"] == s for e in entradas) for s in ETIQUETAS_SITUACION}
    definitivas = [e["calif"]["nota"] for e in entradas if e["calif"]["situacion"] == "definitiva"]
    linea = (f"{len(entradas)} evaluaciones: {cuenta['definitiva']} definitivas, {cuenta['provisional']} "
             f"provisionales, {cuenta['pendiente']} pendientes")
    if definitivas:
        linea += f". Media de las definitivas: {calm.numero(sum(definitivas) / len(definitivas), dec)}"
    out += [linea + ".", ""]

    no_generados = [e for e in entradas if e["calif"]["situacion"] != "definitiva"]
    if no_generados:
        out += ["## Informes no generados", "",
                "Solo se generan informes de notas definitivas. Resuelve lo pendiente "
                "(`revisar-correccion`, `taskai lote`) y vuelve a ejecutar `taskai informes`.", ""]
        out += [_item(f"{e['calif']['usuario']} ({e['calif']['situacion']}): " + "; ".join(e["calif"]["motivos"]))
                for e in no_generados] + [""]

    out += ["## Detalle por alumno", ""]
    for e in entradas:
        out += _detalle_profesor(e["ev"], e["calif"], e["informe"], dec)
    return "\n".join(out).rstrip() + "\n"


# ---------------------------------------------------------------------------
# Escritura con protección de ediciones
# ---------------------------------------------------------------------------

def separar(texto: str) -> tuple[dict | None, str]:
    """``(cabecera, cuerpo)`` de un archivo de informe; ``cabecera`` es ``None`` si no la tiene."""
    primera, _, resto = texto.partition("\n")
    m = _RE_CABECERA.match(primera.strip())
    if not m:
        return None, texto
    return {"huella": m["huella"], "fecha": m["fecha"]}, resto


def componer(cuerpo: str) -> str:
    return f"<!-- taskai: huella_generada={huella(cuerpo)}, generado={evm.ahora()} -->\n{cuerpo}"


def estado_archivo(ruta: Path, cuerpo_nuevo: str | None = None) -> str:
    """``no_existe`` | ``al_dia`` | ``desactualizado`` | ``editado`` | ``editado_desactualizado``.

    Sin ``cuerpo_nuevo`` solo distingue ``editado`` de ``al_dia`` (sin editar).
    """
    if not ruta.exists():
        return "no_existe"
    cabecera, cuerpo = separar(ruta.read_text(encoding="utf-8"))
    editado = cabecera is None or huella(cuerpo) != cabecera["huella"]
    desactualizado = cuerpo_nuevo is not None and (cabecera is None or huella(cuerpo_nuevo) != cabecera["huella"])
    if editado:
        return "editado_desactualizado" if desactualizado else "editado"
    return "desactualizado" if desactualizado else "al_dia"


def escribir_protegido(ruta: Path, cuerpo: str, *, forzar: bool = False) -> str:
    """Escribe ``cuerpo`` respetando las ediciones del profesor.

    Devuelve ``creado`` | ``actualizado`` | ``sin_cambios`` | ``editado`` (editado y sin
    novedades) | ``conservado`` (editado y con novedades:
    se escribe ``<nombre>.nuevo.md``) | ``forzado`` (editado y sobrescrito, con ``.bak``).
    """
    estado = estado_archivo(ruta, cuerpo)
    nuevo = ruta.with_suffix(".nuevo.md")
    if estado == "no_existe":
        ruta.parent.mkdir(parents=True, exist_ok=True)
        ruta.write_text(componer(cuerpo), encoding="utf-8")
        return "creado"
    if estado in ("al_dia", "editado"):
        if nuevo.exists():
            nuevo.unlink()  # ya no hay nada nuevo que ofrecer
        return "sin_cambios" if estado == "al_dia" else "editado"
    if estado == "desactualizado":
        ruta.write_text(componer(cuerpo), encoding="utf-8")
        return "actualizado"
    if forzar:
        shutil.copy2(ruta, ruta.with_suffix(".md.bak"))
        ruta.write_text(componer(cuerpo), encoding="utf-8")
        if nuevo.exists():
            nuevo.unlink()
        return "forzado"
    nuevo.write_text(componer(cuerpo), encoding="utf-8")
    return "conservado"


# ---------------------------------------------------------------------------
# Orquestación
# ---------------------------------------------------------------------------

def _dir_informes(tarea: Tarea, sin_nota: bool) -> Path:
    base = tarea.directorio / "informes"
    return base / "sin_nota" if sin_nota else base


def dir_markdown(tarea: Tarea, sin_nota: bool = False) -> Path:
    return _dir_informes(tarea, sin_nota) / "markdown"


def sin_contenido(cuerpo: str) -> bool:
    """El informe solo tiene la cabecera (título, alumno y fecha): nada que leer."""
    return not any(l.startswith("## ") for l in cuerpo.splitlines())


def _contexto(tarea: Tarea) -> tuple[dict, dict, dict, int, str]:
    datos = json.loads(tarea.ruta_cuestiones.read_text(encoding="utf-8"))
    especifica = rub.cargar_yaml(tarea.ruta_rubrica)
    general = rub.cargar_yaml(tarea.ruta_rubrica_general)
    decimales = int((general.get("calificacion") or {}).get("decimales", 2))
    titulo = tarea.config.get("titulo") or tarea.id
    return datos, especifica, general, decimales, titulo


def cuerpo_informe(tarea: Tarea, ev: dict, calif: dict | None = None, *, sin_nota: bool = False) -> str | None:
    """Cuerpo que se generaría ahora para el alumno (``None`` si su nota no es definitiva)."""
    datos, especifica, general, dec, titulo = _contexto(tarea)
    calif = calif or calm.calificar_evaluacion(tarea, ev, especifica, general, datos)
    if calif["situacion"] != "definitiva":
        return None
    return informe_alumno(ev, calif, especifica, dec, titulo, sin_nota=sin_nota)


def estado_informe(tarea: Tarea, ev: dict, calif: dict | None = None, *, sin_nota: bool = False) -> str:
    """Estado del informe Markdown de un alumno respecto a lo que se generaría ahora.

    Además de los de ``estado_archivo``: ``no_corresponde`` (existe, pero la nota ya no es definitiva).
    """
    ruta = dir_markdown(tarea, sin_nota) / f"{ev['alumno']['usuario']}.md"
    cuerpo = cuerpo_informe(tarea, ev, calif, sin_nota=sin_nota)
    if cuerpo is None:
        return "no_corresponde" if ruta.exists() else "no_existe"
    return estado_archivo(ruta, cuerpo)


def generar_informes(tarea: Tarea, *, usuario: str | None = None, forzar: bool = False,
                     sin_nota: bool = False) -> dict:
    """Genera los informes de los alumnos con nota definitiva y el resumen del profesor.

    Con ``sin_nota`` genera la variante sin nota en su propio directorio y no toca
    el resumen del profesor (``resumen`` es ``None``). Avisa de los informes que
    se quedan sin contenido (solo cabecera), para que el profesor los complete.

    Devuelve ``{"alumnos": [{usuario, situacion, resultado, ruta}], "resumen": resultado, "avisos": [...]}``.
    ``resultado`` de un alumno puede ser además ``no_generado`` (nota no definitiva).
    """
    datos, especifica, general, dec, titulo = _contexto(tarea)
    evaluaciones = calm.cargar_evaluaciones(tarea)
    if usuario is not None and not any(ev["alumno"]["usuario"] == usuario for ev in evaluaciones):
        raise FileNotFoundError(f"no hay evaluación registrada de {usuario}")
    base = dir_markdown(tarea, sin_nota)
    entradas, alumnos, avisos = [], [], []
    for ev in sorted(evaluaciones, key=lambda e: e["alumno"]["usuario"]):
        u = ev["alumno"]["usuario"]
        calif = calm.calificar_evaluacion(tarea, ev, especifica, general, datos)
        ruta = base / f"{u}.md"
        if usuario is not None and u != usuario:
            resultado = estado_informe(tarea, ev, calif, sin_nota=sin_nota)
        elif calif["situacion"] != "definitiva":
            resultado = "no_generado"
            if ruta.exists():
                avisos.append(f"{u}: existe un informe anterior ({ruta.name}) que ya no corresponde "
                              f"(nota {calif['situacion']}); no se ha borrado: no lo entregues")
        else:
            cuerpo = informe_alumno(ev, calif, especifica, dec, titulo, sin_nota=sin_nota)
            resultado = escribir_protegido(ruta, cuerpo, forzar=forzar)
            if resultado in ("creado", "actualizado", "sin_cambios", "forzado") and sin_contenido(cuerpo):
                avisos.append(f"{u}: el informe solo tiene la cabecera (sin detalle ni observaciones); "
                              f"añádele una observación editando {ruta.name}")
            if resultado == "conservado":
                avisos.append(f"{u}: el informe tiene ediciones del profesor y no se ha sobrescrito; "
                              f"la versión nueva está en {ruta.with_suffix('.nuevo.md').name} (--forzar para sustituir)")
        if usuario is None or u == usuario:
            alumnos.append({"usuario": u, "situacion": calif["situacion"], "resultado": resultado, "ruta": str(ruta)})
        entradas.append({"ev": ev, "calif": calif, "informe": _texto_estado(resultado)})

    res_resumen = None
    if entradas and not sin_nota:
        res_resumen = escribir_protegido(base / ARCHIVO_RESUMEN, resumen_profesor(entradas, titulo, dec),
                                         forzar=forzar)
        if res_resumen == "conservado":
            avisos.append(f"{ARCHIVO_RESUMEN} tiene ediciones y no se ha sobrescrito; "
                          f"la versión nueva está en {Path(ARCHIVO_RESUMEN).with_suffix('.nuevo.md')}")
    return {"alumnos": alumnos, "resumen": res_resumen, "avisos": avisos}


def _texto_estado(resultado: str) -> str:
    return {
        "creado": "generado", "actualizado": "generado", "sin_cambios": "generado", "forzado": "generado",
        "al_dia": "generado", "conservado": "editado (hay versión nueva)", "editado": "editado",
        "editado_desactualizado": "editado (desactualizado)", "desactualizado": "desactualizado",
        "no_generado": "no generado", "no_existe": "no generado", "no_corresponde": "no corresponde",
    }.get(resultado, resultado)


# ---------------------------------------------------------------------------
# PDF (Typst)
# ---------------------------------------------------------------------------

def dir_pdf(tarea: Tarea, sin_nota: bool = False) -> Path:
    return _dir_informes(tarea, sin_nota) / "pdf"


def generar_pdfs(tarea: Tarea, *, usuario: str | None = None, forzar: bool = False,
                 sin_nota: bool = False) -> dict:
    """Compila a PDF los informes Markdown **actuales** (con las ediciones del profesor).

    Se omite un informe cuya nota ya no es definitiva, o que está desactualizado
    (hay que ejecutar antes ``taskai informes``); si además está editado, ``forzar``
    lo compila igualmente. El resumen del profesor se compila siempre (salvo con ``usuario``).
    Devuelve ``{"documentos": [{nombre, resultado, motivo, avisos}], "avisos": [...]}``.
    """
    from . import typst as ty

    if ty.ejecutable() is None:
        raise ty.ErrorTypst("no se encuentra el ejecutable `typst`; instálalo para generar PDF")
    base_md, base_pdf = dir_markdown(tarea, sin_nota), dir_pdf(tarea, sin_nota)
    evaluaciones = {ev["alumno"]["usuario"]: ev for ev in calm.cargar_evaluaciones(tarea)}
    if usuario is not None and not (base_md / f"{usuario}.md").exists():
        raise FileNotFoundError(f"no existe el informe {base_md / (usuario + '.md')} (ejecuta `taskai informes{' --sin-nota' * sin_nota}`)")
    rutas = sorted(p for p in base_md.glob("*.md") if not p.name.endswith(".nuevo.md")) if base_md.exists() else []
    documentos, avisos = [], []
    for ruta in rutas:
        nombre = ruta.stem
        if usuario is not None and nombre != usuario:
            continue
        pdf = base_pdf / f"{nombre}.pdf"
        motivo = None
        if ruta.name != ARCHIVO_RESUMEN:
            ev = evaluaciones.get(nombre)
            estado = estado_informe(tarea, ev, sin_nota=sin_nota) if ev else None
            if ev is None:
                motivo = "no hay evaluación registrada de este alumno"
            elif estado == "no_corresponde":
                motivo = "la nota ya no es definitiva"
            elif estado == "desactualizado":
                motivo = f"informe desactualizado: ejecuta antes `taskai informes{' --sin-nota' * sin_nota}`"
            elif estado == "editado_desactualizado" and not forzar:
                motivo = (f"informe editado y desactualizado: revisa {ruta.with_suffix('.nuevo.md').name} "
                          "o usa --forzar para compilar tu versión")
        if motivo:
            documentos.append({"nombre": nombre, "resultado": "omitido", "motivo": motivo, "avisos": []})
            if pdf.exists():
                avisos.append(f"{nombre}: el PDF anterior ({pdf.name}) no se ha actualizado: no lo entregues")
            continue
        avisos_conv = ty.compilar(ruta.read_text(encoding="utf-8"), pdf)
        documentos.append({"nombre": nombre, "resultado": "generado", "motivo": None, "avisos": avisos_conv})
    return {"documentos": documentos, "avisos": avisos}


# ---------------------------------------------------------------------------
# Paquete para Moodle
# ---------------------------------------------------------------------------

# Prefijo de la descarga masiva de Moodle: «Nombre Apellidos_<id>_assignsubmission_file_».
# Moodle asigna cada archivo del zip de retroalimentación por ese <id> de participante
# (no por el nombre) y separa los campos por «_», así que el nombre no puede contenerlo.
_RE_ID_MOODLE = re.compile(r"^(?P<prefijo>[^_/]+_(?P<id>\d+)_assignsubmission_file_)")


def ruta_paquete_moodle(tarea: Tarea, sin_nota: bool = False) -> Path:
    return tarea.directorio / "informes" / f"moodle_{tarea.id}{'_sin_nota' * sin_nota}.zip"


def prefijo_moodle(tarea: Tarea, ev: dict) -> tuple[str, str] | None:
    """``(prefijo, id)`` de Moodle sacados del nombre de la entrega (el evaluado o el actual)."""
    nombres = [ev["entrega"]["archivo"],
               evm.ruta_entrega(tarea, ev["entrega"]["archivo"], ev["alumno"]["usuario"]).name]
    for nombre in nombres:
        m = _RE_ID_MOODLE.match(Path(nombre).name)
        if m:
            return m["prefijo"], m["id"]
    return None


def empaquetar_moodle(tarea: Tarea, destino: Path | None = None, *, sin_nota: bool = False) -> dict:
    """Zip con los PDF de los alumnos para «Subir múltiples archivos de retroalimentación en un ZIP».

    Cada PDF se llama ``<prefijo de su entrega>Informe_<tarea>_<usuario>.pdf``. Se omite un
    alumno si su informe no está listo para entregar (nota no definitiva, Markdown
    desactualizado, PDF inexistente o anterior al Markdown) o si no se conoce su id de
    Moodle (o lo comparte con otro). El resumen del profesor nunca se incluye.
    Devuelve ``{"ruta", "incluidos": [{usuario, id, archivo}], "omitidos": [{usuario, motivo}]}``.
    """
    import zipfile

    destino = Path(destino) if destino else ruta_paquete_moodle(tarea, sin_nota)
    base_md, base_pdf = dir_markdown(tarea, sin_nota), dir_pdf(tarea, sin_nota)
    opcion = " --sin-nota" if sin_nota else ""
    candidatos, omitidos = [], []
    for ev in sorted(calm.cargar_evaluaciones(tarea), key=lambda e: e["alumno"]["usuario"]):
        u = ev["alumno"]["usuario"]
        md, pdf = base_md / f"{u}.md", base_pdf / f"{u}.pdf"
        estado = estado_informe(tarea, ev, sin_nota=sin_nota)
        motivo = None
        if estado in ("no_existe", "no_corresponde"):
            motivo = f"sin informe: la nota no es definitiva o falta `taskai informes{opcion}`"
        elif estado in ("desactualizado", "editado_desactualizado"):
            motivo = f"informe desactualizado: ejecuta `taskai informes{opcion}` y `taskai pdf{opcion}`"
        elif not pdf.exists():
            motivo = f"falta el PDF: ejecuta `taskai pdf{opcion}`"
        elif pdf.stat().st_mtime < md.stat().st_mtime:
            motivo = "el PDF es anterior al Markdown (¿lo editaste después?): ejecuta `taskai pdf{opcion}`"
        moodle = prefijo_moodle(tarea, ev)
        if motivo is None and moodle is None:
            motivo = ("el nombre de su entrega no trae el id de Moodle "
                      "(«Nombre_<id>_assignsubmission_file_...»)")
        if motivo:
            omitidos.append({"usuario": u, "motivo": motivo})
            continue
        candidatos.append({"usuario": u, "id": moodle[1],
                           "archivo": f"{moodle[0]}Informe_{tarea.id}_{u}.pdf", "pdf": pdf})

    por_id: dict[str, list[str]] = {}
    for c in candidatos:
        por_id.setdefault(c["id"], []).append(c["usuario"])
    incluidos = []
    for c in candidatos:
        otros = [o for o in por_id[c["id"]] if o != c["usuario"]]
        if otros:
            omitidos.append({"usuario": c["usuario"],
                             "motivo": f"id de Moodle {c['id']} repetido (también {', '.join(otros)})"})
        else:
            incluidos.append(c)

    if incluidos:
        destino.parent.mkdir(parents=True, exist_ok=True)
        temporal = destino.with_name(destino.name + ".tmp")
        with zipfile.ZipFile(temporal, "w", zipfile.ZIP_DEFLATED) as z:
            for c in incluidos:
                z.write(c["pdf"], c["archivo"])
        temporal.replace(destino)
    return {"ruta": str(destino) if incluidos else None,
            "incluidos": [{k: c[k] for k in ("usuario", "id", "archivo")} for c in incluidos],
            "omitidos": sorted(omitidos, key=lambda o: o["usuario"])}
