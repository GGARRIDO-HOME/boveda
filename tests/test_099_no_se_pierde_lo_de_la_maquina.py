"""0.9.9: lo visto al aplicar en el CT 917 de verdad.

La simulación decía «SOLO CT: SCRAPING_PROXY_URL, SCRAPING_PROXY_SITES» y «Aplicar cambios» las quitó de los dos
ficheros sin avisar: el .env se escribe entero. Ahora el desplegador no escribe nada mientras haya variables de la
máquina que la plantilla no tiene y nadie confirmó que sobran (`--quitar VAR`). Vale para todo lo que despliega.
La web enseña la lista y pide marcar «Sí, sobran». «Importarlas» sabe una variable que está en varios servicios del
mismo CT y ya no ofrece lo que la plantilla tiene (una simulación vieja ofrecía duplicar secretos).
"""
import re

import yaml

from boveda.motor import desplegador as D
from dobles import Destino
from tests.test_motor_desplegador import ENV_VIEJO, correr, datos, sin_fallos_al_arrancar  # noqa: F401 - fixture

CON_PROXY = ENV_VIEJO + b"PROXY_URL=x\nPROXY_SITES=y\n"


def _pendiente(html):
    return re.search(r'name="pendiente" value="([^"]+)"', html).group(1)


# ── el desplegador ────────────────────────────────────────────────────────────

def test_no_despliega_si_se_perderian_variables_de_la_maquina(datos, monkeypatch, capsys):  # noqa: F811
    d = sin_fallos_al_arrancar(Destino())
    d.ficheros["/opt/app/.env"] = CON_PROXY
    assert correr(datos, ["201", "--aplicar", "--desatendido"], d, monkeypatch) == D.SE_PERDERIAN
    salida = capsys.readouterr()
    assert "NO SE DESPLIEGA" in salida.err and "PROXY_SITES, PROXY_URL" in salida.err
    assert d.ficheros["/opt/app/.env"] == CON_PROXY, "no se ha tocado nada"
    assert not {"escribir", "reiniciar", "recrear"} & set(d.operaciones())


def test_con_quitar_confirmado_si_despliega(datos, monkeypatch):  # noqa: F811
    d = sin_fallos_al_arrancar(Destino())
    d.ficheros["/opt/app/.env"] = CON_PROXY
    argv = ["201", "--aplicar", "--desatendido", "--quitar", "PROXY_URL", "--quitar", "PROXY_SITES"]
    assert correr(datos, argv, d, monkeypatch) == 0
    assert b"PROXY_URL" not in d.ficheros["/opt/app/.env"]


def test_quitar_solo_una_no_basta_si_hay_otra(datos, monkeypatch, capsys):  # noqa: F811
    d = sin_fallos_al_arrancar(Destino())
    d.ficheros["/opt/app/.env"] = CON_PROXY
    assert correr(datos, ["201", "--aplicar", "--desatendido", "--quitar", "PROXY_URL"], d, monkeypatch) == D.SE_PERDERIAN
    err = capsys.readouterr().err
    assert "PROXY_SITES" in err and "PROXY_URL" not in err.split("perderían:")[1]


def test_el_secundario_tambien_cuenta(datos, monkeypatch, capsys):  # noqa: F811
    d = sin_fallos_al_arrancar(Destino())
    d.ficheros["/opt/app/worker.env"] = b"TOKEN=viejo\nSOLO_WORKER=1\n"
    assert correr(datos, ["201", "--aplicar", "--desatendido"], d, monkeypatch) == D.SE_PERDERIAN
    assert "/opt/app/worker.env: SOLO_WORKER" in capsys.readouterr().err


def test_el_ensayo_sigue_diciendolo_sin_parar(datos, monkeypatch, capsys):  # noqa: F811
    d = sin_fallos_al_arrancar(Destino())
    d.ficheros["/opt/app/.env"] = CON_PROXY
    assert correr(datos, ["201"], d, monkeypatch) == 0
    assert "SOLO CT:  ['PROXY_SITES', 'PROXY_URL']" in capsys.readouterr().out


def test_quitar_exige_un_nombre_valido():
    for malo in (["201", "--quitar"], ["201", "--quitar", "A B"], ["201", "--quitar", "--aplicar"]):
        try:
            D._argumentos(malo)
        except D.Salir as s:
            assert s.codigo == 2
        else:
            raise AssertionError(malo)


def test_el_motor_pasa_lo_confirmado():
    from boveda.motor.paquete import MotorPaquete
    m = object.__new__(MotorPaquete)
    pedido = {}
    m._exigir_escritor = lambda: None
    m._mod = lambda modulo, *args: ["mod", *args]
    m._destino_arg = lambda ct: str(ct)
    m._correr = lambda args, clave=None, tiempo=None: pedido.setdefault("args", args)
    m.desplegar(917, "clave", ["B", "A", "A"])
    assert pedido["args"] == ["mod", "917", "--aplicar", "--desatendido", "--quitar", "A", "--quitar", "B"]


# ── la web ────────────────────────────────────────────────────────────────────

def test_aplicar_ensena_lo_que_se_perderia_y_pide_confirmarlo(abierto, doble):
    html = abierto.post("/entregar/ensayo", {"ct": "201"}).get_data(as_text=True)
    assert 'id="se-perderian"' in html and "<code>VIEJA_SOLO_CT</code>" in html
    assert 'name="quitar_solo_ct" value="1" required' in html and "Aplicar y quitar 1 variable(s)" in html
    r = abierto.post("/entregar/aplicar", {"pendiente": _pendiente(html)})
    assert r.status_code == 400 and "VIEJA_SOLO_CT" in r.get_data(as_text=True)
    assert not [x for x in doble.llamadas if x[0] == "desplegar"]
    # la simulación sigue valiendo: se confirma y se aplica
    r = abierto.post("/entregar/aplicar", {"pendiente": _pendiente(html), "quitar_solo_ct": "1"})
    assert r.status_code == 200
    assert ("desplegar-quitando", 201, "VIEJA_SOLO_CT") in doble.llamadas


def test_sin_nada_que_cambiar_lo_dice_y_deja_reiniciar(abierto, doble):
    doble.solo_ct = {}
    html = abierto.post("/entregar/ensayo", {"ct": "201"}).get_data(as_text=True)
    assert 'id="se-perderian"' not in html and 'id="nada-que-aplicar"' in html and ">Reiniciar igualmente</button>" in html
    assert abierto.post("/entregar/aplicar", {"pendiente": _pendiente(html)}).status_code == 200
    assert not [x for x in doble.llamadas if x[0] == "desplegar-quitando"]


def test_importar_no_ofrece_lo_que_la_plantilla_ya_tiene(abierto, doble):
    doble.solo_ct = {201: ["VIEJA_SOLO_CT", "API_TOKEN"]}   # API_TOKEN ya va a api_token: simulación vieja
    abierto.post("/entregar/ensayo", {"ct": "201"})
    html = abierto.get("/adoptar/201").get_data(as_text=True)
    assert 'name="accion_VIEJA_SOLO_CT"' in html and 'name="accion_API_TOKEN"' not in html
    r = abierto.post("/adoptar/201", {"accion_API_TOKEN": "secreto", "nombre_API_TOKEN": "otro_token"})
    assert r.status_code == 400, "no hay nada que importar: no se duplica"
    assert "otro_token" not in doble.texto_mapa


def test_una_variable_en_dos_servicios_se_importa_en_los_dos(abierto, doble, app):
    doble.texto_mapa = doble.texto_mapa.replace("  notas:\n    ct: 202\n", "  notas:\n    ct: 201\n", 1)
    doble.solo_ct = {201: ["VIEJA_SOLO_CT"]}
    abierto.post("/entregar/ensayo", {"ct": "201"})
    bloques = app.extensions["boveda"]["ensayos"].leer()["201"]["bloques"]
    assert {b["servicio"] for b in bloques} == {"tienda", "notas"}
    html = abierto.get("/adoptar/201").get_data(as_text=True)
    assert html.count('name="accion_VIEJA_SOLO_CT"') == 1 and "tienda, notas" in html
    doble.llamadas.clear()
    r = abierto.post("/adoptar/201", {"accion_VIEJA_SOLO_CT": "secreto", "nombre_VIEJA_SOLO_CT": "vieja",
                                      "modo_VIEJA_SOLO_CT": "externa"})
    assert r.status_code == 409, "el doble da otra huella en cada fichero: no es un solo secreto"
    assert "vieja" not in yaml.safe_load(doble.texto_mapa)["services"]


def test_una_variable_igual_en_dos_servicios_va_a_los_dos(abierto, doble, monkeypatch):
    doble.texto_mapa = doble.texto_mapa.replace("  notas:\n    ct: 202\n", "  notas:\n    ct: 201\n", 1)
    doble.solo_ct = {201: ["VIEJA_SOLO_CT"]}
    real = doble.huella_captura
    monkeypatch.setattr(doble, "huella_captura", lambda ct, ruta, var, s: real(ct, "/misma", var, s))
    abierto.post("/entregar/ensayo", {"ct": "201"})
    r = abierto.post("/adoptar/201", {"accion_VIEJA_SOLO_CT": "secreto", "nombre_VIEJA_SOLO_CT": "vieja",
                                      "modo_VIEJA_SOLO_CT": "externa"})
    assert r.status_code == 303, r.get_data(as_text=True)[-600:]
    e = yaml.safe_load(doble.texto_mapa)["services"]["vieja"]
    assert {d["servicio"] for d in e["destinos"]} == {"tienda", "notas"}
    assert "VIEJA_SOLO_CT=${SECRET:vieja}" in doble.plantillas["tienda"]
    assert "VIEJA_SOLO_CT=${SECRET:vieja}" in doble.plantillas["notas"]


def test_retirar_confirma_que_se_quitan_las_suyas(abierto, doble):
    html = abierto.post("/secretos/tienda_db/retirar/ensayo", {}).get_data(as_text=True)
    m = re.search(r'name="pendiente" value="([^"]+)"', html)
    assert m, html[-800:]
    texto = "RETIRAR"
    frase = re.search(r'name="confirmacion"[^>]*', html)
    datos_post = {"pendiente": m.group(1)}
    if frase:
        datos_post["confirmacion"] = texto
    abierto.post("/secretos/tienda_db/retirar/aplicar", datos_post)
    assert ("desplegar-quitando", 201, "tienda:DB_PASSWORD") in doble.llamadas, doble.llamadas
