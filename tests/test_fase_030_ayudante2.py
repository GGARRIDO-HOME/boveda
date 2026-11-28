"""Hallazgos de la revisión 0.3.0 del lado del ayudante, el instalador, la página Versiones y la configuración
(docs/INSTALADOR-WEB.md). Cada control tiene su prueba; los mutantes van en tests/mutantes.d/030-ayudante2.py.
Ningún valor secreto: todo son claves y frases de juguete."""
import json
import os
import pathlib
import re
import subprocess

import pytest

from ayudante_dobles import Montaje, clave_de_prueba, etiqueta_firmada, firmantes_de, git
from conftest import hacer_config
from test_ayudante_instalar import correr, repo_firmado  # noqa: F401  (fixture y helper del instalador)
from test_instalador import _ENV_PY3
from test_instalacion_pasos import FRASE, _hasta_quien_entra, app, ayudante, base, cfg, paso  # noqa: F401
from test_ayudante_versiones import m, descargas, instalador  # noqa: F401  (fixtures del ayudante)
from boveda import ayudante as A
from boveda import ayudante_cliente as AY
from boveda import ayudante_protocolo as P
from boveda import config as C
from boveda import instalacion as INS
from boveda import seguridad as S
from boveda import versiones_web as V

NO_ROOT = pytest.mark.skipif(os.geteuid() == 0, reason="las pruebas del modo prueba no corren como root")
EMPAQ = pathlib.Path(__file__).resolve().parent.parent / "empaquetado"
# La expresión que usa instalar.sh para --version (ver empaquetado/instalar.sh).
RE_INSTALAR = re.compile(r"v[0-9]+\.[0-9]+\.[0-9]+")


def _version(m_, nombre, verificada=True):
    d = m_.rutas.versiones / nombre
    d.mkdir(parents=True, exist_ok=True)
    (d / ".instalada").write_text("")
    if verificada:
        (d / "VERIFICADO").write_text(f"etiqueta={nombre}\ncommit=abc\n")
    return d


# ── 1. Migración desde 0.2.x: identidad y BOVEDA_LOGINS ─────────────────────

def _tailscale_doble(carpeta: pathlib.Path, serve_ok=True, funnel=False) -> str:
    carpeta.mkdir(parents=True, exist_ok=True)
    serve = {"Web": {"x.ts.net:443": {"Handlers": {"/": {"Proxy": A.URL_WEB}}}}} if serve_ok else {}
    (carpeta / "serve.json").write_text(json.dumps(serve))
    (carpeta / "funnel.json").write_text(json.dumps({"AllowFunnel": {"x.ts.net:443": True}} if funnel else {}))
    guion = carpeta / "tailscale"
    guion.write_text(f"""#!/bin/sh
case "$*" in
  "serve status --json") cat "{carpeta}/serve.json" ;;
  "funnel status --json") cat "{carpeta}/funnel.json" ;;
  *) echo "doble tailscale: $*" >&2; exit 9 ;;
esac
""")
    guion.chmod(0o755)
    return str(carpeta)


def _env_previo(x: pathlib.Path, logins=True, identidad=True):
    """Lo que dejaba la 0.2.x: boveda.env con BOVEDA_LOGINS y la identidad en su sitio (o no)."""
    (x / "etc/boveda").mkdir(parents=True, exist_ok=True)
    (x / "var/lib/boveda").mkdir(parents=True, exist_ok=True)
    lineas = [f"BOVEDA_IDENTIDAD={x}/var/lib/boveda/humano.age"]
    if logins:
        lineas.append("BOVEDA_LOGINS=dueno@ejemplo.invalido")
    (x / "etc/boveda/boveda.env").write_text("\n".join(lineas) + "\n")
    if identidad:
        (x / "var/lib/boveda/humano.age").write_bytes(b"identidad de juguete\n")


def _instalar_prefijo(repo, x, tailscale_dir=None):
    env = {"PATH": f"{tailscale_dir}:{_ENV_PY3.get('PATH', os.environ['PATH'])}"} if tailscale_dir else None
    return correr("--version", "v0.3.0", "--origen", str(repo["origen"]), "--firmantes", str(repo["fijar"]),
                  "--prefijo", str(x), env=env, script=repo["script"])


def test_migracion_con_identidad_y_logins_pone_la_marca(repo_firmado, tmp_path):
    x = (tmp_path / "p")
    x.mkdir()
    x = x.resolve()
    _env_previo(x)
    ts = _tailscale_doble(tmp_path / "ts")
    r = _instalar_prefijo(repo_firmado, x, ts)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Migración: la bóveda queda marcada" in r.stdout
    assert (x / "etc/boveda/instalada").exists()
    cfg = C.Config(modo="produccion", marca=x / "etc/boveda/instalada", estado=tmp_path)
    assert cfg.instalacion is False


def test_migracion_sin_serve_para_con_error_y_no_reinicia_la_web(repo_firmado, tmp_path):
    """N5: con identidad y BOVEDA_LOGINS, si la marca no se puede poner, el guion PARA. Ni la web se reinicia, ni
    se escriben unidades, ni cambia `actual` (todo eso va después de la migración)."""
    x = (tmp_path / "p")
    x.mkdir()
    x = x.resolve()
    _env_previo(x)
    ts = _tailscale_doble(tmp_path / "ts", serve_ok=False)
    r = _instalar_prefijo(repo_firmado, x, ts)
    assert r.returncode != 0, r.stdout + r.stderr
    assert "no pude marcar la bóveda como instalada" in r.stderr
    assert "--version v0.3.0" in r.stderr and "systemctl restart boveda.service" in r.stderr
    assert not (x / "etc/boveda/instalada").exists()
    assert "systemctl restart" not in r.stdout
    assert not (x / "etc/systemd/system/boveda.service").exists()
    assert not (x / "opt/boveda/actual").exists()


def test_migracion_con_funnel_para_con_error(repo_firmado, tmp_path):
    x = (tmp_path / "p")
    x.mkdir()
    x = x.resolve()
    _env_previo(x)
    ts = _tailscale_doble(tmp_path / "ts", funnel=True)
    r = _instalar_prefijo(repo_firmado, x, ts)
    assert r.returncode != 0, r.stdout + r.stderr
    assert not (x / "etc/boveda/instalada").exists()
    assert "systemctl restart" not in r.stdout and not (x / "opt/boveda/actual").exists()


def test_sin_identidad_no_se_marca_y_queda_el_asistente(repo_firmado, tmp_path):
    x = (tmp_path / "p")
    x.mkdir()
    x = x.resolve()
    _env_previo(x, identidad=False)
    ts = _tailscale_doble(tmp_path / "ts")
    r = _instalar_prefijo(repo_firmado, x, ts)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Migración" not in r.stdout and "AVISO: no marco" not in r.stdout
    assert not (x / "etc/boveda/instalada").exists()
    cfg = C.Config(modo="produccion", marca=x / "etc/boveda/instalada", estado=tmp_path)
    assert cfg.instalacion is True


def test_instalar_deja_tmpfiles_del_socket_y_suelo_de_version(repo_firmado, tmp_path):
    x = (tmp_path / "p").resolve()
    assert _instalar_prefijo(repo_firmado, x).returncode == 0
    tmpf = (x / "etc/tmpfiles.d/boveda.conf").read_text()
    assert "/run/boveda" in tmpf and "root" in tmpf and "boveda" in tmpf and "0750" in tmpf
    declarada = (pathlib.Path(__file__).resolve().parent.parent / "empaquetado/version-minima").read_text().strip()
    assert (x / "etc/boveda/version-minima").read_text().strip() == declarada  # lo que declara el árbol instalado


def test_la_consola_no_se_reenlaza_si_ya_apunta_bien(repo_firmado, tmp_path):
    """Con /usr/local/bin no escribible (ProtectSystem=strict del ayudante), una reinstalación no falla."""
    x = (tmp_path / "p").resolve()
    assert _instalar_prefijo(repo_firmado, x).returncode == 0
    enlace = x / "usr/local/bin/boveda-ayudante"
    assert enlace.is_symlink()
    carpeta = enlace.parent
    carpeta.chmod(0o555)
    try:
        r = _instalar_prefijo(repo_firmado, x)
    finally:
        carpeta.chmod(0o755)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "La consola ya apunta" in r.stdout


def test_el_marcar_del_ayudante_exige_identidad_y_logins(m):
    with pytest.raises(A.ErrorVerbo, match="falta la identidad"):
        m.ayudante()._marcar_instalada({})
    m.identidad()
    with pytest.raises(A.ErrorVerbo, match="BOVEDA_LOGINS"):
        m.ayudante()._marcar_instalada({})


# ── 2. Página Versiones: descarga de ruedas, tiempos y expresión de la etiqueta ──

def test_la_expresion_de_la_etiqueta_es_la_de_instalar_sh():
    """El protocolo es un subconjunto de lo que acepta instalar.sh: ninguna etiqueta aceptada por el protocolo
    puede rechazarla el instalador, y -rc queda fuera de los dos."""
    muestras = ["v0.3.0", "v10.2.33", "v1.0.0-rc1", "v0.3", "main", "v0.3.0;x", "v100.0.0", "v1000.0.0"]
    for s in muestras:
        if re.fullmatch(P.RE_ETIQUETA, s):
            assert RE_INSTALAR.fullmatch(s), s
    assert not re.fullmatch(P.RE_ETIQUETA, "v1.0.0-rc1")
    assert "^v[0-9]+\\.[0-9]+\\.[0-9]+$" in (EMPAQ / "instalar.sh").read_text()


def test_el_presupuesto_del_ayudante_cabe_en_lo_que_espera_la_web():
    """La web espera TIEMPO_VERBO + margen. Lo que el ayudante puede gastar en instalar_version (preparar, fetch e
    instalador) tiene que caber en TIEMPO_VERBO, y el cliente no puede esperar menos que eso."""
    gasto = A.PLAZO_PREPARAR + A.PLAZO_FETCH + A.PLAZO_INSTALAR
    assert gasto <= P.TIEMPO_VERBO["instalar_version"]
    assert AY.tiempo_de("instalar_version") >= P.TIEMPO_VERBO["instalar_version"] + P.MARGEN_CLIENTE > gasto
    assert AY.tiempo_de("estado") == AY.TIEMPO_LIMITE


# Un lock de juguete con la forma que exige _lock_estricto (nombre==versión y hashes de 64 hex).
LOCK_BUENO = "flask==3.1.0 \\\n    --hash=sha256:" + "a" * 64 + " \\\n    --hash=sha256:" + "b" * 64 + "\n# via boveda\n"


@pytest.fixture
def repo_con_lock(tmp_path):
    """Un origen con la etiqueta v0.3.0 ANOTADA y firmada por la clave `a` (la que fija `ajustes`)."""
    src = tmp_path / "src"
    src.mkdir()
    git("init", "-q", cwd=src)
    (src / "requirements.lock").write_text(LOCK_BUENO)
    git("add", "-A", cwd=src)
    git("commit", "-q", "-m", "versión", cwd=src)
    etiqueta_firmada(src, "v0.3.0", clave_de_prueba(tmp_path, "a"))
    bare = tmp_path / "origen.git"
    git("clone", "--bare", "-q", str(src), str(bare))
    return bare


@pytest.fixture
def pip_doble(monkeypatch):
    """Sustituye SOLO la orden de pip por una que escribe lo que la prueba decide en --dest. Git sigue real."""
    registro = {"llamadas": [], "escribir": None}
    original = subprocess.run

    def fingido(orden, **kw):
        if "pip" not in orden:
            return original(orden, **kw)
        registro["llamadas"].append((list(orden), dict(kw.get("env") or {})))
        destino = pathlib.Path(orden[orden.index("--dest") + 1])
        if registro["escribir"] is None:
            (destino / "pruebapaquete-0.1-py3-none-any.whl").write_bytes(b"rueda de juguete\n")
            return subprocess.CompletedProcess(orden, 0, b"", b"")
        return registro["escribir"](destino)

    monkeypatch.setattr(subprocess, "run", fingido)
    return registro


@pytest.fixture
def ajustes(tmp_path, repo_con_lock):
    (tmp_path / "var/lib/boveda").mkdir(parents=True)
    desc = tmp_path / "var/lib/boveda/descargas/boveda.git"
    a = V.Ajustes(origen="file://" + str(repo_con_lock), descargas=desc,
                  firmantes=firmantes_de(tmp_path, tmp_path / "a"))
    V.descargar(a, "taller")
    return a


def test_descargar_paquetes_pip_desarmado_y_con_hashes(ajustes, pip_doble):
    assert V.descargar_paquetes(ajustes, "v0.3.0") == "bajadas"
    orden, env = pip_doble["llamadas"][0]
    for marca in ("-I", "--isolated", "--require-hashes", "--only-binary=:all:", "--no-deps", "--no-cache-dir"):
        assert marca in orden, marca
    # El índice es el FIJO de la web, y ninguna otra fuente de índices ni de ruedas entra.
    assert orden[orden.index("--index-url") + 1] == "https://pypi.org/simple"
    for prohibido in ("--extra-index-url", "-i", "--find-links", "-f", "--no-index", "--trusted-host", "--isolated-"):
        assert prohibido not in orden, prohibido
    assert env.get("PIP_CONFIG_FILE") == "/dev/null"
    assert not [k for k in env if k.startswith("PIP_") and k not in ("PIP_CONFIG_FILE", "PIP_NO_CACHE_DIR")]
    final = ajustes.descargas.parent / "paquetes" / "v0.3.0"
    assert (final / "pruebapaquete-0.1-py3-none-any.whl").read_bytes() == b"rueda de juguete\n"
    assert oct((ajustes.descargas.parent / "paquetes").stat().st_mode & 0o777) == "0o700"
    assert oct(ajustes.descargas.parent.stat().st_mode & 0o777) == "0o700"


def test_descargar_paquetes_segunda_vez_no_vuelve_a_bajar(ajustes, pip_doble, monkeypatch):
    # Lo que pip deja (la rueda de juguete) tiene que cuadrar con el lock para que «ya» sea válido (cierre 0.3.0).
    import hashlib
    datos = b"rueda de juguete\n"
    lock = f"pruebapaquete==0.1 \\\n    --hash=sha256:{hashlib.sha256(datos).hexdigest()}\n".encode("ascii")
    monkeypatch.setattr(V, "_lock_de", lambda a, c: lock)
    V.descargar_paquetes(ajustes, "v0.3.0")
    assert V.descargar_paquetes(ajustes, "v0.3.0") == "ya"
    assert len(pip_doble["llamadas"]) == 1


def test_una_salida_con_enlace_no_se_guarda(ajustes, pip_doble):
    def con_enlace(destino):
        (destino / "malo-0.1-py3-none-any.whl").symlink_to("/etc/passwd")
        return subprocess.CompletedProcess([], 0, b"", b"")
    pip_doble["escribir"] = con_enlace
    with pytest.raises(V.ErrorVersiones, match="no es una rueda regular"):
        V.descargar_paquetes(ajustes, "v0.3.0")
    assert not (ajustes.descargas.parent / "paquetes" / "v0.3.0").exists()


def test_demasiadas_ruedas_no_se_guardan(ajustes, pip_doble, monkeypatch):
    monkeypatch.setattr(V, "MAX_RUEDAS", 1)

    def dos(destino):
        (destino / "a-1-py3-none-any.whl").write_bytes(b"a")
        (destino / "b-1-py3-none-any.whl").write_bytes(b"b")
        return subprocess.CompletedProcess([], 0, b"", b"")
    pip_doble["escribir"] = dos
    with pytest.raises(V.ErrorVersiones, match="número de ficheros"):
        V.descargar_paquetes(ajustes, "v0.3.0")
    assert not (ajustes.descargas.parent / "paquetes" / "v0.3.0").exists()


def test_pip_que_tarda_demasiado_da_504(ajustes, pip_doble):
    def lento(destino):
        raise subprocess.TimeoutExpired("pip", 1)
    pip_doble["escribir"] = lento
    with pytest.raises(V.ErrorVersiones) as e:
        V.descargar_paquetes(ajustes, "v0.3.0")
    assert e.value.codigo == 504


def test_etiqueta_sin_lock_no_se_descarga(ajustes, pip_doble):
    with pytest.raises(V.ErrorVersiones, match="no está en el clon"):
        V.descargar_paquetes(ajustes, "v0.9.9")
    assert pip_doble["llamadas"] == []


# ── 3. El ayudante: copia de ruedas, suelo, rollback, consola ───────────────

@NO_ROOT
def test_copia_de_ruedas_no_sigue_enlaces_ni_acepta_otra_cosa(m, instalador, tmp_path):  # noqa: F811
    ruedas = m.rutas.lib / "descargas" / "paquetes" / "v0.3.0"
    ayu = m.ayudante()

    (ruedas / "enlace-0.1-py3-none-any.whl").symlink_to(ruedas / "pruebapaquete-0.1-py3-none-any.whl")
    (tmp_path / "t1").mkdir()
    with pytest.raises(A.ErrorVerbo, match="enlaces"):
        ayu._copiar_paquetes("v0.3.0", tmp_path / "t1")
    (ruedas / "enlace-0.1-py3-none-any.whl").unlink()

    (ruedas / "notas.txt").write_text("no es rueda")
    (tmp_path / "t2").mkdir()
    with pytest.raises(A.ErrorVerbo, match="no es una rueda"):
        ayu._copiar_paquetes("v0.3.0", tmp_path / "t2")
    (ruedas / "notas.txt").unlink()

    (ruedas / "grande-0.1-py3-none-any.whl").write_bytes(b"x" * 100)
    # el tope de tamaño (un solo fichero, más grande que lo permitido)
    from boveda import ayudante as AA
    antes = AA.MAX_RUEDA
    AA.MAX_RUEDA = 50
    (tmp_path / "t3").mkdir()
    try:
        with pytest.raises(A.ErrorVerbo, match="demasiado grandes"):
            ayu._copiar_paquetes("v0.3.0", tmp_path / "t3")
    finally:
        AA.MAX_RUEDA = antes


@NO_ROOT
def test_copia_de_ruedas_con_la_carpeta_enlazada_se_niega(m, instalador, tmp_path):  # noqa: F811
    real = m.rutas.lib / "descargas" / "otra"
    real.mkdir(parents=True)
    (real / "x-1-py3-none-any.whl").write_bytes(b"x")
    carpeta = m.rutas.lib / "descargas" / "paquetes" / "v0.3.0"
    carpeta.rename(m.rutas.lib / "descargas" / "guardada")
    carpeta.symlink_to(real)
    (tmp_path / "t4").mkdir()
    with pytest.raises(A.ErrorVerbo, match="enlaces"):
        m.ayudante()._copiar_paquetes("v0.3.0", tmp_path / "t4")


@NO_ROOT
def test_copia_de_ruedas_con_demasiadas_se_niega(m, instalador, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(A, "MAX_RUEDAS", 0)
    (tmp_path / "t5").mkdir()
    with pytest.raises(A.ErrorVerbo, match="número de ruedas"):
        m.ayudante()._copiar_paquetes("v0.3.0", tmp_path / "t5")


@NO_ROOT
def test_instalar_no_baja_del_suelo_de_version(m, descargas, instalador):  # noqa: F811
    (m.rutas.etc / "version-minima").write_text("v0.4.0\n")
    with pytest.raises(A.ErrorVerbo, match="versión mínima"):
        m.ayudante()._instalar_version({"etiqueta": "v0.3.0"})
    assert not (m.dir / "instalar.args").exists()


@NO_ROOT
def test_volver_no_baja_del_suelo_pero_la_consola_si(m):
    _version(m, "v0.2.0")
    _version(m, "v0.3.0")
    (m.rutas.etc / "version-minima").write_text("v0.3.0\n")
    ayu = m.ayudante()
    with pytest.raises(A.ErrorVerbo, match="versión mínima"):
        ayu._volver_version({"etiqueta": "v0.2.0"})
    assert ayu.volver_consola("v0.2.0") == "v0.2.0"
    assert os.readlink(m.rutas.actual) == str(m.rutas.versiones / "v0.2.0")


@NO_ROOT
def test_si_el_instalador_cambia_actual_y_cae_se_vuelve_atras(m, descargas, instalador):  # noqa: F811
    anterior = os.readlink(m.rutas.actual)
    instalador.write_text(f"""#!/bin/bash
ln -sfn "{m.rutas.versiones}/v0.3.0" "{m.rutas.opt}/actual"
exit 1
""")
    with pytest.raises(A.ErrorVerbo, match="he vuelto a la anterior"):
        m.ayudante()._instalar_version({"etiqueta": "v0.3.0"})
    assert os.readlink(m.rutas.actual) == anterior


@NO_ROOT
def test_si_el_instalador_falla_antes_de_cambiar_actual_se_dice_que_no_cambio_nada(m, descargas, instalador):  # noqa: F811
    anterior = os.readlink(m.rutas.actual)
    (m.dir / "instalar.rc").write_text("1")
    with pytest.raises(A.ErrorVerbo, match="no instaló v0.3.0"):
        m.ayudante()._instalar_version({"etiqueta": "v0.3.0"})
    assert os.readlink(m.rutas.actual) == anterior


@NO_ROOT
def test_la_consola_marcar_y_volver_estan_y_el_uso_los_nombra():
    assert {"marcar", "volver"} <= set(A.ORDENES_CONSOLA)
    assert "marcar" in A.USO and "volver vX.Y.Z" in A.USO


@NO_ROOT
def test_el_fetch_del_ayudante_no_ejecuta_un_hook_de_configuracion_global(m, descargas, tmp_path, monkeypatch):  # noqa: F811
    """Control positivo: el hook de la configuración global SÍ se ejecuta con git si el entorno no lo desarma.
    Control negativo: el fetch del ayudante, con el mismo hook en GIT_CONFIG_GLOBAL del proceso, no lo ejecuta
    (su entorno no hereda esa variable y fija GIT_CONFIG_GLOBAL=/dev/null)."""
    assert "fetch.fsckObjects=true" in A.GIT_NEUTRO
    marca = tmp_path / "marca-hook"
    hook = tmp_path / "hook.sh"
    hook.write_text(f'#!/bin/sh\ntouch "{marca}"\nexec git pack-objects "$@"\n')
    hook.chmod(0o755)
    gcfg = tmp_path / "gitconfig"
    gcfg.write_text(f"[uploadpack]\n\tpackObjectsHook = {hook}\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(gcfg))
    # positivo
    destino_pos = tmp_path / "pos.git"
    subprocess.run(["git", "init", "-q", "--bare", str(destino_pos)], check=True)
    subprocess.run(["git", "--git-dir", str(destino_pos), "-c", "protocol.file.allow=always", "fetch", "-q",
                    f"file://{descargas}", "+refs/tags/v0.3.0:refs/tags/v0.3.0"], check=False, capture_output=True)
    assert marca.exists(), "el control positivo no ejecutó el hook: la prueba no dice nada"
    marca.unlink()
    # negativo: el camino del ayudante
    ayu = m.ayudante()
    destino = tmp_path / "neg.git"
    ayu._git(["init", "--bare", "--quiet", "--template=", str(destino)], cwd=str(tmp_path))
    ayu._git(["--git-dir", str(destino), "-c", f"safe.directory={descargas}", "fetch", "--quiet", "--no-tags",
              f"file://{descargas}", "+refs/tags/v0.3.0:refs/tags/v0.3.0"], cwd=str(tmp_path), permitir_file=True)
    assert not marca.exists(), "el hook de la configuración global se ejecutó desde el ayudante"


@NO_ROOT
def test_la_unidad_del_ayudante_endurecida_y_lo_que_no_contiene_documentado():
    texto = (EMPAQ / "boveda-ayudante.service").read_text()
    lineas = set(texto.splitlines())
    for linea in ("CapabilityBoundingSet=CAP_CHOWN CAP_DAC_OVERRIDE CAP_FOWNER", "AmbientCapabilities=",
                  "SystemCallArchitectures=native", "ProtectKernelLogs=yes", "RestrictNamespaces=yes",
                  "ProtectClock=yes", "RestrictRealtime=yes"):
        assert linea in lineas, linea
    assert "SystemCallFilter=" not in "\n".join(l for l in texto.splitlines() if not l.startswith("#"))
    assert "Escritura en /etc/systemd/system" in texto


# ── 4. Configuración: la marca y las variables de Versiones ───────────────

def test_marca_con_error_que_no_es_enoent_no_arranca(tmp_path):
    fichero = tmp_path / "fichero"
    fichero.write_text("x")
    cfg = C.Config(modo="produccion", marca=fichero / "instalada", estado=tmp_path)
    with pytest.raises(C.ErrorConfig, match="No arranco"):
        cfg.comprobar_marca()


def test_marca_ausente_es_sin_marca_y_no_falla(tmp_path):
    cfg = C.Config(modo="produccion", marca=tmp_path / "no" / "existe", estado=tmp_path)
    cfg.comprobar_marca()
    assert cfg.instalacion is True


def test_variables_de_versiones_van_a_la_configuracion(monkeypatch):
    monkeypatch.setenv("BOVEDA_REPO_ORIGEN", "https://ejemplo.invalid/o.git")
    monkeypatch.setenv("BOVEDA_DESCARGAS", "/srv/d/boveda.git")
    monkeypatch.setenv("BOVEDA_FIRMANTES", "/srv/f")
    cfg = C.Config.desde_entorno()
    assert cfg.origen_repo == "https://ejemplo.invalid/o.git"
    assert str(cfg.descargas) == "/srv/d/boveda.git" and str(cfg.firmantes) == "/srv/f"
    assert not hasattr(V, "ajustes_de_entorno") and not hasattr(V, "VAR_ORIGEN")


# ── 5. Asistente: la frase con límite, y la identidad de la 0.2.x ─────────

def test_la_frase_de_la_identidad_tiene_limite(estado, monkeypatch, reloj, doble):
    from boveda.app import create_app
    cfg = hacer_config(estado)
    create_app(cfg, motor=doble, reloj=reloj)

    def mal(_c, _f):
        raise S.ContrasenaIncorrecta()
    monkeypatch.setattr(S, "abrir_identidad", mal)
    ctx = INS.Ctx(cfg, "dueno@ejemplo.invalido", form={})
    from flask import g as flask_g
    app = create_app(cfg, motor=doble, reloj=reloj)
    with app.test_request_context():
        flask_g.quien = "dueno@ejemplo.invalido"
        for _ in range(cfg.intentos):
            with pytest.raises(INS.ErrorFrase, match="Frase incorrecta"):
                INS.abrir_con_limite(ctx, b"x", "frase mala")
        with pytest.raises(INS.ErrorFrase, match="Demasiados intentos"):
            INS.abrir_con_limite(ctx, b"x", "frase mala")


def test_adoptar_identidad_de_0_2_sin_claves_registra_la_publica(estado, monkeypatch, reloj, doble):
    import pyrage
    from boveda.app import create_app
    from flask import g
    ident = pyrage.x25519.Identity.generate()
    cfg = hacer_config(estado, datos=estado / "datos")
    app = create_app(cfg, motor=doble, reloj=reloj)
    monkeypatch.setattr(S, "abrir_identidad", lambda _c, _f: bytearray(str(ident).encode() + b"\n"))
    with app.test_request_context():
        g.quien = "dueno@ejemplo.invalido"
        sin_frase = INS._hacer_identidad(INS.Ctx(cfg, "dueno@ejemplo.invalido", form={}))
        assert not sin_frase.ok and "escribe su frase" in sin_frase.mensaje
        r = INS._hacer_identidad(INS.Ctx(cfg, "dueno@ejemplo.invalido", form={"frase": "frase de juguete larga"}))
    assert r.ok, r.mensaje
    claves = INS.leer_claves(cfg)
    assert claves["humana"] == str(ident.to_public()) and claves["rescate"] == ""
    # sin rescate no se crea un repo nuevo: se explica, no se inventa una clave
    ctx = INS.Ctx(cfg, "dueno@ejemplo.invalido", form={"modo": "nueva"})
    with app.test_request_context():
        g.quien = "dueno@ejemplo.invalido"
        r2 = INS._hacer_datos(ctx)
    assert not r2.ok and "clave de rescate" in r2.mensaje


def test_un_paso_hecho_no_se_vuelve_a_ejecutar(app, ayudante, cfg):  # noqa: F811
    """Un segundo POST del paso «identidad» no hace nada: ni vuelve a registrar la clave ni cambia el rescate."""
    c = _hasta_quien_entra(app, ayudante)
    paso(c, "identidad", frase=FRASE, frase2=FRASE)
    antes = INS.leer_claves(cfg)
    r = paso(c, "identidad", frase=FRASE, frase2=FRASE)
    assert "ya estaba hecho" in r.get_data(as_text=True)
    assert INS.leer_claves(cfg) == antes


@NO_ROOT
def test_el_entorno_del_ayudante_no_hereda_el_del_proceso(m):  # noqa: F811
    """Solo el entorno fijado: nada del proceso (ni variables GIT_*, ni PIP_*) llega a las órdenes del ayudante."""
    assert set(m.ayudante()._entorno()) == {"PATH", "HOME", "LC_ALL", "PIP_NO_CACHE_DIR"}
