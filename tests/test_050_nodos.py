"""0.5, «Conectar un nodo» desde la web: lo guardado (boveda/nodos_conexion.py), el transporte que elige el motor
(boveda/conectores/elegir.py), la configuración firmada antes de operar, la herramienta del motor
(boveda/motor/nodos.py) y la página «Nodos» (boveda/nodos_web.py). Sin red: ssh-keyscan y ssh son dobles."""
import base64
import json
import os
import pathlib
import stat
import subprocess
import sys

import pytest

from boveda import nodos_conexion as NC
from boveda.conectores import elegir
from boveda.conectores import operaciones as op
from boveda.conectores import proxmox
from boveda.motor import datos as D
from boveda.motor import nodos as MN

import pyrage  # noqa: E402
IDENTIDAD = str(pyrage.x25519.Identity.generate())
ED = "AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl"
OTRA = base64.b64encode(b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20" + bytes(range(32))).decode()


# ── lo guardado ─────────────────────────────────────────────────────────────────────────────────────

FIRMANTES_PUBLICADOS = pathlib.Path(__file__).resolve().parent.parent / "empaquetado/allowed_signers"

def test_guardar_cargar_y_quitar(tmp_path):
    NC.guardar(tmp_path, "nodo5", "192.0.2.10", 22, "ssh-ed25519", ED)
    NC.guardar(tmp_path, "pve", "192.0.2.11", 2222, "ssh-ed25519", OTRA)
    assert NC.cargar(tmp_path) == {"nodo5": {"host": "192.0.2.10", "puerto": 22},
                                   "pve": {"host": "192.0.2.11", "puerto": 2222}}
    kh = (tmp_path / NC.KNOWN_HOSTS).read_text().splitlines()
    assert f"192.0.2.10 ssh-ed25519 {ED}" in kh and f"[192.0.2.11]:2222 ssh-ed25519 {OTRA}" in kh
    for f in (NC.FICHERO, NC.KNOWN_HOSTS):
        assert stat.S_IMODE((tmp_path / f).stat().st_mode) == 0o600
    NC.quitar(tmp_path, "nodo5")
    assert list(NC.cargar(tmp_path)) == ["pve"]
    assert all("192.0.2.10" not in x for x in (tmp_path / NC.KNOWN_HOSTS).read_text().splitlines())


def test_reconectar_cambia_host_y_huella_sin_duplicar(tmp_path):
    NC.guardar(tmp_path, "nodo5", "192.0.2.10", 22, "ssh-ed25519", ED)
    NC.guardar(tmp_path, "nodo5", "192.0.2.20", 22, "ssh-ed25519", OTRA)
    assert NC.cargar(tmp_path)["nodo5"]["host"] == "192.0.2.20"
    assert (tmp_path / NC.KNOWN_HOSTS).read_text().splitlines() == [f"192.0.2.20 ssh-ed25519 {OTRA}"]


@pytest.mark.parametrize("nodo,host", [("", "192.0.2.1"), ("-nodo5", "192.0.2.1"), ("nodo5 x", "192.0.2.1"),
                                       ("nodo5", ""), ("nodo5", "-oProxyCommand=x"), ("nodo5", "a b"),
                                       ("nodo5", "300.1.1.1"), ("nodo5", "a..b")])
def test_nombres_y_hosts_malos_se_niegan(tmp_path, nodo, host):
    with pytest.raises(NC.ErrorNodos):
        NC.guardar(tmp_path, nodo, host, 22, "ssh-ed25519", ED)
    assert not (tmp_path / NC.FICHERO).exists()


def test_clave_de_servidor_mala_se_niega(tmp_path):
    with pytest.raises(NC.ErrorNodos):
        NC.guardar(tmp_path, "nodo5", "192.0.2.10", 22, "ssh-ed25519", "no es base64!")


@pytest.mark.parametrize("contenido", ["no json", '{"version": 2, "nodos": {}}', '{"version": 1, "nodos": []}',
                                       '{"version": 1, "nodos": {"nodo5": {"host": "-x", "puerto": 22}}}',
                                       '{"version": 1, "nodos": {"nodo5": {"host": "h", "puerto": 0}}}',
                                       '{"version": 1, "nodos": {"nodo5": {"host": "h", "puerto": 22, "otro": 1}}}'])
def test_un_fichero_raro_falla_cerrado(tmp_path, contenido):
    (tmp_path / NC.FICHERO).write_text(contenido)
    with pytest.raises(NC.ErrorNodos):
        NC.cargar(tmp_path)


def _keyscan(tmp_path, salida: str) -> str:
    f = tmp_path / "keyscan"
    f.write_text(f"#!{sys.executable}\nimport sys\nsys.stdout.write({salida!r})\n")
    f.chmod(0o755)
    return str(f)


def test_escanear_da_huellas_ed25519_primero_y_solo_del_host(tmp_path):
    ks = _keyscan(tmp_path, f"192.0.2.10 ssh-rsa {OTRA}\n192.0.2.10 ssh-ed25519 {ED}\notro ssh-ed25519 {OTRA}\n"
                            "# comentario\n")
    claves = NC.escanear("192.0.2.10", keyscan=ks)
    assert [c[0] for c in claves] == ["ssh-ed25519", "ssh-rsa"]
    assert claves[0][2] == "SHA256:+DiY3wvvV6TuJJhbpZisF/zLDA0zPMSvHdkr4UvCOqU"   # la de GitHub, publicada


def test_escanear_sin_respuesta_lo_dice(tmp_path):
    with pytest.raises(NC.ErrorNodos, match="no contesta"):
        NC.escanear("192.0.2.10", keyscan=_keyscan(tmp_path, ""))


def test_la_orden_del_nodo_lleva_el_ct_y_la_huella_al_final():
    b = NC.orden_para_el_nodo("140", FIRMANTES_PUBLICADOS)
    assert b.startswith("CT=140\n") and "verify-tag" in b and "--solo-nodo" in b
    assert b.splitlines()[-1] == "ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub"
    for malo in ("14", "140; rm -rf /", "abc", ""):
        with pytest.raises(NC.ErrorNodos):
            NC.orden_para_el_nodo(malo, FIRMANTES_PUBLICADOS)


def test_el_bloque_fija_el_firmante_y_no_lo_lee_del_clon():
    linea = FIRMANTES_PUBLICADOS.read_text().strip()
    b = NC.orden_para_el_nodo("140", FIRMANTES_PUBLICADOS)
    assert f"printf '%s\\n' '{linea}' > \"$T/firmantes\"" in b
    assert "empaquetado/allowed_signers" not in b, "el firmante del clon lo pondría quien prepara el bundle"
    assert b.index("firmantes") < b.index("verify-tag") < b.index("arranque-proxmox.sh")


def test_el_bloque_lleva_el_firmante_fijado_en_esta_instalacion(tmp_path):
    """0.7.0: quien publica su propia versión firma con su clave; el bloque lleva la del fichero fijado, no una del
    código. Con varias (rotación), todas."""
    f = tmp_path / "allowed_signers"
    otra = 'yo@ejemplo.org namespaces="git" ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOtraClaveDePruebaQueNoEsLaDelAutor0'
    f.write_text("# comentario\n" + otra + "\n" + FIRMANTES_PUBLICADOS.read_text())
    b = NC.orden_para_el_nodo("140", f)
    assert f"'{otra}' '{FIRMANTES_PUBLICADOS.read_text().strip()}' > \"$T/firmantes\"" in b


@pytest.mark.parametrize("contenido", ["", "# solo comentario\n", "x namespaces=\"git\" ssh-ed25519 AAAA'; rm -rf / #\n",
                                       'x namespaces="git" ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOtraClave\'x\n',
                                       'x namespaces="git,file" ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOtraClaveDePrueba\n'])
def test_un_firmante_raro_no_da_bloque(tmp_path, contenido):
    f = tmp_path / "allowed_signers"
    f.write_text(contenido)
    with pytest.raises(NC.ErrorNodos):
        NC.orden_para_el_nodo("140", f)
    with pytest.raises(NC.ErrorNodos):
        NC.orden_para_el_nodo("140", tmp_path / "no-existe")


def test_la_orden_del_nodo_es_la_de_la_guia():
    guia = (pathlib.Path(__file__).resolve().parent.parent / "docs/instalar/proxmox.md").read_text()
    for linea in NC.orden_para_el_nodo("140", FIRMANTES_PUBLICADOS).splitlines()[1:-1]:
        assert linea.strip() in guia, linea


# ── el transporte ───────────────────────────────────────────────────────────────────────────────────

def _con_nodos(tmp_path, monkeypatch, nodos=(("nodo5", "192.0.2.10"),)):
    for n, h in nodos:
        NC.guardar(tmp_path, n, h, 22, "ssh-ed25519", ED)
    monkeypatch.setenv(elegir.VARIABLE, str(tmp_path / NC.FICHERO))


def test_sin_nodos_conectados_se_queda_el_transporte_de_antes(tmp_path, monkeypatch):
    monkeypatch.delenv(elegir.VARIABLE, raising=False)
    assert isinstance(elegir.conector(D.Topologia(nodo_por_defecto="pve")), proxmox.ProxmoxSsh)
    monkeypatch.setenv(elegir.VARIABLE, str(tmp_path / NC.FICHERO))       # fichero que aún no existe
    assert isinstance(elegir.conector(D.Topologia(nodo_por_defecto="pve")), proxmox.ProxmoxSsh)


def test_con_nodos_va_por_la_orden_forzada_y_un_solo_nodo_es_el_de_todos(tmp_path, monkeypatch):
    _con_nodos(tmp_path, monkeypatch)
    c = elegir.conector(D.Topologia())
    assert isinstance(c, elegir.OrdenFirmada)
    assert c.lugar(101) == op.Lugar("nodo5", "101")
    con = c.conexiones["nodo5"]
    assert con.host == "192.0.2.10" and con.clave == tmp_path / NC.CLAVE and con.known_hosts == tmp_path / NC.KNOWN_HOSTS


def test_con_dos_nodos_hace_falta_la_topologia(tmp_path, monkeypatch):
    _con_nodos(tmp_path, monkeypatch, (("nodo5", "192.0.2.10"), ("pve", "192.0.2.11")))
    c = elegir.conector(D.Topologia())
    with pytest.raises(D.ErrorDatos):
        c.lugar(101)
    c = elegir.conector(D.Topologia(nodo_por_defecto="pve", nodos={"101": "nodo5"}))
    assert c.lugar(101).nodo == "nodo5" and c.lugar(102).nodo == "pve"


def test_un_ct_de_un_nodo_no_conectado_no_sale(tmp_path, monkeypatch):
    _con_nodos(tmp_path, monkeypatch)
    c = elegir.conector(D.Topologia(nodo_por_defecto="nodo5", nodos={"200": "otro"}))
    with pytest.raises(op.ErrorConexion, match="otro"):
        c.leer(c.lugar(200), "/opt/app/.env")


def test_fichero_de_nodos_roto_no_cae_al_transporte_de_antes(tmp_path, monkeypatch):
    (tmp_path / NC.FICHERO).write_text("{roto")
    monkeypatch.setenv(elegir.VARIABLE, str(tmp_path / NC.FICHERO))
    with pytest.raises(op.ErrorConexion):
        elegir.conector(D.Topologia(nodo_por_defecto="pve"))


def test_ssh_con_puerto_solo_si_no_es_el_22():
    c22 = op.Conexion(host="h", clave=pathlib.Path("/k"), known_hosts=pathlib.Path("/kh"))
    c2 = op.Conexion(host="h", clave=pathlib.Path("/k"), known_hosts=pathlib.Path("/kh"), puerto=2222)
    assert "-p" not in op._opciones_ssh(c22)
    o = op._opciones_ssh(c2)
    assert o[o.index("-p") + 1] == "2222" and o[-2:] == ["--", "h"]


# ── la configuración firmada antes de operar ────────────────────────────────────────────────────────

@pytest.fixture
def firmada(tmp_path, monkeypatch):
    _con_nodos(tmp_path, monkeypatch)
    monkeypatch.setenv("BOVEDA_FIRMAR_NODOS", "1")         # lo pone paquete.py solo al aplicar
    llamadas = {"enviar": [], "correr": []}
    from boveda import nodos_config as NCfg
    monkeypatch.setattr(D, "datos", lambda: D.Datos(raiz=tmp_path))
    monkeypatch.setattr(NCfg, "generar", lambda d, nodo, serie: f"{nodo}:{d.topologia.nodo_por_defecto}".encode())
    llamadas["registro"] = "h1"                             # la huella del registro de ahora (sin serie)
    monkeypatch.setattr(elegir, "huella_registro", lambda d, nodo: llamadas["registro"])
    monkeypatch.setattr(NCfg, "firmar_y_enviar",
                        lambda estado, nodo, contenido, ident, con: llamadas["enviar"].append((nodo, contenido,
                                                                                              bytes(ident)))
                        or "serie 1 huella 0123456789abcdef")
    monkeypatch.setattr(op.Orden, "_correr", lambda self, lugar, o, args, entrada, tope:
                        llamadas["correr"].append((lugar.nodo, o)) or b"0\n")
    return elegir.conector(D.Topologia()), llamadas


def test_sin_identidad_no_firma_y_sigue(firmada, monkeypatch):
    c, ll = firmada
    monkeypatch.delenv("SOPS_AGE_KEY", raising=False)
    assert c.asegurar_configuracion("nodo5") is None
    c.cerrojo_leer(c.lugar_nodo("nodo5"))
    assert ll["enviar"] == [] and ll["correr"] == [("nodo5", "cerrojo_leer")]


def test_con_identidad_manda_la_configuracion_una_vez_y_antes(firmada, monkeypatch):
    c, ll = firmada
    monkeypatch.setenv("SOPS_AGE_KEY", IDENTIDAD)
    c.cerrojo_leer(c.lugar_nodo("nodo5"))
    c.cerrojo_leer(c.lugar_nodo("nodo5"))
    assert len(ll["enviar"]) == 1
    nodo, contenido, ident = ll["enviar"][0]
    assert nodo == "nodo5" and contenido == b"nodo5:nodo5", "con la topología de un solo nodo conectado"
    assert ident.startswith(b"AGE-SECRET-KEY-1")
    assert ll["correr"] == [("nodo5", "cerrojo_leer"), ("nodo5", "cerrojo_leer")]


def test_si_el_nodo_no_acepta_la_configuracion_no_se_opera(firmada, monkeypatch):
    c, ll = firmada
    from boveda import nodos_config as NCfg

    def falla(*_a):
        raise NCfg.ErrorNodos("firma no aceptada")
    monkeypatch.setattr(NCfg, "firmar_y_enviar", falla)
    monkeypatch.setenv("SOPS_AGE_KEY", IDENTIDAD)
    with pytest.raises(op.ConfiguracionNoValida, match="firma no aceptada"):
        c.leer(c.lugar(101), "/opt/app/.env")
    assert ll["correr"] == []


# ── la herramienta del motor ────────────────────────────────────────────────────────────────────────

def test_motor_nodos_peticion_mala(monkeypatch):
    assert MN.main(["borrar", "nodo5"]) == 2 and MN.main(["comprobar", "-x"]) == 2 and MN.main([]) == 2


def test_motor_nodos_sin_conectar(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv(elegir.VARIABLE, str(tmp_path / NC.FICHERO))
    monkeypatch.setattr(D, "datos", lambda: D.Datos(raiz=tmp_path))
    assert MN.main(["comprobar", "nodo5"]) == 1 and "no está conectado" in capsys.readouterr().out


def test_motor_nodos_comprobar_y_configurar(firmada, monkeypatch, capsys):
    monkeypatch.delenv("SOPS_AGE_KEY", raising=False)
    assert MN.main(["comprobar", "nodo5"]) == 0 and "contesta" in capsys.readouterr().out
    assert MN.main(["configurar", "nodo5"]) == 1 and "desbloqueada" in capsys.readouterr().out
    monkeypatch.setenv("SOPS_AGE_KEY", IDENTIDAD)
    assert MN.main(["configurar", "nodo5"]) == 0 and "aceptó" in capsys.readouterr().out


def test_motor_nodos_sin_llegar_al_nodo(firmada, monkeypatch, capsys):
    def corta(*_a):
        raise op.ErrorConexion("ssh a nodo5 falló")
    monkeypatch.setattr(op.Orden, "_correr", corta)
    monkeypatch.delenv("SOPS_AGE_KEY", raising=False)
    assert MN.main(["comprobar", "nodo5"]) == 1 and "Shell" in capsys.readouterr().out


def test_el_hijo_del_motor_sabe_donde_estan_los_nodos(tmp_path):
    from boveda.motor import paquete
    fuente = (pathlib.Path(paquete.__file__)).read_text()
    assert '"BOVEDA_NODOS_CONECTADOS"' in fuente and '"nodos-conectados.json"' in fuente
    assert NC.FICHERO == "nodos-conectados.json" and elegir.VARIABLE == "BOVEDA_NODOS_CONECTADOS"


# ── la página ───────────────────────────────────────────────────────────────────────────────────────

def test_la_pagina_pide_desbloquear(nav):
    r = nav.get("/nodos")
    assert r.status_code in (302, 403) or "Desbloquear" in r.get_data(as_text=True)
    assert "Prepara el nodo" not in r.get_data(as_text=True)


def test_la_pagina_enseña_la_orden_con_el_ct(abierto, monkeypatch):
    import dataclasses
    from boveda import app as APP
    sin_fijar = abierto.get("/nodos?ct=140").get_data(as_text=True)
    assert "CT=140" not in sin_fijar and "firmante" in sin_fijar, "sin firmante fijado no hay bloque (0.7.0)"
    original = APP.cfg
    monkeypatch.setattr(APP, "cfg", lambda: dataclasses.replace(original(), firmantes=FIRMANTES_PUBLICADOS))
    html = abierto.get("/nodos?ct=140").get_data(as_text=True)
    assert "CT=140" in html and "--solo-nodo" in html and "Ningún nodo todavía" in html
    assert 'href="/nodos"' in abierto.get("/configuracion").get_data(as_text=True), "Configuración lleva a Nodos"
    assert "tres cifras" in abierto.get("/nodos?ct=1;x").get_data(as_text=True)


def test_conectar_comprobar_configurar_y_quitar(abierto, estado, doble, monkeypatch):
    monkeypatch.setattr(NC, "escanear", lambda host: [("ssh-ed25519", ED, NC.huella(ED))])
    r = abierto.post("/nodos/escanear", {"nodo": "nodo5", "host": "192.0.2.10"})
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and NC.huella(ED) in html and "iguales" in html
    assert not (estado / NC.FICHERO).exists(), "escanear no guarda nada"
    datos = {"nodo": "nodo5", "host": "192.0.2.10", "tipo": "ssh-ed25519", "blob": ED}
    r = abierto.post("/nodos/confirmar", datos)
    assert r.status_code == 400 and not (estado / NC.FICHERO).exists(), "sin la huella del nodo no se guarda"
    r = abierto.post("/nodos/confirmar", {**datos, "huella_nodo": f"256 {NC.huella(OTRA)} root@nodo5 (ED25519)"})
    assert r.status_code == 400 and not (estado / NC.FICHERO).exists(), "con otra huella tampoco"
    r = abierto.post("/nodos/confirmar", {**datos, "huella_nodo": f"256 {NC.huella(ED)} root@nodo5 (ED25519)"})
    assert r.status_code == 200 and "✔" in r.get_data(as_text=True)
    assert NC.cargar(estado) == {"nodo5": {"host": "192.0.2.10", "puerto": 22}}
    r = abierto.post("/nodos/nodo5/configurar")
    assert r.status_code == 200 and "aceptó la configuración" in r.get_data(as_text=True)
    assert ("nodo", "configurar", "nodo5") in doble.llamadas or any("configurar" in str(x) for x in doble.llamadas)
    r = abierto.post("/nodos/nodo5/quitar")
    assert r.status_code == 302 and NC.cargar(estado) == {}


def test_escanear_con_host_malo_no_pregunta(abierto, monkeypatch):
    llamado = []
    monkeypatch.setattr(NC, "escanear", lambda host: llamado.append(host))
    r = abierto.post("/nodos/escanear", {"nodo": "nodo5", "host": "-oProxyCommand=x"})
    assert r.status_code == 400 and llamado == []


def test_confirmar_con_clave_manipulada_no_guarda(abierto, estado):
    r = abierto.post("/nodos/confirmar", {"nodo": "nodo5", "host": "192.0.2.10", "tipo": "ssh-ed25519",
                                          "blob": "x\n192.0.2.66 ssh-ed25519 " + ED,
                                          "huella_nodo": NC.huella(ED)})
    assert r.status_code == 400 and not (estado / NC.FICHERO).exists()


def test_comprobar_sin_cerrojo_en_el_nodo_es_que_contesta(firmada, monkeypatch, capsys):
    def no_hay(*_a):
        raise op.NoExiste("no hay cerrojo")
    monkeypatch.setattr(op.Orden, "_correr", no_hay)
    monkeypatch.delenv("SOPS_AGE_KEY", raising=False)
    assert MN.main(["comprobar", "nodo5"]) == 0


def test_los_datos_toman_el_nodo_conectado_si_es_uno(tmp_path, monkeypatch):
    datos_dir = tmp_path / "datos"
    datos_dir.mkdir()
    monkeypatch.setenv("BOVEDA_DATOS", str(datos_dir))
    monkeypatch.delenv(elegir.VARIABLE, raising=False)
    assert D.datos().topologia.nodo_por_defecto is None
    _con_nodos(tmp_path, monkeypatch)
    assert D.datos().topologia.nodo_de("101") == "nodo5", "el desplegador pregunta a la topología directamente"
    (datos_dir / "boveda.yaml").write_text("topologia: {nodo_por_defecto: pve}\n")
    assert D.datos().topologia.nodo_por_defecto == "pve", "lo escrito en boveda.yaml manda"


def test_reconectar_avisa_de_que_cambia_la_clave(abierto, estado, monkeypatch):
    NC.guardar(estado, "nodo5", "192.0.2.10", 22, "ssh-ed25519", ED)
    monkeypatch.setattr(NC, "escanear", lambda host: [("ssh-ed25519", OTRA, NC.huella(OTRA))])
    html = abierto.post("/nodos/escanear", {"nodo": "nodo5", "host": "192.0.2.20"}).get_data(as_text=True)
    assert "ya estaba conectado" in html and "192.0.2.10" in html


def test_huella_coincide_exacta():
    h = NC.huella(ED)
    assert NC.huella_coincide(f"256 {h} root@nodo5 (ED25519)", h) and NC.huella_coincide(h, h)
    assert not NC.huella_coincide(h[:-1], h) and not NC.huella_coincide("", h)
    assert not NC.huella_coincide(f"{h}X", h) and not NC.huella_coincide(f"X{h}", h)


def test_host_en_minusculas():
    assert NC.validar_host("Pve.LAN") == "pve.lan"


def test_un_ensayo_no_firma_aunque_tenga_la_identidad(firmada, monkeypatch):
    c, ll = firmada
    monkeypatch.delenv("BOVEDA_FIRMAR_NODOS")
    monkeypatch.setenv("SOPS_AGE_KEY", IDENTIDAD)
    c.cerrojo_leer(c.lugar_nodo("nodo5"))
    assert ll["enviar"] == [] and ll["correr"] == [("nodo5", "cerrojo_leer")]


def test_firmar_queda_en_la_auditoria_sin_valores(firmada, monkeypatch, tmp_path):
    c, ll = firmada
    aud = tmp_path / "auditoria.jsonl"
    monkeypatch.setenv("BOVEDA_AUDITORIA", str(aud))
    monkeypatch.setenv("SOPS_AGE_KEY", IDENTIDAD)
    c.asegurar_configuracion("nodo5")
    linea = json.loads(aud.read_text().splitlines()[-1])
    assert linea["accion"] == "nodo-configuracion" and linea["nodo"] == "nodo5" and "huella_config" in linea
    assert IDENTIDAD not in aud.read_text()


# ── 0.4.12: un ensayo manda la configuración solo si el registro cambió ──────────────────────────────────────────

def test_ensayo_manda_la_configuracion_si_el_nodo_no_la_tiene(firmada, monkeypatch):
    """Un programa recién creado: el nodo no deja leer su ruta hasta tener la configuración nueva."""
    c, ll = firmada
    monkeypatch.setenv("BOVEDA_FIRMAR_NODOS", elegir.MODO_SI_CAMBIA)
    monkeypatch.setenv("SOPS_AGE_KEY", IDENTIDAD)
    c.cerrojo_leer(c.lugar_nodo("nodo5"))
    assert [n for n, *_ in ll["enviar"]] == ["nodo5"]
    assert ll["correr"] == [("nodo5", "cerrojo_leer")]
    assert elegir.enviadas(c.ruta_estado) == {"nodo5": "h1"}


def test_ensayo_no_manda_nada_si_el_registro_no_cambio(firmada, monkeypatch):
    c, ll = firmada
    elegir.apuntar_enviada(c.ruta_estado, "nodo5", "h1")
    monkeypatch.setenv("BOVEDA_FIRMAR_NODOS", elegir.MODO_SI_CAMBIA)
    monkeypatch.setenv("SOPS_AGE_KEY", IDENTIDAD)
    c.cerrojo_leer(c.lugar_nodo("nodo5"))
    c.cerrojo_leer(c.lugar_nodo("nodo5"))
    assert ll["enviar"] == [] and len(ll["correr"]) == 2


def test_ensayo_vuelve_a_mandar_cuando_cambia_el_registro(firmada, monkeypatch):
    c, ll = firmada
    elegir.apuntar_enviada(c.ruta_estado, "nodo5", "h1")
    ll["registro"] = "h2"
    monkeypatch.setenv("BOVEDA_FIRMAR_NODOS", elegir.MODO_SI_CAMBIA)
    monkeypatch.setenv("SOPS_AGE_KEY", IDENTIDAD)
    c.cerrojo_leer(c.lugar_nodo("nodo5"))
    assert len(ll["enviar"]) == 1 and elegir.enviadas(c.ruta_estado) == {"nodo5": "h2"}


def test_aplicar_firma_siempre_y_apunta_lo_enviado(firmada, monkeypatch):
    c, ll = firmada
    elegir.apuntar_enviada(c.ruta_estado, "nodo5", "h1")
    monkeypatch.setenv("SOPS_AGE_KEY", IDENTIDAD)
    c.asegurar_configuracion("nodo5")
    assert len(ll["enviar"]) == 1 and elegir.enviadas(c.ruta_estado) == {"nodo5": "h1"}


def test_ensayo_sin_identidad_no_firma(firmada, monkeypatch):
    c, ll = firmada
    monkeypatch.setenv("BOVEDA_FIRMAR_NODOS", elegir.MODO_SI_CAMBIA)
    monkeypatch.delenv("SOPS_AGE_KEY", raising=False)
    assert c.asegurar_configuracion("nodo5") is None and ll["enviar"] == []


def test_enviadas_roto_vuelve_a_mandar(tmp_path):
    (tmp_path / elegir.ENVIADAS).write_text("no es json")
    assert elegir.enviadas(tmp_path) == {}


def test_paquete_y_elegir_dicen_lo_mismo():
    from boveda.motor import paquete
    assert paquete.FIRMAR_SI_CAMBIA == elegir.MODO_SI_CAMBIA
    assert paquete.M_DESPLEGADOR in paquete.LEEN_CT and paquete.M_PONER not in paquete.LEEN_CT


def test_paquete_solo_pide_firmar_al_aplicar(tmp_path):
    from boveda.motor import paquete
    fuente = pathlib.Path(paquete.__file__).read_text()
    assert 'firmar = "--aplicar" in args or' in fuente and 'env["BOVEDA_FIRMAR_NODOS"] = "1"' in fuente


# ── 0.4.9: el nodo se ofrece y se conecta con un botón ──────────────────────────────────────────────────────────────

def _oferta(estado, nombre="nodo5", **cambios):
    d = pathlib.Path(estado) / NC.OFRECIDOS
    d.mkdir(parents=True, exist_ok=True)
    o = {"version": 1, "nodo": nombre, "host": "192.0.2.10", "puerto": 22, "tipo": "ssh-ed25519", "blob": ED,
         **cambios}
    (d / f"{nombre}.json").write_text(json.dumps(o))


def test_ofrecidos_valida_cada_oferta(tmp_path):
    _oferta(tmp_path)
    _oferta(tmp_path, "malo1", host="-oProxy=x")
    _oferta(tmp_path, "malo2", blob="no base64!")
    _oferta(tmp_path, "malo3", puerto=2222)
    d = tmp_path / NC.OFRECIDOS
    (d / "otro-nombre.json").write_text(json.dumps({"version": 1, "nodo": "malo4", "host": "192.0.2.10",
                                                    "puerto": 22, "tipo": "ssh-ed25519", "blob": ED}))
    _oferta(tmp_path, "malo5", extra=1)
    (tmp_path / NC.OFRECIDOS / "roto.json").write_text("{")
    assert list(NC.ofrecidos(tmp_path)) == ["nodo5"]
    assert NC.ofrecidos(tmp_path)["nodo5"]["huella"] == NC.huella(ED)


def test_aceptar_oferta_conecta_y_la_borra(tmp_path):
    _oferta(tmp_path)
    NC.aceptar_oferta(tmp_path, "nodo5")
    assert NC.cargar(tmp_path) == {"nodo5": {"host": "192.0.2.10", "puerto": 22}}
    assert NC.ofrecidos(tmp_path) == {}
    with pytest.raises(NC.ErrorNodos, match="pega otra vez"):
        NC.aceptar_oferta(tmp_path, "nodo5")


def test_la_web_conecta_la_oferta_con_un_boton(abierto, estado, doble):
    _oferta(estado)
    html = abierto.get("/nodos").get_data(as_text=True)
    assert "Listos para conectar" in html and "Conectar nodo5" in html and "192.0.2.10" in html
    r = abierto.post("/nodos/ofrecido/nodo5/conectar")
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "conectado y con su configuración" in html, html[-800:]
    assert NC.cargar(estado) == {"nodo5": {"host": "192.0.2.10", "puerto": 22}} and NC.ofrecidos(estado) == {}
    acciones = [x for x in doble.llamadas if x[0] == "nodo"]
    assert [a[1] for a in acciones] == ["comprobar", "configurar", "inventario"]     # 0.5: y sus CT y VM


def test_si_el_nodo_no_contesta_no_se_manda_configuracion(abierto, estado, doble):
    _oferta(estado)
    doble.fallar["nodo"] = "no llego al nodo nodo5"
    r = abierto.post("/nodos/ofrecido/nodo5/conectar")
    assert r.status_code == 502 and [x[1] for x in doble.llamadas if x[0] == "nodo"] == ["comprobar"]


def test_descartar_una_oferta(abierto, estado):
    _oferta(estado)
    r = abierto.post("/nodos/ofrecido/nodo5/descartar")
    assert r.status_code == 302 and NC.ofrecidos(estado) == {} and NC.cargar(estado) == {}


def test_un_registro_que_no_vale_sale_como_mensaje_no_como_traza(firmada, monkeypatch, capsys):
    from boveda import nodos_config as NCfg
    from boveda.motor import registro

    def roto(*_a):
        raise registro.ErrorRegistro("el mapa no tiene sección `despliegues`")
    monkeypatch.setattr(NCfg, "generar", roto)
    monkeypatch.setenv("SOPS_AGE_KEY", IDENTIDAD)
    assert MN.main(["configurar", "nodo5"]) == 1
    salida = capsys.readouterr().out
    assert "no aceptó" in salida and "despliegues" in salida and "Traceback" not in salida
