"""El repositorio remoto del repo de datos: dónde se guarda la copia de los secretos CIFRADOS (0.6.0).

POR QUÉ EXISTE. La bóveda guarda sus secretos cifrados en un repo git local (BOVEDA_DATOS). Para no perderlos si se
pierde el servidor, y para poder llevarlos a otra instalación, ese repo se sube a un remoto. Hasta la 0.5 eso se hacía
fuera de la web: un guion de consola solo para GitHub (`empaquetado/conectar-datos.sh`, con `gh`), o a mano. La bóveda
tiene que poder instalarse en cualquier servidor, sin nada de quien la escribió, así que el remoto se elige y se
gestiona desde la interfaz:

  - cualquier servidor git por SSH (GitHub, GitLab, Codeberg, Gitea, Forgejo, uno propio): `git@host:cuenta/repo.git`
    o `ssh://usuario@host:puerto/ruta`; o una carpeta de esta máquina (un repo «bare» en otro disco), por ruta absoluta;
  - la bóveda crea SU clave SSH (ed25519, en BOVEDA_ESTADO/remoto/clave) y enseña la pública, para registrarla en ese
    repo como clave de despliegue CON ESCRITURA (solo ese repo, nunca la cuenta entera);
  - la clave del servidor no se acepta a ciegas: se lee, se enseña su huella y la persona la confirma; después, solo
    esa (StrictHostKeyChecking). La de github.com se compara además con la que publica GitHub;
  - nada de la configuración SSH del sistema: `ssh -F /dev/null`, sin agente, con su clave y su known_hosts. Si la
    bóveda no tiene clave propia, se usa el `ssh` del sistema tal cual (instalaciones de antes, configuradas a mano).

«Traer» solo avanza (fast-forward). Lo que llega del remoto y no escribió esta bóveda queda en solo lectura hasta que
el dueño lo acepta en Salud (boveda/propio.py y el ancla): traer no salta esa comprobación, la provoca.

Nada de aquí lee ni escribe un valor: solo git, ssh y metadatos. Sin librerías de red (tests/test_web_seguridad.py):
todo va por los programas `git`, `ssh`, `ssh-keygen` y `ssh-keyscan`.
"""
from __future__ import annotations

import errno
import functools
import os
import pathlib
import pwd
import re
import shlex
import subprocess
import tempfile
import threading
from dataclasses import dataclass, field


NOMBRE = "origin"
DIR = "remoto"
CLAVE = "clave"
CONOCIDOS = "known_hosts"
TIEMPO = 90

# github.com publica sus huellas (docs.github.com, «GitHub's SSH key fingerprints»). Las de otros servidores las
# confirma la persona viéndolas en la web de su proveedor.
PUBLICADAS = {
    "github.com": {"SHA256:+DiY3wvvV6TuJJhbpZisF/zLDA0zPMSvHdkr4UvCOqU", "SHA256:p2QAMXNIC1TJYWeIOttrVc98/R1BUFWu3/LiyKgUfQM",
                   "SHA256:uNiVztksCsDhcc0u9e8BujQXVUpKZIDTMczCvj3tD2s"},
}

_USUARIO = r"[A-Za-z0-9._-]{1,64}"
_HOST = r"[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?"
_RUTA = r"[A-Za-z0-9._~-][A-Za-z0-9._~/-]{0,199}"
URL_SCP = re.compile(rf"^(?P<usuario>{_USUARIO})@(?P<host>{_HOST}):(?P<ruta>{_RUTA})$")
URL_SSH = re.compile(rf"^ssh://(?:(?P<usuario>{_USUARIO})@)?(?P<host>{_HOST})(?::(?P<puerto>[0-9]{{1,5}}))?/(?P<ruta>{_RUTA})$")
URL_LOCAL = re.compile(r"^/[A-Za-z0-9._~/-]{1,300}$")
HUELLA = re.compile(r"^SHA256:[A-Za-z0-9+/]{43}$")
RAMA = re.compile(r"^[A-Za-z0-9._/-]{1,100}$")


# 0.10.0: el Resumen mira el remoto en segundo plano: dos git a la vez sobre la misma referencia se estorban.
_RED = threading.RLock()


def _de_uno_en_uno(f):
    @functools.wraps(f)
    def g(*a, **k):
        with _RED:
            return f(*a, **k)
    return g


class ErrorRemoto(Exception):
    pass


@dataclass(frozen=True)
class Url:
    texto: str
    tipo: str               # «ssh» o «local»
    host: str = ""
    puerto: int = 22

    @property
    def host_conocido(self) -> str:
        """Cómo aparece el servidor en known_hosts."""
        return self.host if self.puerto == 22 else f"[{self.host}]:{self.puerto}"


@dataclass
class Resultado:
    ok: bool
    texto: str
    datos: dict = field(default_factory=dict)


def analizar(texto: str) -> Url:
    """La dirección del remoto, validada. Solo SSH o una carpeta local: https pediría una contraseña o un token que
    la bóveda tendría que guardar, y `ext::`, `file://` y otras formas de git ejecutan o leen cosas que no deben."""
    t = (texto or "").strip()
    if not t or len(t) > 320 or any(c.isspace() for c in t):
        raise ErrorRemoto("Escribe la dirección del repo, sin espacios.")
    if t.startswith(("https://", "http://")):
        raise ErrorRemoto("Usa la dirección SSH del repo (git@servidor:cuenta/repo.git), no la https: con https la "
                          "bóveda tendría que guardar una contraseña o un token de tu cuenta.")
    if ".." in re.split(r"[/:]", t) or "//" in t.replace("ssh://", "", 1):
        raise ErrorRemoto("La dirección no puede llevar «..» ni «//».")
    m = URL_SSH.match(t)
    if m:
        puerto = int(m.group("puerto") or 22)
        if not 1 <= puerto <= 65535:
            raise ErrorRemoto("El puerto tiene que estar entre 1 y 65535.")
        return Url(t, "ssh", m.group("host").lower(), puerto)
    m = URL_SCP.match(t)
    if m:
        return Url(t, "ssh", m.group("host").lower(), 22)
    if URL_LOCAL.match(t):
        return Url(t, "local")
    raise ErrorRemoto("No reconozco la dirección. Formas válidas: git@servidor:cuenta/repo.git, "
                      "ssh://usuario@servidor:puerto/ruta/repo.git o una ruta absoluta de esta máquina.")


# ── rutas y clave propia ──────────────────────────────────────────────────────────────────────────────────────

def _dir(cfg) -> pathlib.Path:
    return pathlib.Path(cfg.estado) / DIR


def ruta_clave(cfg) -> pathlib.Path:
    return _dir(cfg) / CLAVE


def ruta_conocidos(cfg) -> pathlib.Path:
    return _dir(cfg) / CONOCIDOS


def tiene_clave(cfg) -> bool:
    return ruta_clave(cfg).is_file()


def publica(cfg) -> str | None:
    try:
        return (ruta_clave(cfg).with_suffix(".pub")).read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def asegurar_clave(cfg) -> str:
    """La clave SSH propia de la bóveda (ed25519, sin frase: la usa el servicio sin nadie delante). Una que ya existe
    no se cambia: está registrada en el remoto. -> la pública."""
    d = _dir(cfg)
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(d, 0o700)
    if not tiene_clave(cfg):
        r = subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "boveda-datos", "-f", str(ruta_clave(cfg))],
                           capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
        if r.returncode != 0:
            raise ErrorRemoto(f"no pude crear la clave SSH: {(r.stderr or r.stdout).strip()[:300]}")
    os.chmod(ruta_clave(cfg), 0o600)
    pub = publica(cfg)
    if not pub:
        raise ErrorRemoto("la clave SSH no tiene parte pública")
    return pub


# ── la clave del servidor ─────────────────────────────────────────────────────────────────────────────────────

def _huella_de_linea(linea: str) -> str | None:
    r = subprocess.run(["ssh-keygen", "-l", "-E", "sha256", "-f", "-"], input=linea + "\n", capture_output=True,
                       text=True, timeout=15)
    partes = r.stdout.split()
    return partes[1] if r.returncode == 0 and len(partes) > 1 and HUELLA.match(partes[1]) else None


def escanear(url: Url) -> list:
    """Las claves que el servidor enseña ahora: [{tipo, huella, linea, publicada}]. `publicada`: coincide con la
    huella que publica el proveedor (solo github.com), None si no hay lista para ese servidor."""
    if url.tipo != "ssh":
        return []
    r = subprocess.run(["ssh-keyscan", "-T", "15", "-t", "ed25519,ecdsa,rsa", "-p", str(url.puerto), "--", url.host],
                       capture_output=True, text=True, timeout=40, stdin=subprocess.DEVNULL)
    claves = []
    for linea in r.stdout.splitlines():
        linea = linea.strip()
        if not linea or linea.startswith("#"):
            continue
        partes = linea.split()
        if len(partes) < 3 or partes[0] != url.host_conocido:
            continue
        huella = _huella_de_linea(linea)
        if huella:
            lista = PUBLICADAS.get(url.host)
            claves.append({"tipo": partes[1], "huella": huella, "linea": " ".join(partes[:3]),
                           "publicada": (huella in lista) if lista is not None else None})
    if not claves:
        raise ErrorRemoto(f"no pude leer la clave del servidor {url.host} (puerto {url.puerto}): ¿está bien escrito y "
                          "accesible desde esta máquina?")
    return claves


def fijar_servidor(cfg, url: Url, huella: str) -> None:
    """Escribe en el known_hosts de la bóveda SOLO la clave cuya huella confirmó la persona, leída otra vez ahora:
    si entre que la vio y que confirmó la cambia alguien, no coincide y no se escribe nada."""
    if not HUELLA.match(huella or ""):
        raise ErrorRemoto("Falta la huella del servidor que has comprobado.")
    claves = escanear(url)
    elegida = next((c for c in claves if c["huella"] == huella), None)
    if elegida is None:
        raise ErrorRemoto("El servidor ya no enseña la clave que confirmaste. No se ha guardado nada: vuelve a empezar "
                          "y, si se repite, no sigas (alguien podría estar en medio).")
    if elegida["publicada"] is False:
        raise ErrorRemoto(f"La clave de {url.host} no es ninguna de las que publica el proveedor: no se acepta.")
    d = _dir(cfg)
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    ruta = ruta_conocidos(cfg)
    try:
        previas = [l for l in ruta.read_text(encoding="utf-8").splitlines() if l.split(" ", 1)[0] != url.host_conocido]
    except OSError:
        previas = []
    tmp = ruta.with_suffix(".tmp")
    tmp.write_text("\n".join([*previas, elegida["linea"]]) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, ruta)


def huellas_fijadas(cfg, url: Url) -> list:
    """Las huellas que la bóveda tiene fijadas para ese servidor."""
    if url.tipo != "ssh":
        return []
    try:
        lineas = [l for l in ruta_conocidos(cfg).read_text(encoding="utf-8").splitlines()
                  if l.split(" ", 1)[0] == url.host_conocido]
    except OSError:
        return []
    return [h for h in (_huella_de_linea(l) for l in lineas) if h]


# ── git ───────────────────────────────────────────────────────────────────────────────────────────────────────

def _ssh(cfg) -> str | None:
    """El ssh con el que habla git: el de la bóveda si tiene clave propia; None, el del sistema."""
    if not tiene_clave(cfg):
        return None
    opciones = ["ssh", "-F", "/dev/null", "-i", str(ruta_clave(cfg)), "-o", "IdentitiesOnly=yes",
                "-o", "IdentityAgent=none", "-o", f"UserKnownHostsFile={ruta_conocidos(cfg)}",
                "-o", "GlobalKnownHostsFile=/dev/null", "-o", "StrictHostKeyChecking=yes", "-o", "BatchMode=yes",
                "-o", "ConnectTimeout=20"]
    return " ".join(shlex.quote(o) for o in opciones)


def _entorno(cfg) -> dict:
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG") if k in os.environ}
    env["GIT_TERMINAL_PROMPT"] = "0"
    ssh = _ssh(cfg)
    if ssh:
        env["GIT_SSH_COMMAND"] = ssh
    return env


def _desarmado(raiz) -> list:
    """Lo que git ejecuta por configuración no sale de `.git/`, y aquí no hay hooks: un merge escribe el árbol y DESPUÉS
    lanza `post-merge`, así que los de `ops/hooks/` serían los recién traídos, que nadie ha aceptado (auditoría
    2026-12). Solo hablan ssh y las carpetas locales."""
    return ["-c", "core.fsmonitor=false", "-c", f"core.hooksPath={os.devnull}",
            "-c", "commit.gpgsign=false", "-c", "credential.helper=", "-c", "protocol.allow=never",
            "-c", "protocol.ssh.allow=always", "-c", "protocol.file.allow=always"]


def _git(cfg, raiz, *args, tiempo=TIEMPO) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(["git", "-C", str(raiz), *_desarmado(raiz), *args], capture_output=True, text=True,
                              errors="replace", timeout=tiempo, env=_entorno(cfg), stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(args, 124, "", f"git tardó más de {tiempo} s")


def _salida(r) -> str:
    return ((r.stdout or "") + (r.stderr or "")).strip()[-2000:]


def _es_repo(raiz) -> bool:
    return raiz is not None and (pathlib.Path(raiz) / ".git").exists()


def url_actual(cfg, raiz) -> str | None:
    if not _es_repo(raiz):
        return None
    r = _git(cfg, raiz, "remote", "get-url", NOMBRE, tiempo=15)
    return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None


def rama(cfg, raiz) -> str:
    r = _git(cfg, raiz, "symbolic-ref", "--short", "HEAD", tiempo=15)
    nombre = r.stdout.strip()
    return nombre if r.returncode == 0 and RAMA.match(nombre) else "main"


def _cuentas(cfg, raiz, rama_: str) -> tuple | None:
    """(por subir, por traer) contra lo último que se trajo del remoto; None si nunca se trajo."""
    ref = f"refs/remotes/{NOMBRE}/{rama_}"
    if _git(cfg, raiz, "rev-parse", "--verify", "-q", ref, tiempo=15).returncode != 0:
        return None
    r = _git(cfg, raiz, "rev-list", "--left-right", "--count", f"HEAD...{ref}", tiempo=15)
    try:
        delante, detras = (int(x) for x in r.stdout.split())
    except ValueError:
        return None
    return delante, detras


def cuentas(cfg, raiz) -> tuple | None:
    """0.10.0: (por subir, por traer) contra lo último que se miró del remoto, sin red. None sin repo, sin remoto o si
    nunca se ha mirado."""
    if not _es_repo(raiz) or not url_actual(cfg, raiz):
        return None
    return _cuentas(cfg, raiz, rama(cfg, raiz))


def asuntos_por_traer(cfg, raiz, cuantos: int = 5) -> list:
    rama_ = rama(cfg, raiz)
    r = _git(cfg, raiz, "log", f"-{int(cuantos)}", "--format=%s", f"HEAD..refs/remotes/{NOMBRE}/{rama_}", "--", tiempo=15)
    if r.returncode != 0:
        return []
    return ["".join(x if x.isprintable() else "·" for x in l)[:160] for l in r.stdout.split("\n") if l.strip()]


def por_subir(cfg, raiz) -> int:
    """0.8.3: commits guardados que la copia remota aún no tiene (sin red: contra lo último que se trajo). Sin remoto, 0."""
    if not _es_repo(raiz):
        return 0
    c = _cuentas(cfg, raiz, rama(cfg, raiz))
    return c[0] if c else 0


def estado(cfg, raiz) -> dict:
    """Lo que enseña la página «Repositorio». Sin red: lo de las cuentas es contra lo último que se trajo."""
    url = url_actual(cfg, raiz)
    info = {"hay_repo": _es_repo(raiz), "datos": str(raiz) if raiz else "", "url": url, "clave_propia": tiene_clave(cfg),
            "publica": publica(cfg), "rama": rama(cfg, raiz) if _es_repo(raiz) else "", "cuentas": None,
            "huellas": [], "tipo": None, "host": ""}
    if url:
        try:
            u = analizar(url)
            info.update(tipo=u.tipo, host=u.host, huellas=huellas_fijadas(cfg, u))
        except ErrorRemoto:
            info["tipo"] = "ajena"     # puesta a mano con otra forma: se enseña, no se toca
        info["cuentas"] = _cuentas(cfg, raiz, info["rama"])
    return info


def conectar(cfg, raiz, texto_url: str, huella: str = "") -> Resultado:
    """Apunta el repo de datos a un remoto (nuevo o cambiado). Con SSH: fija la clave del servidor confirmada y prueba
    que la clave de la bóveda entra. No sube ni trae nada."""
    if not _es_repo(raiz):
        return Resultado(False, "Todavía no hay repo de datos: créalo primero (Arranque o el asistente de instalación).")
    url = analizar(texto_url)
    if url.tipo == "ssh":
        asegurar_clave(cfg)
        fijar_servidor(cfg, url, huella)
    elif not (pathlib.Path(url.texto) / "HEAD").exists() and not (pathlib.Path(url.texto) / ".git").exists():
        return Resultado(False, f"En {url.texto} no hay un repo git. Créalo con: git init --bare {url.texto}")
    else:
        motivo = _no_escribible(pathlib.Path(url.texto))
        if motivo:
            return Resultado(False, motivo)
    orden = "set-url" if url_actual(cfg, raiz) else "add"
    r = _git(cfg, raiz, "remote", orden, NOMBRE, url.texto, tiempo=15)
    if r.returncode != 0:
        return Resultado(False, f"No pude guardar el remoto: {_salida(r)}")
    p = probar(cfg, raiz)
    if not p.ok:
        return Resultado(False, "Remoto guardado, pero todavía no entro: " + p.texto, p.datos)
    return Resultado(True, "Remoto guardado y comprobado. " + p.texto, p.datos)


def _no_escribible(ruta: pathlib.Path) -> str:
    """0.7.0: una carpeta local tiene que admitir escritura de verdad, no solo existir. En producción la web corre con
    `ProtectSystem=strict` y solo escribe en su estado y en sus datos: sin esto, «Conectar» decía que sí y «Subir»
    fallaba con un error de git (visto en el ensayo de la 0.7.0). Prueba a crear un fichero en `objects/` y lo borra."""
    objetos = ruta / "objects" if (ruta / "objects").is_dir() else ruta / ".git" / "objects"
    try:
        fd, nombre = tempfile.mkstemp(prefix=".boveda-prueba-", dir=objetos)
        os.close(fd)
        os.unlink(nombre)
        return ""
    except OSError as e:
        if e.errno == errno.EROFS:
            return (f"La bóveda no puede escribir en {ruta}: el servicio solo escribe en sus propias carpetas. Para "
                    f"permitirlo, como root: crea /etc/systemd/system/boveda.service.d/copia.conf con las líneas "
                    f"«[Service]» y «ReadWritePaths={ruta}», y luego systemctl daemon-reload y systemctl restart boveda.")
        try:
            usuario = pwd.getpwuid(os.getuid()).pw_name
        except KeyError:
            usuario = str(os.getuid())
        return (f"La bóveda no puede escribir en {ruta}: tiene que ser del usuario de la bóveda "
                f"(chown -R {usuario} {ruta}).")


def probar(cfg, raiz) -> Resultado:
    """¿Entra la bóveda en el remoto? Con `git ls-remote`: lee las ramas, no descarga nada."""
    if not url_actual(cfg, raiz):
        return Resultado(False, "No hay remoto.")
    r = _git(cfg, raiz, "ls-remote", "--heads", NOMBRE, tiempo=60)
    if r.returncode != 0:
        texto = _salida(r)
        if "Permission denied" in texto or "publickey" in texto:
            return Resultado(False, "el servidor no acepta la clave de la bóveda. Regístrala en el repo como clave "
                                    "de despliegue CON ESCRITURA y vuelve a probar.")
        if "Host key verification failed" in texto or "REMOTE HOST IDENTIFICATION HAS CHANGED" in texto:
            return Resultado(False, "la clave del servidor no es la que confirmaste. No sigas hasta saber por qué.")
        if "not found" in texto.lower() or "does not appear to be a git repository" in texto:
            return Resultado(False, "el servidor dice que ese repo no existe (o la clave no tiene acceso a él).")
        return Resultado(False, texto or "git ls-remote falló")
    ramas = [l.split("refs/heads/", 1)[1] for l in r.stdout.splitlines() if "refs/heads/" in l]
    return Resultado(True, "El remoto está vacío: «Subir» le pondrá lo que hay aquí." if not ramas
                     else f"Ramas en el remoto: {', '.join(ramas[:10])}.", {"vacio": not ramas, "ramas": ramas})


def quitar(cfg, raiz) -> Resultado:
    """Deja de usar el remoto. No borra nada del remoto ni de aquí; la clave de la bóveda se queda."""
    if not url_actual(cfg, raiz):
        return Resultado(True, "No había remoto.")
    r = _git(cfg, raiz, "remote", "remove", NOMBRE, tiempo=15)
    return Resultado(r.returncode == 0, "Remoto quitado. Los datos siguen aquí." if r.returncode == 0 else _salida(r))


def _enlaces_nuevos(cfg, raiz, ref: str):
    """Las rutas que el remoto añade o cambia y que son un enlace (120000) o un submódulo (160000). None si no se pudo
    mirar."""
    r = _git(cfg, raiz, "diff-tree", "-r", "-z", "--no-renames", "--raw", "HEAD", ref, tiempo=60)
    if r.returncode != 0:
        return None
    trozos, salida = r.stdout.split("\0"), []
    for cabecera, ruta in zip(trozos[0::2], trozos[1::2]):
        campos = cabecera.split(" ")
        if len(campos) < 5 or not cabecera.startswith(":"):
            return None
        if campos[1] in ("120000", "160000"):
            salida.append(re.sub(r"[^\w./ @+-]", "?", ruta)[:120])
    return salida


def _bajar(cfg, raiz, rama_: str) -> Resultado:
    """`git fetch` de la rama a `refs/remotes/`. No avanza la rama de aquí ni toca un fichero."""
    r = _git(cfg, raiz, "fetch", "--no-tags", NOMBRE, f"+refs/heads/{rama_}:refs/remotes/{NOMBRE}/{rama_}")
    if r.returncode != 0:
        if "couldn't find remote ref" in _salida(r):
            return Resultado(True, "El remoto está vacío: no hay nada que traer.", {"vacio": True})
        p = probar(cfg, raiz)
        return Resultado(False, f"No pude traer: {p.texto if not p.ok else _salida(r)}")
    return Resultado(True, "")


@_de_uno_en_uno
def mirar(cfg, raiz) -> Resultado:
    """0.10.0: ¿hay algo nuevo en el remoto? Solo lo baja para poder contarlo (`cuentas`): traerlo es «Traer»."""
    if not _es_repo(raiz) or not url_actual(cfg, raiz):
        return Resultado(True, "")
    return _bajar(cfg, raiz, rama(cfg, raiz))


@_de_uno_en_uno
def traer(cfg, raiz) -> Resultado:
    """Trae lo nuevo del remoto, solo si avanza (fast-forward). Con cambios sin guardar, git solo deja seguir si lo que
    llega no toca esos ficheros. Si las dos copias se separaron, no mezcla: lo dice."""
    if not url_actual(cfg, raiz):
        return Resultado(False, "No hay remoto: elige uno en «Repositorio».")
    rama_ = rama(cfg, raiz)
    b = _bajar(cfg, raiz, rama_)
    if not b.ok or b.datos.get("vacio"):
        return Resultado(b.ok, b.texto, {"traidos": 0} if b.ok else {})
    delante, detras = _cuentas(cfg, raiz, rama_) or (0, 0)
    if detras == 0:
        return Resultado(True, "Ya estaba al día: no hay nada nuevo en el remoto.", {"traidos": 0})
    if delante:
        return Resultado(False, f"Las dos copias se han separado: aquí hay {delante} commit(s) que el remoto no tiene y "
                                f"allí {detras} que aquí no están. La bóveda no las mezcla sola. Mira qué cambió en el "
                                "remoto y quién lo hizo antes de seguir.", {"delante": delante, "detras": detras})
    enlaces = _enlaces_nuevos(cfg, raiz, f"refs/remotes/{NOMBRE}/{rama_}")
    if enlaces is None:
        return Resultado(False, "No pude mirar qué trae el remoto, así que no he traído nada.")
    if enlaces:
        return Resultado(False, "Lo que llega del remoto trae enlaces simbólicos o submódulos, y la bóveda no los usa: "
                                f"{', '.join(enlaces[:5])}. No he traído nada. Mira quién los puso y quítalos del "
                                "remoto.", {"enlaces": enlaces[:20]})
    m = _git(cfg, raiz, "merge", "--ff-only", "--no-edit", f"refs/remotes/{NOMBRE}/{rama_}")
    if m.returncode != 0:
        return Resultado(False, f"No pude avanzar: {_salida(m)}")
    return Resultado(True, f"Traídos {detras} commit(s) del remoto. Si no los escribió esta bóveda, Salud te pedirá "
                           "aceptarlos antes de volver a escribir.", {"traidos": detras})


@_de_uno_en_uno
def subir(cfg, raiz) -> Resultado:
    """Sube lo guardado. Si el remoto tiene algo que aquí no está, git lo rechaza y se dice que hay que traer antes."""
    if not url_actual(cfg, raiz):
        return Resultado(False, "No hay remoto: elige uno en «Repositorio» (Más → Repositorio).")
    rama_ = rama(cfg, raiz)
    r = _git(cfg, raiz, "push", "--porcelain", NOMBRE, f"HEAD:refs/heads/{rama_}", tiempo=180)
    texto = _salida(r)
    if r.returncode != 0:
        if "[rejected]" in texto or "fetch first" in texto or "non-fast-forward" in texto:
            return Resultado(False, "El remoto tiene cambios que aquí no están. Pulsa «Traer» y vuelve a subir.")
        p = probar(cfg, raiz)
        return Resultado(False, f"No pude subir: {p.texto if not p.ok else texto}")
    _git(cfg, raiz, "fetch", "--no-tags", NOMBRE, f"+refs/heads/{rama_}:refs/remotes/{NOMBRE}/{rama_}")
    return Resultado(True, "Subido." if "[up to date]" not in texto else "Ya estaba subido: no había nada nuevo.")


def clonar(cfg, raiz, texto_url: str, huella: str = "") -> Resultado:
    """Para el asistente de instalación: trae un repo de datos que ya existe a BOVEDA_DATOS (vacía o sin crear)."""
    destino = pathlib.Path(raiz)
    if destino.exists() and (not destino.is_dir() or any(destino.iterdir())):
        return Resultado(False, f"{destino} no está vacía: no se pisa.")
    url = analizar(texto_url)
    if url.tipo == "ssh":
        asegurar_clave(cfg)
        fijar_servidor(cfg, url, huella)
    destino.mkdir(parents=True, exist_ok=True)
    try:
        r = subprocess.run(["git", *_desarmado(destino), "clone", "--no-tags", "--", url.texto, str(destino)],
                           capture_output=True, text=True, timeout=300, env=_entorno(cfg), stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        r = subprocess.CompletedProcess([], 124, "", "git clone tardó más de 300 s")
    if r.returncode != 0:
        for hijo in destino.iterdir():
            subprocess.run(["rm", "-rf", "--", str(hijo)], timeout=60)
        texto = _salida(r)
        if "Permission denied" in texto or "publickey" in texto:
            texto = "el servidor no acepta la clave de la bóveda: regístrala en el repo y vuelve a probar."
        return Resultado(False, f"No pude traer el repo: {texto}")
    return Resultado(True, f"Repo de datos traído a {destino}.")
