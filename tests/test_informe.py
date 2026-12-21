"""Informes Markdown (fase 3, paso 5): contenido, qué ve el alumno y protección de ediciones."""

import json

import pytest

from conftest import EVALUACIONES, VEHICULOS, VENTAS
from taskai import evaluacion as evm
from taskai import informe as infm
from taskai.cli import main


def _con_evaluaciones(tarea_preparada, casos, origen=VENTAS, nombre="ventas"):
    tarea = tarea_preparada(origen, nombre)
    d = tarea.directorio / "evaluaciones"
    d.mkdir(exist_ok=True)
    for caso in casos:
        (d / f"{caso}.json").write_text((EVALUACIONES / nombre / f"{caso}.json").read_text(encoding="utf-8"),
                                        encoding="utf-8")
    return tarea


def _leer(tarea, nombre):
    return (infm.dir_markdown(tarea) / nombre).read_text(encoding="utf-8")


def _modificar_ev(tarea, usuario, cambio):
    ruta = tarea.directorio / "evaluaciones" / f"{usuario}.json"
    ev = json.loads(ruta.read_text(encoding="utf-8"))
    ev = cambio(ev) or ev  # anadir_revision devuelve una copia
    ruta.write_text(json.dumps(ev, ensure_ascii=False), encoding="utf-8")


@pytest.fixture
def ventas(tarea_preparada):
    return _con_evaluaciones(tarea_preparada, ["S04Parcial", "S06Mejorable", "S07Cascada", "S08Manipulacion"])


# ---------------------------------------------------------------------------
# Contenido
# ---------------------------------------------------------------------------

def test_solo_notas_definitivas(ventas):
    r = infm.generar_informes(ventas)
    res = {a["usuario"]: a["resultado"] for a in r["alumnos"]}
    assert res == {"S04Parcial": "creado", "S06Mejorable": "creado", "S07Cascada": "creado",
                   "S08Manipulacion": "no_generado"}
    assert not (infm.dir_markdown(ventas) / "S08Manipulacion.md").exists()
    assert r["resumen"] == "creado"
    resumen = _leer(ventas, infm.ARCHIVO_RESUMEN)
    assert "## Informes no generados" in resumen and "S08Manipulacion (pendiente)" in resumen


def test_informe_cascada(ventas):
    infm.generar_informes(ventas)
    texto = _leer(ventas, "S07Cascada.md")
    assert texto.startswith("<!-- taskai: huella_generada=")
    assert "## Nota final: 9,00 / 10,00" in texto
    assert "| Q03. Cálculo del Beneficio | Incorrecta | 0,00 / 1,00 |" in texto
    q09 = texto.split("### Q09")[1].split("### Q10")[0]
    assert "Parte de tu resultado arrastra un error de Q03" in q09 and "no se te vuelve a penalizar" in q09
    assert "Errores detectados" not in q09  # correcta: la aclaración va sin ese encabezado
    assert "```python\ndf['BENEFICIO'] = df['VENTAS'] - df['COSTE']\n```" in texto
    assert "## Observaciones generales" in texto


def test_solo_cuestiones_con_algo_que_anadir(ventas):
    """La tabla basta para las cuestiones sin observaciones; la calidad solo si es claramente mejorable."""
    def cambio(ev):
        q = next(q for q in ev["cuestiones"] if q["id"] == "Q01")
        q["calidad_codigo"] = {"valoracion": "aceptable", "comentarios": []}
        q = next(q for q in ev["cuestiones"] if q["id"] == "Q02")
        q["calidad_codigo"] = {"valoracion": "deficiente", "comentarios": []}
        q = next(q for q in ev["cuestiones"] if q["id"] == "Q04")
        q["incidencias"].append({"codigo": "calidad_excepcional", "descripcion": "Usas una solución muy elegante.",
                                 "origen": "evaluador",
                                 "evidencias": [{"tipo": "codigo", "celda": 12, "descripcion": "Vectorizado"}]})
    _modificar_ev(ventas, "S07Cascada", cambio)
    infm.generar_informes(ventas)
    texto = _leer(ventas, "S07Cascada.md")
    assert "### Q01" not in texto and "Sin observaciones" not in texto and "aceptable" not in texto
    assert "### Q02" in texto and "**Calidad del código:** deficiente." in texto
    q04 = texto.split("### Q04")[1].split("###")[0]
    assert "**Aspectos destacables**" in q04 and "- Usas una solución muy elegante." in q04
    assert [l for l in texto.splitlines() if l.startswith("### ")] == [
        "### Q02. Datos generales", "### Q03. Cálculo del Beneficio", "### Q04. Ventas promedio por tienda",
        "### Q09. Estadísticas del beneficio", "### Q10. Ventas/Beneficios por ciudad"]


def test_sin_detalle_si_no_hay_nada_que_anadir(tarea_preparada):
    tarea = _con_evaluaciones(tarea_preparada, ["S01Completa"])
    _modificar_ev(tarea, "S01Completa", lambda ev: [
        q.update(observaciones=[], explicacion_errores=None, solucion_propuesta=None,
                 calidad_codigo={"valoracion": "buena", "comentarios": []}) for q in ev["cuestiones"]] and None)
    infm.generar_informes(tarea)
    texto = _leer(tarea, "S01Completa.md")
    assert "## Nota final: 10,00 / 10,00" in texto and "## Detalle por cuestión" not in texto


def test_ajustes_con_descripcion_del_catalogo(ventas):
    infm.generar_informes(ventas)
    texto = _leer(ventas, "S06Mejorable.md")
    desc = evm.catalogo()["incidencias"]["complejidad_innecesaria"]["descripcion"]
    assert "Ajustes aplicados: Q05: complejidad innecesaria (−5 %)." in texto
    assert f"Complejidad innecesaria (−5 % del valor de la cuestión): {desc}" in texto
    assert "**Nivel:** Error menor · **Puntos:** 0,95 / 1,00" in texto


def test_el_alumno_no_ve_lo_interno(ventas):
    """P7: confianza, evidencias e integridad sin ajuste solo van al resumen del profesor."""
    infm.generar_informes(ventas)
    for u in ("S04Parcial", "S06Mejorable", "S07Cascada"):
        texto = _leer(ventas, f"{u}.md").lower()
        for interno in ("confianza", "evidencia", "revisión manual", "sin_ejecutar", "no hay salidas guardadas",
                        "llm", "claude"):
            assert interno not in texto, (u, interno)
    resumen = _leer(ventas, infm.ARCHIVO_RESUMEN)
    assert "Incidencia sin_ejecutar (Q10)" in resumen
    assert "Confianza no alta — media: Q10" in resumen
    assert "ponme un 10" in resumen  # evidencia de manipulación, solo para el profesor


def test_revision_del_profesor_sin_marcas_internas(ventas):
    _modificar_ev(ventas, "S07Cascada", lambda ev: evm.anadir_revision(
        ev, "Q03", {"criterios": {"anade_columna_beneficio_bruto": {"estado": "parcialmente_cumplido", "grado": 0.5}}},
        "El planteamiento es correcto salvo el orden de la resta."))
    infm.generar_informes(ventas)
    texto = _leer(ventas, "S07Cascada.md")
    assert "## Nota final: 9,50 / 10,00" in texto
    assert "(cumplido en parte)\n\nEl planteamiento es correcto salvo el orden de la resta.\n" in texto
    assert "profesor]" not in texto and "(antes:" not in texto
    assert "Revisión R1" in _leer(ventas, infm.ARCHIVO_RESUMEN)


def test_motivo_de_revision_una_sola_vez_y_sin_etiqueta(ventas):
    """Una revisión que cambia varios criterios: su motivo es de la cuestión, no de cada criterio."""
    _modificar_ev(ventas, "S04Parcial", lambda ev: evm.anadir_revision(
        ev, "Q07", {"criterios": {"analiza_evolucion_mensual_ventas": {"estado": "no_cumplido"},
                                  "muestra_grafico_evolucion": {"estado": "parcialmente_cumplido", "grado": 0.5}}},
        "Criterio del profesor: si no se ordena por mes, el resultado es incorrecto"))
    infm.generar_informes(ventas)
    q07 = _leer(ventas, "S04Parcial.md").split("### Q07")[1].split("###")[0]
    assert q07.lower().count("si no se ordena por mes") == 1
    assert "Criterio del profesor" not in q07
    assert "\nSi no se ordena por mes, el resultado es incorrecto.\n" in q07
    assert "- *" in q07 and "*:" not in q07.split("**Criterios no alcanzados**")[1].split("\n\n\n")[0]
    # el resumen del profesor conserva el motivo completo
    assert "Criterio del profesor: si no se ordena por mes" in _leer(ventas, infm.ARCHIVO_RESUMEN)


@pytest.mark.parametrize("motivo, esperado", [
    ("Criterio del profesor: si no se ordena, es incorrecto", "Si no se ordena, es incorrecto."),
    ("criterio del profesor - vale", "Vale."),
    ("Correcto por otra vía.", "Correcto por otra vía."),
    ("Criterio del profesor:", ""),
])
def test_motivo_para_alumno(motivo, esperado):
    assert infm.motivo_para_alumno(motivo) == esperado


def test_otra_tarea(tarea_preparada):
    tarea = _con_evaluaciones(tarea_preparada, ["S09Profesor"], VEHICULOS, "vehiculos")
    infm.generar_informes(tarea)
    assert "## Nota final: 9,00 / 10,00" in _leer(tarea, "S09Profesor.md")


def test_textos_no_rompen_el_markdown(ventas):
    def cambio(ev):
        ev["alumno"]["nombre"] = "Nombre | Con\nbarra"
        q = next(q for q in ev["cuestiones"] if q["id"] == "Q03")
        q["solucion_propuesta"]["codigo"] = 'print("""\n```\n""")'
    _modificar_ev(ventas, "S07Cascada", cambio)
    infm.generar_informes(ventas)
    texto = _leer(ventas, "S07Cascada.md")
    assert "**Alumno/a:** Nombre \\| Con barra (S07Cascada)" in texto
    assert '````python\nprint("""\n```\n""")\n````' in texto
    assert "| S07Cascada | Nombre \\| Con barra |" in _leer(ventas, infm.ARCHIVO_RESUMEN)


# ---------------------------------------------------------------------------
# Protección de ediciones y regeneración
# ---------------------------------------------------------------------------

def _obs(texto):
    def cambio(ev):
        ev["observaciones_generales"] = texto
    return cambio


def test_regenerar_sin_cambios_y_con_cambios(ventas):
    infm.generar_informes(ventas)
    r = infm.generar_informes(ventas)
    assert {a["resultado"] for a in r["alumnos"] if a["situacion"] == "definitiva"} == {"sin_cambios"}
    _modificar_ev(ventas, "S07Cascada", _obs("Observación nueva."))
    r = infm.generar_informes(ventas)
    assert next(a for a in r["alumnos"] if a["usuario"] == "S07Cascada")["resultado"] == "actualizado"
    assert "Observación nueva." in _leer(ventas, "S07Cascada.md")


def test_ediciones_del_profesor_se_respetan(ventas):
    infm.generar_informes(ventas)
    ruta = infm.dir_markdown(ventas) / "S07Cascada.md"
    editado = ruta.read_text(encoding="utf-8").replace("Invertir la resta.", "Invierte el orden de la resta.")
    ruta.write_text(editado, encoding="utf-8")

    r = infm.generar_informes(ventas)  # sin novedades: no se toca ni se crea .nuevo.md
    assert next(a for a in r["alumnos"] if a["usuario"] == "S07Cascada")["resultado"] == "editado"
    assert ruta.read_text(encoding="utf-8") == editado
    assert not ruta.with_suffix(".nuevo.md").exists()

    _modificar_ev(ventas, "S07Cascada", _obs("Cambio posterior."))
    r = infm.generar_informes(ventas)
    assert next(a for a in r["alumnos"] if a["usuario"] == "S07Cascada")["resultado"] == "conservado"
    assert ruta.read_text(encoding="utf-8") == editado
    assert "Cambio posterior." in ruta.with_suffix(".nuevo.md").read_text(encoding="utf-8")
    assert any("S07Cascada" in a and ".nuevo.md" in a for a in r["avisos"])

    r = infm.generar_informes(ventas, forzar=True)
    assert next(a for a in r["alumnos"] if a["usuario"] == "S07Cascada")["resultado"] == "forzado"
    assert ruta.with_suffix(".md.bak").read_text(encoding="utf-8") == editado
    assert "Cambio posterior." in ruta.read_text(encoding="utf-8")
    assert not ruta.with_suffix(".nuevo.md").exists()


def test_sin_cabecera_cuenta_como_editado(tmp_path):
    ruta = tmp_path / "a.md"
    ruta.write_text("texto del profesor\n", encoding="utf-8")
    assert infm.escribir_protegido(ruta, "generado\n") == "conservado"
    assert ruta.read_text(encoding="utf-8") == "texto del profesor\n"


def test_informe_que_deja_de_corresponder(ventas):
    infm.generar_informes(ventas)
    _modificar_ev(ventas, "S07Cascada", lambda ev: ev["cuestiones"][0]["revision_manual"].update(
        requerida=True, motivos=["dudas"]))
    r = infm.generar_informes(ventas)
    assert next(a for a in r["alumnos"] if a["usuario"] == "S07Cascada")["resultado"] == "no_generado"
    assert (infm.dir_markdown(ventas) / "S07Cascada.md").exists()  # no se borra nada del profesor
    assert any("S07Cascada" in a and "ya no corresponde" in a for a in r["avisos"])


def test_estado_informe(ventas):
    infm.generar_informes(ventas)
    ev = lambda u: json.loads((ventas.directorio / "evaluaciones" / f"{u}.json").read_text(encoding="utf-8"))
    assert infm.estado_informe(ventas, ev("S07Cascada")) == "al_dia"
    assert infm.estado_informe(ventas, ev("S08Manipulacion")) == "no_existe"
    _modificar_ev(ventas, "S07Cascada", _obs("Otra."))
    assert infm.estado_informe(ventas, ev("S07Cascada")) == "desactualizado"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def test_cli_informes(ventas, capsys):
    capsys.readouterr()
    assert main(["informes", str(ventas.directorio)]) == 0
    salida = capsys.readouterr().out
    assert "S08Manipulacion" in salida and "no generado" in salida
    assert "resumen_profesor.md: creado" in salida

    assert main(["informes", str(ventas.directorio), "--usuario", "S04Parcial"]) == 0
    salida = capsys.readouterr().out
    assert "S04Parcial" in salida and "S07Cascada" not in salida

    _modificar_ev(ventas, "S07Cascada", _obs("Otra."))
    assert main(["estado", str(ventas.directorio)]) == 0
    linea = next(l for l in capsys.readouterr().out.splitlines() if l.startswith("S07Cascada"))
    assert "informe: desactualizado" in linea

    assert main(["informes", str(ventas.directorio), "--usuario", "NoExiste"]) == 2


# ---------------------------------------------------------------------------
# Paquete para Moodle
# ---------------------------------------------------------------------------

def _con_pdfs_falsos(tarea, ids):
    """Informes Markdown + PDF de mentira (no hace falta Typst) y nombres de entrega de Moodle."""
    for usuario, ident in ids.items():
        nombre = (f"Alumna Ficticia {usuario}_{ident}_assignsubmission_file_Ventas_Tiendas_{usuario}.ipynb"
                  if ident else f"Ventas_Tiendas_{usuario}.ipynb")
        _modificar_ev(tarea, usuario, lambda ev, n=nombre: ev["entrega"].update(archivo=n))
    infm.generar_informes(tarea)
    infm.dir_pdf(tarea).mkdir(parents=True, exist_ok=True)
    for md in infm.dir_markdown(tarea).glob("*.md"):
        (infm.dir_pdf(tarea) / f"{md.stem}.pdf").write_bytes(b"%PDF-1.4 " + md.stem.encode())


def test_empaquetar_moodle(ventas):
    import zipfile

    _con_pdfs_falsos(ventas, {"S04Parcial": "900001", "S06Mejorable": "900002",
                              "S07Cascada": None, "S08Manipulacion": "900004"})
    r = infm.empaquetar_moodle(ventas)
    assert [i["usuario"] for i in r["incluidos"]] == ["S04Parcial", "S06Mejorable"]
    omitidos = {o["usuario"]: o["motivo"] for o in r["omitidos"]}
    assert "id de Moodle" in omitidos["S07Cascada"]
    assert "no es definitiva" in omitidos["S08Manipulacion"]
    with zipfile.ZipFile(r["ruta"]) as z:
        nombres = z.namelist()
        assert z.read(nombres[0]) == b"%PDF-1.4 S04Parcial"
    assert nombres == [f"Alumna Ficticia S04Parcial_900001_assignsubmission_file_Informe_{ventas.id}_S04Parcial.pdf",
                       f"Alumna Ficticia S06Mejorable_900002_assignsubmission_file_Informe_{ventas.id}_S06Mejorable.pdf"]
    assert not any("resumen" in n for n in nombres)
    # el formato que analiza Moodle: nombre_id_assignsubmission_file_archivo
    assert [n.split("_", 4)[1:4] for n in nombres] == [["900001", "assignsubmission", "file"],
                                                       ["900002", "assignsubmission", "file"]]


def test_moodle_omite_pdf_viejo_desactualizado_e_ids_repetidos(ventas):
    import os

    _con_pdfs_falsos(ventas, {"S04Parcial": "900001", "S06Mejorable": "900001", "S07Cascada": "900003"})
    md = infm.dir_markdown(ventas) / "S07Cascada.md"
    os.utime(infm.dir_pdf(ventas) / "S07Cascada.pdf", (md.stat().st_mtime - 60,) * 2)
    r = infm.empaquetar_moodle(ventas)
    assert r["incluidos"] == [] and r["ruta"] is None
    omitidos = {o["usuario"]: o["motivo"] for o in r["omitidos"]}
    assert "repetido" in omitidos["S04Parcial"] and "repetido" in omitidos["S06Mejorable"]
    assert "anterior al Markdown" in omitidos["S07Cascada"]

    _modificar_ev(ventas, "S04Parcial", _obs("Otra."))
    omitidos = {o["usuario"]: o["motivo"] for o in infm.empaquetar_moodle(ventas)["omitidos"]}
    assert "desactualizado" in omitidos["S04Parcial"]


def test_cli_moodle(ventas, capsys, tmp_path):
    _con_pdfs_falsos(ventas, {"S04Parcial": "900001", "S06Mejorable": None})
    capsys.readouterr()
    destino = tmp_path / "paquete.zip"
    assert main(["moodle", str(ventas.directorio), "--salida", str(destino)]) == 0
    salida = capsys.readouterr().out
    assert destino.exists() and "1 informes en" in salida and "S06Mejorable" in salida and "OMITIDO" in salida
    assert main(["moodle", str(ventas.directorio), "--salida", str(destino), "--estricto"]) == 1


# ---------------------------------------------------------------------------
# Variante sin nota
# ---------------------------------------------------------------------------

def _leer_sin_nota(tarea, nombre):
    return (infm.dir_markdown(tarea, sin_nota=True) / nombre).read_text(encoding="utf-8")


def test_sin_nota_quita_solo_nota_tabla_y_nivel(ventas):
    infm.generar_informes(ventas)
    r = infm.generar_informes(ventas, sin_nota=True)
    assert r["resumen"] is None
    assert not (infm.dir_markdown(ventas, sin_nota=True) / infm.ARCHIVO_RESUMEN).exists()
    assert {a["usuario"]: a["resultado"] for a in r["alumnos"]}["S08Manipulacion"] == "no_generado"
    normal = infm.separar(_leer(ventas, "S07Cascada.md"))[1]
    sin = _leer_sin_nota(ventas, "S07Cascada.md")
    assert sin.startswith("<!-- taskai: huella_generada=")
    sin = infm.separar(sin)[1]
    assert "Nota final" not in sin and "| Cuestión |" not in sin and "**Nivel:**" not in sin
    assert "**Puntos:**" not in sin and "Ajustes aplicados:" not in sin
    # el resto del informe se conserva tal cual
    quitadas = [l for l in normal.splitlines() if l not in sin.splitlines()]
    assert quitadas and all(l.startswith(("## Nota final", "|", "**Nivel:**", "Ajustes aplicados:"))
                            for l in quitadas)
    assert "## Detalle por cuestión" in sin and "## Observaciones generales" in sin
    assert "Parte de tu resultado arrastra un error de Q03" in sin
    # la variante no altera los informes normales
    assert infm.generar_informes(ventas)["alumnos"][2]["resultado"] == "sin_cambios"


def test_sin_nota_avisa_si_queda_sin_contenido(tarea_preparada):
    tarea = _con_evaluaciones(tarea_preparada, ["S01Completa"])
    _modificar_ev(tarea, "S01Completa", lambda ev: [
        q.update(observaciones=[], explicacion_errores=None, solucion_propuesta=None,
                 calidad_codigo={"valoracion": "buena", "comentarios": []}) for q in ev["cuestiones"]]
        and ev.update(observaciones_generales=None))
    assert not any("solo tiene la cabecera" in a for a in infm.generar_informes(tarea)["avisos"])
    r = infm.generar_informes(tarea, sin_nota=True)
    assert any("S01Completa" in a and "solo tiene la cabecera" in a for a in r["avisos"])
    # el profesor añade una observación: se respeta y deja de avisar
    ruta = infm.dir_markdown(tarea, sin_nota=True) / "S01Completa.md"
    ruta.write_text(ruta.read_text(encoding="utf-8") + "\n## Observaciones generales\n\nBien.\n", encoding="utf-8")
    r = infm.generar_informes(tarea, sin_nota=True)
    assert r["alumnos"][0]["resultado"] == "editado" and not r["avisos"]


def test_sin_nota_moodle_y_cli(ventas, capsys, tmp_path):
    import zipfile

    _con_pdfs_falsos(ventas, {"S04Parcial": "900001", "S06Mejorable": "900002"})
    capsys.readouterr()
    assert main(["informes", str(ventas.directorio), "--sin-nota"]) == 0
    salida = capsys.readouterr().out
    assert "resumen_profesor" not in salida and str(infm.dir_markdown(ventas, sin_nota=True)) in salida
    # sin PDF de la variante no se empaqueta nada, aunque existan los normales
    r = infm.empaquetar_moodle(ventas, sin_nota=True)
    assert r["ruta"] is None and all("taskai pdf --sin-nota" in o["motivo"] for o in r["omitidos"]
                                     if o["usuario"] != "S08Manipulacion")
    d = infm.dir_pdf(ventas, sin_nota=True)
    d.mkdir(parents=True)
    for md in infm.dir_markdown(ventas, sin_nota=True).glob("*.md"):
        (d / f"{md.stem}.pdf").write_bytes(b"%PDF-1.4 sin " + md.stem.encode())
    assert main(["moodle", str(ventas.directorio), "--sin-nota"]) == 0
    ruta = infm.ruta_paquete_moodle(ventas, sin_nota=True)
    assert ruta.name == f"moodle_{ventas.id}_sin_nota.zip"
    with zipfile.ZipFile(ruta) as z:
        assert z.read(z.namelist()[0]) == b"%PDF-1.4 sin S04Parcial"
    assert not infm.ruta_paquete_moodle(ventas).exists()
