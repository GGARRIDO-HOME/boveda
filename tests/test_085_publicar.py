"""0.8.5: «Publicar» = Guardar y Subir en un paso (boveda/app.py `guardar_publicar`, el botón de la cabecera y la
página Publicar). Lo pidió el dueño: Guardar y Subir sueltos, escondidos en Configuración, no tenían sentido.
Cada prueba tiene su mutante en tests/mutantes.d/085-publicar.py.
"""
from boveda import remoto as REM
from conftest import FRASE


def _con_remoto(monkeypatch, url="git@github.com:cuenta/datos.git"):
    monkeypatch.setattr(REM, "url_actual", lambda cfg, raiz: url)


def _llamadas(doble):
    return [c[0] for c in doble.llamadas if c[0] in ("commit", "subir")]


def test_guarda_y_sube_en_un_paso(abierto, doble, monkeypatch):
    _con_remoto(monkeypatch)
    doble.sucios.add("ops/vault-mapa.yaml")
    r = abierto.post("/guardar/publicar", {"mensaje": "alta de algo"})
    assert r.status_code == 200 and "Publicado: guardado y subido" in r.get_data(as_text=True)
    assert [c[0] for c in doble.commits] == ["alta de algo"]
    assert ("subir",) in doble.llamadas


def test_sin_copia_remota_solo_guarda(abierto, doble, monkeypatch):
    _con_remoto(monkeypatch, None)
    doble.sucios.add("ops/vault-mapa.yaml")
    r = abierto.post("/guardar/publicar", {"mensaje": "alta de algo"})
    assert "No hay copia remota" in r.get_data(as_text=True)
    assert doble.commits and ("subir",) not in doble.llamadas


def test_un_mensaje_con_valor_no_publica_nada(abierto, doble, monkeypatch):
    _con_remoto(monkeypatch)
    abierto.post("/secretos/api_token/revelar", {"frase": FRASE})          # la sesión conoce el valor
    doble.sucios.add("ops/vault-mapa.yaml")
    r = abierto.post("/guardar/publicar", {"mensaje": "ver " + doble.vault["services"]["API_TOKEN"]})
    assert r.status_code == 400 and doble.vault["services"]["API_TOKEN"] not in r.get_data(as_text=True)
    assert not doble.commits and ("subir",) not in doble.llamadas


def test_con_cambios_el_mensaje_es_obligatorio(abierto, doble, monkeypatch):
    _con_remoto(monkeypatch)
    doble.sucios.add("ops/vault-mapa.yaml")
    assert abierto.post("/guardar/publicar", {"mensaje": ""}).status_code == 400
    assert not doble.commits and ("subir",) not in doble.llamadas


def test_si_guardar_falla_no_sube(abierto, doble, monkeypatch):
    _con_remoto(monkeypatch)
    doble.sucios.add("ops/vault-mapa.yaml")
    doble.fallar["commit"] = "git dijo que no"
    r = abierto.post("/guardar/publicar", {"mensaje": "alta de algo"})
    assert "No se pudo guardar: no se ha subido nada." in r.get_data(as_text=True)
    assert ("subir",) not in doble.llamadas


def test_si_subir_falla_lo_dice(abierto, doble, monkeypatch):
    _con_remoto(monkeypatch)
    doble.sucios.add("ops/vault-mapa.yaml")
    doble.fallar["subir"] = "El remoto tiene cambios que aquí no están."
    html = abierto.post("/guardar/publicar", {"mensaje": "alta de algo"}).get_data(as_text=True)
    assert "Guardado, pero no se pudo subir" in html and "El remoto tiene cambios" in html


def test_solo_guardado_sube_sin_pedir_mensaje(abierto, doble, monkeypatch):
    _con_remoto(monkeypatch)
    monkeypatch.setattr(REM, "por_subir", lambda cfg, raiz: 2)
    html = abierto.get("/guardar").get_data(as_text=True)
    assert 'id="por-subir"' in html and 'id="mensaje"' not in html and 'id="publicar-mensaje"' not in html
    r = abierto.post("/guardar/publicar", {})
    assert r.status_code == 200 and "Publicado: subido" in r.get_data(as_text=True)
    assert not doble.commits and ("subir",) in doble.llamadas


def test_sin_sesion_no_publica(nav, doble, monkeypatch):
    _con_remoto(monkeypatch)
    doble.sucios.add("ops/vault-mapa.yaml")
    assert nav.post("/guardar/publicar", {"mensaje": "alta de algo"}).status_code in (302, 403)
    assert not doble.commits


def test_configuracion_ya_no_lleva_guardar(abierto):
    assert 'href="/guardar"' not in abierto.get("/configuracion").get_data(as_text=True)


def test_solo_cuenta_lo_que_la_boveda_guarda(abierto, doble, monkeypatch):
    """Visto en la demo: un fichero ajeno encendía «Publicar (1)» y «Guardar» decía que no había nada suyo."""
    import re
    from boveda.motor.paquete import MotorPaquete
    _con_remoto(monkeypatch)
    doble.GESTIONADOS = MotorPaquete.GESTIONADOS
    doble.sucios.add("vault/nota-ajena.txt")
    html = abierto.get("/salud").get_data(as_text=True)
    assert 'id="pendiente-guardar"' not in html
    pagina = abierto.get("/guardar").get_data(as_text=True)
    assert 'id="otros-cambios"' in pagina and "vault/nota-ajena.txt" in pagina and 'id="nada-que-publicar"' in pagina
    doble.sucios.add("ops/vault-mapa.yaml")
    assert re.search(r'id="pendiente-guardar"[^>]*>.*?Publicar (?:</span>)?\(1\)', abierto.get("/salud").get_data(as_text=True), re.S)
