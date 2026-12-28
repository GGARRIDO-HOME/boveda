"""El programa de alta de un destino (0.7.1, docs/DESTINOS.md): UN fichero de Python que se pega en el destino con
una línea, y que instala allí lo que la bóveda necesita para entrar.

Lleva dentro, como texto, la orden forzada (`conectores/orden_forzada.py`) y su instalador
(`conectores/instalar_nodo.py`), la clave pública de la bóveda para los destinos, la de firma de configuraciones y
los parámetros del alta (nombre, modo, IP de la bóveda y raíces). No lleva ningún secreto: la URL de un solo uso
que lo sirve puede verla cualquiera que llegue a la web.

La línea lleva la HUELLA del fichero: el destino la comprueba con `sha256sum -c` antes de ejecutarlo, así que un
intermediario no puede cambiar lo que se ejecuta (aunque el destino no se fíe del certificado de la web).

El programa es determinista: con los mismos parámetros y la misma versión de la bóveda sale el mismo fichero y la
misma huella. Así la URL de un solo uso no guarda el fichero: lo vuelve a generar y comprueba que la huella es la que
se enseñó. Si la bóveda se actualiza entre medias, la huella cambia y el alta falla cerrada (hay que preparar otra).
"""
from __future__ import annotations

import base64
import hashlib
import pathlib
import re
import shlex

from .conectores import orden_forzada as of

FUENTES = ("orden_forzada.py", "instalar_nodo.py")
MODOS = ("restringido", "libre")
CLAVE = re.compile(r"^(ssh-ed25519|ecdsa-sha2-nistp256|ssh-rsa) [A-Za-z0-9+/]{20,1000}={0,3}\Z")
IP = re.compile(r"^[0-9A-Fa-f:.]{2,45}\Z")

PLANTILLA = '''#!/usr/bin/env python3
"""Alta de esta máquina como destino «{nombre}» de una bóveda (modo {modo}).

Lo genera la página «Destinos» de la bóveda. Instala:
{que}
No lleva ningún secreto. Al terminar imprime la huella de la clave de servidor de esta máquina: compárala con la que
enseña la bóveda antes de confirmar.
"""
import base64
import hashlib
import os
import shutil
import sys
import tempfile

NOMBRE = {nombre!r}
MODO = {modo!r}
IP_BOVEDA = {ip!r}
RAICES = {raices!r}
SSH_USUARIOS = {ssh_usuarios!r}
KUBERNETES = {kubernetes!r}
KUBECONFIG = {kubeconfig!r}
CLAVE_BOVEDA = {clave!r}
FIRMANTE = {firmante!r}
FUENTES = {{
{fuentes}
}}


def huellas():
    """Las huellas SHA256 de las claves de servidor de esta máquina (las de `ssh-keygen -lf`)."""
    salida = []
    for tipo in ("ed25519", "ecdsa", "rsa"):
        ruta = "/etc/ssh/ssh_host_%s_key.pub" % tipo
        try:
            with open(ruta, encoding="ascii") as f:
                partes = f.read().split()
            crudo = base64.b64decode(partes[1], validate=True)
        except (OSError, IndexError, ValueError):
            continue
        h = base64.b64encode(hashlib.sha256(crudo).digest()).decode("ascii").rstrip("=")
        salida.append("SHA256:%s (%s)" % (h, tipo.upper()))
    return salida


def main():
    if sys.version_info < (3, 9):
        print("boveda-alta: hace falta python3 3.9 o más", file=sys.stderr)
        return 2
    if MODO == "restringido" and os.geteuid() != 0:
        print("boveda-alta: pégalo como root (sudo -i), o prepara el destino en modo libre", file=sys.stderr)
        return 2
    d = tempfile.mkdtemp(prefix="boveda-alta-")
    try:
        for nombre, b64 in FUENTES.items():
            with open(os.path.join(d, nombre), "wb") as f:
                f.write(base64.b64decode(b64))
        for nombre, linea in (("clave.pub", CLAVE_BOVEDA), ("firmante.pub", FIRMANTE)):
            with open(os.path.join(d, nombre), "w", encoding="ascii") as f:
                f.write(linea + "\\n")
        sys.path.insert(0, d)
        import instalar_nodo
        if MODO == "libre":
            args = ["--libre", "--clave-pub", os.path.join(d, "clave.pub"), "--ip-boveda", IP_BOVEDA]
        else:
            args = ["--maquina", NOMBRE, "--clave-pub", os.path.join(d, "clave.pub"),
                    "--firmante-pub", os.path.join(d, "firmante.pub"), "--ip-boveda", IP_BOVEDA,
                    "--raices", ",".join(RAICES)]
            if SSH_USUARIOS:
                args += ["--ssh-usuario", ",".join(SSH_USUARIOS)]
            if KUBERNETES:
                args += ["--kubernetes", KUBERNETES] + (["--kubeconfig", KUBECONFIG] if KUBECONFIG else [])
        rc = instalar_nodo.main(args)
    finally:
        shutil.rmtree(d, ignore_errors=True)
    if rc != 0:
        return rc
    print("boveda-alta: listo. La huella de esta máquina (compárala con la de la bóveda):")
    for h in huellas() or ["(no encuentro /etc/ssh/ssh_host_*_key.pub: ¿está instalado el servidor ssh?)"]:
        print("  " + h)
    return 0


if __name__ == "__main__":
    sys.exit(main())
'''


class ErrorAlta(Exception):
    pass


def _fuente(nombre: str) -> bytes:
    return (pathlib.Path(of.__file__).parent / nombre).read_bytes()


def programa(*, nombre: str, modo: str, ip: str, raices, clave_pub: str, firmante_pub: str,
             ssh_usuarios=(), kubernetes="", kubeconfig: str = "") -> bytes:
    """El fichero de alta. Valida todo lo que va dentro: el programa se ejecuta como root en el destino."""
    if not of.NODO.fullmatch(nombre or ""):
        raise ErrorAlta("el nombre del destino: minúsculas, cifras y guion, empezando por letra")
    if modo not in MODOS:
        raise ErrorAlta("el modo es restringido o libre")
    if not IP.match(ip or ""):
        raise ErrorAlta("la IP de la bóveda no es válida")
    raices = list(raices or [])
    if modo == "libre":
        kubernetes = kubeconfig = ""        # en libre no hay receptor, que es quien habla con el clúster
    espacios = "todos" if kubernetes == "todos" else ",".join(sorted(set(kubernetes or [])))
    if espacios and espacios != "todos" and not all(
            of.ESPACIO_KUBERNETES.fullmatch(e) and not of.espacio_vetado(e) for e in espacios.split(",")) \
            or kubeconfig and not of.ruta_ok(kubeconfig):
        raise ErrorAlta("Kubernetes: «todos» o una lista de espacios de nombres que no sean del sistema, y una ruta absoluta")
    if modo == "restringido" and (not (raices or espacios) or not all(of.raiz_valida_maquina(r) for r in raices)):
        raise ErrorAlta("las carpetas: rutas absolutas que no sean del sistema (p. ej. /srv, /opt/app)")
    ssh_usuarios = sorted(set(ssh_usuarios or []))
    if not all(of.USUARIO_SSH.fullmatch(u) for u in ssh_usuarios):
        raise ErrorAlta("los usuarios de authorized_keys: nombres de usuario del sistema")
    if modo == "libre":
        ssh_usuarios = []          # en libre la bóveda ya entra con una shell: no hay límites que ampliar
        firmante_pub = ""          # en libre no hay receptor ni configuración firmada: no lleva clave de firma
    elif not CLAVE.match(firmante_pub or ""):
        raise ErrorAlta("la clave de firma no tiene la forma esperada")
    if not CLAVE.match(clave_pub or ""):
        raise ErrorAlta("la clave de la bóveda no tiene la forma esperada")
    fuentes = "\n".join(f"    {n!r}: {base64.b64encode(_fuente(n)).decode('ascii')!r}," for n in FUENTES)
    que = ("  - la orden forzada de la bóveda en /usr/local/lib/boveda, con sus límites en /etc/boveda;\n"
           "  - la clave de la bóveda en /root/.ssh/authorized_keys, con command=, restrict y from=."
           + ("\n  - permiso para que la bóveda ponga y quite SUS claves (líneas boveda:*) en authorized_keys de: "
              + ", ".join(ssh_usuarios) + "." if ssh_usuarios else "")
           + (f"\n  - permiso para leer y escribir los Secret de Kubernetes de: {espacios}." if espacios else "")
           if modo == "restringido" else
           "  - solo la clave de la bóveda en ~/.ssh/authorized_keys de quien lo ejecuta, con restrict y from=\n"
           "    (modo libre: quien tenga esa clave tiene una shell de este usuario).")
    texto = PLANTILLA.format(nombre=nombre, modo=modo, ip=ip, raices=raices if modo == "restringido" else [],
                             ssh_usuarios=ssh_usuarios, kubernetes=espacios, kubeconfig=kubeconfig, clave=clave_pub, firmante=firmante_pub, fuentes=fuentes,
                             que=que)
    return texto.encode("utf-8")


def huella(contenido: bytes) -> str:
    return hashlib.sha256(contenido).hexdigest()


def linea(url_base: str, codigo: str, sha: str) -> str:
    """La línea que se pega en el destino: descarga a una carpeta temporal propia, comprueba la huella y ejecuta."""
    if not re.fullmatch(r"https?://[A-Za-z0-9.:\[\]-]{1,260}(/[A-Za-z0-9._~/-]{0,200})?", url_base or "") \
            or not re.fullmatch(r"[A-Za-z0-9_-]{20,64}", codigo or "") or not re.fullmatch(r"[0-9a-f]{64}", sha or ""):
        raise ErrorAlta("no puedo componer la línea del alta")
    url = shlex.quote(f"{url_base.rstrip('/')}/alta/{codigo}")
    return (f'T=$(mktemp -d) && curl -fsS {url} -o "$T/alta" && echo "{sha}  $T/alta" | sha256sum -c - '
            f'&& python3 -I "$T/alta"; rm -rf "$T"')


def linea_descargado(sha: str) -> str:
    """La línea para un destino que no llega a la web: el fichero se copió a mano a ./boveda-alta."""
    if not re.fullmatch(r"[0-9a-f]{64}", sha or ""):
        raise ErrorAlta("huella no válida")
    return f'echo "{sha}  boveda-alta" | sha256sum -c - && python3 -I boveda-alta'
