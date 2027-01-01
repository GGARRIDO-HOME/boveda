"""0.17.0: aplicar por servicio. Un CT puede tener varios programas y aplicar los reescribía y reiniciaba TODOS, aunque solo cambiara
uno (en el CT 917, cambiar un valor del scraper reiniciaba también la web). Con `--solo PROGRAMA` se tocan los elegidos y con
`--de SECRETO`, al rotar, los que usan ese secreto."""
import pytest

from boveda.motor import desplegador as D
from test_087_varios_por_ct import REGISTRO, _destino, correr, datos  # noqa: F401 - la misma máquina de juguete: app, w1 y w2

FICHEROS = {"app": "/opt/app/.env", "w1": "/opt/app/w1.env", "w2": "/opt/app/w2.env"}


def _escritos(d):
    return [a[0] for o, a, _ in d.llamadas if o == "escribir"]


def _reiniciados(d):
    return [a[0] for o, a, _ in d.llamadas if o == "reiniciar"]


def _leidos(d):
    return [a[0] for o, a, _ in d.llamadas if o == "leer"]


@pytest.mark.parametrize("solo, quedan, reinician", [
    (["w1"], ["w1"], ["w1"]), (["app"], ["app"], ["app-backend"]), (["w2", "app"], ["app", "w2"], ["w2", "app-backend"])])
def test_solo_se_toca_lo_elegido(datos, monkeypatch, solo, quedan, reinician):
    d = _destino()
    args = [x for s in solo for x in ("--solo", s)]
    assert correr(["201", "--aplicar", "--desatendido", "--quitar", "LOG", *args], d, monkeypatch) == 0
    assert _escritos(d) == [FICHEROS[s] for s in quedan] and _reiniciados(d) == reinician
    assert set(_leidos(d)) == {FICHEROS[s] for s in quedan}, "a los demás ni se les pregunta"


def test_lo_que_le_pase_a_otro_no_para_al_elegido(datos, monkeypatch, capsys):
    """LOG está en la máquina y no en la plantilla de app, y la de w2 no se puede rellenar: eso para a todos, pero no a w1 solo."""
    (datos / "services/w2/.env.template").write_text("A=${SECRET:no_hay}\n")
    assert correr(["201", "--aplicar", "--desatendido"], _destino(), monkeypatch) == 1
    d = _destino()
    assert correr(["201", "--aplicar", "--desatendido", "--solo", "w1"], d, monkeypatch) == 0
    assert _escritos(d) == [FICHEROS["w1"]]


def test_el_elegido_se_sigue_negando_si_perderia_algo(datos, monkeypatch):
    d = _destino()
    assert correr(["201", "--aplicar", "--desatendido", "--solo", "app"], d, monkeypatch) == D.SE_PERDERIAN
    assert _escritos(d) == []


@pytest.mark.parametrize("args, rc", [(["--solo", "nada"], 1), (["--solo"], 2), (["--solo", "../x"], 2), (["--de"], 2), (["--de", "A B"], 2)])
def test_un_filtro_que_no_vale_no_aplica_a_todos(datos, monkeypatch, args, rc):
    d = _destino()
    assert correr(["201", "--aplicar", "--desatendido", "--quitar", "LOG", *args], d, monkeypatch) == rc
    assert d.operaciones() == []


def _uno_cada_uno(datos):
    """app usa app_token; w1, otro_token (y su parte otro_token__b); w2, ninguno."""
    (datos / "services/w1/.env.template").write_text("A=${SECRET:otro_token__b}\n")
    (datos / "services/w2/.env.template").write_text("PUERTO=1\n")
    d201 = "destinos: [{ct: 201, servicio: "
    (datos / "ops/vault-mapa.yaml").write_text(
        "services:\n"
        f"  app_token: {{rotacion: interna, {d201}app, var: TOKEN}}]}}\n"
        "  otro_token: {rotacion: interna, destinos: []}\n"
        f"  mixto: {{rotacion: interna, {d201}w2, var: M}}, {{ct: 201, formato: fichero, fichero: /opt/m}}]}}\n"
        f"  de_w2: {{rotacion: interna, {d201}w2, formato: fichero, fichero: /opt/y}}]}}\n"
        "  suelto: {rotacion: interna, destinos: [{ct: 201, formato: fichero, fichero: /opt/x}]}\n"
        "  lejos: {rotacion: interna, destinos: [{ct: 202, formato: fichero, fichero: /opt/z}, "
        "{ct: 201, servicio: w2, formato: pem, fichero: /opt/p}]}\n" + REGISTRO[REGISTRO.index("despliegues:"):])


@pytest.mark.parametrize("secreto, usan", [
    ("app_token", {"app"}), ("otro_token", {"w1"}), ("otro_token__b", {"w1"}), ("de_w2", {"w2"}), ("lejos", {"w2"}),
    ("suelto", {"app", "w1", "w2"}), ("mixto", {"app", "w1", "w2"}), ("no_existe", {"app", "w1", "w2"})])
def test_quien_usa_un_secreto(datos, secreto, usan):
    """Ante la duda, todos: un destino que no dice de qué programa es, o un secreto que no usa ninguno."""
    from boveda.motor import datos as DT
    from boveda.motor import render
    _uno_cada_uno(datos)
    assert render.lo_usan(secreto, ["app", "w1", "w2"], "201", DT.datos()) == usan


def test_de_un_secreto_entrega_a_quien_lo_usa(datos, monkeypatch):
    _uno_cada_uno(datos)
    monkeypatch.setattr(D.render, "cargar_secrets", lambda d=None, avisos=None: {"APP_TOKEN": "x" * 20, "OTRO_TOKEN__B": "y" * 20})
    d = _destino()
    assert correr(["201", "--aplicar", "--desatendido", "--quitar", "LOG", "--de", "app_token"], d, monkeypatch) == 0
    assert _escritos(d) == [FICHEROS["app"]] and _reiniciados(d) == ["app-backend"]
    (datos / "services/w1/.env.template").unlink()
    d = _destino()
    assert correr(["201", "--de", "app_token"], d, monkeypatch) == 1, "con una plantilla que no se puede leer no se sabe: todos"


def test_la_vuelta_atras_devuelve_lo_que_cambio_ese_despliegue(datos, monkeypatch):
    """Antes solo volvía el del principal: con lo demás escrito en el mismo despliegue, se quedaba a medias sin decirlo."""
    d = _destino()
    sello = "20260822-153000"
    d.ficheros[FICHEROS["w1"] + ".bak-" + sello] = b"TOKEN=de-entonces\n"
    antes = d.ficheros[FICHEROS["app"]]
    assert correr(["201", "--rollback", sello, "--aplicar"], d, monkeypatch) == 0
    assert d.ficheros[FICHEROS["w1"]] == b"TOKEN=de-entonces\n" and d.ficheros[FICHEROS["app"]] == antes
    assert _reiniciados(d) == ["w1"]


def test_un_secundario_de_systemd_que_no_arranca_ya_no_pasa_por_bueno(datos, monkeypatch, capsys):
    p = datos / "ops/vault-mapa.yaml"
    p.write_text(p.read_text().replace("w2.env, secundario: true", "w2.env, secundario: true, reinicio: systemd"))
    d = _destino()
    d.unidades["w2"] = "failed"
    assert correr(["201", "--aplicar", "--desatendido", "--quitar", "LOG"], d, monkeypatch) == 1
    assert "w2 FALLIDA" in capsys.readouterr().out
