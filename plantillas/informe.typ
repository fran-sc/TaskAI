// Plantilla Typst de los informes de TaskAI (A4).
// `taskai pdf` la copia junto al documento generado y la importa así:
//   #import "informe.typ": informe
//   #show: informe.with(titulo: "...", alumno: "...")
// Puede editarse (márgenes, tipografía, colores). Solo se dispone de las
// fuentes integradas en Typst: Libertinus Serif, New Computer Modern y
// DejaVu Sans Mono.

#let gris = luma(110)
#let fondo = luma(244)

#let informe(titulo: "", alumno: "", cuerpo) = {
  set document(title: if alumno != "" { titulo + " — " + alumno } else { titulo })
  set text(lang: "es", font: "Libertinus Serif", size: 10.5pt)
  set par(leading: 0.62em, spacing: 0.9em)
  set page(
    paper: "a4",
    margin: (x: 2cm, top: 2.4cm, bottom: 2.2cm),
    header: context {
      if counter(page).get().first() > 1 {
        set text(8pt, fill: gris)
        titulo
        h(1fr)
        alumno
        v(-0.6em)
        line(length: 100%, stroke: 0.4pt + gris)
      }
    },
    footer: context {
      set text(8pt, fill: gris)
      h(1fr)
      [Página #counter(page).display("1 de 1", both: true)]
      h(1fr)
    },
  )

  show heading.where(level: 1): it => {
    set text(17pt)
    block(below: 1em, it)
  }
  show heading.where(level: 2): it => {
    set text(13.5pt)
    block(above: 1.4em, below: 0.8em, it)
  }
  show heading.where(level: 3): it => {
    set text(11.5pt)
    block(above: 1.3em, below: 0.7em, sticky: true, it)
  }

  show raw: set text(font: "DejaVu Sans Mono", size: 8.5pt)
  show raw.where(block: true): it => block(
    fill: fondo, inset: 8pt, radius: 3pt, width: 100%, breakable: true, it,
  )

  set table(
    stroke: 0.5pt + luma(185),
    inset: (x: 6pt, y: 4pt),
    fill: (x, y) => if y == 0 { luma(232) },
  )
  show table.cell.where(y: 0): strong

  show quote.where(block: true): it => block(
    fill: fondo, inset: (x: 10pt, y: 6pt), stroke: (left: 2pt + luma(170)), width: 100%, it.body,
  )

  set list(indent: 0.6em)
  set enum(indent: 0.6em)

  cuerpo
}
