"""032-guion: las funciones ct_* del guion EJECUTADAS de verdad, fuera de pct.

El ensayo del 18-11 en nodo2 paró el guion tres veces por fallos que los dobles de `pct` no veían: los dobles no ejecutan
lo que corre dentro del CT. Aquí cada función se extrae del guion real y se ejecuta con bash y `set -euo pipefail`, con
`BOVEDA_RAIZ_CT` apuntando a un directorio temporal (en el CT vale vacío). El PATH y el locale se miran a través de
`en_ct` real, con un `pct` de prueba que ejecuta localmente la orden que `en_ct` le manda.
"""
import hashlib
import os
import re
import subprocess
import sys
import tomllib

from test_arranque_proxmox import RAIZ, SCRIPT, crear_origen, ETIQUETA_PAQUETE

TEXTO = SCRIPT.read_text(encoding="utf-8")
SOPS_FALSO = b"binario sops de prueba\n"
PATH_CT = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"


def _def(nombre):
    """La definición real de una función del guion (una línea o bloque hasta el «}» de columna 0)."""
    lineas = TEXTO.splitlines()
    i = next(n for n, l in enumerate(lineas) if re.match(re.escape(nombre) + r"\(\) \{", l))
    if lineas[i].rstrip().endswith("}"):
        return lineas[i] + "\n"
    j = next(n for n in range(i + 1, len(lineas)) if lineas[n] == "}")
    return "\n".join(lineas[i:j + 1]) + "\n"


def _linea(prefijo):
    return next(l for l in TEXTO.splitlines() if l.startswith(prefijo))


def _entorno(tmp_path, bindir=None):
    raiz = tmp_path / "raiz"
    (raiz / "usr/local/bin").mkdir(parents=True, exist_ok=True)
    (tmp_path / "tmp").mkdir(exist_ok=True)
    env = {
        "PATH": f"{bindir}:{os.environ['PATH']}" if bindir else os.environ["PATH"],
        "HOME": str(tmp_path), "TMPDIR": str(tmp_path / "tmp"), "BOVEDA_RAIZ_CT": str(raiz),
        "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "p", "GIT_AUTHOR_EMAIL": "p@x", "GIT_COMMITTER_NAME": "p", "GIT_COMMITTER_EMAIL": "p@x",
    }
    return raiz, env


def _bash(codigo, env):
    return subprocess.run(["bash", "-c", "set -euo pipefail\n" + codigo], capture_output=True, text=True, env=env)


def _curl_falso(bindir, contenido):
    """Un `curl` de mentira: escribe `contenido` en el fichero de -o. El resto de la orden no se usa."""
    bindir.mkdir(parents=True, exist_ok=True)
    f = bindir / "curl"
    f.write_text(f"#!{sys.executable}\nimport sys\na = sys.argv[1:]\n"
                 f"open(a[a.index('-o') + 1], 'wb').write(open({str(contenido)!r}, 'rb').read())\n")
    f.chmod(0o755)


def _repo_con_etiquetas(tmp_path, etiquetas):
    """Un repo con una etiqueta por cada nombre, y un bundle POR etiqueta que no tiene HEAD (como el que hace la web)."""
    repo = tmp_path / "repo"
    env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_AUTHOR_NAME": "p", "GIT_AUTHOR_EMAIL": "p@x",
           "GIT_COMMITTER_NAME": "p", "GIT_COMMITTER_EMAIL": "p@x"}
    git = ["git", "-C", str(repo), "-c", "commit.gpgsign=false"]
    subprocess.run(["git", "-c", "init.defaultBranch=main", "init", "-q", str(repo)], check=True, env=env)
    bundles = {}
    for n, et in enumerate(etiquetas):
        (repo / "f.txt").write_text(f"version {n}\n")
        subprocess.run([*git, "add", "."], check=True, env=env)
        subprocess.run([*git, "commit", "-q", "-m", f"c{n}"], check=True, env=env)
        subprocess.run([*git, "tag", et], check=True, env=env)
        b = tmp_path / f"{et}.bundle"
        subprocess.run([*git, "bundle", "create", str(b), f"refs/tags/{et}"], check=True, env=env,
                       capture_output=True)
        heads = subprocess.run([*git, "bundle", "list-heads", str(b)], check=True, env=env,
                               capture_output=True, text=True).stdout
        assert "HEAD" not in heads, "el bundle de prueba debe venir sin HEAD"
        bundles[et] = b
    return repo, bundles


# ── ct_preparar y ct_sops: sin depender de una carpeta que se cree después ────────────────────────────────────────

def test_ct_preparar_crea_la_carpeta_privada_en_la_raiz_del_ct(tmp_path):
    raiz, env = _entorno(tmp_path)
    r = _bash(_def("ct_preparar") + "ct_preparar", env)
    assert r.returncode == 0, r.stderr
    assert (raiz / "root/boveda-arranque").is_dir()
    assert (raiz / "root/boveda-arranque").stat().st_mode & 0o777 == 0o700


def test_ct_sops_instala_con_descarga_simulada_sin_carpeta_previa(tmp_path):
    bindir = tmp_path / "bin"
    contenido = tmp_path / "descargado"
    contenido.write_bytes(SOPS_FALSO)
    _curl_falso(bindir, contenido)
    raiz, env = _entorno(tmp_path, bindir)
    r = _bash(_def("ct_sops") + f"ct_sops 3.13.3 {hashlib.sha256(SOPS_FALSO).hexdigest()}", env)
    assert r.returncode == 0, r.stderr
    sops = raiz / "usr/local/bin/sops"
    assert sops.read_bytes() == SOPS_FALSO and sops.stat().st_mode & 0o777 == 0o755
    assert not (raiz / "root/boveda-arranque").exists(), "ct_sops no debe depender de esa carpeta"
    assert list((tmp_path / "tmp").iterdir()) == [], "el temporal se borra"


def test_ct_sops_con_sha256_malo_no_instala_nada(tmp_path):
    bindir = tmp_path / "bin"
    contenido = tmp_path / "descargado"
    contenido.write_bytes(SOPS_FALSO)
    _curl_falso(bindir, contenido)
    raiz, env = _entorno(tmp_path, bindir)
    r = _bash(_def("ct_sops") + "ct_sops 3.13.3 " + "0" * 64, env)
    assert r.returncode != 0 and "no coincide" in r.stderr
    assert not (raiz / "usr/local/bin/sops").exists()
    assert list((tmp_path / "tmp").iterdir()) == []


# ── ct_clonar, ct_actualizar y ct_verificar con un bundle REAL sin HEAD ───────────────────────────────────────────

def test_ct_clonar_desde_bundle_sin_head_no_muestra_avisos_de_git(tmp_path):
    repo, bundles = _repo_con_etiquetas(tmp_path, ["v0.3.1"])
    raiz, env = _entorno(tmp_path)
    r = _bash(_def("ct_clonar") + f"ct_clonar {bundles['v0.3.1']}", env)
    assert r.returncode == 0, r.stderr
    assert "hint:" not in r.stderr, r.stderr
    tags = subprocess.run(["git", "-C", str(raiz / "opt/boveda-src"), "tag", "-l"], capture_output=True,
                          text=True, check=True).stdout.split()
    assert tags == ["v0.3.1"]


def test_ct_actualizar_trae_etiquetas_de_un_bundle_sin_head_y_se_repite(tmp_path):
    # El ensayo: la segunda ejecución con el bundle sin HEAD paraba con «couldn't find remote ref HEAD».
    repo, bundles = _repo_con_etiquetas(tmp_path, ["v0.3.1", "v0.3.2"])
    raiz, env = _entorno(tmp_path)
    assert _bash(_def("ct_clonar") + f"ct_clonar {bundles['v0.3.1']}", env).returncode == 0
    r = _bash(_def("ct_actualizar") + f"ct_actualizar {bundles['v0.3.2']}", env)
    assert r.returncode == 0, r.stderr
    tags = subprocess.run(["git", "-C", str(raiz / "opt/boveda-src"), "tag", "-l"], capture_output=True,
                          text=True, check=True).stdout.split()
    assert tags == ["v0.3.1", "v0.3.2"]
    r2 = _bash(_def("ct_actualizar") + f"ct_actualizar {bundles['v0.3.1']}", env)
    assert r2.returncode == 0, r2.stderr


def test_ct_verificar_sigue_comprobando_la_firma_tras_actualizar_con_bundle(tmp_path):
    src = tmp_path / "fuente"
    firmante = tmp_path / "allowed_signers"
    crear_origen(src, firmante, ETIQUETA_PAQUETE)
    bundle = tmp_path / "boveda.bundle"
    subprocess.run(["git", "-C", str(src), "bundle", "create", str(bundle), f"refs/tags/{ETIQUETA_PAQUETE}"],
                   check=True, capture_output=True)
    raiz, env = _entorno(tmp_path)
    assert _bash(_def("ct_clonar") + f"ct_clonar {bundle}", env).returncode == 0
    assert _bash(_def("ct_actualizar") + f"ct_actualizar {bundle}", env).returncode == 0
    ok = _bash(_def("ct_verificar") + f"ct_verificar {ETIQUETA_PAQUETE} {firmante}", env)
    assert ok.returncode == 0, ok.stderr
    malo = _bash(_def("ct_verificar") + f"ct_verificar v9.9.9 {firmante}", env)
    assert malo.returncode != 0


# ── el último paso: boveda-ayudante con el PATH del CT ────────────────────────────────────────────────────────────

def test_ct_codigo_llama_a_boveda_ayudante_y_toma_la_ultima_linea(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    ayu = bindir / "boveda-ayudante"
    ayu.write_text("#!/bin/sh\necho 'aviso'\necho 'ABCD-EFGH-JKLM-NPQR'\n")
    ayu.chmod(0o755)
    _, env = _entorno(tmp_path, bindir)
    r = _bash(_def("ct_codigo") + "ct_codigo", env)
    assert r.returncode == 0, r.stderr
    assert r.stdout == "ABCD-EFGH-JKLM-NPQR\n"



# ── 0.5.7: el modo de Tailscale según lo que tenga el CT (ejecutado de verdad) ─────────────────────────────────────

def _systemctl_falso(bindir):
    bindir.mkdir(parents=True, exist_ok=True)
    f = bindir / "systemctl"
    f.write_text(f"#!/bin/sh\necho \"$*\" >> {str(bindir / 'systemctl.diario')!r}\n")
    f.chmod(0o755)
    return bindir / "systemctl.diario"


def _tailscaled(raiz):
    f = raiz / "etc/default/tailscaled"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text('# Set the port to listen on for incoming VPN packets.\nPORT="41641"\n\nFLAGS=""\n')   # el de Debian
    return f


def test_ct_ts_modo_con_dev_net_tun_deja_tun_sin_reiniciar(tmp_path):
    raiz, env = _entorno(tmp_path, tmp_path / "bin")
    diario = _systemctl_falso(tmp_path / "bin")
    f = _tailscaled(raiz)
    (raiz / "dev/net").mkdir(parents=True)
    (raiz / "dev/net/tun").symlink_to("/dev/null")              # un dispositivo de caracteres, como /dev/net/tun
    r = _bash(_def("ct_ts_modo") + "ct_ts_modo", env)
    assert r.returncode == 0, r.stderr
    assert 'FLAGS=""' in f.read_text().splitlines() and "userspace" not in f.read_text()
    assert not diario.exists(), "el fichero de Debian ya era TUN: no hace falta reiniciar tailscaled"


def test_ct_ts_modo_sin_dev_net_tun_va_en_espacio_de_usuario_una_vez(tmp_path):
    raiz, env = _entorno(tmp_path, tmp_path / "bin")
    diario = _systemctl_falso(tmp_path / "bin")
    f = _tailscaled(raiz)
    r = _bash(_def("ct_ts_modo") + "ct_ts_modo", env)
    assert r.returncode == 0, r.stderr
    flags = [l for l in f.read_text().splitlines() if l.startswith("FLAGS=")]
    assert flags == ['FLAGS="--tun=userspace-networking"']
    assert 'PORT="41641"' in f.read_text(), "el resto del fichero se queda"
    assert diario.read_text().splitlines() == ["restart tailscaled"]
    assert _bash(_def("ct_ts_modo") + "ct_ts_modo", env).returncode == 0
    assert diario.read_text().splitlines() == ["restart tailscaled"], "repetirlo no reinicia otra vez"


def test_ct_ts_modo_pasa_a_tun_si_el_ct_ya_tiene_el_dispositivo(tmp_path):
    """Un fichero que venía en espacio de usuario y un CT que ya tiene /dev/net/tun: queda en TUN."""
    raiz, env = _entorno(tmp_path, tmp_path / "bin")
    diario = _systemctl_falso(tmp_path / "bin")
    f = _tailscaled(raiz)
    f.write_text(f.read_text().replace('FLAGS=""', 'FLAGS="--tun=userspace-networking"'))
    (raiz / "dev/net").mkdir(parents=True)
    (raiz / "dev/net/tun").symlink_to("/dev/null")
    assert _bash(_def("ct_ts_modo") + "ct_ts_modo", env).returncode == 0
    assert [l for l in f.read_text().splitlines() if l.startswith("FLAGS=")] == ['FLAGS=""']
    assert diario.read_text().splitlines() == ["restart tailscaled"]

# ── en_ct: el PATH y el locale que ve cada orden dentro del CT (ejecutado de verdad) ──────────────────────────────

def _pct_que_ejecuta_local(bindir):
    """Hace de `pct exec`: ejecuta localmente la orden `bash -c …` que en_ct le manda, con un entorno de nodo
    (PATH mínimo, LANG=en_US.UTF-8 y sin LC_ALL, como en el ensayo)."""
    bindir.mkdir(parents=True, exist_ok=True)
    f = bindir / "pct"
    f.write_text(
        f"#!{sys.executable}\nimport os, subprocess, sys\n"
        "a = sys.argv[1:]\nassert a[0] == 'exec'\ncmd = a[a.index('--') + 1:]\n"
        "env = {k: v for k, v in os.environ.items() if k not in ('LC_ALL', 'LANG')}\n"
        "env.update(PATH='/usr/bin:/bin', LANG='en_US.UTF-8')\n"
        "sys.exit(subprocess.run(cmd, env=env).returncode)\n")
    f.chmod(0o755)


def test_en_ct_lleva_el_path_completo_y_un_locale_que_existe(tmp_path):
    bindir = tmp_path / "bin"
    _pct_que_ejecuta_local(bindir)
    _, env = _entorno(tmp_path, bindir)
    env["BOVEDA_RAIZ_CT"] = "/no/debe/llegar/al/ct"          # el entorno del nodo no puede redirigir el CT
    codigo = "\n".join([
        _linea("sin_control() {"),
        _linea("ENTORNO_CT="),
        *[_def("en_ct").rstrip("\n")],
        'ct_sonda() { printf "PATH=%s\\nLC_ALL=%s\\nLANG=%s\\nRAIZ=%s\\n" "$PATH" "${LC_ALL:-}" "${LANG:-}" "${BOVEDA_RAIZ_CT:-}"; echo aviso >&2; }',
        "CTID=140",
        "en_ct ct_sonda",
    ])
    r = _bash(codigo, env)
    assert r.returncode == 0, r.stderr
    salida = dict(l.split("=", 1) for l in r.stdout.splitlines())
    assert salida["PATH"] == PATH_CT
    assert salida["LC_ALL"] == "C.UTF-8" and salida["LANG"] == "C.UTF-8"
    assert salida["RAIZ"] == "", "BOVEDA_RAIZ_CT no llega al CT"
    assert "aviso" in r.stderr, "los errores del CT siguen saliendo"


# ── la etiqueta por defecto es la de la versión del paquete ──────────────────────────────────────────────────────

def test_etiqueta_por_defecto_es_la_version_del_paquete():
    version = tomllib.loads((RAIZ / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    m = re.search(r"^ETIQUETA=(\S+)$", TEXTO, re.M)
    assert m and m.group(1) == f"v{version}", (m and m.group(1), version)
    minima = (RAIZ / "empaquetado/version-minima").read_text(encoding="ascii").strip()
    assert minima == f"v{version}"
