"""0.8.11: «Ver el valor» a la vista en la ficha y «Ver el valor actual» en «Cambiar valor». Sigue pidiendo la frase."""
from tests.conftest import FRASE, csrf_de


def test_la_ficha_ensena_ver_el_valor_fuera_de_mas_acciones(abierto):
    html = abierto.get("/secretos/api_token").get_data(as_text=True)
    boton = 'id="ver-valor" href="/secretos/api_token/revelar"'
    assert boton in html and "Ver el valor</a>" in html
    assert html.index(boton) < html.index('class="pestanas apartados"')      # a la vista, arriba de los apartados


def test_cambiar_valor_tiene_el_ojo_para_ver_el_de_ahora(abierto):
    html = abierto.get("/secretos/api_token/valor").get_data(as_text=True)
    assert 'id="ver-actual" href="/secretos/api_token/revelar?volver=valor"' in html
    assert "Ver el valor actual" in html


def test_ver_el_actual_pide_la_frase_y_vuelve_a_cambiar_el_valor(abierto, doble):
    form = abierto.get("/secretos/api_token/revelar?volver=valor").get_data(as_text=True)
    assert 'name="frase"' in form and 'name="volver" value="valor"' in form
    token = csrf_de(abierto, "/secretos/api_token/revelar?volver=valor")
    r = abierto.post("/secretos/api_token/revelar", {"frase": FRASE, "_csrf": token, "volver": "valor"})
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and html.count(doble.vault["services"]["API_TOKEN"]) == 1
    assert 'href="/secretos/api_token/valor">Volver a cambiar el valor' in html
    sin = abierto.post("/secretos/api_token/revelar", {"_csrf": token, "volver": "valor"})
    assert sin.status_code == 403                                     # sin frase, nada


def test_sin_volver_no_ofrece_cambiar(abierto):
    token = csrf_de(abierto, "/secretos/api_token/revelar")
    html = abierto.post("/secretos/api_token/revelar", {"frase": FRASE, "_csrf": token}).get_data(as_text=True)
    assert "Volver a cambiar el valor" not in html
