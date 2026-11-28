"""La pieza común para crear un repo de datos NUEVO: estructura vacía en esquema 1, `.sops.yaml`
con los destinatarios que se le den, `boveda.yaml` con la marca de origen, y un commit.

La usan el importador (boveda/importar.py, que luego rellena el repo con los datos de otro) y el
asistente de arranque de la web (boveda/arranque.py, repo vacío). No importa nada del motor: la web
la llama y no debe cargar código del motor. Las rutas por defecto son las de las herramientas de antes; una prueba
(tests/test_nuevo.py) vigila que sigan siendo las del motor (boveda/motor/datos.py).

Nada de aquí escribe un valor en claro: las secciones van vacías y cifradas. sops corre siempre con
SOPS_AGE_KEY_FILE=/nonexistent salvo cuando el importador le pasa la identidad vieja (en el entorno,
nunca por argv).
"""
from __future__ import annotations

import os
import pathlib
import re
import shutil
import subprocess

import pyrage
import yaml

from . import propio

RUTAS_POR_DEFECTO = {
    "mapa": "ops/vault-mapa.yaml",
    "servicios": "vault/sops/services.sops.env",
    "infra": "vault/sops/infrastructure.sops.yaml",
    "huellas": "vault/huellas.json",
    "plantillas": "services/{servicio}/.env.template",
}
# El tipo de cada fichero cifrado, para pasárselo a sops por nombre (no por extensión).
TIPO_CIFRADO = {"servicios": "dotenv", "infra": "yaml"}
VACIO_CIFRADO = {"servicios": "", "infra": "{}\n"}
CONFIG = "boveda.yaml"
MAPA_VACIO = """\
# Registro de la bóveda (esquema 1). Lo edita la web; los cambios van por commit.
# Sin `despliegues`: el motor exige que tenga algo, y un repo nuevo no tiene servicios todavía.
esquema: 1
services: {}
infrastructure: {}
en_base_de_datos: {}
por_revocar: []
fuera_de_alcance: []
falsos_positivos: []
"""
IDENTIDAD_GIT = ["-c", "user.name=boveda", "-c", "user.email=boveda@localhost", "-c", "commit.gpgsign=false"]
ENV_BASE = ("PATH", "HOME", "LANG")
RECIPIENTE_DOTENV = re.compile(r"^sops_age__list_[0-9]+__map_recipient=(age1[a-z0-9]+)$", re.M)


class ErrorNuevo(Exception):
    """Un motivo para la persona. Nunca contiene un valor."""


def _relativa(nombre: str, ruta: str) -> str:
    partes = pathlib.PurePosixPath(ruta).parts
    if not isinstance(ruta, str) or not ruta or ruta.startswith("/") or ".." in partes or "\\" in ruta \
            or "\0" in ruta or ("{servicio}" not in ruta and nombre == "plantillas"):
        raise ErrorNuevo(f"la ruta de {nombre} no vale: {ruta!r}")
    return ruta


def rutas_de(extra: dict | None = None) -> dict:
    rutas = {**RUTAS_POR_DEFECTO, **(extra or {})}
    for nombre, ruta in rutas.items():
        if nombre not in RUTAS_POR_DEFECTO:
            raise ErrorNuevo(f"no conozco la pieza «{nombre}»")
        _relativa(nombre, ruta)
    return rutas


def destinatarios_validos(lista) -> list:
    """Claves públicas age (`age1…`), sin repetir. Una identidad secreta no pasa: eso es un fallo grave."""
    salida = []
    for d in lista or []:
        d = str(d).strip()
        if not d:
            continue
        if d.startswith("AGE-SECRET-KEY"):
            raise ErrorNuevo("un destinatario es una clave SECRETA: se pasa la pública (age1…)")
        try:
            pyrage.x25519.Recipient.from_str(d)
        except Exception:  # noqa: BLE001 - el texto no se repite
            raise ErrorNuevo("un destinatario no es una clave pública age válida (age1…)") from None
        if d not in salida:
            salida.append(d)
    if not salida:
        raise ErrorNuevo("hace falta al menos un destinatario (clave pública age1…)")
    return salida


def comprobar_destino(destino) -> bool:
    """-> True si hay que crear la carpeta. Niega si existe y no está vacía."""
    destino = pathlib.Path(destino)
    if destino.exists():
        if not destino.is_dir():
            raise ErrorNuevo(f"{destino} existe y no es una carpeta")
        if any(destino.iterdir()):
            raise ErrorNuevo(f"{destino} ya existe y no está vacío: no se pisa")
        return False
    return True


def _sops(destino, args: list, env: dict | None = None, pass_fds=()) -> subprocess.CompletedProcess:
    """sops en el repo. La salida no se devuelve al usuario: puede llevar rutas o, en un fallo raro, algo más."""
    exe = shutil.which("sops")
    if not exe:
        raise ErrorNuevo("no encuentro sops en el PATH")
    if env is None:
        env = {k: os.environ[k] for k in ENV_BASE if k in os.environ}
        env.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
        env["SOPS_AGE_KEY_FILE"] = "/nonexistent"
    env = {**env, "NO_COLOR": "1"}
    return subprocess.run([exe, *args], cwd=str(destino), env=env, capture_output=True, text=True, timeout=300,
                          pass_fds=tuple(pass_fds))


# Lo que desarma git en un repo que NO es nuestro (el checkout de origen del importador): sin ganchos,
# sin monitor de sistema de ficheros (un `core.fsmonitor` en .git/config ejecuta un comando).
DESARMADO_GIT = ["-c", "core.fsmonitor=false", "-c", "core.hooksPath=" + os.devnull]


def env_git() -> dict:
    """El entorno de git: lista blanca. Nada de SOPS_* (la identidad vieja va solo a sops) ni de la
    configuración global o del sistema del usuario. Sin descarga perezosa de objetos (un remoto promisor no se
    consulta) y sin protocolos de transporte (un `uploadpack` o `ext::` del origen no se ejecuta)."""
    env = {k: os.environ[k] for k in ENV_BASE if k in os.environ}
    env.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
    env.update({"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0",
                "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": "none"})
    return env


# Lo que, en un .git/config, hace que git lea otros ficheros, filtre o descargue. Primero se busca como TEXTO,
# con cualquier forma (cabecera en la misma línea que otra sección, con o sin `=`, con comillas). Después, lo que
# git ENTIENDE: `git config --file … --name-only --list` no ejecuta nada.
_CABECERA_PELIGROSA = re.compile(r'\[\s*(filter|include|includeif)[\s."\]]', re.IGNORECASE)
_CLAVE_PARCIAL = re.compile(r"\b(promisor|partialclonefilter|partialclone|worktreeconfig)\b", re.IGNORECASE)
_CLAVE_ENTENDIDA = re.compile(r"^(filter|include|includeif)\.|\.promisor$|\.partialclonefilter$"
                              r"|^extensions\.(partialclone|worktreeconfig)$", re.IGNORECASE)


def origen_parcial(origen) -> str | None:
    """El motivo si el repo es un clon parcial o tiene un remoto promisor (sus objetos pueden venir de otro
    sitio), si incluye otros ficheros o filtra, o si es un worktree (config.worktree / commondir), que no se
    audita. Nada de esto ejecuta git: los ficheros se leen como texto, y la configuración, con `git config`
    desarmado (env_git)."""
    base = pathlib.Path(origen) / ".git"
    if (base / "config.worktree").exists() or (base / "commondir").exists():
        return "el origen es un worktree (config.worktree o commondir): no se audita"
    cfg = base / "config"
    try:
        texto = cfg.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    if _CABECERA_PELIGROSA.search(texto):
        return "el .git/config del origen incluye otros ficheros o filtros (include, filter)"
    if _CLAVE_PARCIAL.search(texto):
        return "el origen es un clon parcial o tiene un remoto promisor (partialclone, promisor)"
    r = subprocess.run(["git", "config", "--file", str(cfg), "--name-only", "--list"], env=env_git(),
                       capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        return "no se pudo leer la configuración del origen"
    for clave in r.stdout.splitlines():
        if _CLAVE_ENTENDIDA.search(clave):
            return f"el origen define {clave}: no se importa desde él"
    return None


def git_origen(origen, *args) -> subprocess.CompletedProcess:
    """git sobre un repo AJENO (el origen): desarmado y con el entorno de `env_git`."""
    return subprocess.run(["git", "-C", str(origen), *DESARMADO_GIT, *args], env=env_git(),
                          capture_output=True, text=False, timeout=120)


def _git(destino, *args) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(destino), "-c", "core.fsmonitor=false", *IDENTIDAD_GIT, *args],
                          env=env_git(), capture_output=True, text=True, timeout=120)


def git_desarmado(destino, *args) -> subprocess.CompletedProcess:
    """Como `_git`, con los hooks apagados: `core.hooksPath=/dev/null`, por delante de la configuración del repo (la
    línea de la orden gana a `.git/config`). Para las órdenes de consola que confirman en un repo de datos que puede
    tener cualquier cosa dentro (`huellas regenerar`). La configuración global y la del sistema ya no entran (env_git)."""
    return subprocess.run(["git", "-C", str(destino), "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null",
                           *IDENTIDAD_GIT, *args], env=env_git(), capture_output=True, text=True, timeout=120)


def preparar(destino, destinatarios, *, rutas: dict | None = None, mapa_texto: str | None = None,
             bloque: dict | None = None) -> pathlib.Path:
    """Crea la estructura (sin cifrar aún) y el `git init`. No hace commit.

    `bloque` son las secciones de boveda.yaml que se copian tal cual (`disposicion`, `topologia`)."""
    destino = pathlib.Path(destino)
    destinatarios = destinatarios_validos(destinatarios)
    rutas = rutas_de(rutas)
    comprobar_destino(destino)
    destino.mkdir(parents=True, exist_ok=True)
    if _git(destino, "init", "-q", "-b", "main").returncode != 0:
        raise ErrorNuevo("git init falló")
    _git(destino, "config", "user.name", "boveda")
    _git(destino, "config", "user.email", "boveda@localhost")
    (destino / ".sops.yaml").write_text(f"creation_rules:\n  - age: {','.join(destinatarios)}\n", encoding="utf-8")
    cfg = {"origen": propio.MARCA_VALOR, **(bloque or {})}
    (destino / CONFIG).write_text(yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True), encoding="utf-8")
    _escribir(destino / rutas["mapa"], mapa_texto if mapa_texto is not None else MAPA_VACIO)
    return destino


def _escribir(ruta: pathlib.Path, texto: str | bytes) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(texto, bytes):
        ruta.write_bytes(texto)
    else:
        ruta.write_text(texto, encoding="utf-8")


def cifrar_vacios(destino, rutas: dict | None = None) -> None:
    """Las dos secciones cifradas vacías, para el arranque desde cero (el importador las reemplaza)."""
    rutas = rutas_de(rutas)
    for nombre in TIPO_CIFRADO:
        ruta = pathlib.Path(destino) / rutas[nombre]
        if ruta.exists():
            continue
        _escribir(ruta, VACIO_CIFRADO[nombre])
        r = _sops(destino, ["--encrypt", "--in-place", "--input-type", TIPO_CIFRADO[nombre],
                            "--output-type", TIPO_CIFRADO[nombre], rutas[nombre]])
        if r.returncode != 0:
            raise ErrorNuevo(f"sops no pudo cifrar la sección {nombre} vacía")


def destinatarios_de(fichero) -> set:
    """Los destinatarios age con los que está cifrado un fichero de sops, leídos de sus metadatos
    (la parte pública: no se descifra nada)."""
    texto = pathlib.Path(fichero).read_text(encoding="utf-8")
    if RECIPIENTE_DOTENV.search(texto):
        return set(RECIPIENTE_DOTENV.findall(texto))
    try:
        crudo = yaml.safe_load(texto) or {}
    except yaml.YAMLError:
        return set()
    sops = crudo.get("sops") if isinstance(crudo, dict) else None
    if not isinstance(sops, dict):
        return set()
    return {e.get("recipient") for e in sops.get("age") or [] if isinstance(e, dict) and e.get("recipient")}


def confirmar(destino, mensaje: str, *, diario, por: str, creacion: bool) -> str:
    """Un commit con todo lo del repo y el HEAD al diario (repo-propio si es la creación)."""
    destino = pathlib.Path(destino)
    if _git(destino, "add", "-A").returncode != 0:
        raise ErrorNuevo("git add falló")
    r = _git(destino, "commit", "-q", "-m", mensaje)
    if r.returncode != 0:
        raise ErrorNuevo("git commit falló")
    head = _git(destino, "rev-parse", "HEAD").stdout.strip()
    if creacion:
        propio.registrar_creado(diario, destino, head, por)
    else:
        propio.registrar_head(diario, destino, head, por)
    return head
