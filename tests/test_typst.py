"""PDF con Typst (fase 3, paso 6): conversor Markdown → Typst, seguridad y compilación real."""

import json
import re
import shutil
import subprocess

import pytest

from conftest import EVALUACIONES, VENTAS
from taskai import informe as infm
from taskai import typst as ty
from taskai.cli import main

HAY_TYPST = ty.ejecutable() is not None
HAY_PDFTOTEXT = shutil.which("pdftotext") is not None
requiere_typst = pytest.mark.skipif(not HAY_TYPST, reason="typst no está instalado")

_RE_CADENA = re.compile(r'"(?:\\.|[^"\\])*"')


def codigo_fuera_de_cadenas(typ: str) -> str:
    """El documento sin el contenido de las cadenas literales: lo único que Typst interpreta."""
    return _RE_CADENA.sub('""', typ)


def cuerpo(md: str) -> str:
    typ, _ = ty.markdown_a_typst(md)
    return typ.split("\n", 3)[3]  # sin las líneas de import y show


def texto_pdf(ruta) -> str:
    return subprocess.run(["pdftotext", "-layout", str(ruta), "-"], capture_output=True, text=True,
                          check=True).stdout


# ---------------------------------------------------------------------------
# Conversor
# ---------------------------------------------------------------------------

def test_cadena_escapa():
    assert ty.cadena('a "b" \\ c\nd\x00') == '"a \\"b\\" \\\\ c\\nd"'


def test_inyeccion_queda_como_texto():
    md = ('# Título #read("/etc/passwd")\n\n'
          'Texto con #read("/etc/passwd") y $x$ y <etiqueta> y @ref y ]#[ y \\" y `#eval("1")`.\n\n'
          '- *#import "@preview/x:1.0": y*\n\n'
          '| a | #sys.inputs |\n|---|---|\n| ] [ | "#panic()" |\n\n'
          '```python\n#read("/etc/passwd")\n"""\n```\n')
    typ, _ = ty.markdown_a_typst(md)
    codigo = codigo_fuera_de_cadenas(typ)
    for peligroso in ("read", "eval", "panic", "sys", "preview", "$"):
        assert peligroso not in codigo, peligroso
    # fuera de las cadenas solo hay funciones del conversor
    funciones = set(re.findall(r"#([a-z.]+)", codigo))
    assert funciones <= {"import", "show", "heading", "raw", "strong", "emph", "list", "enum", "table",
                         "quote", "line", "linebreak"}


def test_elementos_basicos():
    t = cuerpo("## Sección\n\nUna **negrita** y *cursiva* con `x = 1`.\n")
    assert '#heading(level: 2)[#"Sección"]' in t
    assert '#"Una "#strong[#"negrita"]#" y "#emph[#"cursiva"]#" con "#raw("x = 1")#"."' in t


def test_snake_case_y_asteriscos_sueltos():
    t = cuerpo("calcula_media_movil con 2 * 3 y a*b\n")
    assert t.strip() == '#"calcula_media_movil con 2 * 3 y a*b"'


def test_escapes_de_markdown():
    assert cuerpo("a \\| b \\* c\n").strip() == '#"a | b * c"'


def test_codigo_en_linea_con_comillas_invertidas():
    assert '#raw("a`b")' in cuerpo("`` a`b ``\n")


def test_bloque_de_codigo_con_valla_larga():
    t = cuerpo('````python\nprint("""\n```\n""")\n````\n')
    assert t.strip() == '#raw("print(\\"\\"\\"\\n```\\n\\"\\"\\")", lang: "python", block: true)'


def test_lenguaje_no_valido_se_ignora():
    assert ', lang:' not in cuerpo('```py"); #read("x\ncodigo\n```\n')


def test_lista_con_continuacion_y_anidada():
    t = cuerpo("- uno\n  sigue\n- dos\n  - dos.a\n\n1. primero\n2. segundo\n")
    assert t.count("#list(") == 2 and "#enum(" in t
    assert '[#"uno"#" "#"sigue"]' in t


def test_tabla():
    t = cuerpo("| Q | Nivel | Puntos |\n|---|---|---:|\n| Q01. A \\| B | Correcta | 1,00 / 1,00 |\n")
    assert "columns: 3" in t and "align: (left, left, right,)" in t
    assert '[#"Q01. A | B"]' in t


def test_cita_salto_y_comentario():
    t = cuerpo("<!-- taskai: huella_generada=x -->\n> una cita\n\nlínea 1  \nlínea 2\n")
    assert "taskai" not in t
    assert '#quote(block: true)[\n#"una cita"\n]' in t
    assert '#"línea 1"#linebreak()#"línea 2"' in t


def test_no_soportado_avisa():
    _, avisos = ty.markdown_a_typst("Mira ![img](a.png) y [enlace](http://x) y <b>html</b>\n")
    assert len(avisos) == 3
    assert ty.markdown_a_typst("Guarda en evaluaciones/<usuario>.json\n")[1] == []


def test_metadatos():
    md = "# Tarea *uno*\n\n**Alumno/a:** Nombre Ficticio (u1)  \n"
    assert ty.metadatos(md) == {"titulo": "Tarea uno", "alumno": "Nombre Ficticio (u1)"}


# ---------------------------------------------------------------------------
# Compilación real
# ---------------------------------------------------------------------------

@requiere_typst
def test_compila_y_la_inyeccion_aparece_literal(tmp_path):
    md = ("# Informe\n\n**Alumno/a:** Nombre Ficticio (u1)\n\n"
          'Observación: #read("/etc/passwd") y #panic("x")\n\n'
          '```python\nprint("#read")\n```\n')
    destino = tmp_path / "salida" / "u1.pdf"
    assert ty.compilar(md, destino) == []
    assert destino.read_bytes().startswith(b"%PDF")
    if HAY_PDFTOTEXT:
        texto = texto_pdf(destino)
        assert '#read("/etc/passwd")' in texto and '#panic("x")' in texto
        assert "root:" not in texto


@requiere_typst
def test_error_de_compilacion(tmp_path, monkeypatch):
    plantilla = tmp_path / "rota.typ"
    plantilla.write_text("#let informe(", encoding="utf-8")
    with pytest.raises(ty.ErrorTypst):
        ty.compilar("# x\n", tmp_path / "x.pdf", plantilla=plantilla)


def _tarea_con_informes(tarea_preparada, casos):
    tarea = tarea_preparada(VENTAS, "ventas")
    d = tarea.directorio / "evaluaciones"
    d.mkdir(exist_ok=True)
    for caso in casos:
        (d / f"{caso}.json").write_text((EVALUACIONES / "ventas" / f"{caso}.json").read_text(encoding="utf-8"),
                                        encoding="utf-8")
    infm.generar_informes(tarea)
    return tarea


def _observacion(tarea, usuario, texto):
    ruta = tarea.directorio / "evaluaciones" / f"{usuario}.json"
    ev = json.loads(ruta.read_text(encoding="utf-8"))
    ev["observaciones_generales"] = texto
    ruta.write_text(json.dumps(ev, ensure_ascii=False), encoding="utf-8")


@requiere_typst
def test_generar_pdfs(tarea_preparada):
    tarea = _tarea_con_informes(tarea_preparada, ["S07Cascada", "S06Mejorable", "S08Manipulacion"])
    md = infm.dir_markdown(tarea) / "S07Cascada.md"
    md.write_text(md.read_text(encoding="utf-8").replace("Invertir la resta.", "Texto EDITADO por el profesor."),
                  encoding="utf-8")
    r = infm.generar_pdfs(tarea)
    res = {d["nombre"]: d["resultado"] for d in r["documentos"]}
    assert res == {"S06Mejorable": "generado", "S07Cascada": "generado", "resumen_profesor": "generado"}
    pdf = infm.dir_pdf(tarea) / "S07Cascada.pdf"
    if HAY_PDFTOTEXT:
        texto = texto_pdf(pdf)
        assert "Texto EDITADO por el profesor." in texto  # se compila el Markdown actual
        assert "huella_generada" not in texto

    # desactualizado sin editar: no se compila
    _observacion(tarea, "S06Mejorable", "Nueva observación.")
    r = infm.generar_pdfs(tarea)
    d = next(d for d in r["documentos"] if d["nombre"] == "S06Mejorable")
    assert d["resultado"] == "omitido" and "taskai informes" in d["motivo"]
    assert any("S06Mejorable" in a and "no lo entregues" in a for a in r["avisos"])

    # editado y desactualizado: solo con --forzar
    _observacion(tarea, "S07Cascada", "Otra observación.")
    infm.generar_informes(tarea)
    d = next(d for d in infm.generar_pdfs(tarea)["documentos"] if d["nombre"] == "S07Cascada")
    assert d["resultado"] == "omitido" and ".nuevo.md" in d["motivo"]
    d = next(d for d in infm.generar_pdfs(tarea, forzar=True)["documentos"] if d["nombre"] == "S07Cascada")
    assert d["resultado"] == "generado"


@requiere_typst
def test_cli_pdf(tarea_preparada, capsys):
    tarea = _tarea_con_informes(tarea_preparada, ["S07Cascada", "S06Mejorable"])
    capsys.readouterr()
    assert main(["pdf", str(tarea.directorio), "--usuario", "S07Cascada"]) == 0
    salida = capsys.readouterr().out
    assert "S07Cascada" in salida and "S06Mejorable" not in salida and "1 PDF en" in salida
    assert (infm.dir_pdf(tarea) / "S07Cascada.pdf").exists()
    assert main(["pdf", str(tarea.directorio), "--usuario", "NoExiste"]) == 2


def test_cli_pdf_sin_typst(tarea_preparada, monkeypatch, capsys):
    tarea = _tarea_con_informes(tarea_preparada, ["S07Cascada"])
    monkeypatch.setattr(ty, "ejecutable", lambda: None)
    assert main(["pdf", str(tarea.directorio)]) == 2
    assert "typst" in capsys.readouterr().err
