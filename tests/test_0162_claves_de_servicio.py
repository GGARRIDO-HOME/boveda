"""0.16.2: una clave SSH por servicio, creada en la bóveda. Se crea y se escribe en la máquina en un paso, y se cambia en dos: primero
se enseña la pública (está dada de alta fuera, en GitHub), y al confirmar se escribe la privada.

De paso: cambiar un valor en la web no escribía los destinos que no son un .env, una rotación no decía el dueño del fichero (y el
receptor la rechazaba) y un destino nuevo no se podía ni simular."""
import datetime
import getpass
import json
import re

import pytest
import yaml

from boveda import app as A
from boveda import quien_entra as QE
from boveda.conectores import operaciones as op
from boveda.motor import claves as C
from boveda.motor import escritores as E
from boveda.motor import localizar as L
from boveda.motor.contrato import Resultado
from boveda.motor.rotacion import boveda_cli
from boveda.motor.rotacion import rotar as rot

import test_motor_rotacion as R
from orden_fakes import Banco
from test_paridad_escritores import TOPO
from test_web_flujos import _copias_ok, _pendiente

toy, entorno = R.toy, R.entorno
FICHERO = "/opt/claves/tienda"
ALTA = {"nombre": "deploy", "seccion": "services", "modo": "externa", "tipo": "ssh", "origen": "generado"}


def _mapa(doble):
    return yaml.safe_load(doble.texto_mapa)["services"]


def _html(r):
    return r.get_data(as_text=True)


def _entregas(doble):
    return [c[1:] for c in doble.llamadas if c[0] == "entregar_destino"]


def _con_destinos(doble, nombre, destinos):
    """Los destinos de un secreto, puestos en el mapa como si ya estuvieran (sin perder sus comentarios)."""
    from boveda import mapa_texto as MT
    t = doble.texto_mapa
    for d in destinos:
        t = MT.anadir_destino(t, nombre, d)
    doble.texto_mapa = t


@pytest.fixture
def con_clave(abierto, doble):
    r = abierto.post("/secretos/nuevo", {**ALTA, "para_servicio": "tienda", "para_fichero": FICHERO, "para_usuario": "tienda"})
    assert r.status_code == 200, _html(r)
    doble.llamadas.clear()
    return abierto


# ── crearla para un servicio ────────────────────────────────────────────────

def test_crearla_para_un_servicio_la_escribe_y_ensena_la_publica(abierto, doble):
    r = abierto.post("/secretos/nuevo", {**ALTA, "para_servicio": "tienda", "para_fichero": FICHERO, "para_usuario": "tienda"})
    html, e = _html(r), _mapa(doble)["deploy"]
    assert r.status_code == 200 and "Hecho" in html and f"La clave ya está en {FICHERO} (tienda, 201)" in html
    assert e["destinos"] == [{"ct": 201, "servicio": "tienda", "formato": "clave_ssh", "fichero": FICHERO, "modo": "0600", "dueno": "tienda"}]
    assert doble.en_disco[FICHERO] == doble.vault["services"]["DEPLOY"] and _entregas(doble) == [("deploy", 0)]
    assert f"{e['publica']} boveda:deploy" in html and "Deploy keys" in html and "PRIVATE" not in html
    assert not any(c[0] == "desplegar" for c in doble.llamadas), "no reinicia el servicio"


def test_no_pisa_un_fichero_que_ya_existe(abierto, doble):
    doble.en_disco[FICHERO] = "la de ahora"
    r = abierto.post("/secretos/nuevo", {**ALTA, "para_servicio": "tienda", "para_fichero": FICHERO})
    assert r.status_code == 400 and "Ya hay un fichero" in _html(r)
    assert "deploy" not in _mapa(doble) and doble.en_disco[FICHERO] == "la de ahora" and not _entregas(doble)


@pytest.mark.parametrize("campos, motivo", [
    ({"para_fichero": ""}, "en qué fichero"),
    ({"para_fichero": "/home/app/.ssh/deploy"}, "no escribe en .ssh"),
    ({"para_fichero": "relativa"}, ""),
    ({"para_usuario": "Root;id"}, "uno del sistema"),
    ({"para_servicio": "no-existe"}, "no está en el registro"),
])
def test_lo_que_no_vale_no_crea_nada(abierto, doble, campos, motivo):
    r = abierto.post("/secretos/nuevo", {**ALTA, "para_servicio": "tienda", "para_fichero": FICHERO, **campos})
    assert r.status_code == 400 and motivo in _html(r)
    assert "deploy" not in _mapa(doble) and not _entregas(doble)


def test_si_no_se_puede_escribir_lo_dice_y_la_clave_queda_guardada(abierto, doble):
    doble.fallar["entregar_destino"] = "no existe la carpeta"
    html = _html(abierto.post("/secretos/nuevo", {**ALTA, "para_servicio": "tienda", "para_fichero": FICHERO}))
    assert "Falló" in html and "La clave está guardada, pero no se ha podido escribir" in html and "Simular cambios en el CT 201" in html
    assert "DEPLOY" in doble.vault["services"] and _mapa(doble)["deploy"]["destinos"]


def test_sin_servicio_solo_se_guarda(abierto, doble):
    html = _html(abierto.post("/secretos/nuevo", ALTA))
    assert "Hecho" in html and _mapa(doble)["deploy"]["destinos"] == [] and not _entregas(doble) and "ssh-ed25519" in html


def test_el_formulario_viene_relleno_desde_el_servicio(abierto):
    assert "/secretos/nuevo?tipo=ssh&amp;servicio=tienda" in _html(abierto.get("/programas/tienda"))
    html = _html(abierto.get("/secretos/nuevo?tipo=ssh&servicio=tienda"))
    assert re.search(r'<option value="tienda" selected>', html) and re.search(r'value="generado" checked', html)
    assert re.search(r'value="pegado" checked', _html(abierto.get("/secretos/nuevo")))


# ── cambiarla en dos pasos ──────────────────────────────────────────────────

@pytest.mark.parametrize("modo", ["externa", "interna"])
def test_rotarla_ensena_antes_la_publica_y_despues_escribe(con_clave, doble, modo):
    doble.texto_mapa = doble.texto_mapa.replace("    rotacion: externa\n    creado", f"    rotacion: {modo}\n    creado", 1)
    antes, e = doble.vault["services"]["DEPLOY"], _mapa(doble)["deploy"]
    _copias_ok(con_clave, "deploy")
    assert "Generar y ver la pública" in _html(con_clave.get("/secretos/deploy/rotar"))
    html = _html(con_clave.post("/secretos/deploy/rotar/ensayo", {"origen": "generado"}))
    nueva = re.search(r"(ssh-ed25519 \S+) boveda:deploy", html).group(1)
    assert nueva != e["publica"] and "sin borrar todavía la anterior" in html and "Tienes 10 minutos" in html and C.huella("ssh", e["publica"]) in html
    assert doble.vault["services"]["DEPLOY"] == antes and not _entregas(doble), "al enseñarla no ha cambiado nada"
    html = _html(con_clave.post("/secretos/deploy/rotar/aplicar", {"pendiente": _pendiente(html)}))
    assert "Hecho" in html and "borra la pública anterior" in html and C.huella("ssh", e["publica"]) in html
    assert _mapa(doble)["deploy"]["publica"] == nueva == C.publica("ssh", doble.en_disco[FICHERO])
    assert A.SSH_NO_REINICIA in html and not any(c[0] == "desplegar" for c in doble.llamadas)


def test_si_falla_no_manda_borrar_la_anterior(con_clave, doble):
    _copias_ok(con_clave, "deploy")
    html = _html(con_clave.post("/secretos/deploy/rotar/ensayo", {"origen": "generado"}))
    doble.fallar["entregar_destino"] = "sin conexión"
    html = _html(con_clave.post("/secretos/deploy/rotar/aplicar", {"pendiente": _pendiente(html)}))
    assert "Falló" in html and "No borres todavía la pública anterior" in html and "Comprueba que el servicio entra" not in html


def test_una_clave_pegada_con_sus_saltos_tambien_vale(con_clave, doble):
    _copias_ok(con_clave, "deploy")
    mia = C.generar("ssh")
    r = con_clave.post("/secretos/deploy/rotar/ensayo", {"origen": "pegado", "valor": C.desescapar(mia)})
    assert r.status_code == 200 and C.publica("ssh", mia) in _html(r) and "PRIVATE" not in _html(r)
    assert con_clave.post("/secretos/deploy/rotar/ensayo", {"origen": "pegado", "valor": "no es una clave"}).status_code == 400


def test_si_la_boveda_pone_la_publica_la_rotacion_interna_sigue_siendo_de_una_vez():
    f = {"seccion": "services", "modo": "interna", "tipo": "ssh", "destinos": [{"formato": "clave_ssh"}, {"formato": "authorized_keys"}]}
    assert A.flujo_de_rotacion(f)[0] == "interna"
    assert A.flujo_de_rotacion({**f, "destinos": f["destinos"][:1]})[0] == "externa"
    assert A.flujo_de_rotacion({**f, "tipo": "wireguard", "destinos": []})[0] == "interna"


# ── cambiar un valor llega a todos sus destinos ─────────────────────────────

FICHA = {"ct": 201, "formato": "fichero", "fichero": "/opt/tienda/token", "modo": "0600"}


def _cambiar(nav, nombre, valor="un-valor-nuevo-123456"):
    html = _html(nav.post(f"/secretos/{nombre}/valor/ensayo", {"origen": "pegado", "valor": valor}))
    return html, _html(nav.post(f"/secretos/{nombre}/valor/aplicar", {"pendiente": _pendiente(html)}))


def test_cambiar_el_valor_escribe_tambien_los_ficheros(abierto, doble):
    _con_destinos(doble, "api_token", [FICHA])
    ensayo, html = _cambiar(abierto, "api_token")
    assert "/opt/tienda/token no existe: se crea entero." in ensayo and "1 fichero(s)" in ensayo
    assert "Hecho" in html and doble.en_disco["/opt/tienda/token"] == "un-valor-nuevo-123456"
    orden = [c[0] for c in doble.llamadas if c[0] in ("poner", "entregar_destino", "desplegar")]
    assert orden == ["poner", "entregar_destino", "desplegar"], "el servicio reinicia con el fichero ya cambiado"


def test_si_un_fichero_falla_sigue_con_los_demas_y_no_dice_hecho(abierto, doble, monkeypatch):
    _con_destinos(doble, "api_token", [FICHA, {**FICHA, "ct": 129, "fichero": "/opt/otro/token"}])
    real = doble.entregar_destino
    monkeypatch.setattr(doble, "entregar_destino", lambda n, i, k: Resultado(1, "sin conexión") if i == 1 else real(n, i, k))
    _, html = _cambiar(abierto, "api_token")
    assert "Falló" in html and "sin conexión" in html and "/opt/otro/token" in doble.en_disco
    assert any(c[0] == "desplegar" for c in doble.llamadas)


def test_lo_que_se_escribe_a_mano_se_dice(abierto, doble):
    _con_destinos(doble, "api_token", [{"ct": 128, "servicio": "nube", "fichero": "config.php", "escritura": "manual_occ"}])
    _, html = _cambiar(abierto, "api_token")
    assert "ESCRÍBELO TÚ" in html and "config.php (nube)" in html and not _entregas(doble)


def test_la_publica_de_antes_no_se_quita_si_la_privada_no_llego(con_clave, doble, app):
    _con_destinos(doble, "deploy", [{"ct": 129, "formato": "authorized_keys", "fichero": "git"},
                                    {"ct": 129, "formato": "clave_ssh", "fichero": "/opt/claves/otra"}])
    with app.app_context():
        assert [(i, d["formato"]) for i, d in A.en_su_fichero("deploy")[0]] == [(0, "clave_ssh"), (2, "clave_ssh"), (1, "authorized_keys")]
    doble.fallar["entregar_destino"] = "sin conexión"
    html = _html(con_clave.post("/secretos/deploy/valor/ensayo", {"origen": "generado"}))
    con_clave.post("/secretos/deploy/valor/aplicar", {"pendiente": _pendiente(html)})
    assert _entregas(doble) == [("deploy", 0), ("deploy", 2)]


def test_la_fecha_del_cambio_queda_apuntada(abierto, doble):
    _cambiar(abierto, "api_token")
    assert str(_mapa(doble)["api_token"]["rotado"]) == datetime.date.today().isoformat()


def test_si_la_fecha_no_se_puede_apuntar_el_valor_se_entrega_igual(abierto, doble, monkeypatch):
    from boveda import mapa_texto as MT
    real = MT.marcar_campo

    def marcar(t, n, campo, v):
        if campo == "rotado":
            raise MT.EdicionImposible("la entrada va en una línea")
        return real(t, n, campo, v)
    monkeypatch.setattr(MT, "marcar_campo", marcar)
    _, html = _cambiar(abierto, "api_token")
    assert "Hecho" in html and "La fecha del cambio no se ha apuntado" in html and any(c[0] == "desplegar" for c in doble.llamadas)


def test_una_clave_ssh_no_pide_reiniciar_un_servicio_de_su_dueno(con_clave, doble, app):
    doble.texto_mapa = re.sub(r"(  tienda:\n(?:    .*\n)*?)(    env:)", r"\1    reinicio: ninguno\n\2", doble.texto_mapa, count=1)
    assert yaml.safe_load(doble.texto_mapa)["despliegues"]["tienda"]["reinicio"] == "ninguno"
    with app.app_context():
        assert A.los_reinicia_su_dueno("deploy") == ([], True)
        assert A.los_reinicia_su_dueno("api_token")[0] == ["tienda en 201"]


# ── el motor y el receptor de verdad ────────────────────────────────────────

@pytest.fixture
def banco(tmp_path):
    b = Banco(tmp_path)
    return b, op.Orden({"nodo1": op.Conexion(host="nodo1", clave=b.raiz / "clave", known_hosts=b.raiz / "known",
                                             ssh=str(b.ssh_falso()))}, TOPO)


def test_el_receptor_rechaza_un_fichero_con_dueno_si_no_se_dice(banco):
    b, c = banco
    yo, ruta = getpass.getuser(), b.p("opt/app/deploy")
    b.cfg["cts"]["201"]["ficheros"][ruta] = f"0640 {yo}"
    b.escribir_config()
    d, v = {"ct": 201, "formato": "clave_ssh", "fichero": ruta, "modo": "0640", "dueno": yo}, C.generar("ssh")
    assert not E.escribir(201, "clave_ssh", ruta, v, conector=c), "así escribía la rotación"
    assert E.escribir(201, "clave_ssh", ruta, v, conector=c, **E.permisos(d))


def test_los_permisos_son_los_de_la_configuracion_firmada():
    todo = {"modo": "0640", "dueno": "app"}
    assert E.permisos({"formato": "pem", **todo}) == todo and E.permisos({"formato": "yaml", **todo}) == {}
    assert E.permisos({"formato": "postfix_sasl", **todo}) == {"modo": "0640"} and E.permisos({"formato": "pem"}) == {}
    assert rot._cmd_escritor({"ct": 201, "formato": "pem", "fichero": "/x", **todo})[-4:] == ["--modo", "0640", "--dueno", "app"]


def test_un_destino_que_aun_no_esta_en_el_registro_se_puede_simular(banco):
    b, c = banco
    d = {"ct": "201", "formato": "clave_ssh", "fichero": b.p("opt/app/nueva")}
    assert L.ensayar(d, c)["accion"] == "crear"
    (b.raiz / "opt/app/nueva").write_text("algo\n")
    assert L.ensayar(d, c)["accion"] == "reemplazar"
    b.limites["raices"] = [b.p("var")]
    b.escribir_config()
    r = L.ensayar(d, c)
    assert not r["ok"] and "fuera de las carpetas que esa máquina deja a la bóveda" in r["motivo"]


def test_la_rotacion_interna_dice_el_modo_y_el_dueno(toy, entorno, monkeypatch):
    mapa = toy / "ops/vault-mapa.yaml"
    from boveda import mapa_texto as MT
    for d in ({"ct": 201, "formato": "fichero", "fichero": "/opt/app/token", "modo": "0640", "dueno": "app"},
              {"ct": 201, "formato": "yaml", "fichero": "/opt/app/c.yml", "clave": "token"}):
        mapa.write_text(MT.anadir_destino(mapa.read_text(), "app_token", d))
    R._sin_comprobaciones_en_vivo(monkeypatch)
    escritos = {}
    monkeypatch.setattr(R.escritores, "escribir", lambda ct, formato, ruta, valor, **k: escritos.update(
        {ruta: (k.get("modo"), k.get("dueno"))}) or True)
    monkeypatch.setattr(boveda_cli, "_reiniciar", lambda ct, svc: True)
    assert boveda_cli.rotar("app_token", True, "prueba") == 0
    assert escritos["/opt/app/token"] == ("0640", "app") and escritos["/opt/app/c.yml"] == (None, None)


# ── la tarjeta del Resumen ──────────────────────────────────────────────────

H1, H2 = "SHA256:" + "A" * 43, "SHA256:" + "B" * 43


def _tarjeta(nav):
    return re.search(r'<a class="cifra" href="(/claves-ssh[^"]*)">.*?<strong>(\d+)</strong>(.*?)</a>', _html(nav.get("/")), re.S).groups()


def test_sin_haber_mirado_no_dice_al_dia(abierto, estado):
    ir, n, texto = _tarjeta(abierto)
    assert (ir, n) == ("/claves-ssh#quien-entra", "0") and "sin mirar" in texto and "al día" not in texto
    QE.guardar(estado, {"201": {"ok": True, "privadas": [{"usuario": "app", "ruta": "/home/app/.ssh/k", "huella": H1}],
                                "autorizadas": [{"usuario": "root", "huella": H2}]}}, "2027-01-01T10:00:00+00:00")
    ir, n, texto = _tarjeta(abierto)
    assert (ir, n) == ("/claves-ssh#quien-entra", "2") and "1 revisar" in texto and "sin mirar" not in texto


def test_una_clave_de_la_boveda_vista_en_una_maquina_cuenta_una_vez(con_clave, doble, estado):
    h = C.huella("ssh", _mapa(doble)["deploy"]["publica"])
    QE.guardar(estado, {"201": {"ok": True, "privadas": [{"usuario": "app", "ruta": "/opt/claves/tienda", "huella": h}],
                                "autorizadas": []}}, "2027-01-01T10:00:00+00:00")
    assert _tarjeta(con_clave)[1] == "1"


def test_el_resumen_propone_mirar_las_claves_hasta_que_se_mira(abierto, estado):
    (estado / "nodos-conectados.json").write_text(json.dumps({"version": 1, "nodos": {"nodo1": {"host": "192.0.2.1", "puerto": 22}}}))
    assert "Aún no se ha mirado qué claves SSH" in _html(abierto.get("/"))
    QE.guardar(estado, {}, "2027-01-01T10:00:00+00:00")
    assert "Aún no se ha mirado qué claves SSH" not in _html(abierto.get("/"))
