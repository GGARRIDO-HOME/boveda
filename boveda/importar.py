"""`boveda importar --desde <checkout> --destinatarios <age1…> [--destinatarios …] DESTINO`

Crea un repo de datos PROPIO de la bóveda en DESTINO con los datos de un checkout de las herramientas de antes
(o de cualquier repo con la disposición del motor), en UN solo commit inicial:

  1. La identidad VIEJA llega por SOPS_AGE_KEY o SOPS_AGE_KEY_FILE. Nunca por argv (se niega).
  2. Cada fichero cifrado se COPIA tal cual (cifrado) y se le aplica, con la identidad vieja,
     `sops rotate` (clave de datos nueva) y `sops updatekeys` (destinatarios nuevos). Así el
     orden es el único posible: después de updatekeys la vieja ya no puede rotar nada.
  3. El registro, las plantillas y huellas.json se copian en claro. Son datos sin valores; ningún
     VALOR en claro pasa por disco: los secretos nunca se descifran aquí.
  4. Se comprueba: los destinatarios son los nuevos, la vieja NO abre ningún fichero cifrado, y el
     registro vale con el esquema 1.
  5. Un commit. El diario apunta el HEAD como de la bóveda (boveda/propio.py).

Sin el historial de las herramientas de antes. Niega si DESTINO existe y no está vacío, o si la identidad vieja
figura entre los destinatarios nuevos. Si algo falla a mitad, borra lo que creó.
"""
from __future__ import annotations

import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

import pyrage
import yaml

from . import nuevo
from . import seguridad as S

CLAVE_FD = "BOVEDA_CLAVE_FD"
MODOS_REGULARES = ("100644", "100755")
MODO_ENLACE = "120000"


class ErrorImportar(Exception):
    pass


def _leer_fd(fd: int) -> bytes:
    trozos = []
    try:
        while True:
            b = os.read(fd, 65536)
            if not b:
                return b"".join(trozos)
            trozos.append(b)
    finally:
        os.close(fd)


def _texto_de_la_identidad() -> bytes:
    """La identidad vieja, y se QUITA del entorno del proceso. Viene, en orden: del descriptor que dejó la CLI al
    ceder (`ceder_identidad`), o de SOPS_AGE_KEY / SOPS_AGE_KEY_FILE (llamadas de librería, tests). Ojo: quitarla de
    `os.environ` no cambia el entorno INICIAL del proceso (/proc/<pid>/environ); por eso la CLI se cede antes."""
    fd = os.environ.pop(CLAVE_FD, None)
    if fd is not None:
        try:
            return _leer_fd(int(fd))
        except (OSError, ValueError):
            raise ErrorImportar("no puedo leer la identidad vieja del descriptor de la CLI") from None
    if os.environ.get("SOPS_AGE_KEY"):
        texto = os.environ.pop("SOPS_AGE_KEY").encode()
        os.environ.pop("SOPS_AGE_KEY_FILE", None)
        return texto
    if os.environ.get("SOPS_AGE_KEY_FILE"):
        ruta = os.environ.pop("SOPS_AGE_KEY_FILE")
        try:
            return pathlib.Path(ruta).read_bytes()
        except OSError:
            raise ErrorImportar("no puedo leer SOPS_AGE_KEY_FILE") from None
    raise ErrorImportar("falta la identidad vieja: pásala por SOPS_AGE_KEY o SOPS_AGE_KEY_FILE "
                        "(nunca por argumentos)")


def ceder_identidad(argv: list) -> None:
    """Punto de entrada de `boveda importar`, ANTES de tocar nada. Si la identidad está en el entorno, el proceso se
    REEMPLAZA (execve) por otro con el mismo PID y un entorno sin ella: la identidad viaja por un pipe heredado, que
    no aparece en ningún entorno. Así ningún hijo (git, un filtro del origen) puede leerla de /proc: el entorno
    inicial del proceso ya no la tiene. Si no hay identidad en el entorno, no hace nada."""
    if CLAVE_FD in os.environ:
        return
    if not (os.environ.get("SOPS_AGE_KEY") or os.environ.get("SOPS_AGE_KEY_FILE")):
        return
    texto = _texto_de_la_identidad()
    r, w = os.pipe()
    try:
        while texto:
            n = os.write(w, texto)
            texto = texto[n:]
    finally:
        os.close(w)
    os.set_inheritable(r, True)
    env = dict(os.environ)
    env[CLAVE_FD] = str(r)
    # -I -B: sin el directorio actual en sys.path (un boveda/ o un yaml.py de ahí no se cargaría) y sin .pyc.
    # El código que se ejecuta es el de ESTE paquete (su raíz, no la del cwd).
    raiz = str(pathlib.Path(__file__).resolve().parent.parent)
    codigo = ("import sys, runpy; sys.path.insert(0, %r); sys.argv = %r; "
              "runpy.run_module('boveda.cli', run_name='__main__', alter_sys=True)") % (raiz, ["boveda", *argv])
    os.execve(sys.executable, [sys.executable, "-I", "-B", "-c", codigo], env)


def _identidad_vieja() -> tuple:
    """-> (identidad vieja en bytes, claves públicas de la identidad vieja)."""
    texto = _texto_de_la_identidad()
    try:
        claves = S.extraer_claves(texto)
    except ValueError:
        raise ErrorImportar("la identidad vieja no es una identidad age") from None
    publicas = set()
    for linea in bytes(claves).decode().splitlines():
        if linea.strip():
            publicas.add(str(pyrage.x25519.Identity.from_str(linea.strip()).to_public()))
    S.borrar(claves)
    return texto, publicas


def _sops_vieja(destino, args: list, texto: bytes) -> subprocess.CompletedProcess:
    """sops con la identidad vieja. La clave va por un pipe que SOLO hereda sops (SOPS_AGE_KEY_FILE=/dev/fd/N):
    ni en el entorno de este proceso ni en el de sus hijos."""
    r, w = os.pipe()
    try:
        while texto:
            n = os.write(w, texto)
            texto = texto[n:]
        os.close(w)
        env = {k: os.environ[k] for k in nuevo.ENV_BASE if k in os.environ}
        env.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
        env["SOPS_AGE_KEY_FILE"] = f"/dev/fd/{r}"
        return nuevo._sops(destino, args, env=env, pass_fds=(r,))
    finally:
        os.close(r)
        try:
            os.close(w)
        except OSError:
            pass


def _versionados(src: pathlib.Path) -> dict:
    """{ruta: modo de git} de lo CONFIRMADO en HEAD del checkout de origen. Sin `.git` no hay de dónde saber qué
    está confirmado: se niega. Lee el árbol de HEAD (ls-tree), no el de trabajo."""
    if not (src / ".git").is_dir():
        raise ErrorImportar("el origen no es un repo git: sin HEAD no se sabe qué está confirmado; niego")
    r = nuevo.git_origen(src, "ls-tree", "-r", "-z", "HEAD")
    if r.returncode != 0:
        raise ErrorImportar("no puedo leer el HEAD del checkout de origen (¿sin commits?)")
    out = {}
    for entrada in r.stdout.decode("utf-8", "replace").split("\0"):
        if entrada:
            meta, _, ruta = entrada.partition("\t")
            out[ruta] = meta.split()[0]
    return out


def _leer_confirmado(src: pathlib.Path, rel: str, versionados: dict) -> bytes | None:
    """El contenido de `rel` TAL COMO ESTÁ EN HEAD, con `git cat-file blob`: no aplica filtros ni atributos y no
    toca el disco del origen (ni `skip-worktree`, ni `assume-unchanged`, ni un cambio sin confirmar lo cambian).
    None si no está confirmado. Niega si HEAD lo tiene como enlace o submódulo."""
    modo = versionados.get(rel)
    if modo is None:
        return None
    if modo == MODO_ENLACE:
        raise ErrorImportar(f"{rel} es un enlace simbólico confirmado en el origen: no se importa")
    if modo not in MODOS_REGULARES:
        raise ErrorImportar(f"{rel} es un submódulo o un modo raro en HEAD: no se importa")
    r = nuevo.git_origen(src, "cat-file", "blob", f"HEAD:{rel}")
    if r.returncode != 0:
        raise ErrorImportar(f"no puedo leer {rel} de HEAD")
    return r.stdout


def _disposicion(crudo_bytes):
    """La disposición (rutas) que dice el boveda.yaml de HEAD, leída de una copia temporal de ESE contenido."""
    from .motor.datos import Datos
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="boveda-disposicion-"))
    try:
        if crudo_bytes is not None:
            (tmp / "boveda.yaml").write_bytes(crudo_bytes)
        return Datos.desde(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _coincide_plantilla(patron: str, rel: str) -> bool:
    """`services/{servicio}/.env.template` contra una ruta de HEAD: el servicio es [a-z0-9][a-z0-9-]*."""
    partes = patron.split("{servicio}")
    return re.fullmatch("[a-z0-9][a-z0-9-]*".join(re.escape(x) for x in partes), rel) is not None


def _escribir(ruta: pathlib.Path, contenido: bytes) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_bytes(contenido)


def _mapa_con_esquema(texto: str) -> str:
    try:
        crudo = yaml.safe_load(texto) or {}
    except yaml.YAMLError:
        raise ErrorImportar("el registro de origen no es YAML válido") from None
    if not isinstance(crudo, dict):
        raise ErrorImportar("el registro de origen tiene que ser un diccionario")
    if "esquema" not in crudo:
        return "esquema: 1\n" + texto          # esquema 1 es el de siempre: se escribe para que sea explícito
    if crudo["esquema"] != 1:
        raise ErrorImportar(f"el registro de origen es del esquema {crudo['esquema']!r}: esta bóveda entiende el 1")
    return texto


def importar(desde, destino, destinatarios, *, diario, por: str = "importar", pimienta: bytes | None = None) -> dict:
    from .motor import registro as REG
    from .motor.datos import Datos, ErrorDatos

    src = pathlib.Path(desde).resolve()
    if not src.is_dir():
        raise ErrorImportar(f"{src} no es una carpeta")
    # La identidad PRIMERO: su descriptor se lee y se cierra antes de cualquier orden de git. Así no queda un pipe
    # legible por /proc/<pid>/fd mientras git trabaja sobre un origen que no controlamos.
    texto_vieja, publicas_viejas = _identidad_vieja()
    motivo_parcial = nuevo.origen_parcial(src)
    if motivo_parcial:
        raise ErrorImportar(f"{motivo_parcial}: sus objetos pueden venir de otro sitio; no se importa")
    versionados = _versionados(src)               # lo que HEAD confirma; todo lo demás sale de ahí
    crudo_bytes = _leer_confirmado(src, "boveda.yaml", versionados)
    try:
        d_src = _disposicion(crudo_bytes)
    except ErrorDatos as e:
        raise ErrorImportar(f"el origen no tiene una disposición válida: {e}") from None
    destinatarios = nuevo.destinatarios_validos(destinatarios)
    dest = pathlib.Path(destino).resolve()
    if dest == src or src in dest.parents:
        raise ErrorImportar("el destino no puede estar dentro del origen")
    if publicas_viejas & set(destinatarios):
        raise ErrorImportar("la identidad vieja está entre los destinatarios nuevos: no cambiaría nada")
    creado = nuevo.comprobar_destino(dest)
    rutas = d_src.disposicion
    bloque = {}
    crudo = (yaml.safe_load(crudo_bytes.decode("utf-8")) or {}) if crudo_bytes is not None else {}
    for clave in ("disposicion", "topologia"):
        if isinstance(crudo, dict) and clave in crudo:
            bloque[clave] = crudo[clave]
    avisos = []
    try:
        nuevo.preparar(dest, destinatarios, rutas=rutas, bloque=bloque)
        # Las dos secciones cifradas: la copia (de HEAD), rotada y con destinatarios nuevos.
        cifrados = []
        for nombre, tipo in nuevo.TIPO_CIFRADO.items():
            rel = rutas[nombre]
            contenido = _leer_confirmado(src, rel, versionados)
            if contenido is None:
                avisos.append(f"la sección {nombre} no existe en el origen: queda vacía")
                continue
            _escribir(dest / rel, contenido)
            cifrados.append((nombre, tipo, rel))
        nuevo.cifrar_vacios(dest, rutas)
        for nombre, tipo, rel in cifrados:
            r = _sops_vieja(dest, ["rotate", "--in-place", "--input-type", tipo, "--output-type", tipo, rel], texto_vieja)
            if r.returncode != 0:
                raise ErrorImportar(f"sops no pudo rotar {nombre} con la identidad vieja")
            r = _sops_vieja(dest, ["updatekeys", "--yes", rel], texto_vieja)
            if r.returncode != 0:
                raise ErrorImportar(f"sops no pudo cambiar los destinatarios de {nombre}")
        # El registro, las plantillas y huellas.json: en claro, sin valores, tal como están en HEAD.
        mapa_bytes = _leer_confirmado(src, rutas["mapa"], versionados)
        if mapa_bytes is None:
            raise ErrorImportar("el registro no está confirmado en el origen: niego")
        try:
            mapa_src = mapa_bytes.decode("utf-8")
        except UnicodeDecodeError:
            raise ErrorImportar("el registro de origen no es texto UTF-8") from None
        (dest / rutas["mapa"]).parent.mkdir(parents=True, exist_ok=True)
        (dest / rutas["mapa"]).write_text(_mapa_con_esquema(mapa_src), encoding="utf-8")
        huellas = _leer_confirmado(src, rutas["huellas"], versionados)
        if huellas is not None:
            _escribir(dest / rutas["huellas"], huellas)
            _huellas_validas(dest / rutas["huellas"])
        # Un directorio de servicio que es un enlace (services/app -> otro sitio) esconde sus plantillas: se niega.
        partes = rutas["plantillas"].split("/")
        for k in range(1, len(partes)):
            prefijo = "/".join(partes[:k])
            for rel, modo in versionados.items():
                if modo == MODO_ENLACE and _coincide_plantilla(prefijo, rel):
                    raise ErrorImportar(f"{rel} es un enlace simbólico confirmado en el origen: no se importa")
        n_plantillas = 0
        for rel in sorted(versionados):
            if _coincide_plantilla(rutas["plantillas"], rel):
                contenido = _leer_confirmado(src, rel, versionados)
                _escribir(dest / rel, contenido)
                n_plantillas += 1
        resultado = _verificar(dest, rutas, destinatarios, texto_vieja)
        mapa = yaml.safe_load((dest / rutas["mapa"]).read_text(encoding="utf-8")) or {}
        errores = REG.validar(mapa)
        if errores:
            raise ErrorImportar("el registro importado no vale: " + "; ".join(errores[:3]))
        Datos.desde(dest)
        if pimienta is not None and (dest / rutas["huellas"]).is_file():
            try:
                h = json.loads((dest / rutas["huellas"]).read_text(encoding="utf-8"))
            except ValueError:
                h = {}
            if h.get("pimienta") != S.hp("pimienta", pimienta)[:8]:
                avisos.append("huellas.json no corresponde a la pimienta que tienes: regenéralas antes de usarlo")
        head = nuevo.confirmar(dest, "bóveda: repo de datos importado de la v1 (esquema 1)",
                               diario=diario, por=por, creacion=True)
    except Exception:
        if creado:
            shutil.rmtree(dest, ignore_errors=True)
        raise
    n_secretos = sum(len(registro_secciones(mapa).get(s) or {}) for s in ("services", "infrastructure"))
    return {"destino": str(dest), "head": head, "secretos": n_secretos, "plantillas": n_plantillas,
            "secciones_cifradas": [c[0] for c in cifrados], "avisos": avisos, **resultado}


def registro_secciones(mapa: dict) -> dict:
    return {k: v for k, v in (mapa or {}).items() if isinstance(v, dict)}


# El fallo de sops cuando ninguna identidad del fichero es la que se le da (sops 3.x). Cualquier otro fallo
# (fichero roto, sops que no arranca) NO prueba que la vieja no abra: no se da por bueno.
# Las dos formas que da sops (3.x) cuando NINGUNA identidad que se le da es destinataria: depende de cómo llegue
# la identidad. Cualquier otro fallo (fichero roto, sops que no arranca) NO prueba que la vieja no abra.
NO_ABRE = re.compile(r"no identity matched|identity did not match any of the recipients")
MENSAJE_NO_ABRE = re.compile(r"(?:no identity matched|identity did not match any of the recipients)[^.\n]*")


def _huellas_validas(ruta: pathlib.Path) -> None:
    """huellas.json tiene que ser JSON con la forma que escribe boveda/motor/huellas.py. Si no, falla."""
    try:
        h = json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ErrorImportar("huellas.json no es JSON válido: niego la importación") from None
    if not (isinstance(h, dict) and h.get("version") == 1
            and isinstance(h.get("pimienta"), str) and re.fullmatch(r"[0-9a-f]{8}", h["pimienta"])
            and isinstance(h.get("agujas"), dict) and isinstance(h.get("secretos"), dict)):
        raise ErrorImportar("huellas.json no tiene la forma de las huellas de la bóveda: niego la importación")


def _verificar(dest: pathlib.Path, rutas: dict, destinatarios: list, texto_vieja: bytes) -> dict:
    """Lo que dice que la importación es buena: destinatarios nuevos y la identidad vieja fuera. Que la
    vieja no abra se da por bueno solo con el fallo de identidad de sops, no con cualquier error."""
    mensaje = ""
    for nombre in nuevo.TIPO_CIFRADO:
        ruta = dest / rutas[nombre]
        if not ruta.is_file():
            continue
        if nuevo.destinatarios_de(ruta) != set(destinatarios):
            raise ErrorImportar(f"los destinatarios de {nombre} no son los nuevos")
        r = _sops_vieja(dest, ["--decrypt", rutas[nombre]], texto_vieja)
        if r.returncode == 0:
            raise ErrorImportar(f"la identidad vieja todavía abre {nombre}")
        if not NO_ABRE.search(r.stderr or ""):
            raise ErrorImportar(f"sops falló con la identidad vieja en {nombre} por otra causa: no es la prueba "
                                "de que no abra, y no la doy por buena")
        if not mensaje:
            m = MENSAJE_NO_ABRE.search(r.stderr or "")
            mensaje = m.group(0) if m else ""
    return {"vieja_no_abre": True, "mensaje_vieja": mensaje[:200]}
