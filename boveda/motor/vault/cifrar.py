"""La única manera de guardar un fichero del vault: cifrado, o nada.

POR QUÉ EXISTE (auditoría 2026-12, S3a-02): los cuatro escritores (vault-poner, la captura, `rotar` y `rotar_clave_bd`)
dejaban el vault ENTERO en claro sobre el fichero cifrado y después llamaban a `sops -e -i`. Un sops que no acababa a
tiempo o un proceso muerto entre medias lo dejaba así en el repo de datos, y «Publicar» lo subía. Aquí el claro va a
sops por stdin y el fichero solo cambia cuando el resultado ya está cifrado.
"""
from __future__ import annotations

import subprocess

from .. import enlaces

ESPERA = 60


def guardar(destino, claro: str, raiz) -> str:
    """Cifra `claro` y reemplaza `destino` con ello. -> '' si está hecho; si no, el motivo, y `destino` sigue como
    estaba. `--filename-override`: sin nombre de fichero, sops no sabría qué regla de `.sops.yaml` ni qué formato
    tocan. En bytes, para que nada traduzca los saltos de línea de un valor."""
    try:
        r = subprocess.run(["sops", "encrypt", "--filename-override", str(destino)], cwd=raiz,
                           input=claro.encode("utf-8"), capture_output=True, timeout=ESPERA)
    except subprocess.TimeoutExpired:
        return f"sops no terminó de cifrar en {ESPERA} s"
    except OSError as e:
        return f"no se pudo ejecutar sops ({e.strerror})"
    if r.returncode != 0:
        return r.stderr.decode(errors="replace").strip()[:200] or f"sops salió con {r.returncode}"
    if b"ENC[" not in r.stdout:
        return "sops dijo que sí, pero lo que devolvió no está cifrado"
    try:
        enlaces.escribir(destino, r.stdout, 0o600)
    except OSError as e:
        return f"no se pudo escribir {destino} ({e.strerror})"
    return ""
