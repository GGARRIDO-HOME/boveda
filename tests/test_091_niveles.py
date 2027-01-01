"""0.9.1: niveles en los límites (lectura, secretos, root) y `claves_listar` («quién entra dónde»). docs/DISENO-0.9.md §1."""
import base64
import hashlib
import json
import os
import pathlib
import subprocess

import pytest

from orden_fakes import Banco
from boveda import niveles as NV
from boveda import nodos_conexion as NC
from boveda import quien_entra as QE
from boveda.conectores import instalar_nodo as IN
from boveda.conectores import operaciones as op
from boveda.conectores import orden_forzada as of
from boveda.motor import quien_entra as MQ
from test_050_web_inventario import BLOB, _conectado

# La cabecera de una privada, armada al vuelo (escrita entera, el escáner de secretos la tomaría por una de verdad).
CABECERA_PRIVADA = "-----BEGIN " + "OPENSSH PRIVATE" + " KEY-----"


def _blob(semilla: str) -> str:
    """Un blob con forma de clave pública (base64 de bytes inventados): no es una clave de nadie."""
    return base64.b64encode(hashlib.sha512(semilla.encode()).digest()).decode()


def _huella(blob: str) -> str:
    return "SHA256:" + base64.b64encode(hashlib.sha256(base64.b64decode(blob)).digest()).decode().rstrip("=")


@pytest.fixture
def banco(tmp_path):
    return Banco(tmp_path)


# ── el receptor: cada operación con su nivel ─────────────────────────────────

def test_sin_niveles_todo_sigue_en_secretos(banco):
    assert of.nivel_de(banco.limites, "201") == "secretos" and of.nivel_de(banco.limites, "nodo") == "secretos"
    ruta = banco.p("opt/app/.env")
    rc, _o, err = banco.orden(f"escribir 201 {ruta} 0600 nuevo - 20260101-010101", entrada=b"A=1\n")
    assert rc == 0, err


def test_en_lectura_se_lee_pero_no_se_escribe(banco):
    ruta = banco.p("opt/app/.env")
    assert banco.orden(f"escribir 201 {ruta} 0600 nuevo - 20260101-010101", entrada=b"A=1\n")[0] == 0
    banco.limites["niveles"] = {"201": "lectura"}
    banco.escribir_config()
    rc, out, _err = banco.orden(f"leer 201 {ruta}")
    assert rc == 0 and out == b"A=1\n"
    previa = hashlib.sha256(b"A=1\n").hexdigest()
    rc, _o, err = banco.orden(f"escribir 201 {ruta} 0600 {previa} - 20260101-010102", entrada=b"A=2\n")
    assert rc == of.RECHAZO and "--nivel 201=secretos" in err and "lectura" in err
    assert pathlib.Path(ruta).read_bytes() == b"A=1\n"
    # Los otros CT, sin decir nada, siguen en secretos.
    assert of.nivel_de(banco.limites, "129") == "secretos"


def test_el_nivel_del_nodo_vale_para_el_propio_nodo(banco):
    banco.limites["niveles"] = {"nodo": "lectura"}
    banco.escribir_config()
    ruta = banco.p("etc/postfix/sasl_passwd")
    rc, _o, err = banco.orden(f"escribir nodo {ruta} 0600 nuevo - 20260101-010101", entrada=b"x\n")
    assert rc == of.RECHAZO and "--nivel nodo=secretos" in err
    # El cerrojo no depende del nivel.
    assert banco.orden("cerrojo_leer nodo")[0] in (0, of.NO_EXISTE)


def test_las_operaciones_sin_nivel_y_las_de_lectura():
    assert of.nivel_necesario("cerrojo_tomar") is None and of.nivel_necesario("entrada") is None
    assert of.nivel_necesario("configurar") is None
    for o in ("inventario", "claves_listar", "leer", "buscar", "autorizadas"):
        assert of.nivel_necesario(o) == "lectura", o
    for o in ("escribir", "reiniciar", "autorizar", "dar_acceso", "postgres_fila"):
        assert of.nivel_necesario(o) == "secretos", o
    # Toda operación del receptor tiene su nivel decidido (ninguna queda en el aire).
    assert set(of.OPERACIONES_DE_NIVEL_LECTURA) <= set(of.OPERACIONES) | {of.OPERACION_CONFIGURAR}
    assert set(of.OPERACIONES_SIN_NIVEL) <= set(of.OPERACIONES) | {of.OPERACION_CONFIGURAR}


def test_los_limites_validan_los_niveles(banco):
    base = dict(banco.limites)
    of.validar_limites({**base, "niveles": {"201": "root", "nodo": "lectura"}})
    for malo in ({"201": "todo"}, {"local": "root"}, {"x": "lectura"}, ["201"], {"201": None}):
        with pytest.raises(of.ConfiguracionNoValida):
            of.validar_limites({**base, "niveles": malo})
    maq = {"version": 1, "modo": of.MODO_MAQUINA, "nodo": "vps", "raices": ["/opt"]}
    of.validar_limites({**maq, "niveles": {"local": "lectura"}})
    with pytest.raises(of.ConfiguracionNoValida):
        of.validar_limites({**maq, "niveles": {"201": "lectura"}})


def test_la_configuracion_solo_puede_bajar_el_nivel(banco):
    lim = {**banco.limites, "niveles": {"201": "lectura"}}
    of.comprobar_limites({"version": 1, "cts": {}, "niveles": {"201": "lectura", "129": "lectura"}}, lim)
    with pytest.raises(of.ConfiguracionNoValida, match="más que los límites"):
        of.comprobar_limites({"version": 1, "cts": {}, "niveles": {"201": "secretos"}}, lim)
    with pytest.raises(of.ConfiguracionNoValida):
        of.comprobar_limites({"version": 1, "cts": {}, "niveles": {"129": "root"}}, lim)
    # La bajada vale en el receptor: secretos en los límites, lectura en la configuración.
    assert of.nivel_de({"niveles": {}}, "129", {"niveles": {"129": "lectura"}}) == "lectura"
    assert of.nivel_de({"niveles": {"129": "lectura"}}, "129", {"niveles": {"129": "root"}}) == "lectura"


def test_una_configuracion_que_baja_el_nivel_frena_la_escritura(banco):
    banco.cfg["niveles"] = {"201": "lectura"}
    banco.escribir_config()
    ruta = banco.p("opt/app/.env")
    rc, _o, err = banco.orden(f"escribir 201 {ruta} 0600 nuevo - 20260101-010101", entrada=b"A=1\n")
    assert rc == of.RECHAZO and "lectura" in err and not pathlib.Path(ruta).exists()


def test_el_inventario_dice_el_nivel(banco):
    banco.limites["niveles"] = {"201": "root", "nodo": "lectura"}
    banco.escribir_config()
    rc, out, err = banco.orden("inventario nodo")
    assert rc == 0, err
    d = json.loads(out)
    assert d["nivel"] == "lectura"
    g = {x["id"]: x for x in d["guests"]}
    assert g["201"]["nivel"] == "root" and g["129"]["nivel"] == "secretos"


# ── claves_listar: el guion y su filtro ──────────────────────────────────────

def _maquina_de_claves(tmp_path):
    """Un /etc/passwd de juguete con dos usuarios, sus ~/.ssh y un tercero con .ssh enlazado (no se sigue)."""
    casa = tmp_path / "home"
    for u in ("ana", "deploy", "otro"):
        (casa / u).mkdir(parents=True)
    ssh = casa / "ana" / ".ssh"
    ssh.mkdir()
    (ssh / "id_ed25519").write_text(CABECERA_PRIVADA + "\ncontenido-que-no-sale\n")
    (ssh / "id_ed25519.pub").write_text(f"ssh-ed25519 {_blob('ana')} ana@pc\n")
    (ssh / "sin_pub").write_text(CABECERA_PRIVADA + "\notro-contenido-que-no-sale\n")
    (ssh / "notas.txt").write_text("nada\n")
    (ssh / "authorized_keys").write_text(
        f"# comentario\n\nssh-ed25519 {_blob('x')} portatil de ana\n"
        f'from="10.0.0.5",command="/usr/bin/true",restrict ssh-ed25519 {_blob("y")} boveda:copia\n')
    d = casa / "deploy" / ".ssh"
    d.mkdir()
    (d / "authorized_keys").symlink_to(ssh / "authorized_keys")        # enlace a otro sitio: no se sigue
    (casa / "otro" / ".ssh").symlink_to(ssh)                            # .ssh enlazado: no se sigue
    passwd = tmp_path / "passwd"
    passwd.write_text("".join(f"{u}:x:100{i}:100{i}::{casa / u}:/bin/sh\n" for i, u in enumerate(("ana", "deploy",
                                                                                                    "otro"))))
    return of.GUION_CLAVES_LISTAR.replace("/etc/passwd", str(passwd))


def test_el_guion_lista_claves_sin_contenido(tmp_path):
    guion = _maquina_de_claves(tmp_path)
    r = subprocess.run(["sh", "-c", guion], capture_output=True, env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"})
    assert r.returncode == 0, r.stderr
    assert b"contenido-que-no-sale" not in r.stdout and b"PRIVATE" not in r.stdout
    d = json.loads(of.claves_listadas(r.stdout))
    priv = {p["ruta"].rsplit("/", 1)[1]: p for p in d["privadas"]}
    assert set(priv) == {"id_ed25519", "sin_pub"}, "solo las privadas, y no las de un .ssh enlazado"
    assert priv["id_ed25519"]["blob"] == _blob("ana") and priv["id_ed25519"]["usuario"] == "ana"
    aut = d["autorizadas"]
    assert [a["usuario"] for a in aut] == ["ana", "ana"], "el authorized_keys enlazado de deploy no se sigue"
    assert aut[0] == {"usuario": "ana", "tipo": "ssh-ed25519", "blob": _blob("x"), "desde": "", "command": False,
                      "comentario": "portatil_de_ana"}
    assert aut[1]["desde"] == "10.0.0.5" and aut[1]["command"] is True and aut[1]["comentario"] == "boveda:copia"


def test_el_filtro_descarta_lo_que_no_tiene_su_forma():
    sale = of.claves_listadas("\n".join([
        f"PRIV ana /home/ana/.ssh/id ssh-ed25519 {_blob('a')}",
        f"PRIV ana /home/ana/.ssh/id {CABECERA_PRIVADA}",                      # contenido de una privada: fuera
        "PRIV ana /home/ana/.ssh/id ssh-ed25519 b3BlbnNzaC1rZXktdjEAAAAA BBBB",   # de más: fuera
        "PRIVH ana /home/ana/.ssh/x SHA256:" + "A" * 43,
        "PRIVH ana /home/ana/.ssh/y basura",
        f"AUT ana ssh-ed25519 {_blob('b')} - no -",
        f"AUT ana ssh-dss {_blob('c')} - no -",                                 # tipo que no está en la lista
        f"AUT ana ssh-ed25519 {_blob('d')} \"$(id)\" no -",
        f"AUT Ana!; ssh-ed25519 {_blob('e')} - no -",
    ]).encode())
    d = json.loads(sale)
    assert [p.get("blob", p.get("huella")) for p in d["privadas"]] == [_blob("a"), "SHA256:" + "A" * 43, ""]
    assert [a["blob"] for a in d["autorizadas"]] == [_blob("b")]


def test_claves_listar_en_el_receptor_solo_es_de_lectura(banco):
    banco.limites["niveles"] = {"201": "lectura"}
    banco.escribir_config()
    rc, out, err = banco.orden("claves_listar 201")
    assert rc == 0, err
    assert set(json.loads(out)) == {"privadas", "autorizadas"}
    assert banco.orden("claves_listar nadie")[0] == of.RECHAZO


def test_el_cliente_vuelve_a_validar_y_solo_guarda_huellas():
    d = {"privadas": [{"usuario": "ana", "ruta": "/home/ana/.ssh/id", "tipo": "ssh-ed25519", "blob": _blob("a")},
                      {"usuario": "ana", "ruta": "/home/ana/.ssh/x", "huella": "SHA256:" + "B" * 43},
                      {"usuario": "ana; rm", "ruta": "/x", "huella": ""}],
         "autorizadas": [{"usuario": "root", "tipo": "ssh-ed25519", "blob": _blob("b"), "desde": "10.0.0.1",
                          "command": True, "comentario": "boveda"},
                         {"usuario": "root", "tipo": "ssh-ed25519", "blob": "A" * 17, "desde": "",
                          "command": False, "comentario": ""}]}
    r = op.claves_listar_valido(json.dumps(d).encode())
    assert r["privadas"] == [{"usuario": "ana", "ruta": "/home/ana/.ssh/id", "huella": _huella(_blob("a")),
                              "tipo": "ssh-ed25519"},
                             {"usuario": "ana", "ruta": "/home/ana/.ssh/x", "huella": "SHA256:" + "B" * 43, "tipo": ""}]
    assert r["autorizadas"] == [{"usuario": "root", "tipo": "ssh-ed25519", "huella": _huella(_blob("b")),
                                 "desde": "10.0.0.1", "command": True, "comentario": "boveda"}]
    assert "blob" not in json.dumps(r)
    with pytest.raises(op.ComprobacionFallida):
        op.claves_listar_valido(b"[]")


# ── la consola: --nivel ──────────────────────────────────────────────────────

def _limites_en(raiz: pathlib.Path, lim: dict) -> pathlib.Path:
    ruta = raiz / "etc/boveda" / of.LIMITES_NOMBRE
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(json.dumps(lim))
    return ruta


def test_nivel_desde_la_consola(tmp_path):
    lim = {"version": 1, "nodo": "nodo5", "cts": ["201"], "raices": ["/opt"], "raices_nodo": []}
    ruta = _limites_en(tmp_path, lim)
    vistos = []
    assert IN.cambiar_niveles(str(tmp_path), ["201=root", "nodo=lectura"], registrar=vistos.append) == [
        "201: secretos -> root", "nodo: secretos -> lectura"]
    assert json.loads(ruta.read_text())["niveles"] == {"201": "root", "nodo": "lectura"}
    assert vistos and "201: secretos -> root" in vistos[0]
    # Volver a secretos quita la entrada; sin cambios no se escribe nada.
    assert IN.cambiar_niveles(str(tmp_path), ["201=secretos"]) == ["201: root -> secretos"]
    assert json.loads(ruta.read_text())["niveles"] == {"nodo": "lectura"}
    antes = ruta.stat().st_mtime_ns
    assert IN.cambiar_niveles(str(tmp_path), ["nodo=lectura"]) == [] and ruta.stat().st_mtime_ns == antes
    IN.cambiar_niveles(str(tmp_path), ["nodo=secretos"])
    assert "niveles" not in json.loads(ruta.read_text())
    for malo in (["local=root"], ["201=todo"], ["201"], ["nodo=root;rm"]):
        with pytest.raises(IN.ErrorInstalacion):
            IN.cambiar_niveles(str(tmp_path), malo)


def test_nivel_en_una_maquina(tmp_path):
    ruta = _limites_en(tmp_path, {"version": 1, "modo": of.MODO_MAQUINA, "nodo": "vps", "raices": ["/opt"]})
    assert IN.cambiar_niveles(str(tmp_path), ["local=lectura"]) == ["local: secretos -> lectura"]
    assert json.loads(ruta.read_text())["niveles"] == {"local": "lectura"}
    with pytest.raises(IN.ErrorInstalacion, match="no es un objetivo"):
        IN.cambiar_niveles(str(tmp_path), ["201=root"])


def test_nivel_sin_limites_o_con_otras_opciones(tmp_path):
    with pytest.raises(IN.ErrorInstalacion, match="aún no hay límites"):
        IN.cambiar_niveles(str(tmp_path), ["nodo=lectura"])
    ruta = _limites_en(tmp_path, {"version": 1, "nodo": "nodo5", "cts": ["201"], "raices": ["/opt"],
                                  "raices_nodo": []})
    assert IN.main(["--nivel", "nodo=lectura", "--nodo", "nodo5", "--raiz", str(tmp_path)]) == 2
    assert "niveles" not in json.loads(ruta.read_text())
    assert IN.main(["--nivel", "201=root", "--raiz", str(tmp_path)]) == 0


# ── la web: lo que dijo cada máquina ─────────────────────────────────────────

def test_los_niveles_de_la_web_son_los_del_receptor():
    assert NV.NIVELES == of.NIVELES == QE.NIVELES


def test_anotar_niveles_dice_lo_que_cambio(tmp_path):
    assert NV.anotar(tmp_path, {"201": "secretos", "nodo:n5": "lectura", "x y": "root", "202": "todo"}) == []
    assert NV.cargar(tmp_path).keys() == {"201", "nodo:n5"}
    assert json.loads((tmp_path / NV.FICHERO).read_text())["niveles"].keys() == {"201", "nodo:n5"}
    assert NV.anotar(tmp_path, {"201": "root", "nodo:n5": "lectura"}) == [("201", "secretos", "root")]
    assert NV.nivel(tmp_path, "201") == "root" and NV.nivel(tmp_path, "999") == ""
    assert oct((tmp_path / NV.FICHERO).stat().st_mode)[-3:] == "600"


def test_el_inventario_apunta_el_nivel_y_avisa_si_cambia(tmp_path, estado, doble, reloj, desbloqueo_simulado,
                                                         monkeypatch):
    nav = _conectado(tmp_path, estado, doble, reloj)
    monkeypatch.setattr(type(doble), "inventario_nodo",
                        [{**g, "nivel": "lectura" if g["id"] == "205" else "secretos"} for g in doble.inventario_nodo])
    nav.post("/nodos/nodo5/inventario", {})
    assert NV.nivel(estado, "205") == "lectura" and NV.nivel(estado, "nodo:nodo5") == "secretos"
    html = nav.get("/maquinas/205?ver=acceso").get_data(as_text=True)
    assert 'id="nivel"' in html and "lectura" in html and "instalar_nodo.py --nivel 205=secretos" in html
    assert 'id="nivel-sin-canal"' not in html
    html = nav.get("/nodos/nodo5?ver=ajustes").get_data(as_text=True)
    assert 'id="nivel"' in html and "instalar_nodo.py --nivel nodo=lectura" in html
    # Sube a root: se apunta, se avisa y, sin canal comprobado, la página lo dice en amarillo.
    monkeypatch.setattr(type(doble), "inventario_nodo",
                        [{**g, "nivel": "root" if g["id"] == "205" else "secretos"} for g in doble.inventario_nodo])
    nav.post("/nodos/nodo5/inventario", {})
    registro = (estado / "avisos.jsonl").read_text()
    assert "205: de «lectura» a «root»" in registro
    assert 'id="nivel-sin-canal"' in nav.get("/maquinas/205").get_data(as_text=True)


def test_una_maquina_sin_nivel_apuntado_no_dice_nada(abierto):
    assert 'id="nivel"' not in abierto.get("/maquinas/201").get_data(as_text=True)


# ── quién entra dónde ────────────────────────────────────────────────────────

def _lugares():
    hb, hs = _huella(_blob("boveda")), _huella(_blob("secreto"))
    hx, hy = _huella(_blob("suelta")), _huella(_blob("todo"))
    aut = lambda h, u="root", **k: {"usuario": u, "huella": h, "desde": "", "command": False, "comentario": "",  # noqa
                                    **k}
    return {
        "nodo:nodo5": {"ok": True, "nivel": "secretos", "privadas": [],
                       "autorizadas": [aut(hb, command=True), aut(hy)]},
        "201": {"ok": True, "nivel": "lectura",
                "privadas": [{"usuario": "deploy", "ruta": "/home/deploy/.ssh/id_ed25519", "huella": hy}],
                "autorizadas": [aut(hs, "deploy"), aut(hx), aut(hy)]},
        "205": {"ok": True, "nivel": "secretos", "privadas": [], "autorizadas": [aut(hy, "<b>"), aut(hy, "deploy")]},
        "130": {"ok": False, "motivo": "OrdenRechazada: no contesta"},
    }, (hb, hs, hx, hy)


def test_cruzar_huellas():
    lugares, (hb, hs, hx, hy) = _lugares()
    c = QE.cruzar(QE.limpiar(lugares), {hs: ["ssh_deploy"]}, {hb})
    por = {x["huella"]: x for x in c["claves"]}
    assert por[hb]["es_entrada"] and por[hb]["est"] == "ok"
    assert por[hs]["boveda"] == ["ssh_deploy"] and por[hs]["est"] == "ok"
    assert por[hx]["sin_origen"] and por[hx]["est"] == "leve"
    assert por[hy]["privadas"][0]["lugar"] == "201" and por[hy]["en_todo"] and por[hy]["est"] == "leve"
    assert [e["lugar"] for e in por[hy]["entra"]] == ["201", "205", "nodo:nodo5"], "un usuario sin su forma no cuenta"
    assert c["fallos"] == [{"lugar": "130", "texto": "130", "motivo": "OrdenRechazada: no contesta"}]
    assert [x["est"] for x in c["claves"]][:2] == ["leve", "leve"], "lo que hay que mirar, primero"


def test_mirar_las_claves_desde_la_web(abierto, doble, estado, monkeypatch):
    html = abierto.get("/claves-ssh").get_data(as_text=True)
    assert 'id="quien-entra"' in html and "Todavía no se ha mirado" in html
    lugares, (hb, hs, hx, hy) = _lugares()
    doble.respuesta_quien_entra = {"lugares": lugares}
    r = abierto.post("/claves-ssh/mirar", {})
    assert r.status_code == 302 and r.headers["Location"].endswith("/claves-ssh")     # 0.17.0: a la lista
    assert ("quien_entra",) in doble.llamadas
    assert NV.nivel(estado, "201") == "lectura"
    guardado = (estado / QE.FICHERO).read_text()
    assert hx in guardado and "<b>" not in guardado
    html = abierto.get("/claves-ssh").get_data(as_text=True)
    assert hx in html and "No sabemos de quién es" in html and "mejor una por uso" in html and "no contestó" in html
    assert "/home/deploy/.ssh/id_ed25519" in abierto.get("/claves-ssh?ver=servicios").get_data(as_text=True)


def test_mirar_las_claves_pide_la_sesion(nav):
    assert nav.post("/claves-ssh/mirar", {}).status_code == 403


def test_mirar_si_el_motor_falla(abierto, doble):
    doble.fallar["quien_entra"] = "sin conexión"
    r = abierto.post("/claves-ssh/mirar", {})
    assert r.status_code == 502 and "sin conexión" in r.get_data(as_text=True)


class _Conector:
    """Un nodo con dos CT (uno apagado), una VM sin agente, un destino con receptor y uno libre."""

    def __init__(self):
        self.conexiones = {"nodo5": object(), "vps": object()}
        self.maquinas = {"vps"}
        self.pedidos = []
        conector = self

        class Libres:
            conexiones = {"suelta": object()}

            def lugar(self, n):
                return op.Lugar(n, of.OBJETIVO_LOCAL)

            def claves_listar(self, lugar):
                conector.pedidos.append(("libre", lugar.nodo))
                return {"privadas": [], "autorizadas": []}

        self.libres = Libres()

    def lugar_nodo(self, n):
        return op.Lugar(n, "nodo")

    def inventario_nodo(self, n):
        return {"nivel": "lectura", "guests": [
            {"id": "201", "tipo": "ct", "estado": "running", "permitido": True, "nivel": "root"},
            {"id": "202", "tipo": "ct", "estado": "stopped", "permitido": True},
            {"id": "140", "tipo": "ct", "estado": "running", "permitido": False},
            {"id": "130", "tipo": "vm", "estado": "running", "permitido": True, "agente": "activado"}]}

    def inventario_maquina(self, n):
        return {"nivel": "secretos"}

    def claves_listar(self, lugar):
        self.pedidos.append((lugar.nodo, lugar.objetivo))
        if lugar.objetivo == "201":
            raise op.ErrorConexion("se cortó")
        return {"privadas": [], "autorizadas": []}


def test_el_motor_mira_lo_que_alcanza():
    c = _Conector()
    r = MQ.mirar(c)["lugares"]
    assert c.pedidos == [("nodo5", "nodo"), ("nodo5", "201"), ("vps", "local"), ("libre", "suelta")]
    assert r["nodo:nodo5"] == {"ok": True, "nivel": "lectura", "privadas": [], "autorizadas": []}
    assert r["201"]["ok"] is False and "se cortó" in r["201"]["motivo"] and r["201"]["nivel"] == "root"
    assert r["vps"]["nivel"] == "secretos" and r["suelta"]["nivel"] == ""
    assert "202" not in r and "140" not in r and "130" not in r
    assert MQ.main(["sobra"]) == 2


def test_la_huella_de_la_entrada_es_la_de_la_bóveda(abierto, doble, estado):
    ruta = estado / (NC.CLAVE + ".pub")
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(f"ssh-ed25519 {BLOB} boveda\n")
    h = NC.huella(BLOB)
    doble.respuesta_quien_entra = {"lugares": {"201": {"ok": True, "nivel": "secretos", "privadas": [],
                                                       "autorizadas": [{"usuario": "root", "huella": h, "desde": "",
                                                                        "command": True, "comentario": ""}]}}}
    abierto.post("/claves-ssh/mirar", {})
    assert "la usa la bóveda" in abierto.get("/claves-ssh").get_data(as_text=True)


def test_el_guion_no_lee_privadas_fuera_de_ssh(tmp_path):
    """Una privada en el home, fuera de ~/.ssh, no se mira: solo ~/.ssh."""
    guion = _maquina_de_claves(tmp_path)
    (tmp_path / "home" / "ana" / "suelta").write_text(CABECERA_PRIVADA + "\nx\n")
    r = subprocess.run(["sh", "-c", guion], capture_output=True, env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"})
    assert b"/home/ana/suelta" not in r.stdout and os.fsencode(str(tmp_path / "home/ana/suelta")) not in r.stdout


def test_la_maquina_ensena_sus_claves(abierto, doble):
    lugares, (hb, hs, hx, hy) = _lugares()
    doble.respuesta_quien_entra = {"lugares": lugares}
    abierto.post("/claves-ssh/mirar", {})
    html = abierto.get("/maquinas/201?ver=acceso").get_data(as_text=True)
    assert 'id="claves-maquina"' in html and "/home/deploy/.ssh/id_ed25519" in html and hx in html
    assert 'id="nivel"' in html and "lectura" in html


def test_reinstalar_conserva_los_niveles(tmp_path):
    from test_074_acceso import _linea
    raiz = tmp_path / "raiz"
    (raiz / "root").mkdir(parents=True)
    pub = tmp_path / "c.pub"
    pub.write_text(_linea() + "\n")
    IN.instalar(str(raiz), str(pub), "192.0.2.40", ["151"], ["/srv"], nodo="nodo5")
    IN.cambiar_niveles(str(raiz), ["151=lectura"])
    IN.instalar(str(raiz), str(pub), "192.0.2.40", ["151", "152"], ["/srv"], nodo="nodo5")
    lim = json.loads((raiz / "etc/boveda" / of.LIMITES_NOMBRE).read_text())
    assert lim["niveles"] == {"151": "lectura"} and "152" in lim["cts"]
