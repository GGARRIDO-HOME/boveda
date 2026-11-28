"""`boveda servicio`: la bóveda personal como servicio de tu usuario, sin root (0.4, fase 5).

    boveda servicio instalar [--puerto N] [--url URL] [--comprobar]
    boveda servicio quitar
    boveda servicio estado

Qué hace según el sistema:
  - Linux, y WSL con systemd: una unidad de usuario, `~/.config/systemd/user/boveda.service`, que arranca al
    entrar (y sin sesión abierta si activas `loginctl enable-linger`).
  - macOS: un agente de launchd, `~/Library/LaunchAgents/org.boveda.web.plist`.
  - Sin ninguno de los dos (WSL sin systemd): no instala nada y dice cómo arrancarla a mano.

La configuración va en `~/.config/boveda/boveda.env` (0600, solo rutas y ajustes, nunca un valor). Si ya existe,
no se toca: el servicio la lee al arrancar. `PATH` se guarda allí tal como está al instalar, para que el servicio
encuentre `sops` y `git` donde los encuentras tú.
"""
from __future__ import annotations

import argparse
import os
import pathlib
import platform
import plistlib
import shlex
import shutil
import subprocess
import sys

ETIQUETA_MAC = "org.boveda.web"
UNIDAD = "boveda.service"


def casa() -> pathlib.Path:
    return pathlib.Path(os.environ.get("HOME") or pathlib.Path.home())


def config_dir() -> pathlib.Path:
    base = os.environ.get("XDG_CONFIG_HOME")
    return pathlib.Path(base) / "boveda" if base else casa() / ".config" / "boveda"


def fichero_env() -> pathlib.Path:
    return config_dir() / "boveda.env"


def cargar_env_personal() -> bool:
    """Para la consola (`boveda acceso …`): si no hay BOVEDA_MODO en el entorno y existe el `boveda.env` de
    `boveda servicio`, toma de él las variables BOVEDA_*, sin pisar ninguna que ya esté. Así la consola habla con la
    misma bóveda que el servicio. -> True si lo cargó."""
    if os.environ.get("BOVEDA_MODO"):
        return False
    try:
        texto = fichero_env().read_text()
    except OSError:
        return False
    for linea in texto.splitlines():
        clave, sep, valor = linea.strip().partition("=")
        if sep and clave.startswith("BOVEDA_") and clave.isidentifier() and clave not in os.environ:
            os.environ[clave] = valor.strip().strip('"')
    return True


def sistema() -> str:
    """'systemd', 'launchd' o 'ninguno'."""
    if platform.system() == "Darwin":
        return "launchd"
    if shutil.which("systemctl"):
        r = subprocess.run(["systemctl", "--user", "show-environment"], capture_output=True, text=True)
        if r.returncode == 0:
            return "systemd"
    return "ninguno"


def es_wsl() -> bool:
    try:
        return "microsoft" in pathlib.Path("/proc/version").read_text().lower()
    except OSError:
        return False


def ejecutable() -> str:
    """`boveda-web` de esta misma instalación (el venv de pipx o el que sea), con ruta absoluta."""
    junto = pathlib.Path(sys.executable).parent / "boveda-web"
    if junto.exists():
        return str(junto)
    hallado = shutil.which("boveda-web")
    if not hallado:
        raise SystemExit("boveda servicio: no encuentro `boveda-web` (¿está instalada la bóveda en este Python?)")
    return str(pathlib.Path(hallado).resolve())


def path_limpio() -> str:
    """El PATH de ahora sin las entradas que no caben sin comillas en un .env (las de Windows en WSL, con espacios):
    el mismo fichero lo leen systemd y `sh`, y ninguna de esas carpetas tiene sops ni git para Linux."""
    partes = [p for p in os.environ.get("PATH", "").split(":")
              if p and not any(c in p for c in ' "\'$`#\\')]
    return ":".join(partes) or "/usr/local/bin:/usr/bin:/bin"


def texto_env(puerto: int, url: str) -> str:
    lineas = [
        "# Bóveda personal (docs/PERSONAL.md). SOLO rutas y ajustes: ningún valor secreto va aquí.",
        "BOVEDA_MODO=personal",
        f"BOVEDA_PUERTO={puerto}",
    ]
    if url:
        lineas.append(f"BOVEDA_URL={url}")
    lineas += [
        "# Cookie Secure: Firefox y Chrome la guardan también en http://localhost. Si tu navegador no mantiene",
        "# la sesión en http://localhost (algunas versiones de Safari), pon 0.",
        "BOVEDA_COOKIE_SEGURA=1",
        "# El PATH con el que se instaló: el servicio necesita sops y git.",
        f"PATH={path_limpio()}",
    ]
    return "\n".join(lineas) + "\n"


def texto_unidad(web: str, env: pathlib.Path) -> str:
    return f"""[Unit]
Description=Bóveda personal (secretos)
After=network-online.target

[Service]
Type=simple
EnvironmentFile={env}
ExecStart={web}
Restart=on-failure
RestartSec=5
# Sin volcados de memoria: la identidad desbloqueada vive en este proceso.
LimitCORE=0
NoNewPrivileges=yes
PrivateTmp=yes
UMask=0077

[Install]
WantedBy=default.target
"""


def datos_plist(web: str, env: pathlib.Path, registro: pathlib.Path) -> dict:
    # launchd no lee ficheros .env: un sh corto lo carga y cede el proceso a boveda-web (sin shell que quede).
    return {
        "Label": ETIQUETA_MAC,
        "ProgramArguments": ["/bin/sh", "-c", 'set -a; . "$1"; exec "$2"', "sh", str(env), web],
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},
        "StandardOutPath": str(registro),
        "StandardErrorPath": str(registro),
        "Umask": 0o077,
        "SoftResourceLimits": {"Core": 0},
    }


def _escribir(ruta: pathlib.Path, texto: str | bytes, modo: int) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = ruta.with_name(ruta.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, modo)
    with os.fdopen(fd, "wb") as f:
        f.write(texto.encode() if isinstance(texto, str) else texto)
    os.replace(tmp, ruta)


def _correr(argv: list, comprobar: bool) -> int:
    print("  $ " + shlex.join(argv))
    if comprobar:
        return 0
    return subprocess.run(argv).returncode


def unidad_systemd() -> pathlib.Path:
    base = os.environ.get("XDG_CONFIG_HOME")
    raiz = pathlib.Path(base) if base else casa() / ".config"
    return raiz / "systemd" / "user" / UNIDAD


def plist_mac() -> pathlib.Path:
    return casa() / "Library" / "LaunchAgents" / f"{ETIQUETA_MAC}.plist"


def instalar(puerto: int, url: str, comprobar: bool) -> int:
    env = fichero_env()
    if env.exists():
        print(f"Configuración: {env} (ya existe, no se toca)")
    else:
        print(f"Configuración: {env} (nueva, 0600)")
        if not comprobar:
            _escribir(env, texto_env(puerto, url), 0o600)
    s = sistema()
    web = ejecutable()
    if s == "systemd":
        unidad = unidad_systemd()
        print(f"Servicio: {unidad}")
        if not comprobar:
            _escribir(unidad, texto_unidad(web, env), 0o644)
        rc = _correr(["systemctl", "--user", "daemon-reload"], comprobar)
        rc = rc or _correr(["systemctl", "--user", "enable", "--now", UNIDAD], comprobar)
        print("Para que arranque aunque no hayas entrado: loginctl enable-linger")
    elif s == "launchd":
        plist = plist_mac()
        registro = casa() / "Library" / "Logs" / "boveda.log"
        print(f"Servicio: {plist}")
        if not comprobar:
            registro.parent.mkdir(parents=True, exist_ok=True)
            _escribir(plist, plistlib.dumps(datos_plist(web, env, registro)), 0o644)
        dominio = f"gui/{os.getuid()}"
        _correr(["launchctl", "bootout", f"{dominio}/{ETIQUETA_MAC}"], comprobar)   # si ya estaba; puede fallar
        rc = _correr(["launchctl", "bootstrap", dominio, str(plist)], comprobar)
    else:
        print("No hay systemd de usuario ni launchd: no instalo ningún servicio.")
        if es_wsl():
            print("En WSL puedes activar systemd (/etc/wsl.conf: [boot] systemd=true; luego `wsl --shutdown`) y "
                  "volver a lanzar esta orden. Mientras, arráncala a mano:")
        else:
            print("Arráncala a mano:")
        print(f"  set -a; . {shlex.quote(str(env))}; set +a; {shlex.quote(web)}")
        print("  (en una sesión de tmux o screen, si quieres que siga al cerrar la terminal)")
        return 0
    if rc:
        print("El servicio no arrancó: mira `boveda servicio estado`.", file=sys.stderr)
        return 1
    print(f"Hecho. Primer usuario: boveda acceso enlace TU_NOMBRE  ·  web: http://127.0.0.1:{_puerto(env, puerto)}/")
    return 0


def _puerto(env: pathlib.Path, defecto: int) -> int:
    try:
        for linea in env.read_text().splitlines():
            if linea.startswith("BOVEDA_PUERTO="):
                return int(linea.partition("=")[2])
    except (OSError, ValueError):
        pass
    return defecto


def quitar() -> int:
    s = sistema()
    if s == "systemd":
        _correr(["systemctl", "--user", "disable", "--now", UNIDAD], False)
        unidad_systemd().unlink(missing_ok=True)
        _correr(["systemctl", "--user", "daemon-reload"], False)
    elif s == "launchd":
        _correr(["launchctl", "bootout", f"gui/{os.getuid()}/{ETIQUETA_MAC}"], False)
        plist_mac().unlink(missing_ok=True)
    print(f"Servicio quitado. La configuración ({fichero_env()}) y los datos (~/.local/share/boveda) se quedan.")
    return 0


def estado() -> int:
    s = sistema()
    if s == "systemd":
        return _correr(["systemctl", "--user", "status", "--no-pager", UNIDAD], False)
    if s == "launchd":
        return _correr(["launchctl", "print", f"gui/{os.getuid()}/{ETIQUETA_MAC}"], False)
    print("Sin systemd de usuario ni launchd: no hay servicio instalado.")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="boveda servicio", description="La bóveda personal como servicio de tu usuario.")
    sub = ap.add_subparsers(dest="orden", required=True)
    p = sub.add_parser("instalar", help="crea la configuración (si falta) y el servicio, y lo arranca")
    p.add_argument("--puerto", type=int, default=8470)
    p.add_argument("--url", default="", help="BOVEDA_URL (para las passkeys), p. ej. http://localhost:8470")
    p.add_argument("--comprobar", action="store_true", help="dice qué haría, sin cambiar nada")
    sub.add_parser("quitar", help="para y quita el servicio; deja configuración y datos")
    sub.add_parser("estado", help="el estado del servicio")
    a = ap.parse_args(argv)
    if a.orden == "instalar":
        if not 1024 <= a.puerto <= 65535:
            print("boveda servicio: el puerto va de 1024 a 65535", file=sys.stderr)
            return 2
        if a.url:
            from .passkeys import parte_rp
            if parte_rp(a.url.rstrip("/")) is None:
                print("boveda servicio: --url es https://nombre o http://localhost:puerto", file=sys.stderr)
                return 2
        return instalar(a.puerto, a.url.rstrip("/"), a.comprobar)
    return quitar() if a.orden == "quitar" else estado()
