"""Los nodos de Proxmox conectados a la bóveda (0.5): a qué host entra y con qué huella de servidor.

Lo escribe la web (página «Nodos») y lo lee el motor para llegar a los CT por la orden forzada del nodo
(`boveda/conectores/elegir.py`). No importa nada del motor: la web lo usa en su propio proceso.

En el estado de la bóveda (`BOVEDA_ESTADO`, del usuario boveda):

  nodos-conectados.json        {"version": 1, "nodos": {"nodo5": {"host": "192.0.2.10", "puerto": 22}}}
  .ssh/known_hosts_nodos       la clave de servidor de cada nodo, la que confirmó la persona al conectar
  .ssh/id_ed25519_nodos        la clave de la bóveda (la crea el instalador; aquí solo se lee la pública)

La clave de servidor se trae con `ssh-keyscan` y la persona la confirma comparando la huella con la que
enseña el propio nodo: hasta entonces no se guarda nada. Nada de esto es secreto, pero un host o una
huella falsos llevarían los valores a otra máquina: por eso se valida todo y se escribe de una vez.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import pathlib
import re
import subprocess
import tempfile

FICHERO = "nodos-conectados.json"
OFRECIDOS = "nodos-ofrecidos"   # 0.4.9: lo deja el nodo al preparar (arranque-proxmox.sh, ct_oferta)
KNOWN_HOSTS = ".ssh/known_hosts_nodos"
INVENTARIO = "nodos-inventario.json"   # 0.5: los CT y VM de cada nodo, como los dio su orden forzada
CLAVE = ".ssh/id_ed25519_nodos"
NODO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.-]{0,62}\Z")          # el de boveda/motor/datos.py (NODO_OK)
HOST = re.compile(r"^(?:[0-9]{1,3}(?:\.[0-9]{1,3}){3}|[A-Za-z0-9][A-Za-z0-9.-]{0,252})\Z")
CT = re.compile(r"^[1-9][0-9]{2,8}\Z")
LINEA_CLAVE = re.compile(r"^(ssh-ed25519|ecdsa-sha2-nistp256|ssh-rsa) ([A-Za-z0-9+/]{20,1000}={0,3})\Z")
TIPOS = ("ed25519", "ecdsa", "rsa")
TOPE_KEYSCAN = 64 * 1024
# 0.7.0: el firmante de las versiones ya no va escrito aquí. Es el que fijó el instalador en /etc/boveda/allowed_signers
# (BOVEDA_FIRMANTES), de root y de solo lectura para la web, y lo que el bloque del nodo lleva ESCRITO: el nodo no lo
# lee del clon (si lo leyera, un bundle con su propio firmante se daría por bueno). Quien publica su propia versión
# firma con su clave. Cada línea, con esta forma cerrada: cabe entre comillas simples sin escaparla.
LINEA_FIRMANTE = re.compile(r'^[A-Za-z0-9._@-]{1,64} namespaces="git" (ssh-ed25519|ecdsa-sha2-nistp256|ssh-rsa) '
                            r'[A-Za-z0-9+/]{20,1000}={0,3}( [A-Za-z0-9 ._@-]{0,64})?\Z')
TOPE_FIRMANTES = 8


class ErrorNodos(Exception):
    pass


def validar_nodo(nombre: str) -> str:
    nombre = (nombre or "").strip()
    if not NODO.match(nombre):
        raise ErrorNodos("el nombre del nodo: letras, cifras, punto y guion (el que sale en Proxmox, p. ej. pve)")
    return nombre


def validar_host(host: str) -> str:
    host = (host or "").strip().lower()             # ssh compara los nombres sin mayúsculas
    if not HOST.match(host) or host.startswith("-") or ".." in host:
        raise ErrorNodos("la dirección del nodo: una IP (192.0.2.10) o un nombre, sin espacios")
    if host[0].isdigit() and host.replace(".", "").isdigit() and any(int(p) > 255 for p in host.split(".")):
        raise ErrorNodos("la dirección del nodo no es una IP válida")
    return host


def huella(blob_b64: str) -> str:
    """La huella SHA256 de una clave pública, como la enseña `ssh-keygen -lf`."""
    try:
        crudo = base64.b64decode(blob_b64, validate=True)
    except ValueError:
        raise ErrorNodos("la clave de servidor no es base64 válido") from None
    return "SHA256:" + base64.b64encode(hashlib.sha256(crudo).digest()).decode("ascii").rstrip("=")


def huella_coincide(pegado: str, huella_: str) -> bool:
    """Si lo que pegó la persona (la línea de `ssh-keygen -lf`, o solo la huella) lleva exactamente `huella_`."""
    return huella_ in re.findall(r"(?<![A-Za-z0-9+/:])SHA256:[A-Za-z0-9+/]{43}(?![A-Za-z0-9+/=])", pegado or "")


# ── lo guardado ─────────────────────────────────────────────────────────────────────────────────────

def cargar(estado: pathlib.Path) -> dict:
    """{nombre: {"host", "puerto"}} de los nodos conectados. Un fichero que no tiene la forma esperada no vale:
    falla cerrado (ErrorNodos) en vez de llevar valores a un host a medias."""
    ruta = pathlib.Path(estado) / FICHERO
    if not ruta.exists():
        return {}
    try:
        d = json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ErrorNodos(f"{FICHERO} no se puede leer") from None
    if not isinstance(d, dict) or d.get("version") != 1 or not isinstance(d.get("nodos"), dict):
        raise ErrorNodos(f"{FICHERO} no tiene la forma esperada")
    nodos = {}
    for nombre, n in d["nodos"].items():
        if not isinstance(n, dict) or set(n) != {"host", "puerto"}:
            raise ErrorNodos(f"{FICHERO}: el nodo {nombre!r} no tiene la forma esperada")
        puerto = n["puerto"]
        if isinstance(puerto, bool) or not isinstance(puerto, int) or not 1 <= puerto <= 65535:
            raise ErrorNodos(f"{FICHERO}: el puerto del nodo {nombre!r} no vale")
        nodos[validar_nodo(nombre)] = {"host": validar_host(n["host"]), "puerto": puerto}
    return nodos


def _escribir(ruta: pathlib.Path, texto: str) -> None:
    ruta.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=ruta.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(texto)
            f.flush()
            os.fchmod(f.fileno(), 0o600)
            os.fsync(f.fileno())
        os.replace(tmp, ruta)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# ── 0.5: el inventario de cada nodo (lo que contestó `inventario nodo`), para el árbol de la portada ──────────

def _guest_ok(g) -> bool:
    return (isinstance(g, dict) and re.fullmatch(r"[0-9]{1,9}", str(g.get("id", ""))) is not None
            and g.get("tipo") in ("ct", "vm") and isinstance(g.get("permitido"), bool))


def limpiar_inventario(guests) -> list:
    """Solo lo que tiene la forma de un guest: id, tipo, nombre, estado, permitido y, en una VM, agente."""
    salida = []
    for g in guests if isinstance(guests, list) else []:
        if not _guest_ok(g):
            continue
        nombre = str(g.get("nombre") or "")
        estado = str(g.get("estado") or "")
        salida.append({"id": str(g["id"]), "tipo": g["tipo"],
                       "nombre": nombre if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,62}", nombre) else "",
                       "estado": estado if re.fullmatch(r"[a-z]{1,20}", estado) else "desconocido",
                       "permitido": g["permitido"],
                       **({"agente": g.get("agente") if g.get("agente") in ("no", "activado", "responde") else "no"}
                          if g["tipo"] == "vm" else {})})
    return salida


def guardar_inventario(estado: pathlib.Path, nodo: str, guests, cuando: str) -> None:
    datos = cargar_inventario(estado)
    datos[validar_nodo(nodo)] = {"cuando": cuando, "guests": limpiar_inventario(guests)}
    _escribir(pathlib.Path(estado) / INVENTARIO, json.dumps({"version": 1, "nodos": datos}, indent=2,
                                                             sort_keys=True) + "\n")


def cargar_inventario(estado: pathlib.Path) -> dict:
    """{nodo: {"cuando", "guests"}}. Sin fichero o roto: vacío (el árbol sale sin los CT sin programas)."""
    try:
        d = json.loads((pathlib.Path(estado) / INVENTARIO).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    nodos = d.get("nodos") if isinstance(d, dict) else None
    if not isinstance(nodos, dict):
        return {}
    return {n: {"cuando": str(v.get("cuando") or ""), "guests": limpiar_inventario(v.get("guests"))}
            for n, v in nodos.items() if isinstance(v, dict) and isinstance(n, str) and NODO.match(n)}


def _known_hosts(estado: pathlib.Path) -> list:
    ruta = pathlib.Path(estado) / KNOWN_HOSTS
    return ruta.read_text(encoding="utf-8").splitlines() if ruta.exists() else []


def _clave_known_hosts(host: str, puerto: int) -> str:
    return host if puerto == 22 else f"[{host}]:{puerto}"


def guardar(estado: pathlib.Path, nombre: str, host: str, puerto: int, tipo: str, blob: str) -> None:
    """Conecta (o vuelve a conectar) un nodo: su host y la clave de servidor confirmada. Sustituye lo que hubiera
    de ese nodo y de ese host; los demás no se tocan."""
    nombre, host = validar_nodo(nombre), validar_host(host)
    if not LINEA_CLAVE.match(f"{tipo} {blob}"):
        raise ErrorNodos("la clave de servidor no tiene la forma esperada")
    huella(blob)                                       # base64 de verdad
    nodos = cargar(estado)
    anterior = nodos.get(nombre)
    nodos[nombre] = {"host": host, "puerto": int(puerto)}
    quitar_de = {_clave_known_hosts(host, puerto)}
    if anterior:
        quitar_de.add(_clave_known_hosts(anterior["host"], anterior["puerto"]))
    lineas = [x for x in _known_hosts(estado) if x.split(" ", 1)[0] not in quitar_de]
    lineas.append(f"{_clave_known_hosts(host, puerto)} {tipo} {blob}")
    _escribir(pathlib.Path(estado) / KNOWN_HOSTS, "\n".join(lineas) + "\n")
    _escribir(pathlib.Path(estado) / FICHERO,
              json.dumps({"version": 1, "nodos": nodos}, indent=2, sort_keys=True) + "\n")


def quitar(estado: pathlib.Path, nombre: str) -> None:
    nodos = cargar(estado)
    n = nodos.pop(validar_nodo(nombre), None)
    if n is None:
        return
    clave = _clave_known_hosts(n["host"], n["puerto"])
    lineas = [x for x in _known_hosts(estado) if x.split(" ", 1)[0] != clave]
    _escribir(pathlib.Path(estado) / KNOWN_HOSTS, "\n".join(lineas) + ("\n" if lineas else ""))
    _escribir(pathlib.Path(estado) / FICHERO,
              json.dumps({"version": 1, "nodos": nodos}, indent=2, sort_keys=True) + "\n")


def publica(estado: pathlib.Path) -> str | None:
    """La clave pública de la bóveda para los nodos (solo «tipo blob»), o None si no existe."""
    ruta = pathlib.Path(estado) / (CLAVE + ".pub")
    try:
        partes = ruta.read_text(encoding="ascii").split()
    except (OSError, UnicodeDecodeError):
        return None
    if len(partes) < 2 or not LINEA_CLAVE.match(f"{partes[0]} {partes[1]}"):
        return None
    return f"{partes[0]} {partes[1]}"


# ── los nodos que se ofrecen (0.4.9) ─────────────────────────────────────────────────────────────────

def ofrecidos(estado: pathlib.Path) -> dict:
    """{nombre: {"host", "puerto", "tipo", "blob", "huella"}} de los nodos que dejaron su oferta al prepararse. Una
    oferta que no tiene la forma esperada no sale (no se conecta nada a medias)."""
    d = pathlib.Path(estado) / OFRECIDOS
    salida = {}
    if not d.is_dir():
        return salida
    for f in sorted(d.glob("*.json")):
        try:
            o = json.loads(f.read_text(encoding="utf-8"))
            if not isinstance(o, dict) or o.get("version") != 1 or set(o) != {"version", "nodo", "host", "puerto",
                                                                                "tipo", "blob"}:
                continue
            nombre, host = validar_nodo(o["nodo"]), validar_host(o["host"])
            if f.name != f"{nombre}.json" or o["puerto"] != 22 or not LINEA_CLAVE.match(f"{o['tipo']} {o['blob']}"):
                continue
            salida[nombre] = {"host": host, "puerto": 22, "tipo": o["tipo"], "blob": o["blob"],
                              "huella": huella(o["blob"])}
        except (OSError, ValueError, ErrorNodos, TypeError):
            continue
    return salida


def aceptar_oferta(estado: pathlib.Path, nombre: str) -> dict:
    """Conecta el nodo `nombre` con lo que dejó en su oferta, y la borra. -> la oferta aceptada."""
    nombre = validar_nodo(nombre)
    o = ofrecidos(estado).get(nombre)
    if o is None:
        raise ErrorNodos(f"no hay ninguna oferta válida del nodo {nombre}: pega otra vez el bloque en su Shell")
    guardar(estado, nombre, o["host"], o["puerto"], o["tipo"], o["blob"])
    descartar_oferta(estado, nombre)
    return o


def descartar_oferta(estado: pathlib.Path, nombre: str) -> None:
    try:
        (pathlib.Path(estado) / OFRECIDOS / f"{validar_nodo(nombre)}.json").unlink()
    except FileNotFoundError:
        pass


# ── traer la clave de servidor de un nodo ───────────────────────────────────────────────────────────

def escanear(host: str, puerto: int = 22, keyscan: str = "ssh-keyscan") -> list:
    """Las claves de servidor que dice tener `host`: [(tipo, blob, huella)], ed25519 primero. No se guarda nada:
    la persona tiene que confirmar la huella con la que enseña el propio nodo."""
    host = validar_host(host)
    try:
        r = subprocess.run([keyscan, "-T", "8", "-p", str(int(puerto)), "-t", ",".join(TIPOS), "--", host],
                           capture_output=True, timeout=20, env={"PATH": "/usr/bin:/bin", "LANG": "C"})
    except (OSError, subprocess.TimeoutExpired):
        raise ErrorNodos(f"no he podido preguntar a {host} por su clave de servidor") from None
    if len(r.stdout) > TOPE_KEYSCAN:
        raise ErrorNodos("la respuesta del nodo es demasiado larga")
    claves = []
    for linea in r.stdout.decode("ascii", "replace").splitlines():
        partes = linea.split()
        # Con otro puerto, ssh-keyscan escribe «[host]:puerto» (0.7.1: los destinos pueden ir en otro puerto).
        if len(partes) != 3 or partes[0] not in (host, _clave_known_hosts(host, int(puerto))):
            continue
        tipo, blob = partes[1], partes[2]
        if not LINEA_CLAVE.match(f"{tipo} {blob}") or (tipo, blob) in [(t, b) for t, b, _ in claves]:
            continue
        try:
            claves.append((tipo, blob, huella(blob)))
        except ErrorNodos:
            continue
    if not claves:
        raise ErrorNodos(f"{host} no contesta por ssh (puerto {puerto}): ¿es la IP del nodo y está encendido?")
    orden = {"ssh-ed25519": 0, "ecdsa-sha2-nistp256": 1, "ssh-rsa": 2}
    return sorted(claves, key=lambda c: orden[c[0]])


def firmantes_de(ruta) -> list:
    """Las líneas del fichero de firmantes fijado (allowed_signers), validadas una a una. Sin fichero, vacío o con una
    línea que no tenga la forma de LINEA_FIRMANTE, no hay bloque: falla cerrado."""
    try:
        texto = pathlib.Path(ruta).read_text(encoding="ascii")
    except (OSError, UnicodeDecodeError):
        raise ErrorNodos(f"no puedo leer el firmante de las versiones ({ruta}): lo fija el instalador") from None
    lineas = [l.strip() for l in texto.splitlines() if l.strip() and not l.lstrip().startswith("#")]
    if not lineas or len(lineas) > TOPE_FIRMANTES or not all(LINEA_FIRMANTE.match(l) for l in lineas):
        raise ErrorNodos(f"el firmante de las versiones ({ruta}) no tiene la forma de allowed_signers que espero")
    return lineas


def orden_para_el_nodo(ct: str, firmantes) -> str:
    """El bloque que se pega en la Shell del nodo: copia el código del CT, comprueba la firma en el nodo (con el
    firmante de `firmantes`, escrito en el propio bloque) e instala la orden forzada. El de docs/instalar/proxmox.md."""
    if not CT.match(str(ct)):
        raise ErrorNodos("el número del CT de la bóveda: tres cifras o más (p. ej. 140)")
    lineas = " ".join(f"'{l}'" for l in firmantes_de(firmantes))
    return f"""CT={ct}
command -v git >/dev/null || apt-get install -y git
T=$(mktemp -d) && cd "$T" \\
  && printf '%s\\n' {lineas} > "$T/firmantes" \\
  && pct exec "$CT" -- git -c core.fsmonitor=false -c core.hooksPath=/dev/null -C /opt/boveda/actual/fuente bundle create /root/boveda.bundle --all \\
  && pct pull "$CT" /root/boveda.bundle "$T/boveda.bundle" && pct exec "$CT" -- rm -f /root/boveda.bundle \\
  && git -c init.defaultBranch=main -c advice.detachedHead=false clone -q "$T/boveda.bundle" b && cd b \\
  && V=$(git tag --list 'v*' --sort=-v:refname | head -1) \\
  && git -c gpg.ssh.allowedSignersFile="$T/firmantes" verify-tag "$V" \\
  && git -c advice.detachedHead=false checkout -q "$V" \\
  && bash empaquetado/arranque-proxmox.sh --solo-nodo --ct-existente "$CT" --bundle "$T/boveda.bundle" \\
       --etiqueta "$V" --firmante "$T/firmantes" --si
cd ~ && rm -rf "$T"
ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub"""
