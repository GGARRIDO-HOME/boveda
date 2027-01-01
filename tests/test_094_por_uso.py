"""0.9.4: la guía para partir una clave que entra en todo en claves por uso (docs/CLAVES-POR-USO.md), y la ayuda que
lleva a ella desde Claves SSH."""
import pathlib

from boveda import ayudas as AY
from boveda import quien_entra as QE

GUIA = pathlib.Path(__file__).resolve().parent.parent / "docs" / "CLAVES-POR-USO.md"


def test_la_clave_que_entra_en_todo_lleva_a_la_ayuda(abierto, estado):
    h = "SHA256:" + "A" * 43
    entra = [{"usuario": "root", "huella": h, "desde": "", "command": False, "comentario": ""}]
    privada = [{"usuario": "root", "ruta": "/root/.ssh/id", "huella": h}]       # se sabe de quién es: lo que se avisa es que entra en todo
    QE.guardar(estado, {k: {"ok": True, "privadas": privada if k == "201" else [], "autorizadas": entra} for k in ("201", "202", "203")},
               "2026-12-21T10:00:00+00:00")
    html = abierto.get("/claves-ssh").get_data(as_text=True)
    assert "mejor una por uso" in html and AY.ancla("claves.por_uso") in html


def test_la_guia_usa_lo_que_hay_en_la_web():
    texto = " ".join(GUIA.read_text(encoding="utf-8").split())        # sin los saltos de línea del markdown
    for paso in ("Quién entra", "Root (firmado)", "Generar una clave SSH", "Autorizar o quitar una clave",
                 "Generadas por la bóveda en sus máquinas", "restrict", "from=", "La de la bóveda"):
        assert paso in texto, paso
    assert "docs/CLAVES-POR-USO.md" in AY.todas()["claves.por_uso"]["dudas"]
