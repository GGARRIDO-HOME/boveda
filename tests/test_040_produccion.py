"""0.4 en producción: lo que el ensayo del 24-11 (CT desechable con systemd, docs/INSTALAR.md) encontró roto.

1. «Terminar» del asistente exigía BOVEDA_LOGINS aunque el acceso fuera por contraseña (BOVEDA_ACCESO=clave).
2. No había forma de crear el primer usuario: `boveda` no lee /etc/boveda/boveda.env y el usuario de la web no
   puede leerlo. Ahora: `boveda-ayudante acceso enlace NOMBRE`, como root.
3. «Datos» acababa en «Read-only file system»: nadie creaba BOVEDA_DATOS ni lo ponía en ReadWritePaths.
4. El primer secreto de un repo nuevo no se podía dar de alta: el mapa trae `services: {}` y el editor de texto
   solo reconocía `services:` (también en modo personal).
"""
import json
import os
import pathlib
import sys

import pytest

from ayudante_dobles import LOGINS, Montaje
from boveda import ayudante as A
from boveda import mapa_texto as MT
from boveda import nuevo as N
from test_instalador import _linea_firmante, correr, repo_firmado  # noqa: F401 (repo_firmado es un fixture)

pytestmark = pytest.mark.skipif(os.geteuid() == 0, reason="las pruebas del modo prueba no corren como root")


@pytest.fixture
def m(tmp_path):
    return Montaje(tmp_path)


def _usuarios(m, usuarios):
    (m.rutas.lib / "acceso.json").write_text(json.dumps({"version": 1, "usuarios": usuarios,
                                                         "sesiones": {}, "enlaces": {}}))


# ── 1. Terminar con acceso por contraseña ────────────────────────────────────

def test_con_clave_y_sin_usuarios_no_se_marca(m):
    m.identidad()
    m.env_web(f"BOVEDA_ESTADO={m.rutas.lib}\n")
    with pytest.raises(A.ErrorVerbo, match="no hay usuarios de acceso"):
        m.ayudante()._marcar_instalada({})
    _usuarios(m, {})
    with pytest.raises(A.ErrorVerbo, match="no hay usuarios de acceso"):
        m.ayudante()._marcar_instalada({})
    assert not m.rutas.marca.exists()


def test_con_clave_y_un_usuario_se_marca_sin_logins(m):
    m.identidad()
    m.env_web(f"BOVEDA_ESTADO={m.rutas.lib}\n")
    _usuarios(m, {"ana": {"hash": "x", "passkeys": []}})
    assert m.ayudante()._marcar_instalada({}) == {"instalada": True, "ya": False}


def test_sin_estado_en_el_env_mira_la_carpeta_del_ayudante(m):
    m.identidad()
    m.env_web("BOVEDA_ACCESO=clave\n")
    _usuarios(m, {"ana": {"hash": "x", "passkeys": []}})
    assert m.ayudante()._marcar_instalada({})["instalada"]


def test_tailscale_sin_logins_no_se_marca_aunque_haya_usuarios(m):
    m.identidad()
    m.env_web(f"BOVEDA_ACCESO=tailscale\nBOVEDA_ESTADO={m.rutas.lib}\n")
    _usuarios(m, {"ana": {"hash": "x", "passkeys": []}})
    with pytest.raises(A.ErrorVerbo, match="falta BOVEDA_LOGINS"):
        m.ayudante()._marcar_instalada({})


def test_con_logins_sigue_valiendo_como_en_la_0_3(m):
    m.identidad()
    m.env_web(f"BOVEDA_LOGINS={LOGINS}\n")
    assert m.ayudante()._marcar_instalada({})["instalada"]


def test_acceso_desconocido_no_se_marca(m):
    m.identidad()
    m.env_web(f"BOVEDA_ACCESO=abierto\nBOVEDA_LOGINS={LOGINS}\n")
    with pytest.raises(A.ErrorVerbo, match="ni «tailscale»"):
        m.ayudante()._marcar_instalada({})


def test_acceso_json_enlazado_no_cuenta(m, tmp_path):
    """Lo escribe la web: root no sigue un enlace que la web haya puesto en su lugar."""
    m.identidad()
    m.env_web(f"BOVEDA_ESTADO={m.rutas.lib}\n")
    fuera = tmp_path / "otro.json"
    fuera.write_text(json.dumps({"usuarios": {"ana": {}}}))
    (m.rutas.lib / "acceso.json").symlink_to(fuera)
    with pytest.raises(A.ErrorVerbo, match="no hay usuarios de acceso"):
        m.ayudante()._marcar_instalada({})


@pytest.mark.parametrize("contenido", [b"no es json", b"[1, 2]", b'{"usuarios": ["ana"]}',
                                       b'{"usuarios": {"ana": {}}}' + b" " * (1 << 20)])
def test_acceso_json_raro_no_cuenta(m, contenido):
    m.identidad()
    m.env_web(f"BOVEDA_ESTADO={m.rutas.lib}\n")
    (m.rutas.lib / "acceso.json").write_bytes(contenido)
    with pytest.raises(A.ErrorVerbo, match="no hay usuarios de acceso"):
        m.ayudante()._marcar_instalada({})


# ── 2. boveda-ayudante acceso ────────────────────────────────────────────────

def _con_python(m):
    """`actual/venv/bin/python` del montaje: el Python de las pruebas."""
    bin_ = m.rutas.opt / "versiones" / "v0.4.0" / "venv" / "bin"
    bin_.mkdir(parents=True)
    # En producción el código llega por el .pth del venv verificado; aquí, por PYTHONPATH (por eso se quita el -I).
    raiz = pathlib.Path(__file__).resolve().parent.parent
    (bin_ / "python").write_text(f'#!/bin/sh\n[ "$1" = -I ] && shift\nPYTHONPATH="{raiz}" exec "{sys.executable}" "$@"\n')
    (bin_ / "python").chmod(0o755)
    os.symlink(m.rutas.opt / "versiones" / "v0.4.0", m.rutas.actual)


def _consola(m, *args):
    viejo = dict(os.environ)
    try:
        os.environ.update(m.env_marca_y_codigo())
        return A.consola([*args, "--prueba"])
    finally:
        os.environ.clear()
        os.environ.update(viejo)


def test_acceso_enlace_crea_el_primer_usuario_con_el_env_de_la_web(m, capfd):
    _con_python(m)
    estado = m.raiz / "estado-web"
    estado.mkdir(mode=0o700)
    m.env_web(f"BOVEDA_MODO=produccion\nBOVEDA_ESTADO={estado}\nBOVEDA_URL=https://boveda.ejemplo.ts.net\n"
              "PYTHONPATH=/no/debe/llegar\n")
    assert _consola(m, "acceso", "enlace", "ana") == 0
    out = capfd.readouterr().out
    assert "https://boveda.ejemplo.ts.net/acceso/enlace?t=" in out
    assert len(json.loads((estado / "acceso.json").read_text())["enlaces"]) == 1


def test_acceso_sin_orden_es_uso(m, capfd):
    assert _consola(m, "acceso") == 2
    assert "boveda-ayudante acceso ORDEN" in capfd.readouterr().err


def test_acceso_solo_pasa_variables_boveda(m, monkeypatch):
    _con_python(m)
    m.env_web("BOVEDA_ESTADO=/x\nPYTHONPATH=/malo\nLD_PRELOAD=/malo.so\nbOVEDA_RARA=1\n")
    visto = {}

    def falso_run(argv, env, cwd, **kw):
        visto.update(argv=argv, env=env, cwd=cwd, kw=kw)

        class R:
            returncode = 0
        return R()

    monkeypatch.setattr(A.subprocess, "run", falso_run)
    assert m.ayudante().acceso_como_boveda(["lista"]) == 0
    assert visto["argv"][1:] == ["-I", "-B", "-m", "boveda.cli", "acceso", "lista"]
    assert visto["argv"][0] == str(m.rutas.actual / "venv" / "bin" / "python")
    assert visto["env"]["BOVEDA_ESTADO"] == "/x" and visto["cwd"] == "/"
    assert not {"PYTHONPATH", "LD_PRELOAD", "bOVEDA_RARA"} & set(visto["env"])


def test_acceso_en_produccion_baja_al_usuario_de_la_web(m, monkeypatch):
    m.env_web("BOVEDA_ESTADO=/x\n")
    visto = {}

    class Pw:
        pw_uid, pw_gid = 4242, 4343

    monkeypatch.setattr(A.pwd, "getpwnam", lambda n: Pw if n == "boveda" else None)

    def falso_run(argv, env, cwd, **kw):
        visto.update(kw)

        class R:
            returncode = 3
        return R()

    monkeypatch.setattr(A.subprocess, "run", falso_run)
    assert m.ayudante(prueba=False, uids_extra=()).acceso_como_boveda(["lista"]) == 3
    assert visto == {"user": 4242, "group": 4343, "extra_groups": []}


# ── 3. El repo de datos en el instalador ─────────────────────────────────────

def _instalar_prod(repo, x, env_previo=None):
    firmantes = repo["claves"] / "fijar"
    firmantes.write_text(_linea_firmante(repo["a"].with_suffix(".pub")))
    if env_previo is not None:
        (x / "etc/boveda").mkdir(parents=True)
        (x / "etc/boveda/boveda.env").write_text(env_previo)
    return correr("--version", "v0.2.0", "--firmantes", str(firmantes), "--prefijo", str(x), script=repo["script"])


def test_instalador_crea_datos_y_los_deja_escribir(repo_firmado, tmp_path):
    x = tmp_path / "p"
    r = _instalar_prod(repo_firmado, x)
    assert r.returncode == 0, r.stdout + r.stderr
    datos = x / "srv/boveda/datos"
    assert datos.is_dir() and not any(datos.iterdir())
    assert oct(datos.stat().st_mode & 0o777) == "0o700"
    unidad = (x / "etc/systemd/system/boveda.service").read_text()
    assert f"ReadWritePaths={x}/var/lib/boveda -/srv/boveda/datos\n" in unidad
    assert "@DATOS@" not in unidad


def test_instalador_no_toca_un_repo_de_datos_que_ya_esta(repo_firmado, tmp_path):
    x = tmp_path / "p"
    datos = x / "srv/datos-viejos"
    datos.mkdir(parents=True)
    (datos / "dentro").write_text("del clon\n")
    datos.chmod(0o755)
    r = _instalar_prod(repo_firmado, x, env_previo="BOVEDA_MODO=produccion\nBOVEDA_DATOS=/srv/datos-viejos\n")
    assert r.returncode == 0, r.stdout + r.stderr
    assert (datos / "dentro").read_text() == "del clon\n" and oct(datos.stat().st_mode & 0o777) == "0o755"
    assert "-/srv/datos-viejos\n" in (x / "etc/systemd/system/boveda.service").read_text()


@pytest.mark.parametrize("datos", ["/opt/boveda/actual", "/etc/boveda", "/srv/../etc", "/srv/con espacio",
                                   "/srv", "relativa/datos", "/home/ana/datos"])
def test_instalador_rechaza_datos_fuera_de_srv_y_var_lib(repo_firmado, tmp_path, datos):
    x = tmp_path / "p"
    r = _instalar_prod(repo_firmado, x, env_previo=f"BOVEDA_MODO=produccion\nBOVEDA_DATOS={datos}\n")
    assert r.returncode != 0 and "tiene que ser una carpeta bajo /srv o /var/lib" in r.stderr
    assert not (x / "opt/boveda/actual").exists()


def test_instalador_sin_datos_en_el_env_no_añade_ruta(repo_firmado, tmp_path):
    x = tmp_path / "p"
    r = _instalar_prod(repo_firmado, x, env_previo="BOVEDA_MODO=produccion\n")
    assert r.returncode == 0, r.stdout + r.stderr
    assert f"ReadWritePaths={x}/var/lib/boveda \n" in (x / "etc/systemd/system/boveda.service").read_text()


# ── 4. El mapa de un repo nuevo ──────────────────────────────────────────────

def test_mapa_nuevo_admite_la_primera_entrada_y_vuelve_a_quedar_igual():
    import yaml
    t = MT.anadir_entrada(N.MAPA_VACIO, "services", "uno", {"modo": "interna"})
    assert yaml.safe_load(t)["services"] == {"uno": {"modo": "interna"}}
    t = MT.anadir_entrada(t, "infrastructure", "dos", {"modo": "interna"})
    t = MT.quitar_entrada(MT.quitar_entrada(t, "services", "uno"), "infrastructure", "dos")
    assert t == N.MAPA_VACIO


def test_quitar_la_ultima_entrada_deja_la_seccion_vacia_no_null():
    import yaml
    t = "esquema: 1\nservices:\n  uno:\n    modo: interna\ninfrastructure: {}\n"
    t = MT.quitar_entrada(t, "services", "uno")
    assert yaml.safe_load(t)["services"] == {} and "services: {}" in t


def test_quitar_la_ultima_entrada_conserva_comentarios_de_la_seccion():
    t = "esquema: 1\nservices:\n  # nota\n  uno:\n    modo: interna\ninfrastructure: {}\n"
    t = MT.quitar_entrada(t, "services", "uno")
    assert "  # nota" in t


def test_una_seccion_vacia_repetida_no_se_toca():
    t = "services: {}\nservices: {}\n"
    with pytest.raises(MT.EdicionImposible):
        MT.anadir_entrada(t, "services", "uno", {"modo": "interna"})


# ── 5. arranque-proxmox.sh: BOVEDA_URL con el nombre de Tailscale ────────────

def _ct_url(tmp_path, env_texto):
    from test_032_guion import _bash, _def, _entorno
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / "systemctl").write_text(f"#!/bin/sh\necho \"$*\" >> {tmp_path}/systemctl.log\n")
    (bindir / "systemctl").chmod(0o755)
    raiz, env = _entorno(tmp_path, bindir)
    (raiz / "etc/boveda").mkdir(parents=True)
    f = raiz / "etc/boveda/boveda.env"
    f.write_text(env_texto)
    r = _bash(_def("ct_url") + "ct_url boveda.ejemplo.ts.net", env)
    assert r.returncode == 0, r.stderr
    log = tmp_path / "systemctl.log"
    return f.read_text(), log.read_text() if log.exists() else ""


def test_ct_url_la_pone_si_falta(tmp_path):
    texto, sc = _ct_url(tmp_path, "BOVEDA_MODO=produccion\n# BOVEDA_URL=https://ejemplo\n")
    assert texto.endswith("BOVEDA_URL=https://boveda.ejemplo.ts.net\n") and "# BOVEDA_URL=https://ejemplo" in texto
    assert sc == "try-restart boveda.service\n"


def test_ct_url_sustituye_una_vacia(tmp_path):
    texto, _ = _ct_url(tmp_path, "BOVEDA_URL=\nBOVEDA_PUERTO=8470\n")
    assert texto == "BOVEDA_PUERTO=8470\nBOVEDA_URL=https://boveda.ejemplo.ts.net\n"


def test_ct_url_no_toca_la_que_ya_hay(tmp_path):
    texto, sc = _ct_url(tmp_path, "BOVEDA_URL=https://mia.ejemplo\n")
    assert texto == "BOVEDA_URL=https://mia.ejemplo\n" and sc == ""


def test_el_guion_pone_la_url_tras_validar_el_nombre_y_dice_como_crear_el_usuario():
    from test_032_guion import TEXTO
    i_valida = TEXTO.index('[[ $DNS =~ $re_dns ]] || fallo')
    i_url = TEXTO.index('en_ct ct_url "$DNS"')
    assert i_valida < i_url < TEXTO.index('paso "web y código de un solo uso"')
    assert 'pct exec $CTID -- /usr/local/bin/boveda-ayudante acceso enlace TU_NOMBRE' in TEXTO
