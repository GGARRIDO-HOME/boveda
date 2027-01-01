"""0.4 · fase 3: destinos fuera de Proxmox. `topologia.maquinas` de boveda.yaml declara máquinas por ssh
(`usuario@máquina`, puerto) o `local`, y un destino `ct: <máquina>` llega a ellas. Ver docs/MAQUINAS.md."""
import stat

import pytest

from boveda import agentes as AG
from boveda import seguridad as S
from boveda.conectores.proxmox import OPCIONES_ESCRITOR, ProxmoxSsh
from boveda.motor import datos as D
from boveda.motor import escritores as E

YAML = """
topologia:
  nodo_por_defecto: pve
  hosts: [copias]
  maquinas:
    web1: {ssh: despliegue@web1.ejemplo.org, puerto: 2222}
    vps: {ssh: vps.ejemplo.org}
    este: local
"""


def topologia(tmp_path, texto=YAML):
    (tmp_path / "boveda.yaml").write_text(texto)
    return D.Datos.desde(tmp_path).topologia


# ── boveda.yaml ───────────────────────────────────────────────────────────────
def test_maquinas_se_leen(tmp_path):
    t = topologia(tmp_path)
    assert t.maquinas["web1"] == D.Maquina(ssh="despliegue@web1.ejemplo.org", puerto=2222)
    assert t.maquinas["vps"] == D.Maquina(ssh="vps.ejemplo.org")
    assert t.maquinas["este"].local
    assert t.es_host("web1") and t.es_host("este") and not t.es_host("111")
    assert t.nodo_de("web1") == "web1" and t.nodo_de("111") == "pve"


@pytest.mark.parametrize("maquina", [
    "{ssh: -oProxyCommand=evil}", "{ssh: 'a b'}", "{ssh: 'x;id'}", "{ssh: web, puerto: 0}",
    "{ssh: web, puerto: 70000}", "{ssh: web, puerto: '22'}", "{ssh: web, clave: /x}", "{puerto: 22}",
    "remota", "{ssh: 'Root@web'}",
])
def test_maquina_mal_declarada_no_vale(tmp_path, maquina):
    with pytest.raises(D.ErrorDatos):
        topologia(tmp_path, f"topologia:\n  maquinas:\n    web: {maquina}\n")


@pytest.mark.parametrize("nombre", ["123", "-web", "a b"])
def test_nombre_de_maquina_raro_no_vale(tmp_path, nombre):
    with pytest.raises(D.ErrorDatos):
        topologia(tmp_path, f"topologia:\n  maquinas:\n    '{nombre}': local\n")


# ── el conector ───────────────────────────────────────────────────────────────
def test_por_ssh_con_usuario_y_puerto(tmp_path):
    c = ProxmoxSsh(topologia(tmp_path))
    lugar = c.lugar("web1")
    assert (lugar.nodo, lugar.objetivo) == ("web1", "nodo")
    argv = c._argv(lugar, "echo hola", ["/srv/app/.env"], None)
    assert argv[:-1] == ["ssh", *OPCIONES_ESCRITOR, "-p", "2222", "--", "despliegue@web1.ejemplo.org"]
    assert "pct" not in argv[-1] and argv[-1].startswith("sh -c")


def test_sin_puerto_no_pone_p(tmp_path):
    c = ProxmoxSsh(topologia(tmp_path))
    argv = c._argv(c.lugar("vps"), "true", [], "app")
    assert argv[:-1] == ["ssh", *OPCIONES_ESCRITOR, "--", "vps.ejemplo.org"]
    assert argv[-1].startswith("docker exec -i app sh -c")


def test_lo_de_proxmox_no_cambia(tmp_path):
    c = ProxmoxSsh(topologia(tmp_path))
    argv = c._argv(c.lugar("111"), "true", [], None)
    assert argv[:-1] == ["ssh", *OPCIONES_ESCRITOR, "pve"] and argv[-1].startswith("pct exec 111 -- sh -c")
    argv = c._argv(c.lugar("copias"), "true", [], None)
    assert argv[:-1] == ["ssh", *OPCIONES_ESCRITOR, "copias"]


def test_local_sin_ssh_ni_shell_de_mas(tmp_path):
    c = ProxmoxSsh(topologia(tmp_path))
    assert c._argv(c.lugar("este"), "true", ["a b"], None) == ["sh", "-c", "true", "_", "a b"]
    assert c._llevar("este", "echo x") == ["sh", "-c", "echo x"]


def test_local_escribe_de_verdad(tmp_path):
    c = ProxmoxSsh(topologia(tmp_path))
    f = tmp_path / "app" / ".env"
    f.parent.mkdir()
    f.write_text("OTRA=1\nTOKEN=viejo\n")
    r = E.escribir_resultado("este", "env_linea", str(f), "TOKEN=nuevo-valor-largo", clave="TOKEN", conector=c)
    assert r.ok, r.motivo
    assert f.read_text() == "OTRA=1\nTOKEN=nuevo-valor-largo\n"
    g = tmp_path / "token"
    assert E.escribir_resultado("este", "fichero", str(g), "otro-valor-largo", conector=c).ok
    assert stat.S_IMODE(g.stat().st_mode) == 0o600


def test_en_nodo_local(tmp_path):
    c = ProxmoxSsh(topologia(tmp_path))
    r = c.en_nodo("este", "cat", entrada="hola")
    assert r.ok and r.salida == "hola"


# ── la web ────────────────────────────────────────────────────────────────────
def test_la_web_admite_ct_o_maquina_declarada(tmp_path):
    (tmp_path / "boveda.yaml").write_text(YAML)
    m = AG.maquinas_de(tmp_path)
    assert m == {"web1", "vps", "este", "copias", "pve"}
    assert S.validar_destino("123", m) == 123
    assert S.validar_destino("web1", m) == "web1"
    for malo in ("otra", "99", "web1;id", "-web1", "", "WEB1"):
        with pytest.raises(S.EntradaInvalida):
            S.validar_destino(malo, m)


def test_sin_boveda_yaml_solo_cts(tmp_path):
    assert AG.maquinas_de(tmp_path) == frozenset()
    assert AG.maquinas_de(None) == frozenset()


def test_los_agentes_no_usan_maquinas_con_nombre():
    assert AG.ct_prohibido("web1", {}, frozenset())
    assert not AG.ct_prohibido(123, {}, frozenset())


def test_programa_nuevo_en_una_maquina(tmp_path, estado, doble, reloj, desbloqueo_simulado):
    import yaml
    from boveda.app import create_app
    from conftest import Navegador, hacer_config
    datos = tmp_path / "datos"
    datos.mkdir()
    (datos / "boveda.yaml").write_text(YAML)
    nav = Navegador(create_app(hacer_config(estado, datos=datos), motor=doble, reloj=reloj))
    assert nav.desbloquear().status_code == 302
    html = nav.get("/programas/nuevo?modo=mano").get_data(as_text=True)
    assert '<option value="web1">' in html
    r = nav.post("/programas/nuevo", {"servicio": "web", "ct": "web1", "ruta": "/srv/web/.env"})
    assert r.status_code == 200, r.get_data(as_text=True)    # 0.4.11: al ensayo de la entrega
    assert yaml.safe_load(doble.texto_mapa)["despliegues"]["web"]["ct"] == "web1"
    r = nav.post("/programas/nuevo", {"servicio": "otro", "ct": "otra", "ruta": "/srv/otro/.env"})
    assert r.status_code == 400 and "otro" not in yaml.safe_load(doble.texto_mapa)["despliegues"]


def test_el_desplegador_recibe_ct_o_maquina():
    from boveda.motor.contrato import ErrorMotor
    from boveda.motor.paquete import MotorPaquete
    assert MotorPaquete._destino_arg(230) == "230" and MotorPaquete._destino_arg("web1") == "web1"
    for malo in ("-x", "--aplicar", "a b", "Web1", ""):
        with pytest.raises(ErrorMotor):
            MotorPaquete._destino_arg(malo)


# ── revisión de seguridad de la fase 3 ───────────────────────────────────────
def test_local_no_toca_el_estado_ni_las_claves(tmp_path, monkeypatch):
    from boveda.conectores.operaciones import OrdenRechazada
    estado = tmp_path / "estado"
    estado.mkdir()
    monkeypatch.setenv("BOVEDA_DIARIO", str(estado))
    monkeypatch.setenv("HOME", str(tmp_path / "casa"))
    c = ProxmoxSsh(topologia(tmp_path))
    for ruta in (estado / "identidad.age", estado / "sub" / "x", tmp_path / "casa/.ssh/authorized_keys"):
        r = E.escribir_resultado("este", "fichero", str(ruta), "valor-largo-de-prueba", conector=c)
        assert not r.ok and "no toca la bóveda" in r.motivo
    enlace = tmp_path / "enlace"
    enlace.symlink_to(estado)
    r = E.escribir_resultado("este", "fichero", str(enlace / "x"), "valor-largo-de-prueba", conector=c)
    assert not r.ok and not (estado / "x").exists()
    assert E.escribir_resultado("este", "fichero", str(tmp_path / "app.token"), "valor-largo-de-prueba",
                                conector=c).ok


def test_local_no_hereda_la_identidad(tmp_path, monkeypatch):
    monkeypatch.setenv("SOPS_AGE_KEY", "AGE-SECRET-KEY-1FALSA")
    c = ProxmoxSsh(topologia(tmp_path))
    env = c._entorno(c.lugar("este"))
    assert "SOPS_AGE_KEY" not in env and "PATH" in env
    assert c._entorno(c.lugar("web1")) is None


def test_rc_255_en_local_no_es_de_ssh(tmp_path):
    c = ProxmoxSsh(topologia(tmp_path))
    assert not c._por_ssh(c.lugar("este")) and c._por_ssh(c.lugar("web1")) and c._por_ssh(c.lugar("111"))


@pytest.mark.parametrize("nombre", ["pve", "copias", "Web"])
def test_una_maquina_no_tapa_un_nodo_ni_un_host(tmp_path, nombre):
    with pytest.raises(D.ErrorDatos):
        topologia(tmp_path, f"topologia:\n  nodo_por_defecto: pve\n  hosts: [copias]\n  maquinas:\n    {nombre}: local\n")


def test_la_web_no_ofrece_maquinas_mal_escritas(tmp_path):
    (tmp_path / "boveda.yaml").write_text("topologia:\n  maquinas:\n    buena: local\n    mala: remota\n")
    assert AG.maquinas_de(tmp_path) == {"buena"}


def test_agente_con_programa_en_maquina_es_prohibido_no_500():
    from boveda.agentes import Prohibido, normalizar
    desp = {"web": {"ct": "web1", "env": "/srv/web/.env"}}

    class Alm:
        def ref(self, tipo, nombre):
            return "p_" + "0" * 16 if tipo == "programa" else "s_" + "1" * 16
    with pytest.raises(Prohibido):
        normalizar(Alm(), {"despliegues": desp}, "destino", {"programa": "p_" + "0" * 16, "secreto": "x"},
                   frozenset())


# ── bases_de_datos (fase 6: la tabla de roles sale del código) ───────────────
BASES = """
bases_de_datos:
  postgres_ct: 129
  postgres:
    app: {clave: PG_APP, ct: 118, base: app}
    fotos: {clave: PG_FOTOS, ct: 126, base: fotos, ct_bd: 126, contenedor: fotos_postgres, rol: postgres}
  mysql:
    aula: {clave: AULA_DB, ct: 902, base: aula}
"""


def test_bases_de_datos_se_leen(tmp_path):
    (tmp_path / "boveda.yaml").write_text(BASES)
    b = D.Datos.desde(tmp_path).bases
    assert b.postgres_ct == "129"
    assert b.postgres["app"] == ("PG_APP", "118", "app")
    assert b.postgres["fotos"] == ("PG_FOTOS", "126", "fotos", "126", "fotos_postgres", "postgres")
    assert b.mysql["aula"] == ("AULA_DB", "902", "aula", "localhost")


@pytest.mark.parametrize("malo", [
    "postgres: {App: {clave: X, ct: 1, base: a}}", "postgres: {a: {clave: x, ct: 1, base: a}}",
    "postgres: {a: {clave: X, ct: 'Uno;x', base: a}}", "postgres: {a: {clave: X, ct: 1, base: 'a; drop'}}",
    "postgres: {a: {clave: X, ct: 1, base: a, otra: 1}}", "mysql: {a: {clave: X, ct: 1, base: a, host: '-x'}}",
    "postgres_ct: '12a'", "otra: {}",
])
def test_bases_de_datos_mal_escritas_no_valen(tmp_path, malo):
    (tmp_path / "boveda.yaml").write_text("bases_de_datos:\n  " + malo + "\n")
    with pytest.raises(D.ErrorDatos):
        D.Datos.desde(tmp_path)


def test_sin_bases_de_datos_no_hay_roles(tmp_path, monkeypatch):
    from boveda.motor.rotacion import rotar_clave_bd as bd
    (tmp_path / "boveda.yaml").write_text("topologia: {}\n")
    monkeypatch.setenv("BOVEDA_DATOS", str(tmp_path))
    assert bd.roles() == {} and bd.roles_mysql() == {}
    with pytest.raises(D.ErrorDatos, match="postgres_ct"):
        bd.ct_pg()


def test_el_programa_en_una_maquina_sale_en_las_listas(tmp_path, estado, doble, reloj, desbloqueo_simulado):
    """0.4.15: `despliegues()` de la web filtraba los `ct` que no eran número y el programa desaparecía."""
    from boveda.app import create_app
    from conftest import Navegador, hacer_config
    datos = tmp_path / "datos"
    datos.mkdir()
    (datos / "boveda.yaml").write_text(YAML)
    nav = Navegador(create_app(hacer_config(estado, datos=datos), motor=doble, reloj=reloj))
    assert nav.desbloquear().status_code == 302
    assert nav.post("/programas/nuevo", {"servicio": "web", "ct": "web1", "ruta": "/srv/web/.env"}).status_code == 200
    assert 'href="/programas/web"' in nav.get("/programas").get_data(as_text=True)
    assert nav.get("/programas/web").status_code == 200
    r = nav.post("/programas/nuevo", {"servicio": "otro", "ct": "web1", "ruta": "/srv/otro/.env"})
    # 0.8.7: un segundo programa en la misma máquina entra como secundario (antes se negaba).
    assert r.status_code == 200 and doble.mapa()["despliegues"]["otro"]["secundario"] is True
    assert nav.get("/adoptar").status_code == 200            # adoptar sigue siendo solo de CT y no se rompe
