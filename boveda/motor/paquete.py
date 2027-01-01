"""Driver del motor del paquete `boveda`. Cumple `contrato.Motor`.

Sustituye al driver de las herramientas de antes (`ops/`): no conviven (decisión B del plan
de la bóveda completa). Reglas (decisión A):

  - SOLO PROCESOS HIJOS. Cada herramienta corre como `<python del motor> -I -B -m boveda.motor.X`.
    La web no importa ni una línea del motor (tests/test_motor_nucleo.py vigila el AST).
  - DOS MODOS (BOVEDA_MODO):
      produccion  el motor es una instalación VERIFICADA (BOVEDA_MOTOR: venv/, fuente/ y VERIFICADO,
                  lo instala empaquetado/instalar.sh). El ancla es el commit de VERIFICADO aceptado por
                  el dueño en la web. fuente/ es de solo lectura. Un motor no verificado no ejecuta
                  nada: MotorDesanclado (409 en la web).
      taller      el motor es el código de este checkout (sys.executable), SIN firma. La interfaz lo
                  dice. Los datos se vigilan igual.
  - LOS DATOS (BOVEDA_DATOS, el repo de datos) se vigilan: lo que decide a quién se cifra o qué se
    ejecuta al hacer commit (`.sops.yaml`, `ops/` —hooks incluidos—, `.githooks/`, el pre-commit).
    Un cambio ahí desancla hasta que el dueño lo acepta. El resto del repo son datos.
  - ANCLA: `BOVEDA_ESTADO/motor-anclado`, dos líneas: `motor=<commit>` y `datos=<commit>`. Un fichero
    de otra forma no vale (no hay ancla hasta que se acepte de nuevo).
  - REPO PROPIO (boveda/propio.py): si el repo lo creó la bóveda, un HEAD que ella no escribió (no está
    en el diario) desancla hasta que el dueño lo acepta en Salud. Un checkout que no es propio no se mira.
  - ENTORNO DEL HIJO EN LISTA BLANCA; la identidad solo en SOPS_AGE_KEY y solo cuando hace falta.
  - VALORES SOLO POR STDIN. La salida se limpia de ANSI y se tapa antes de devolverla.
  - Escrituras del repo bajo `escritor()`, con comparar-e-intercambiar.
  - El ensayo de un destino (`ensayar_destino`) es de solo lectura, y su respuesta se valida.
"""
import contextlib
import fcntl
import hashlib
import json
import os
import pathlib
import re
import stat
import subprocess
import sys
import tempfile
import threading
import time

import yaml

from .. import propio as PR
from .. import remoto as REM
from .. import seguridad as S
from ..config import Config, ErrorConfig
from . import enlaces as ENL
from . import interpretes as I
from .contrato import (CambiadoPorOtro, EstadoMotor, ErrorMotor, Motor, MotorDesanclado, Ocupado,
                       Resultado, leer_mapa, rutas_entornos as _rutas_entornos)

LISTA_BLANCA = ("PATH", "HOME", "LANG", "SSH_AUTH_SOCK", "BOVEDA_CERROJO", "BOVEDA_DIARIO", "BOVEDA_PIMIENTA",
                "HOMELAB_PIMIENTA")
MAPA = "ops/vault-mapa.yaml"
SERVICIOS = "vault/sops/services.sops.env"
INFRA = "vault/sops/infrastructure.sops.yaml"
HUELLAS = "vault/huellas.json"
# 0.8.4: ficheros enteros (los .env de una máquina de desarrollo), cada uno bajo su ruta, en un YAML de SOPS.
ENTORNOS = "vault/sops/entornos-locales.sops.yaml"
SHA = re.compile(r"^[0-9a-f]{40}$")
MAQUINA_ARG = re.compile(r"[a-z][a-z0-9.-]{0,62}")      # como seguridad.MAQUINA: nunca empieza por guion
# Lo que decide a quién se cifra o qué se ejecuta al hacer commit: si cambia, se desancla. El mapa es
# DATO aunque viva en ops/.
VIGILADO = ("ops/", ".sops.yaml", "boveda.yaml", ".githooks/", ".pre-commit-config.yaml",
            ":(glob)**/.gitattributes", ":(glob)**/.gitmodules", f":(exclude){MAPA}")
VERIFICADO = "VERIFICADO"
MARCA_VERSION_ELEGIDA = "version-elegida"   # 0.5.3: la versión que el dueño eligió en «Versiones» (su commit)
CADUCIDAD_VERSION_ELEGIDA = 24 * 3600       # una marca de más de un día no acepta nada
_CERROJO_ANCLA = threading.Lock()
ACCIONES = ("parchear", "anadir", "reemplazar", "crear", "fila")
UNIDADES = ("caracteres", "bytes")
CAMPOS_DESTINO_MAX = 256

# Módulos del paquete que hace de cada herramienta (antes, ops/<herramienta>.py).
M_HUELLAS = "boveda.motor.vault.huellas_cli"
M_COHERENCIA = "boveda.motor.verificacion.coherencia"
M_ESTADO = "boveda.motor.rotacion.boveda_cli"
M_VIVO = "boveda.motor.verificacion.vivo"
M_DESPLEGADOR = "boveda.motor.desplegador"
M_PONER = "boveda.motor.vault.poner"
M_ADOPCION = "boveda.motor.adopcion"
M_COPIAS = "boveda.motor.copias"
M_LOCALIZAR = "boveda.motor.localizar"
M_ENTREGA = "boveda.motor.entrega"
M_NODOS = "boveda.motor.nodos"
M_CLAVE_ENTRADA = "boveda.motor.clave_entrada"
M_AVISOS = "boveda.motor.avisos"          # 0.9.0: manda un aviso (la web no abre conexiones)
M_NOCTURNA = "boveda.motor.nocturna"      # 0.9.0 (A10): la comprobación nocturna, de solo lectura
M_ROOT = "boveda.motor.root"                # 0.9.3: el catálogo de root, firmado
M_QUIEN_ENTRA = "boveda.motor.quien_entra"  # 0.9.1: las claves SSH de cada máquina, de solo lectura
FIRMAR_SI_CAMBIA = "si-cambia"          # el mismo valor que conectores/elegir.MODO_SI_CAMBIA (lo comprueba un test)
M_ROTAR_BD = "boveda.motor.rotacion.rotar_clave_bd"
M_DERIVADA = "boveda.motor.rotacion.derivada_web"
M_BOVEDA_CLI = "boveda.motor.rotacion.boveda_cli"
LEEN_CT = (M_DESPLEGADOR, M_ENTREGA, M_ESTADO, M_ROTAR_BD)   # los ensayos que leen los ficheros de los CT
# Más que la suma de los pasos de una rotación y de su vuelta atrás, que ya llevan cada uno su tope: con 900 s, la web
# podía matarla con la contraseña cambiada y nada deshecho (auditoría 2026-12, S4b-05).
TIEMPO_ROTAR = 3600
ROL = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
OP_ID = re.compile(r"^[0-9a-f]{12}$")
COPIA = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
HUELLA_10 = re.compile(r"^[0-9a-f]{10}$")


def clave_vault(nombre: str, seccion: str) -> str:
    """Cómo se llama la clave dentro del fichero SOPS (la regla de vault-poner.py)."""
    return nombre.upper() if seccion == "services" else nombre.lower()


def _etiqueta(args: list) -> str:
    """Un nombre corto para los mensajes de tiempo agotado."""
    if "-m" in args and args.index("-m") + 1 < len(args):
        return args[args.index("-m") + 1].rsplit(".", 1)[-1]
    return pathlib.Path(str(args[0])).name


def _git_seguro(repo, *args, tiempo=30) -> subprocess.CompletedProcess:
    """git sobre un árbol que no es el de datos (el motor): sin fsmonitor, sin configuración de
    usuario ni del sistema, sin GIT_DIR heredado y sin escribir el índice (`GIT_OPTIONAL_LOCKS=0`),
    para que el árbol de solo lectura siga siendo de solo lectura al comprobarlo."""
    entorno = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": "/nonexistent", "LANG": "C.UTF-8",
               "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_OPTIONAL_LOCKS": "0"}
    # `safe.directory` solo para ESTE árbol. El motor lo extrae y lo verifica root (el instalador) y es de solo
    # lectura para la web, que corre como `boveda`: sin esta excepción, git lo rechaza por «dubious ownership».
    # Es seguro porque no hay nada que la web pueda cambiar en él (lo comprueba _verificar_motor).
    return subprocess.run(["git", "-C", str(repo), "-c", "core.fsmonitor=false",
                           "-c", f"safe.directory={pathlib.Path(repo).resolve()}", *args],
                          capture_output=True, text=True, timeout=tiempo, env=entorno)


def _uid_proceso() -> int:
    """El usuario con el que corre la web. Una función aparte para que las pruebas puedan simular el
    caso de producción: el motor es de root y la web corre como `boveda`."""
    return os.geteuid()


def _donde(ct) -> str:
    """Un CT (número) o una máquina con nombre, como lo acepta el motor."""
    s = str(ct)
    if not re.fullmatch(r"[0-9]{1,9}|[a-z][a-z0-9.-]{0,62}", s):
        raise ErrorMotor("destino no válido")
    return s


def _info_importar(texto: str, secretos) -> dict:
    """La respuesta de `boveda.motor.adopcion --importar`, validada."""
    try:
        crudo = json.loads((texto or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"ok": False, "motivo": "respuesta ilegible"}
    if not isinstance(crudo, dict) or crudo.get("ok") is not True:
        motivo = crudo.get("motivo") if isinstance(crudo, dict) else None
        return {"ok": False, "motivo": motivo[:300] if isinstance(motivo, str) else "el motor no pudo leerlo"}
    if secretos is None:
        vs = crudo.get("variables")
        if not isinstance(vs, list):
            return {"ok": False, "motivo": "respuesta ilegible"}
        variables = [{"nombre": v["nombre"], "gestionable": v.get("gestionable") is True,
                      "motivo": str(v.get("motivo") or "")[:80]} for v in vs[:300]
                     if isinstance(v, dict) and isinstance(v.get("nombre"), str) and S.VARIABLE_ENV.fullmatch(v["nombre"])]
        return {"ok": True, "variables": variables}
    plantilla, huellas = crudo.get("plantilla"), crudo.get("huellas")
    if not isinstance(plantilla, str) or not isinstance(huellas, dict) or set(huellas) != set(secretos) \
            or not all(isinstance(h, str) and re.fullmatch(r"[0-9a-f]{16}", h) for h in huellas.values()):
        return {"ok": False, "motivo": "respuesta ilegible"}
    raras = crudo.get("raras")
    if not isinstance(raras, list) or not all(isinstance(n, int) for n in raras):
        return {"ok": False, "motivo": "respuesta ilegible"}
    return {"ok": True, "plantilla": plantilla, "huellas": huellas, "raras": raras[:20]}


def _info_huella(texto: str) -> dict:
    """La respuesta de `boveda.motor.adopcion --huella`, validada: una huella de 16 hex o nada."""
    try:
        crudo = json.loads(texto)
    except ValueError:
        return {"ok": False, "huella": None, "longitud": None, "motivo": "respuesta ilegible"}
    if not isinstance(crudo, dict):
        return {"ok": False, "huella": None, "longitud": None, "motivo": "respuesta ilegible"}
    huella = crudo.get("huella")
    ok = crudo.get("ok") is True and isinstance(huella, str) and re.fullmatch(r"[0-9a-f]{16}", huella) is not None
    lon = crudo.get("longitud")
    return {"ok": ok, "huella": huella if ok else None,
            "longitud": lon if isinstance(lon, int) and not isinstance(lon, bool) and 0 <= lon <= 10**6 else None,
            "motivo": "" if ok else str(crudo.get("motivo") or "no se pudo calcular")[:300]}


ESTADOS_COMPARAR = ("igual", "distinta", "sin_aplicar", "fallo", "sin_huella")


def _info_comparar(texto: str) -> dict:
    """0.9.8: la respuesta de `boveda.motor.adopcion --comparar`, validada. Lo que no encaja se descarta."""
    try:
        crudo = json.loads(texto)
    except ValueError:
        return {"ok": False, "motivo": "respuesta ilegible", "secretos": []}
    if not isinstance(crudo, dict) or not isinstance(crudo.get("secretos"), list):
        return {"ok": False, "motivo": "respuesta ilegible", "secretos": []}
    secretos = []
    for s in crudo["secretos"][:500]:
        if not isinstance(s, dict) or s.get("estado") not in ESTADOS_COMPARAR:
            continue
        nombre = s.get("nombre")
        if not isinstance(nombre, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", nombre):
            continue
        huella = s.get("huella_nueva") if isinstance(s.get("huella_nueva"), str) else ""
        if huella and not re.fullmatch(r"[0-9a-f]{16}", huella):
            huella = ""
        secretos.append({"nombre": nombre,
                         "seccion": s.get("seccion") if s.get("seccion") in ("services", "infrastructure") else "services",
                         "tipo": str(s.get("tipo") or "")[:32], "ruta": str(s.get("ruta") or "")[:256],
                         "var": str(s.get("var") or "")[:64], "estado": s["estado"],
                         "motivo": str(s.get("motivo") or "")[:300], "huella_nueva": huella})
    return {"ok": crudo.get("ok") is True, "motivo": str(crudo.get("motivo") or "")[:300], "secretos": secretos}


def _info_destino(texto: str) -> dict:
    """La respuesta de `boveda.motor.localizar`, validada. Lo que no encaja se descarta: la salida
    la escribe el motor, pero el texto puede traer lo que quedó tras el tapado."""
    try:
        crudo = json.loads(texto)
    except ValueError:
        return {"ok": False, "accion": None, "motivo": "respuesta ilegible del ensayo", "texto": ""}
    if not isinstance(crudo, dict):
        return {"ok": False, "accion": None, "motivo": "respuesta ilegible del ensayo", "texto": ""}

    def entero(v):
        return v if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 10**9 else None

    def cadena(v, n):
        return v[:n] if isinstance(v, str) else ""

    return {
        "ok": crudo.get("ok") is True,
        "accion": crudo.get("accion") if crudo.get("accion") in ACCIONES else None,
        "formato": cadena(crudo.get("formato"), 32),
        "clave": cadena(crudo.get("clave"), 64) or None,
        "linea": entero(crudo.get("linea")),
        "longitud": entero(crudo.get("longitud")),
        "unidad": crudo.get("unidad") if crudo.get("unidad") in UNIDADES else None,
        "filas": entero(crudo.get("filas")),
        "modo_actual": cadena(crudo.get("modo_actual"), 4) or None,
        "texto": cadena(crudo.get("texto"), 400),
        "motivo": cadena(crudo.get("motivo"), 300),
    }


def _json_de(texto: str) -> dict:
    """La línea `JSON {...}` que imprime `derivada_web` (la última). Otra cosa, no vale."""
    lineas = re.findall(r"^JSON (\{.*\})\s*$", texto, re.M)
    if not lineas:
        return {"ok": False, "motivo": "respuesta ilegible del motor"}
    try:
        crudo = json.loads(lineas[-1])
    except ValueError:
        return {"ok": False, "motivo": "respuesta ilegible del motor"}
    return crudo if isinstance(crudo, dict) else {"ok": False, "motivo": "respuesta ilegible del motor"}


def _info_derivada(texto: str) -> dict:
    """La respuesta validada de `derivada_web ensayo`: solo los campos que la web enseña."""
    crudo = _json_de(texto)
    cts = [c for c in crudo.get("cts", []) if isinstance(c, str) and re.fullmatch(r"[0-9]{1,6}", c)] \
        if isinstance(crudo.get("cts"), list) else []
    dest = crudo.get("destinos")
    return {"ok": crudo.get("ok") is True,
            "herramienta": crudo.get("herramienta") if crudo.get("herramienta") in ("apr1", "bcrypt") else None,
            "usuario": crudo.get("usuario") if isinstance(crudo.get("usuario"), str) else None,
            "cts": cts, "destinos": dest if isinstance(dest, int) and not isinstance(dest, bool) else 0,
            "motivo": str(crudo.get("motivo") or "")[:300]}


def _info_entrega(texto: str) -> dict:
    """La respuesta de `derivada_web entregar`. La ruta se valida: tiene que ser una entrega de la bóveda."""
    crudo = _json_de(texto)
    ruta = crudo.get("ruta") if isinstance(crudo.get("ruta"), str) else None
    if crudo.get("ok") is True and not (ruta and re.search(r"/boveda-[0-9a-f]{12}$", ruta)):
        return {"ok": False, "ruta": None, "motivo": "el motor no devolvió una entrega válida"}
    return {"ok": crudo.get("ok") is True, "ruta": ruta if crudo.get("ok") is True else None,
            "motivo": str(crudo.get("motivo") or "")[:300]}


class MotorPaquete(Motor):
    def __init__(self, config: Config):
        if not config.datos:
            raise ErrorConfig("Falta BOVEDA_DATOS (la raíz del repo de datos de la bóveda).")
        raiz = pathlib.Path(config.datos).resolve()
        if not (raiz / MAPA).exists():
            raise ErrorConfig(f"{raiz} no parece un repo de datos de la bóveda (falta {MAPA})")
        self.modo = config.modo
        if self.modo != "produccion":
            # taller (este checkout) y personal (el paquete instalado): el motor es el intérprete de la web.
            if config.motor:
                raise ErrorConfig(f"En modo {self.modo} el motor es el código de la web: quita BOVEDA_MOTOR.")
            self.motor_dir = None
            self.python = sys.executable
        else:
            if not config.motor:
                raise ErrorConfig("Falta BOVEDA_MOTOR: la carpeta de la instalación verificada del motor "
                                  "(la instala empaquetado/instalar.sh).")
            self.motor_dir = pathlib.Path(config.motor).resolve()
            self.python = str(self.motor_dir / "venv" / "bin" / "python")
        self.raiz = raiz
        self.cfg = config
        self._hilo = threading.Lock()          # un escritor también entre hilos de la web
        self._fd_cerrojo = None

    # ── utilidades ───────────────────────────────────────────────────────────
    def _git_cfg(self, hooks: bool = False) -> list:
        """Git desarmado: lo que git EJECUTA por configuración no puede salir de `.git/` (ni versionado
        ni anclado). Sin hooks en todo lo que solo lee: `git status` ya ejecuta `post-index-change`, y es lo que
        se usa para decidir si lo recién traído es de fiar (auditoría 2026-12). Con `hooks`, solo en el commit
        propio, que pasa antes por el ancla: los de `ops/hooks/` del repo de datos, que son código vigilado (el
        pre-commit: cifrado, huellas al día, colados); los de `.git/hooks`, nunca."""
        ganchos = self.raiz / "ops" / "hooks" if hooks else os.devnull
        return ["-c", "core.fsmonitor=false", "-c", f"core.hooksPath={ganchos}",
                "-c", "commit.gpgsign=false", "-c", "core.sshCommand=ssh", "-c", "credential.helper="]

    def _git(self, *args, tiempo=30) -> subprocess.CompletedProcess:
        """En bytes y decodificado aquí: con `text=True`, un byte que no es UTF-8 en un fichero traído lanzaba y dejaba la
        revisión en blanco, y un «\\r» suelto se convertía en salto de línea (auditoría 2026-12)."""
        r = subprocess.run(["git", "-C", str(self.raiz), *self._git_cfg(), *args], capture_output=True,
                           timeout=tiempo, env=self._entorno())
        return subprocess.CompletedProcess(r.args, r.returncode, r.stdout.decode("utf-8", "replace"),
                                           r.stderr.decode("utf-8", "replace"))

    def _entorno(self, clave: str | None = None, firmar_nodos: bool | str = False) -> dict:
        env = {k: os.environ[k] for k in LISTA_BLANCA if k in os.environ}
        env["BOVEDA_DATOS"] = str(self.raiz)
        env["BOVEDA_CERROJO"] = str(self.cfg.cerrojo)
        env["BOVEDA_DIARIO"] = str(self.cfg.diario)
        env["BOVEDA_AUDITORIA"] = str(self.cfg.auditoria)   # marcar-bd sin huella anota aquí el motivo
        if self.cfg.pimienta:
            env["BOVEDA_PIMIENTA"] = str(self.cfg.pimienta)
            env.pop("HOMELAB_PIMIENTA", None)             # la de la configuración manda sobre el nombre viejo
        env.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
        env.setdefault("LANG", "C.UTF-8")
        env["SOPS_AGE_KEY_FILE"] = "/nonexistent"
        env["NO_COLOR"] = "1"
        # `-I` ignora las variables PYTHON*: por eso el hijo lleva también `-B`.
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        # Refuerzo del -I de cada lanzamiento: un `python -m` que se olvide no mira en el directorio actual, que es
        # el repo de datos (auditoría 2026-12).
        env["PYTHONSAFEPATH"] = "1"
        env["PYTHONPYCACHEPREFIX"] = str(self.cfg.estado / "pycache")
        # 0.5: los nodos conectados desde la web (página «Nodos»). Con ellos, el motor llega a los CT por la orden
        # forzada de cada nodo y les manda la configuración firmada (boveda/conectores/elegir.py).
        env["BOVEDA_NODOS_CONECTADOS"] = str(self.cfg.estado / "nodos-conectados.json")
        # 0.8.6: los hooks de ops/hooks y los guiones de ops/ del repo de datos llaman al motor por
        # ops/lib/envoltorio.py, que busca un motor instalado aparte en $HOME (el de antes de la bóveda). El motor es
        # este: se lo damos. Sin esto, «Publicar» se paraba en el pre-commit («el motor no está instalado»).
        env["BOVEDA_PYTHON"] = self.python
        if clave:
            env["SOPS_AGE_KEY"] = clave
        if clave and firmar_nodos:
            # «1»: lo que aplica cambios firma y manda la configuración. «si-cambia» (0.4.12): un ensayo solo la manda
            # si el registro ya no es lo que tiene el nodo (si no, el nodo no deja leer la ruta de un programa nuevo).
            env["BOVEDA_FIRMAR_NODOS"] = "1" if firmar_nodos is True else FIRMAR_SI_CAMBIA
        return env

    def _correr(self, args: list, clave: str | None = None, entrada: bytes | None = None,
                tapar=(), tiempo: int = 300, motor: bool = True) -> Resultado:
        if motor:
            e = self.estado_motor()
            if not e.anclado:
                raise MotorDesanclado(e.motivo or "motor desanclado")
        try:
            # Firmar la configuración de un nodo solo al APLICAR (o al pedirlo en «Nodos»), nunca en un ensayo.
            firmar = "--aplicar" in args or (len(args) >= 2 and args[-2] == "configurar" and M_NODOS in args)
            if not firmar and any(m in args for m in LEEN_CT):
                firmar = FIRMAR_SI_CAMBIA          # un ensayo: solo si el nodo tiene una configuración vieja
            r = subprocess.run(args, cwd=self.raiz, env=self._entorno(clave, firmar), input=entrada,
                               capture_output=True, timeout=tiempo)
            texto = (r.stdout + (b"\n" + r.stderr if r.stderr else b"")).decode(errors="replace")
            rc = r.returncode
        except subprocess.TimeoutExpired:
            texto, rc = f"{_etiqueta(args)}: tiempo agotado", 124
        except OSError as e:
            texto, rc = f"no se pudo ejecutar {_etiqueta(args)}: {e.strerror}", 127
        valores = [v for v in (entrada, clave, *tapar) if v]
        if entrada:
            valores.append(bytes(entrada).rstrip(b"\n"))
        return Resultado(rc, S.tapar(S.sin_ansi(texto), valores).strip("\n"))

    def _mod(self, modulo: str, *args) -> list:
        """El hijo: el intérprete del motor, aislado (-I), sin .pyc (-B) y como módulo del paquete."""
        return [self.python, "-I", "-B", "-m", modulo, *args]

    # ── motor: verificación y ancla ──────────────────────────────────────────
    def _ancla(self) -> dict:
        """{'motor': sha|'', 'datos': sha|''}. Otro formato no vale: no hay ancla."""
        try:
            texto = self.cfg.ancla.read_text()
        except OSError:
            return {}
        salida = {}
        for linea in texto.splitlines():
            clave, sep, valor = linea.partition("=")
            if sep and clave in ("motor", "datos") and (valor == "" or SHA.match(valor)):
                salida[clave] = valor
        return salida

    def _escribir_ancla(self, motor: str, datos: str) -> None:
        # 0.5.3: un temporal propio por escritura (dos peticiones a la vez ya no se pisan el `.tmp`) y un cerrojo.
        self.cfg.ancla.parent.mkdir(parents=True, exist_ok=True)
        with _CERROJO_ANCLA:
            fd, tmp = tempfile.mkstemp(dir=self.cfg.ancla.parent, prefix=".motor-anclado-")
            try:
                with os.fdopen(fd, "w") as f:
                    f.write(f"motor={motor}\ndatos={datos}\n")
                os.replace(tmp, self.cfg.ancla)
            except BaseException:
                with contextlib.suppress(OSError):
                    os.unlink(tmp)
                raise

    def _verificado(self) -> dict | None:
        try:
            texto = (self.motor_dir / VERIFICADO).read_text()
        except OSError:
            return None
        datos = {}
        for linea in texto.splitlines():
            clave, sep, valor = linea.partition("=")
            if sep and clave in ("etiqueta", "commit"):
                datos[clave] = valor
        return datos if SHA.match(datos.get("commit", "")) else None

    @staticmethod
    def _escribible(ruta: str, uid: int) -> str:
        """'' si `ruta` no la puede escribir el proceso ni es suya; si no, el motivo. Un fichero o carpeta
        del proceso, aunque esté en 0555, se puede volver a abrir con chmod: por eso también cuenta el
        dueño. Un enlace no se mira (no es lo que se ejecuta)."""
        st = os.lstat(ruta)
        if stat.S_ISLNK(st.st_mode):
            return ""
        if st.st_uid == uid:
            return f"{ruta} es del usuario de la web (podría cambiar sus permisos)"
        if os.access(ruta, os.W_OK):
            return f"{ruta} se puede escribir"
        return ""

    @classmethod
    def _solo_lectura(cls, raiz: pathlib.Path, uid: int) -> str:
        """'' si todo bajo `raiz` (`.git` incluido) es de otro usuario y no se puede escribir."""
        motivo = cls._escribible(str(raiz), uid)
        if motivo:
            return motivo
        for dirpath, dirnames, filenames in os.walk(raiz):
            for nombre in [*dirnames, *filenames]:
                motivo = cls._escribible(os.path.join(dirpath, nombre), uid)
                if motivo:
                    return motivo
        return ""

    def _verificar_motor(self) -> tuple:
        """-> (commit verificado, motivo de la falta; '' si el código está en orden). No mira el ancla.
        Lo que la web ejecuta, y lo que decide qué se ejecuta, tiene que ser de otro usuario y de solo
        lectura para ella: la carpeta del motor (para que nadie cambie `venv/` ni `fuente/` por otros),
        VERIFICADO, `venv/` (incluidos sus .pth y sitecustomize) y `fuente/` con su `.git`. Y el árbol de
        `fuente/` tiene que estar limpio respecto a su commit, no solo tener el commit que dice VERIFICADO."""
        if self.modo != "produccion":
            return "", ""
        v = self._verificado()
        if v is None:
            return "", "el motor no está verificado (falta VERIFICADO): lo instala empaquetado/instalar.sh"
        commit = v["commit"]
        if not os.access(self.python, os.X_OK):
            return commit, f"falta el intérprete del motor ({self.python})"
        uid = _uid_proceso()
        motivo = (self._escribible(str(self.motor_dir), uid)
                  or self._escribible(str(self.motor_dir / VERIFICADO), uid)
                  or self._solo_lectura(self.motor_dir / "venv", uid))
        if motivo:
            return commit, f"el motor no es de solo lectura para la web: {motivo}"
        fuente = self.motor_dir / "fuente"
        head = _git_seguro(fuente, "rev-parse", "HEAD").stdout.strip()
        if head != commit:
            return commit, f"el árbol del motor está en {head[:12] or '?'} y VERIFICADO dice {commit[:12]}"
        motivo = self._solo_lectura(fuente, uid)
        if motivo:
            return commit, f"el árbol del motor es escribible: {motivo}"
        sucio = _git_seguro(fuente, "status", "--porcelain", "--ignored=matching",
                            "--untracked-files=all")
        if sucio.returncode != 0 or sucio.stdout.strip():
            primera = (sucio.stdout.strip().splitlines() or [sucio.stderr.strip() or "?"])[0]
            return commit, f"el árbol del motor no está limpio respecto a {commit[:12]}: {primera}"
        return commit, ""

    def _aceptar_version_elegida(self, ancla: dict, head_motor: str, motivo_verificacion: str) -> dict:
        """0.5.3: la versión que el dueño eligió en «Versiones» (etiqueta firmada, escrita para confirmar) queda
        aceptada sin pedir la frase otra vez. Versiones deja `version-elegida` con el commit de esa etiqueta; si el
        código instalado es exactamente ese commit y está verificado, se ancla solo la versión (los datos siguen con
        su ancla: un cambio en ellos se revisa aparte). Cualquier otro caso no hace nada."""
        marca = self.cfg.ancla.with_name(MARCA_VERSION_ELEGIDA)
        try:
            texto = marca.read_text()
            vieja = time.time() - marca.stat().st_mtime > CADUCIDAD_VERSION_ELEGIDA
        except OSError:
            return ancla
        if vieja:                                   # una marca colgada (la instalación nunca llegó) no vale
            with contextlib.suppress(OSError):
                marca.unlink()
            return ancla
        commit, etiqueta = "", ""
        for linea in texto.splitlines():
            clave, sep, valor = linea.partition("=")
            if sep and clave == "commit" and SHA.match(valor):
                commit = valor
            elif sep and clave == "etiqueta":
                etiqueta = valor
        verificado = self._verificado() or {}
        misma_etiqueta = bool(etiqueta) and etiqueta == verificado.get("etiqueta")
        if (self.modo == "produccion" and not motivo_verificacion and commit and commit == head_motor
                and misma_etiqueta and ancla.get("motor") and ancla["motor"] != head_motor):
            self._escribir_ancla(head_motor, ancla.get("datos", ""))
            ancla = self._ancla()
        if not commit or commit == head_motor or ancla.get("motor") == commit:
            with contextlib.suppress(OSError):
                marca.unlink()
        return ancla

    def estado_motor(self) -> EstadoMotor:
        ancla = self._ancla()
        head_motor, motivo_motor = self._verificar_motor()
        ancla = self._aceptar_version_elegida(ancla, head_motor, motivo_motor)
        if self.modo == "produccion" and not motivo_motor:
            if not ancla.get("motor"):
                motivo_motor = "todavía no se ha aceptado ninguna versión: revísala y acéptala al desbloquear"
            elif ancla["motor"] != head_motor:
                motivo_motor = "la versión instalada cambió desde la que aceptaste (se actualizó fuera de «Versiones»): revísala al desbloquear"
        head_datos, sucio, datos_ok, motivo_datos, diff = self._estado_datos(ancla.get("datos", ""))
        motivo = motivo_motor or motivo_datos
        anclado = not motivo
        return EstadoMotor(anclado, head_motor, ancla.get("motor", ""), sucio, diff, motivo, modo=self.modo,
                           datos_head=head_datos, datos_ancla=ancla.get("datos", ""))

    def _estado_datos(self, ancla: str) -> tuple:
        """-> (HEAD de datos, ficheros vigilados sucios, ¿anclado?, motivo, diff)."""
        head = self._git("rev-parse", "HEAD").stdout.strip()
        if not SHA.match(head):
            return "", [], False, "no se pudo leer HEAD de los datos", ""
        st = self._git("status", "--porcelain", "--ignored=matching", "--untracked-files=all", "--",
                       *VIGILADO).stdout
        sucio = [l[3:] for l in st.splitlines() if l[3:].strip() and "__pycache__/" not in l[3:]]
        # Un fichero marcado assume-unchanged (minúscula) o skip-worktree (S) esconde sus cambios: cuenta.
        for l in self._git("ls-files", "-v", "--", *VIGILADO).stdout.splitlines():
            if l[:1] == "S" or l[:1].islower():
                sucio.append(l[2:] + " (marcado para que git no lo mire)")
        # Sin excepciones: un HEAD que no sea el último registrado (ni su descendiente registrado) no vale, aunque
        # coincida con el ancla. Un reset al ancla tras commits de la bóveda no se acepta en silencio.
        if PR.es_propio(self.cfg.diario, self.raiz) and not PR.head_aceptable(self.cfg.diario, self.raiz, head):
            return head, sucio, False, "el HEAD de los datos no lo escribió la bóveda: revísalo y acéptalo en el Resumen, «Revisar y aceptar»", \
                self._historia_ajena(ancla, head)
        if self._traido_sin_aceptar():
            return head, sucio, False, "lo último que trajiste del remoto cambia plantillas, el mapa o el vault: " \
                "revísalo y acéptalo en el Resumen, «Revisar y aceptar»", self._historia_ajena(self._traido_sin_aceptar(), head)
        if not ancla:
            return head, sucio, False, "no hay ancla de los datos: acéptalos en Salud", ""
        if self._git("cat-file", "-e", f"{ancla}^{{commit}}").returncode != 0:
            return head, sucio, False, "el ancla de los datos no es un commit de este repo", ""
        d = self._git("diff", "--stat", f"{ancla}..HEAD", "--", *VIGILADO)
        diff = S.sin_ansi(d.stdout)
        if d.returncode != 0 or diff.strip():
            return head, sucio, False, "cambió .sops.yaml, ops/ o los hooks desde el ancla de los datos", \
                diff + ("\n" if diff else "") + ("Sin commit:\n" + "\n".join(f"  {f}" for f in sucio) if sucio else "")
        if sucio:
            return head, sucio, False, "ops/ de los datos tiene cambios sin commit", \
                "Sin commit:\n" + "\n".join(f"  {f}" for f in sucio)
        return head, [], True, "", ""

    # En un repo que no lleva el diario de la bóveda, un HEAD ajeno no se distingue de uno propio. Lo que sí se sabe es
    # qué llegó al pulsar «Traer»: si toca lo que la bóveda gestiona, queda apuntado hasta que el dueño lo acepte.
    def _marca_traido(self) -> pathlib.Path:
        return self.cfg.estado / "traido-sin-aceptar"

    def _traido_sin_aceptar(self) -> str:
        """El HEAD de antes de lo traído que falta por aceptar, o ''."""
        try:
            repo, _, sha = self._marca_traido().read_text().strip().partition("\n")
        except OSError:
            return ""
        return sha if repo == str(self.raiz) and SHA.match(sha) else ""

    def _historia_ajena(self, ancla: str, head: str) -> str:
        """Los commits que no escribió la bóveda: hash, autor y fecha. Nunca el asunto (es texto libre)."""
        rango = [f"{ancla}..{head}"] if SHA.match(ancla or "") else [head]
        out = S.sin_ansi(self._git("log", "--format=%h %an %ad", "--date=short", "-n", "20", *rango).stdout).strip()
        total = self._git("rev-list", "--count", *rango).stdout.strip()
        if total.isdigit() and int(total) > 20:
            out += f"\n… y {int(total) - 20} commit(s) más"
        return out

    # Nada de lo que un repo trae (`.gitattributes`, un visor externo) decide qué se enseña al revisar.
    DIFF_LLANO = ("--text", "--no-ext-diff", "--no-textconv", "--no-color", "--no-renames")

    # Lo que se enseña al revisar tiene tope, para que la página se abra. Si algo no cabe, no se puede aceptar aquí.
    TOPE_REVISION = 1_000_000
    TOPE_LISTA = 300

    def _parche(self, desde: str, *rutas) -> str:
        return S.a_la_vista(self._git("diff", *self.DIFF_LLANO, f"{desde}..HEAD", "--", *rutas).stdout)

    def _secretos_nuevos(self, desde: str) -> list:
        """[(programa, secreto)] que pide cada plantilla ahora y no pedía en `desde`. Se comparan los dos ficheros, no se
        lee el parche: una línea hecha para parecer una cabecera del parche cambiaba el programa o se escondía."""
        def pide(commit, ruta):
            return set(re.findall(r"\$\{SECRET:([^}\s]{1,64})\}", self._git("show", f"{commit}:{ruta}").stdout, re.I))
        nombres = self._git("diff", "--name-only", "--no-renames", "-z", f"{desde}..HEAD", "--", "services/").stdout
        return sorted((ruta.split("/")[1], n) for ruta in nombres.split("\0") if ruta.endswith("/.env.template")
                      for n in pide("HEAD", ruta) - pide(desde, ruta))

    def _vault_que_cambia(self, desde: str) -> list:
        """Una línea por fichero del vault que cambia, con los nombres que entran y salen (van en claro). Cuáles cambian de
        valor no se sabe: al guardar se cifra todo otra vez."""
        def nombres(commit, ruta):
            r = self._git("show", f"{commit}:{ruta}")
            return {n for n in re.findall(r"^([A-Za-z0-9_]+)[=:]", r.stdout, re.M) if not n.startswith("sops")}
        salida = []
        for ruta in self._git("diff", "--name-only", "--no-renames", "-z", f"{desde}..HEAD", "--",
                              "vault/").stdout.split("\0"):
            if ruta:
                antes, ahora = (nombres(c, ruta) if ruta.startswith("vault/sops/") else set() for c in (desde, "HEAD"))
                salida.append(ruta + "".join(f" · {que}: {', '.join(sorted(ns)[:40])}{'…' if len(ns) > 40 else ''}"
                                             for que, ns in (("entran", ahora - antes), ("salen", antes - ahora)) if ns))
        return salida

    def _lo_demas(self, desde: str) -> tuple:
        """-> (texto, ¿entero?). Lo que cambia y no está en VIGILADO: los secretos que una plantilla empieza a pedir, el
        parche de las plantillas y del mapa (no llevan valores: referencias, huellas y configuración) y la lista de
        ficheros. Antes un commit ajeno que solo tocaba una plantilla se aceptaba sin que su nombre saliera (auditoría
        2026-12)."""
        lista = S.a_la_vista(self._git("diff", "--stat=160", *self.DIFF_LLANO, f"{desde}..HEAD").stdout).strip("\n")
        if not lista.strip():
            return "", True
        partes, nuevos = [], self._secretos_nuevos(desde)
        vault = self._vault_que_cambia(desde)
        if vault:
            partes.append("EL VAULT CAMBIA, y los valores no se pueden enseñar aquí. Si no lo guardaste tú desde la bóveda, puede "
                          "traer valores viejos o de otro:\n" + "\n".join(f"  {S.a_la_vista(x)}" for x in vault) + "\n")
        if nuevos:
            partes.append("Secretos que las plantillas empiezan a pedir:\n" +
                          "\n".join(f"  {S.a_la_vista(s)} ← {S.a_la_vista(n)}" for s, n in nuevos) + "\n")
        parche = self._parche(desde, "services/", MAPA)
        if parche.strip():
            partes.append("Plantillas y mapa:\n" + parche[:self.TOPE_REVISION])
        filas = lista.split("\n")
        if len(filas) > self.TOPE_LISTA:                 # la última es el total
            filas = [*filas[:self.TOPE_LISTA], f" … y {len(filas) - 1 - self.TOPE_LISTA} fichero(s) más", filas[-1]]
        partes.append("Todo lo que cambia:\n" + "\n".join(filas) + "\n")
        return "\n".join(partes), len(parche) <= self.TOPE_REVISION

    def aceptar_motor(self, esperado: str, datos_esperado: str | None = None) -> str:
        """El dueño acepta lo que vio. `esperado` es el commit del motor (en taller, vacío); `datos_esperado`,
        el HEAD de los datos. Si cambió algo, no se acepta."""
        e = self.estado_motor()
        if e.head != esperado:
            raise CambiadoPorOtro("el motor cambió desde que lo revisaste: vuelve a mirar el parche")
        if datos_esperado is not None and datos_esperado != e.datos_head:
            raise CambiadoPorOtro("los datos cambiaron desde que lo revisaste: vuelve a mirar el parche")
        _, motivo_verif = self._verificar_motor()
        if motivo_verif:
            raise ErrorMotor(motivo_verif)
        if e.sucio:
            raise ErrorMotor("ops/ de los datos tiene cambios sin commit: no se puede anclar un repo que no está en git")
        if not SHA.match(e.datos_head or ""):
            raise ErrorMotor("no se pudo leer HEAD de los datos")
        if not self.revision()[1]:
            raise ErrorMotor("los cambios de los datos no caben en la revisión, así que no se pueden aceptar sin haberlos "
                             "visto. Míralos en la consola con git diff y deshazlos en el remoto si no son tuyos")
        self._escribir_ancla(e.head, e.datos_head)
        with contextlib.suppress(FileNotFoundError):
            self._marca_traido().unlink()
        if PR.es_propio(self.cfg.diario, self.raiz):
            # Lo que el dueño acepta pasa a ser el último HEAD propio: a partir de aquí es el que vale.
            PR.registrar_head(self.cfg.diario, self.raiz, e.datos_head, por="aceptado")
        return e.head or e.datos_head

    def diff_motor(self) -> str:
        return self.revision()[0]

    def revision(self) -> tuple:
        """-> (lo que hay que leer antes de aceptar, ¿está entero?). El parche de lo vigilado en los datos desde su ancla:
        va lo primero, para que ningún relleno lo empuje fuera. Si el HEAD no lo escribió la bóveda, delante, los commits
        ajenos (hash, autor, fecha), y detrás, todo lo demás que cambia."""
        ancla = self._ancla().get("datos", "")
        cabecera = ""
        head = self._git("rev-parse", "HEAD").stdout.strip()
        propio = SHA.match(head) and head != ancla and PR.es_propio(self.cfg.diario, self.raiz)
        if propio and head not in PR.heads_escritos(self.cfg.diario, self.raiz):
            cabecera = "Commits que no escribió la bóveda (hash, autor, fecha):\n" + \
                self._historia_ajena(ancla, head) + "\n"
        elif propio and self._retrocede(head, ancla):
            # Un HEAD que la bóveda escribió, pero anterior al ancla: los datos retrocedieron. Sin esta línea,
            # el parche (que deshace lo posterior) podía salir vacío y parecer que no había nada.
            cabecera = (f"Los datos han RETROCEDIDO: el HEAD ({head[:12]}) es un commit que escribió la bóveda, "
                        f"pero anterior al ancla ({ancla[:12]}). Lo que sigue es lo que se deshace al "
                        f"volver atrás.\n")
        if not ancla or self._git("cat-file", "-e", f"{ancla}^{{commit}}").returncode != 0:
            return cabecera, True
        cuerpo = self._parche(ancla, *VIGILADO)
        if cabecera.startswith("Los datos han RETROCEDIDO") and not cuerpo.strip():
            cuerpo = "(ningún fichero vigilado cambia entre el ancla y el HEAD)\n"
        traido = self._traido_sin_aceptar()
        demas, entero = self._lo_demas(traido or ancla) if (cabecera or traido) else ("", True)
        if len(cuerpo) > self.TOPE_REVISION:
            cuerpo, entero = cuerpo[:self.TOPE_REVISION] + "\n", False
        aviso = "" if entero else "FALTA PARTE: hay más cambios de los que caben aquí. No se puede aceptar sin verlos.\n\n"
        return aviso + cabecera + cuerpo + ("\n" + demas if demas else ""), entero

    def _retrocede(self, head: str, ancla: str) -> bool:
        """¿Es el HEAD un antepasado del ancla (los datos están por detrás del ancla)?"""
        return self._git("cat-file", "-e", f"{ancla}^{{commit}}").returncode == 0 and \
            self._git("merge-base", "--is-ancestor", head, ancla).returncode == 0

    def huella_estado(self) -> str:
        """Todo lo que lee una entrega o una rotación. Si cambia entre el ensayo y el aplicar, lo confirmado
        ya no es lo que se aplicaría."""
        h = hashlib.sha256()

        def meter(nombre: str, datos: bytes) -> None:
            h.update(f"{nombre}\0{len(datos)}\0".encode())
            h.update(datos)

        meter("HEAD", self._git("rev-parse", "HEAD").stdout.strip().encode())
        meter("MOTOR", self.estado_motor().head.encode())
        for rel in (MAPA, SERVICIOS, INFRA):
            try:
                meter(rel, (self.raiz / rel).read_bytes())
            except OSError:
                meter(rel, b"<falta>")
        for tpl in sorted((self.raiz / "services").glob("*/.env.template")):
            meter(str(tpl.relative_to(self.raiz)), tpl.read_bytes())
        return h.hexdigest()

    # ── datos ────────────────────────────────────────────────────────────────
    def mapa_texto(self) -> str:
        return (self.raiz / MAPA).read_text(encoding="utf-8")

    def mapa(self) -> dict:
        return leer_mapa(self.mapa_texto())

    def _ruta_plantilla(self, servicio: str) -> pathlib.Path:
        S.validar_servicio(servicio)
        ruta = self.raiz / "services" / servicio / ".env.template"
        self._sin_enlaces(ruta)
        return ruta

    def plantilla(self, servicio: str) -> str | None:
        try:
            return self._ruta_plantilla(servicio).read_text(encoding="utf-8")
        except (OSError, S.EntradaInvalida):
            return None

    def huellas(self) -> dict:
        try:
            return json.loads((self.raiz / HUELLAS).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    @staticmethod
    def _claves_env(texto: str) -> set:
        return {l.split("=", 1)[0].strip() for l in texto.splitlines()
                if "=" in l and not l.startswith("#") and not l.startswith("sops_")}

    @staticmethod
    def _claves_yaml(texto: str) -> set:
        try:
            d = yaml.safe_load(texto) or {}
        except yaml.YAMLError:
            return set()
        return {k for k in d if k != "sops"} if isinstance(d, dict) else set()

    def claves_en_vault(self) -> dict:
        """Los NOMBRES de las claves: en SOPS van en claro, sin descifrar nada."""
        out = {"services": set(), "infrastructure": set()}
        try:
            out["services"] = self._claves_env((self.raiz / SERVICIOS).read_text())
        except OSError:
            pass
        try:
            out["infrastructure"] = self._claves_yaml((self.raiz / INFRA).read_text())
        except OSError:
            pass
        return out

    def cambios(self) -> dict:
        st = self._git("status", "--porcelain", "--untracked-files=all").stdout
        ficheros = sorted(l[3:] for l in st.splitlines() if l[3:].strip())
        secretos = set()
        try:
            antes = yaml.safe_load(self._git("show", f"HEAD:{MAPA}").stdout) or {}
        except yaml.YAMLError:
            antes = {}
        ahora = self.mapa()
        for s in ("services", "infrastructure"):
            a, b = antes.get(s) or {}, ahora.get(s) or {}
            secretos |= {n for n in set(a) | set(b) if a.get(n) != b.get(n)}
        try:
            h_antes = json.loads(self._git("show", f"HEAD:{HUELLAS}").stdout or "{}").get("secretos", {})
        except ValueError:
            h_antes = {}
        h_ahora = self.huellas().get("secretos", {})
        secretos |= {n.lower() for n in set(h_antes) | set(h_ahora) if h_antes.get(n) != h_ahora.get(n)}
        return {"ficheros": ficheros, "secretos": sorted(secretos)}

    # ── un solo escritor ─────────────────────────────────────────────────────
    def ocupado(self) -> str | None:
        ruta = pathlib.Path(self.cfg.cerrojo)
        if self._hilo.locked():
            return "la web, con otra operación en curso"
        try:
            ruta.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(ruta, os.O_RDWR | os.O_CREAT, 0o600)
        except OSError as e:
            return f"no se pudo abrir el cerrojo ({e.strerror})"
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return os.pread(fd, 200, 0).decode(errors="replace").strip() or "desconocido"
            fcntl.flock(fd, fcntl.LOCK_UN)
            return None
        finally:
            os.close(fd)

    @contextlib.contextmanager
    def escritor(self, quien: str):
        if not self._hilo.acquire(blocking=False):
            raise Ocupado("la web ya tiene otra operación en curso")
        fd = None
        try:
            e = self.estado_motor()
            if not e.anclado:
                raise MotorDesanclado(e.motivo)
            ruta = pathlib.Path(self.cfg.cerrojo)
            ruta.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(ruta, os.O_RDWR | os.O_CREAT, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                dueño = os.pread(fd, 200, 0).decode(errors="replace").strip() or "desconocido"
                raise Ocupado(f"la bóveda está ocupada por: {dueño}") from None
            os.ftruncate(fd, 0)
            os.pwrite(fd, f"{quien} desde {time.strftime('%F %T')} (pid {os.getpid()})".encode(), 0)
            self._fd_cerrojo = fd
            yield
        finally:
            self._fd_cerrojo = None
            if fd is not None:
                try:
                    os.ftruncate(fd, 0)
                except OSError:
                    pass
                os.close(fd)
            self._hilo.release()

    @contextlib.contextmanager
    def _sin_cerrojo(self):
        """Suelta el flock (no el candado de hilos) mientras corre una herramienta que toma el cerrojo por su
        cuenta (rotar --aplicar, reanudar)."""
        fd = self._fd_cerrojo
        if fd is None:
            yield
            return
        fcntl.flock(fd, fcntl.LOCK_UN)
        try:
            yield
        finally:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Ocupado("otro escritor tomó el cerrojo mientras rotaba la herramienta") from None

    def _exigir_escritor(self):
        if self._fd_cerrojo is None:
            raise ErrorMotor("escritura del repo fuera del cerrojo (bug de la web)")

    def _cas(self, ruta: pathlib.Path, funcion, crear: bool = False) -> None:
        self._exigir_escritor()
        self._sin_enlaces(ruta)
        if ruta.exists():
            leido = ruta.read_bytes()
        elif crear:
            leido = b""
        else:
            raise ErrorMotor(f"no existe {ruta.relative_to(self.raiz)}")
        huella = hashlib.sha256(leido).hexdigest()
        nuevo = funcion(leido.decode("utf-8"))
        if nuevo.encode("utf-8") == leido and ruta.exists():
            return
        actual = ruta.read_bytes() if ruta.exists() else b""
        if hashlib.sha256(actual).hexdigest() != huella:
            raise CambiadoPorOtro(f"{ruta.name} cambió desde que se leyó: no se escribe encima")
        ruta.parent.mkdir(parents=True, exist_ok=True)
        modo = ruta.stat().st_mode & 0o7777 if ruta.exists() else 0o644
        self._sin_enlaces(ruta)
        ENL.escribir(ruta, nuevo.encode("utf-8"), modo)

    def _sin_enlaces(self, ruta: pathlib.Path) -> None:
        try:
            ENL.exigir_sin_enlaces(self.raiz, ruta)
        except ENL.EsEnlace as e:
            raise ErrorMotor(str(e)) from None

    def editar_mapa(self, funcion) -> None:
        self._cas(self.raiz / MAPA, funcion)

    def editar_plantilla(self, servicio: str, funcion, crear: bool = False) -> None:
        self._cas(self._ruta_plantilla(servicio), funcion, crear=crear)

    # ── herramientas sin clave ───────────────────────────────────────────────
    def huellas_comprobar(self):
        r = self._correr(self._mod(M_HUELLAS, "--comprobar"))
        return r, I.huellas_comprobar(r.texto, r.rc)

    def coherencia(self, clave: str | None = None):
        # Sin la clave no se comprueba «mapa → vault» (la herramienta lo dice).
        r = self._correr(self._mod(M_COHERENCIA), clave=clave)
        return r, I.coherencia(r.texto, r.rc)

    def estado_cli(self):
        r = self._correr(self._mod(M_ESTADO, "estado"))
        return r, I.estado_cli(r.texto, r.rc)

    def verificar(self, secreto: str | None = None, recien: bool = False, ct=None):
        """`ct` (0.17.0): solo esa máquina. `recien` (0.16.1): el valor se acaba de cambiar; un servicio que reinicia su dueño sale PENDIENTE, no DISTINTO."""
        args = self._mod(M_VIVO, "--por-huellas", *(["--recien-cambiado"] if recien else []))
        if secreto:
            args += ["--secreto", S.validar_nombre(secreto)]
        if ct is not None:
            args += ["--ct", self._destino_arg(ct)]
        r = self._correr(args, tiempo=900)
        return r, I.verificar(r.texto)

    def ensayar_destino(self, destino: dict):
        """Dónde escribiría la bóveda este destino, leyendo el fichero real del guest. Solo lectura.
        La validación fuerte la hace el hijo; aquí solo se corta lo que no puede ser un destino."""
        if not isinstance(destino, dict) or len(destino) > 16:
            raise ErrorMotor("el destino tiene que ser un objeto de pocos campos")
        for k, v in destino.items():
            if not isinstance(k, str) or isinstance(v, bool) or not isinstance(v, (str, int, type(None))):
                raise ErrorMotor(f"{k}: tipo no válido en el destino")
            if isinstance(v, str) and len(v) > CAMPOS_DESTINO_MAX:
                raise ErrorMotor(f"{k}: demasiado largo")
        entrada = json.dumps(destino, ensure_ascii=False).encode()
        r = self._correr(self._mod(M_LOCALIZAR), entrada=entrada, tiempo=300)
        return r, _info_destino(r.texto)

    # ── herramientas con clave ───────────────────────────────────────────────
    @staticmethod
    def _destino_arg(ct) -> str:
        """El destino de un programa como argumento del desplegador: un CT o una máquina con nombre (0.4)."""
        s = str(ct)
        if s.isdigit():
            return str(int(s))
        if not MAQUINA_ARG.fullmatch(s):
            raise ErrorMotor(f"destino no válido: {s!r}")
        return s

    def ensayo(self, ct, clave: str):
        r = self._correr(self._mod(M_DESPLEGADOR, self._destino_arg(ct)), clave=clave, tiempo=300)
        return r, I.ensayo(r.texto)

    def previa(self, ct, clave: str, de: str = "") -> Resultado:
        args = ["--de", S.validar_nombre(de)] if de else []
        return self._correr(self._mod(M_DESPLEGADOR, self._destino_arg(ct), "--previa", *args), clave=clave, tiempo=300)

    def desplegar(self, ct, clave: str, quitar: list | None = None, ajenos: list | None = None, solo: list | None = None,
                  de: str = "") -> Resultado:
        self._exigir_escritor()
        args = self._mod(M_DESPLEGADOR, self._destino_arg(ct), "--aplicar", "--desatendido")
        for v in sorted(set(quitar or ())):
            if not re.fullmatch(r"(?:[a-z0-9][a-z0-9-]{0,63}:)?(?=.{1,128}\Z)"
                                r"[A-Za-z_][A-Za-z0-9_]*(?:[.-][A-Za-z0-9_]+)*", v):
                raise S.EntradaInvalida("Nombre de variable no válido.")
            args += ["--quitar", v]
        for v in sorted(set(ajenos or ())):
            if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}:[A-Z0-9_]{1,64}", v):
                raise S.EntradaInvalida("Secreto no válido.")
            args += ["--ajeno", v]
        for v in sorted(set(solo or ())):
            args += ["--solo", S.validar_servicio(v)]
        if de:
            args += ["--de", S.validar_nombre(de)]
        return self._correr(args, clave=clave, tiempo=900)

    def poner(self, nombre: str, seccion: str, valor: bytes, clave: str) -> Resultado:
        self._exigir_escritor()
        S.validar_nombre(nombre)
        # vault-poner quita UN salto final (el de la tubería): se añade uno para que el valor llegue intacto.
        entrada = bytes(valor) + b"\n"
        return self._correr(self._mod(M_PONER, clave_vault(nombre, seccion)), clave=clave, entrada=entrada,
                            tiempo=120)

    def huellas_regenerar(self, clave: str) -> Resultado:
        self._exigir_escritor()
        return self._correr(self._mod(M_HUELLAS, "--regenerar"), clave=clave, tiempo=120)

    def rotar_interna(self, nombre: str, aplicar: bool, clave: str, por: str = ""):
        if por and not re.fullmatch(r"[A-Za-z0-9._@+-]{1,80}", por):
            raise ErrorMotor("quien firma no es válido")
        pref = ["--por", por] if por else []
        args = self._mod(M_ESTADO, *pref, "rotar", S.validar_nombre(nombre))
        if aplicar:
            self._exigir_escritor()
            with self._sin_cerrojo():
                r = self._correr(args + ["--aplicar"], clave=clave, tiempo=1800)
        else:
            r = self._correr(args, clave=clave, tiempo=300)
        return r, I.rotar_plan(r.texto)

    def reanudar(self, clave: str) -> Resultado:
        self._exigir_escritor()
        with self._sin_cerrojo():
            return self._correr(self._mod(M_ESTADO, "reanudar"), clave=clave, tiempo=1800)

    def _fichero_vault(self, seccion: str) -> str:
        if seccion not in S.SECCIONES:
            raise ErrorMotor("sección desconocida")
        return SERVICIOS if seccion == "services" else INFRA

    def quitar_del_vault(self, nombre: str, seccion: str, clave: str) -> Resultado:
        self._exigir_escritor()
        k = clave_vault(S.validar_nombre(nombre), seccion)
        return self._correr(["sops", "unset", self._fichero_vault(seccion), json.dumps([k])], clave=clave,
                            tiempo=120)

    def revelar(self, nombre: str, seccion: str, clave: str) -> bytearray:
        k = clave_vault(S.validar_nombre(nombre), seccion)
        r = subprocess.run(["sops", "-d", "--extract", json.dumps([k]), self._fichero_vault(seccion)],
                           cwd=self.raiz, env=self._entorno(clave), capture_output=True, timeout=60)
        if r.returncode != 0:
            raise ErrorMotor(f"no se pudo descifrar {k} (¿está en el vault?)")
        return bytearray(r.stdout)

    def destinatarios(self) -> list:
        from ..nuevo import destinatarios_de
        try:
            return sorted(destinatarios_de(self.raiz / SERVICIOS))
        except (OSError, UnicodeDecodeError):
            return []

    def entornos(self) -> dict | None:
        """0.8.4: las rutas guardadas y a quién está cifrado, sin descifrar: en un YAML de SOPS las claves van en claro
        y solo los valores cifrados. None si el repo de datos no tiene el fichero."""
        try:
            texto = (self.raiz / ENTORNOS).read_text(encoding="utf-8")
        except OSError:
            return None
        try:
            datos = yaml.safe_load(texto)
        except yaml.YAMLError:
            datos = None
        if not isinstance(datos, dict) or not isinstance(datos.get("sops"), dict):
            return {"rutas": [], "destinatarios": [], "error": "no es un fichero de SOPS"}
        age = datos["sops"].get("age") or []
        return {**_rutas_entornos(datos),
                "destinatarios": sorted({a.get("recipient", "") for a in age if isinstance(a, dict)} - {""}),
                "error": ""}

    def revelar_entorno(self, ruta: str, clave: str, maquina: str | None = None) -> bytearray:
        camino = [str(maquina), ruta] if maquina else [ruta]
        r = subprocess.run(["sops", "-d", "--extract", json.dumps(camino), ENTORNOS],
                           cwd=self.raiz, env=self._entorno(clave), capture_output=True, timeout=60)
        if r.returncode != 0:
            raise ErrorMotor(f"no se pudo descifrar {ruta} (¿la bóveda es destinataria del fichero?)")
        return bytearray(r.stdout)

    def capturar(self, ct, clave: str, secretos: list | None = None) -> Resultado:
        self._exigir_escritor()
        args = self._mod(M_ADOPCION, "--escribir", "--ct", _donde(ct))
        for n in secretos or ():
            args += ["--secreto", S.validar_nombre(n)]
        return self._correr(args, clave=clave, tiempo=600)

    def huella_captura(self, ct, ruta: str, var: str, seccion: str, tipo: str = "env_key"):
        # Solo lectura: el hijo lee la variable del CT y devuelve su huella con pimienta. Sin clave.
        pedido = json.dumps({"ct": _donde(ct), "ruta": ruta, "var": var, "seccion": seccion, "tipo": tipo})
        r = self._correr(self._mod(M_ADOPCION, "--huella"), entrada=pedido.encode(), tiempo=300)
        return r, _info_huella(r.texto)

    def comparar_maquina(self, ct):
        # Solo lectura, sin clave: el hijo lee cada secreto de la máquina y devuelve su huella con pimienta.
        pedido = json.dumps({"ct": _donde(ct)})
        r = self._correr(self._mod(M_ADOPCION, "--comparar"), entrada=pedido.encode(), tiempo=600)
        return r, _info_comparar(r.texto)

    def importar_env(self, ct, ruta: str, secretos: dict | None = None) -> tuple:
        """0.7.2: sin `secretos`, los nombres de las variables de un .env que ya existe; con ellos ({VAR: secreto}), la
        plantilla (secretos como ${SECRET:x}, lo demás tal cual) y la huella con pimienta de cada valor. Solo lectura,
        sin clave. -> (Resultado, dict validado)."""
        S.validar_ruta(ruta)
        pedido = {"ct": _donde(ct), "ruta": ruta, **({"secretos": secretos} if secretos is not None else {})}
        r = self._correr(self._mod(M_ADOPCION, "--importar"), entrada=json.dumps(pedido).encode(), tiempo=300)
        return r, _info_importar(r.texto, secretos)

    def borrar_plantilla(self, servicio: str) -> None:
        """0.7.2: deshacer una importación que falló a medias (la plantilla recién creada)."""
        self._exigir_escritor()
        ruta = self._ruta_plantilla(servicio)
        if ruta.exists():
            ruta.unlink()

    def nodo(self, accion: str, nodo: str, clave: str | None = None, guest: str | None = None) -> Resultado:
        """comprobar | configurar | inventario | buscar (este con `guest`) | explorar (0.7.2: con `guest` en un nodo,
        sin él en un destino). inventario, buscar y explorar devuelven JSON en `texto` (0.5)."""
        if accion not in ("comprobar", "configurar", "inventario", "buscar", "explorar") \
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,62}", nodo or ""):
            raise ErrorMotor("petición de nodo no válida")
        if (accion == "buscar" and guest is None) or (accion not in ("buscar", "explorar") and guest is not None) \
                or (guest is not None and not re.fullmatch(r"[0-9]{1,9}", str(guest))):
            raise ErrorMotor("petición de nodo no válida")
        if accion == "configurar" and not clave:
            raise ErrorMotor("configurar un nodo necesita la bóveda desbloqueada")
        extra = [str(guest)] if guest is not None else []
        return self._correr(self._mod(M_NODOS, accion, nodo, *extra), clave=clave if accion == "configurar" else None,
                            tiempo=600 if accion == "explorar" else 300 if accion in ("inventario", "buscar") else 120)

    def enviar_aviso(self, carga: bytes) -> Resultado:
        """0.9.0: un aviso por un canal (motor/avisos.py). La carga, con los secretos del canal, va por stdin."""
        if not isinstance(carga, bytes) or not carga or len(carga) > 64 * 1024:
            raise ErrorMotor("aviso no válido")
        return self._correr(self._mod(M_AVISOS, "enviar"), entrada=carga, tiempo=60, motor=False)

    def nocturna(self, cts) -> Resultado:
        """0.9.0 (A10): nodos, destinos y fechas de los ficheros entregados, sin la identidad (motor/nocturna.py)."""
        cts = [str(c) for c in cts]
        if len(cts) > 500 or not all(re.fullmatch(r"[0-9]{1,9}|[a-z][a-z0-9-]{0,62}", c) for c in cts):
            raise ErrorMotor("lista de máquinas no válida")
        return self._correr(self._mod(M_NOCTURNA, *cts), tiempo=900)

    def quien_entra(self) -> Resultado:
        """0.9.1: las claves SSH (privadas por su huella, authorized_keys) de cada máquina (motor/quien_entra.py)."""
        return self._correr(self._mod(M_QUIEN_ENTRA), tiempo=900)

    def root(self, accion: str, pedido: bytes) -> Resultado:
        """0.9.3: una orden del catálogo de root (motor/root.py). `preparar` arma el lote; `enviar` (con la firma) la
        manda: eso va con el cerrojo de escritura, como cualquier cambio desde la web."""
        if accion not in ("preparar", "enviar") or not isinstance(pedido, bytes) or len(pedido) > 2 << 20:
            raise ErrorMotor("orden de root no válida")
        if accion == "enviar":
            self._exigir_escritor()
        return self._correr(self._mod(M_ROOT, accion), entrada=pedido, tiempo=300)

    def clave_entrada(self, accion: str, firmado: bytes | None = None) -> Resultado:
        """0.7.3: la rotación de la clave de entrada (motor/clave_entrada.py). El hijo toma el cerrojo por su cuenta.
        0.9.2: `preparar` da el lote para la passkey; `firmado` (JSON {lote, firma}) va por stdin a seguir o cancelar."""
        if accion not in ("estado", "empezar", "seguir", "cancelar", "preparar"):
            raise ErrorMotor("acción de la clave de entrada no válida")
        if firmado is not None and (accion not in ("seguir", "cancelar") or not isinstance(firmado, bytes)
                                    or len(firmado) > 1 << 20):
            raise ErrorMotor("lote firmado no válido")
        args = self._mod(M_CLAVE_ENTRADA, accion, *(["--firmado"] if firmado is not None else []))
        if accion in ("estado", "preparar"):
            return self._correr(args, tiempo=120)
        self._exigir_escritor()
        with self._sin_cerrojo():
            return self._correr(args, entrada=firmado, tiempo=900)

    def entregar_destino(self, nombre: str, indice: int, clave: str) -> Resultado:
        self._exigir_escritor()
        if not isinstance(indice, int) or isinstance(indice, bool) or not 0 <= indice < 64:
            raise ErrorMotor("índice de destino no válido")
        return self._correr(self._mod(M_ENTREGA, S.validar_nombre(nombre), str(indice), "--aplicar"),
                            clave=clave, tiempo=900)

    def buscar_copias(self, nombre: str, clave: str) -> Resultado:
        return self._correr(self._mod(M_COPIAS, "--secreto", S.validar_nombre(nombre)), clave=clave, tiempo=1500)

    # ── rotación de los modos que no son interna ni externa (paso 6a, B3) ────
    def rotar_clave_bd(self, nombre: str, rol: str, aplicar: bool, clave: str) -> Resultado:
        if not ROL.match(rol or ""):
            raise ErrorMotor("rol de base de datos no válido")
        S.validar_nombre(nombre)
        args = self._mod(M_ROTAR_BD, "--rol", rol) + (["--aplicar"] if aplicar else [])
        if aplicar:
            self._exigir_escritor()
        return self._correr(args, clave=clave, tiempo=TIEMPO_ROTAR if aplicar else 900)

    def derivada_ensayo(self, nombre: str, clave: str):
        r = self._correr(self._mod(M_DERIVADA, "ensayo", S.validar_nombre(nombre)), clave=clave, tiempo=900)
        return r, _info_derivada(r.texto)

    def derivada_entregar(self, nombre: str, clave: str):
        self._exigir_escritor()
        r = self._correr(self._mod(M_DERIVADA, "entregar", S.validar_nombre(nombre)), clave=clave, tiempo=900)
        return r, _info_entrega(r.texto)

    def derivada_aplicar(self, nombre: str, ruta: str, clave: str) -> Resultado:
        self._exigir_escritor()
        if not re.fullmatch(r"/[^\0]+/boveda-[0-9a-f]{12}", ruta or ""):
            raise ErrorMotor("la entrega no es una ruta de la bóveda")
        return self._correr(self._mod(M_DERIVADA, "aplicar", S.validar_nombre(nombre), ruta), clave=clave,
                            tiempo=TIEMPO_ROTAR)

    def derivada_cancelar(self, ruta: str) -> Resultado:
        # Destruir una entrega sin el ancla (p. ej., al arrancar, o en una bóveda recién creada) sí, pero el
        # motor tiene que estar VERIFICADO: un motor sin verificar no ejecuta nada, ni para esto. Las entregas
        # viven en /dev/shm (tmpfs): si el motor no está verificado, quedan hasta reiniciar o hasta el barrido.
        if not re.fullmatch(r"/[^\0]+/boveda-[0-9a-f]{12}", ruta or ""):
            raise ErrorMotor("la entrega no es una ruta de la bóveda")
        _, motivo = self._verificar_motor()
        if motivo:
            raise MotorDesanclado(motivo)
        return self._correr(self._mod(M_DERIVADA, "cancelar", ruta), tiempo=60, motor=False)

    def marcar_bd(self, op: str, bd: str, huella: str, por: str) -> Resultado:
        self._exigir_escritor()
        if not OP_ID.match(op or "") or not COPIA.match(bd or "") or not HUELLA_10.match(huella or ""):
            raise ErrorMotor("operación, copia o huella no válidas")
        if not re.fullmatch(r"[A-Za-z0-9._@+-]{1,80}", por or ""):
            raise ErrorMotor("quien firma no es válido")
        args = self._mod(M_BOVEDA_CLI, "--por", por, "marcar-bd", op, bd, "--huella", huella)
        # boveda_cli toma el cerrojo por su cuenta: aquí se suelta el de la web mientras corre.
        with self._sin_cerrojo():
            return self._correr(args, tiempo=300)

    # ── git ──────────────────────────────────────────────────────────────────
    GESTIONADOS = re.compile(r"^(vault/sops/[^/]+|vault/huellas\.json|ops/vault-mapa\.yaml|"
                             r"services/[a-z0-9][a-z0-9-]*/\.env\.template)$")

    def commit(self, mensaje: str) -> Resultado:
        self._exigir_escritor()
        ficheros = [f for f in self.cambios()["ficheros"] if self.GESTIONADOS.match(f)]
        if not ficheros:
            return Resultado(1, "No hay cambios de la bóveda que guardar.")
        # Segunda red del guardado cifrado (motor/vault/cifrar.py): lo que se confirma aquí se sube después, y un repo
        # de datos creado por la bóveda no tiene un pre-commit que lo pare.
        en_claro = [f for f in ficheros if f.startswith("vault/sops/") and (self.raiz / f).is_file()
                    and b"ENC[" not in (self.raiz / f).read_bytes()]
        if en_claro:
            return Resultado(1, f"No se guarda nada: {', '.join(en_claro)} no está cifrado. Descarta ese cambio "
                                f"(git checkout -- {' '.join(en_claro)}) o cífralo con sops antes de publicar.")
        r = self._correr(["git", *self._git_cfg(), "add", "--", *ficheros], tiempo=60)
        if not r.ok:
            return r
        # Sin --no-verify: el pre-commit y el commit-msg se ejecutan, los de ops/hooks (vigilados).
        r = self._correr(["git", *self._git_cfg(hooks=True), *self._autor(), "commit", "-m", mensaje, "--", *ficheros],
                         tiempo=300)
        if r.ok and PR.es_propio(self.cfg.diario, self.raiz):
            # Un commit de la bóveda en su repo: su HEAD queda en el diario para que no se rechace después.
            PR.registrar_head(self.cfg.diario, self.raiz, self._git("rev-parse", "HEAD").stdout.strip(), por="web")
        return r

    def _autor(self) -> list:
        """0.8.6: un repo de datos traído de fuera (un clon) puede no tener autor, y el usuario del servicio no tiene
        configuración global: git se niega a hacer el commit (pasó en producción con «Publicar»). Entonces firma como
        la bóveda, igual que en los repos que crea (nuevo.IDENTIDAD_GIT). Si el repo tiene autor, se respeta."""
        nombre = self._git("config", "user.name").stdout.strip()
        correo = self._git("config", "user.email").stdout.strip()
        return [] if nombre and correo else ["-c", f"user.name={nombre or 'boveda'}",
                                             "-c", f"user.email={correo or 'boveda@localhost'}"]

    def subir(self) -> Resultado:
        self._exigir_escritor()
        r = REM.subir(self.cfg, self.raiz)
        return Resultado(0 if r.ok else 1, r.texto)

    def traer(self) -> Resultado:
        self._exigir_escritor()
        antes = self._git("rev-parse", "HEAD").stdout.strip()
        r = REM.traer(self.cfg, self.raiz)
        despues = self._git("rev-parse", "HEAD").stdout.strip()
        if SHA.match(antes) and despues != antes and not PR.es_propio(self.cfg.diario, self.raiz):
            tocados = self._git("diff", "--name-only", "--no-renames", "-z", f"{antes}..{despues}").stdout.split("\0")
            if any(self.GESTIONADOS.match(f) for f in tocados) and not self._traido_sin_aceptar():
                ENL.escribir(self._marca_traido(), f"{self.raiz}\n{antes}\n".encode(), 0o600)
        return Resultado(0 if r.ok else 1, r.texto)

