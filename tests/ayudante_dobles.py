"""Montaje de las pruebas del ayudante (0.3.0, fase A1).

`systemctl` y `tailscale` son guiones en un PATH propio que registran cada llamada; su salida la deciden
ficheros de un directorio del doble (lo escribe la prueba). `git` es el REAL: las pruebas de confianza en el
clon de descargas necesitan lo que git de verdad hace con un clon hostil. Las rutas de root son de tmp_path.
Ningún test toca systemd, tailscale ni /etc de verdad.
"""
import json
import os
import pathlib
import subprocess

from boveda import ayudante as A

SYSTEMCTL = r'''#!/bin/sh
echo "systemctl $*" >> "{log}"
if [ "$1" = is-active ]; then cat "{dir}/unidad.estado" 2>/dev/null || echo inactive; exit 0; fi
exit "$(cat "{dir}/systemctl.rc" 2>/dev/null || echo 0)"
'''

TAILSCALE = r'''#!/bin/sh
echo "tailscale $*" >> "{log}"
case "$*" in
  "status --json") cat "{dir}/status.json" ;;
  "serve status --json") cat "{dir}/serve.json" ;;
  "funnel status --json") cat "{dir}/funnel.json" ;;
  serve\ --bg*) exit "$(cat "{dir}/serve.rc" 2>/dev/null || echo 0)" ;;
  *) echo "doble tailscale: orden no prevista: $*" >&2; exit 9 ;;
esac
'''

LOGINS = "dueno@ejemplo.invalido"
DNS = "boveda.tailnet-ejemplo.ts.net"
SERVE_OK = {"Web": {f"{DNS}:443": {"Handlers": {"/": {"Proxy": A.URL_WEB}}}}, "AllowFunnel": {f"{DNS}:443": False}}


class Reloj:
    def __init__(self, t: float = 1_000_000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t

    def avanzar(self, segundos: float) -> None:
        self.t += segundos


class Montaje:
    def __init__(self, raiz: pathlib.Path):
        self.raiz = raiz
        self.dir = raiz / "dobles"
        self.bin = raiz / "bin"
        self.log_dobles = self.dir / "llamadas.log"
        for d in (self.dir, self.bin, raiz / "etc/boveda", raiz / "opt/boveda/versiones", raiz / "var/lib/boveda",
                  raiz / "var/log"):
            d.mkdir(parents=True, exist_ok=True)
        self.rutas = A.Rutas(etc=raiz / "etc/boveda", opt=raiz / "opt/boveda", lib=raiz / "var/lib/boveda",
                             log=raiz / "var/log/boveda-ayudante.jsonl")
        for nombre, plantilla in (("systemctl", SYSTEMCTL), ("tailscale", TAILSCALE)):
            guion = self.bin / nombre
            guion.write_text(plantilla.format(log=self.log_dobles, dir=self.dir))
            guion.chmod(0o755)
        self.ruta_bin = f"{self.bin}{os.pathsep}{os.environ.get('PATH', '/usr/bin:/bin')}"
        self.escribir("status.json", {"BackendState": "Running", "Self": {"DNSName": DNS + "."}})
        self.escribir("serve.json", SERVE_OK)
        self.escribir("funnel.json", {})

    def escribir(self, nombre: str, datos) -> None:
        (self.dir / nombre).write_text(datos if isinstance(datos, str) else json.dumps(datos))

    def llamadas(self, herramienta: str) -> list[str]:
        if not self.log_dobles.exists():
            return []
        return [l[len(herramienta) + 1:] for l in self.log_dobles.read_text().splitlines()
                if l.startswith(herramienta + " ")]

    def ayudante(self, reloj=None, uids_extra=None, prueba=True) -> A.Ayudante:
        extra = (os.getuid(),) if uids_extra is None else uids_extra
        return A.Ayudante(self.rutas, prueba=prueba, uids_extra=extra, reloj=reloj or Reloj(),
                          ruta_bin=self.ruta_bin)

    def env_marca_y_codigo(self) -> dict:
        """Solo lo que la consola necesita para escribir en este montaje (modo prueba)."""
        return {"BOVEDA_AYUDANTE_ETC": str(self.rutas.etc), "BOVEDA_AYUDANTE_OPT": str(self.rutas.opt),
                "BOVEDA_AYUDANTE_LIB": str(self.rutas.lib), "BOVEDA_AYUDANTE_LOG": str(self.rutas.log),
                "BOVEDA_AYUDANTE_MARCA": str(self.rutas.marca)}

    def identidad(self) -> None:
        """Una identidad de juguete (solo importa que el fichero exista)."""
        self.rutas.lib.mkdir(parents=True, exist_ok=True)
        (self.rutas.lib / "humano.age").write_bytes(b"identidad de juguete\n")

    def env_web(self, lineas: str) -> None:
        (self.rutas.etc / "boveda.env").write_text(lineas)


def git(*args, cwd=None) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-c", "user.name=prueba", "-c", "user.email=prueba@ejemplo.invalido",
                           "-c", "init.defaultBranch=main", *args],
                          cwd=cwd, capture_output=True, text=True, check=True)


def repo_con_etiqueta(carpeta: pathlib.Path, etiqueta: str = "v0.3.0") -> pathlib.Path:
    """Un repo de trabajo con un commit y una etiqueta anotada (sin firmar: el verificador es el de instalar.sh)."""
    carpeta.mkdir(parents=True, exist_ok=True)
    (carpeta / "README.txt").write_text("versión de prueba\n")
    git("init", "-q", cwd=carpeta)
    git("add", "-A", cwd=carpeta)
    git("commit", "-q", "-m", "versión de prueba", cwd=carpeta)
    git("tag", "-a", etiqueta, "-m", etiqueta, cwd=carpeta)
    return carpeta


# ── firmas de juguete (fase 0.3.0 ronda 2): etiquetas firmadas de verdad con ssh-keygen ──────────────────────

def clave_de_prueba(carpeta: pathlib.Path, nombre: str) -> pathlib.Path:
    """Una clave ed25519 de juguete: `nombre` (privada) y `nombre.pub`."""
    k = carpeta / nombre
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", nombre, "-f", str(k)], check=True)
    return k


def firmantes_de(carpeta: pathlib.Path, *claves: pathlib.Path) -> pathlib.Path:
    """Un fichero allowed_signers (`carpeta/firmantes`) con las claves públicas dadas."""
    f = carpeta / "firmantes"
    f.write_text("".join(f'firmante-{i}@prueba namespaces="git" {k.with_suffix(".pub").read_text().strip()}\n'
                         for i, k in enumerate(claves)))
    return f


def etiqueta_firmada(repo: pathlib.Path, etiqueta: str, clave: pathlib.Path) -> None:
    """Etiqueta ANOTADA y firmada con `clave` (la misma forma que usa el repo real)."""
    git("-c", "gpg.format=ssh", "-c", f"user.signingkey={clave}.pub", "tag", "-s", etiqueta, "-m", etiqueta,
        cwd=repo)
