"""Adopción: captura los secretos que solo viven en un CT y los mete en el vault.

Trasladado «tal cual» de las herramientas de antes (`ops/vault-capturar.py`, paso 3b del plan de
la bóveda completa, `plans/boveda-completa-plan-de-construccion-2026-11-14.md`).
Mismo comportamiento, mismas salidas y mismos códigos. Lo que cambia:

  · las rutas del vault y del registro salen de `boveda.motor.datos`, no de la
    raíz del repo;
  · la topología (qué guest es una VM y en qué nodo vive) sale de `boveda.yaml`,
    no de constantes escritas aquí (`VMS`, `NODO_VM`);
  · las órdenes remotas van byte a byte como en el original: el guion por stdin a
    `sh -s`, y `pct exec` / `qm guest exec --pass-stdin 1`.

POR QUÉ EXISTE: el registro declara secretos «por capturar» (`captura:` en cada
entrada de `vault-mapa.yaml`): valores que nunca pasaron por el vault y solo
están en un fichero de un CT. Esta herramienta los saca de ahí y los escribe en
los ficheros SOPS, comprobando la huella que el registro declara. Sin ella, el
vault describe un sistema que no es el que corre.

NO IMPRIME NI UN VALOR: solo nombres, huellas recortadas y longitudes.

El guion de extracción va por stdin (como `censar.sh`): nunca se anidan comillas a
través de bash → ssh → pct exec → sh. Un fallo de escapado en ese camino dejaba
secretos mal capturados sin que nadie lo viera.

    python -m boveda.motor.adopcion                        # informe: no escribe
    python -m boveda.motor.adopcion --escribir             # escribe en los ficheros
    python -m boveda.motor.adopcion --ct 917               # solo un guest
    python -m boveda.motor.adopcion --ct 917 --secreto NOMBRE   # solo esa entrada (se puede repetir)
    echo '{"ct": "917"}' | python -m boveda.motor.adopcion --comparar   # 0.9.8: qué cambió en la máquina (JSON)

Códigos de salida (3d-i, 2026-11-14): 0 si todo se capturó (y, con --escribir, se escribió);
1 si hay algún fallo de captura, un secreto sin huella con --escribir, o la escritura falla.
Antes salía con 0 en todos esos casos, y el verde falso era justo lo que la regla 23 prohíbe.

Con --escribir, todo secreto necesita `origen.huella` en el mapa. Sin ella no hay forma de
comprobar que lo capturado es el valor esperado: un error de ssh o una línea equivocada
acababan en el vault como si fueran el secreto. Sin --escribir (informe) sigue siendo
informativo.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import pathlib
import re
import subprocess
import sys
import tempfile

import yaml

from . import datos as _datos
from . import entorno
from .entorno import comillas as C
from . import huellas as _huellas
from .lineas import lineas, tiene_separador_raro
from .vault import cifrar as _cifrar

VERDE, ROJO, AMAR, GRIS, FIN_ = "\033[32m", "\033[31m", "\033[33m", "\033[90m", "\033[0m"


def h(x: str) -> str:
    return hashlib.sha256(x.encode()).hexdigest()[:10]


# Huella con pimienta (16 hex, `boveda.motor.huellas.hp`): la que declara la web al adoptar (paso 5c).
# Se distingue de la de arriba por la longitud. Sin pimienta, una huella de 16 no se puede comprobar
# y el secreto no se escribe: la regla de la captura no se relaja, solo admite una forma más fuerte.
LONGITUD_HMAC = 16
RUTA_OK = re.compile(r"^/[A-Za-z0-9_./@+-]{1,255}$")
VAR_OK = re.compile(r"^(?=.{1,64}\Z)[A-Za-z][A-Za-z0-9_]*(?:[.-][A-Za-z0-9_]+)*\Z")   # 0.15.0: con puntos y guiones (un Secret)


def coincide_huella(esperada: str, valor, pimienta: bytes | None):
    """-> (coincide, forma). `forma` es «hmac» o «sha»; el texto del valor es el primer fichero si es lista."""
    texto = valor if isinstance(valor, str) else valor[0][1]
    if len(esperada) == LONGITUD_HMAC:
        if pimienta is None:
            return False, "hmac-sin-pimienta"
        return esperada == _huellas.hp(texto.rstrip("\n"), pimienta), "hmac"
    return esperada in (h(texto), h(texto.rstrip("\n"))), "sha"


# 0.7.2: un destino es un CT (número) o una máquina con nombre (un destino de «Destinos», una de boveda.yaml).
DONDE_OK = re.compile(r"[0-9]{1,9}|[a-z][a-z0-9.-]{0,62}")


# 0.10.0: de dónde puede salir un alta que propone un agente. El valor lo lee la bóveda; el agente solo dice el sitio.
#   env_key         la variable `clave` de un .env
#   entrecomillado  `clave "valor"`, `clave = 'valor'`, `"clave": "valor"` (Gradle, TOML, JSON…)
#   fichero         el fichero entero, si es una sola línea
#   fichero_b64     el fichero entero en base64 (un almacén de claves, un respaldo): cabe en una línea
TIPOS_CON_CLAVE = ("env_key", "entrecomillado")
TIPOS_ALTA = TIPOS_CON_CLAVE + ("fichero", "fichero_b64")
CLAVE_COMILLAS_OK = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,63}$")
MAX_BINARIO = 48 << 10
_NO_ES_TEXTO = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff]")      # los sustitutos: bytes que no eran UTF-8


def huella_de_captura(ct: str, ruta: str, var: str, seccion: str, tipo: str = "env_key") -> dict:
    """Lee UN valor del CT (solo lectura) y devuelve su huella con pimienta: una variable de un .env o, con `tipo`, lo
    demás de TIPOS_ALTA. No devuelve el valor. Lo llama la web al enseñar lo que se va a adoptar (paso 5c)."""
    if tipo not in TIPOS_ALTA:
        return {"ok": False, "motivo": "forma de leer desconocida"}
    if not DONDE_OK.fullmatch(str(ct)) or not RUTA_OK.match(ruta or ""):
        return {"ok": False, "motivo": "ct, ruta o variable no válidos"}
    if tipo in TIPOS_CON_CLAVE and not (VAR_OK if tipo == "env_key" else CLAVE_COMILLAS_OK).match(var or ""):
        return {"ok": False, "motivo": "ct, ruta o variable no válidos"}
    if seccion not in ("services", "infrastructure"):
        return {"ok": False, "motivo": "sección desconocida"}
    pim = _huellas.cargar_pimienta()
    if pim is None:
        return {"ok": False, "motivo": "sin la pimienta de las huellas: no se puede calcular la huella"}
    c = ("huella", str(ct), tipo, ruta, *((var,) if tipo in TIPOS_CON_CLAVE else ()), seccion)
    try:
        _, valor, _, err = capturar_una(c)
    except Exception as e:                       # noqa: BLE001 - se dice el motivo, sin el valor
        return {"ok": False, "motivo": f"no se pudo leer: {type(e).__name__}"}
    if err:
        return {"ok": False, "motivo": str(err)[:200]}
    if not valor:
        return {"ok": False, "motivo": "la variable está vacía o no existe" if tipo in TIPOS_CON_CLAVE
                else "el fichero está vacío"}
    texto = valor if isinstance(valor, str) else valor[0][1]
    if "${SECRET:" in texto.upper():
        return {"ok": False, "motivo": "el valor es una referencia a un secreto de la bóveda, no un valor"}
    if _NO_ES_TEXTO.search(texto):
        return {"ok": False, "motivo": "no es texto (lleva bytes que no lo son): propónlo como fichero_b64"}
    if tipo != "env_key" and _validar({"valor": texto}, seccion):
        return {"ok": False, "motivo": "tiene varias líneas y en «services» solo cabe una: propónlo como fichero_b64"}
    return {"ok": True, "huella": _huellas.hp(texto.rstrip("\n"), pim), "longitud": len(texto.rstrip("\n"))}


# ── 0.9.8: los secretos que cambiaron en la máquina ─────────────────────────────────────────────────────────

def comparar_ct(ct: str) -> dict:
    """Cada secreto que la bóveda captura de `ct`, comparado con lo que hay ahora allí. SOLO LECTURA; ningún valor
    sale: por secreto, {nombre, seccion, tipo, ruta, var, estado, motivo} y, si cambió, `huella_nueva` (con pimienta).
    estado: «igual», «distinta», «sin_aplicar» (0.17.0: la máquina sigue con el anterior), «fallo» (no se pudo leer) o
    «sin_huella» (el mapa no declara con qué comparar; trae también `huella_nueva`, la de lo que hay en la máquina).
    Es lo que paraba la importación en el CT 917: secretos ya guardados que el proyecto cambió en la máquina."""
    if not DONDE_OK.fullmatch(str(ct or "")):
        return {"ok": False, "motivo": "máquina no válida", "secretos": []}
    pim = _huellas.cargar_pimienta()
    if pim is None:
        return {"ok": False, "motivo": "sin la pimienta de las huellas: no se puede comparar", "secretos": []}
    mapa = _mapa()
    salida = []
    # 0.17.0: lo que vale es lo que la bóveda guarda AHORA. La huella de `origen` es la del día en que se importó: tras rotar
    # desde la bóveda, la máquina tiene ya el valor nuevo y salía «cambió en la máquina».
    ind = _huellas.cargar_huellas(pimienta=pim)
    ahora = ind.secretos if ind.util and not any("otra versión" in p for p in ind.problemas) else {}
    for c in _capturas_del_mapa(mapa):
        nombre = c[0]
        if str(c[1]) != str(ct):
            continue
        seccion = _seccion_de(mapa, nombre)
        esp = str((((mapa.get(seccion) or {}).get(nombre) or {}).get("origen") or {}).get("huella") or "")
        item = {"nombre": nombre, "seccion": seccion, "tipo": str(c[2]), "ruta": "", "var": "", "estado": "",
                "motivo": "", "huella_nueva": ""}
        if c[2] in TIPOS_CON_CLAVE and len(c) >= 5:
            item.update(ruta=str(c[3]), var=str(c[4]))
        elif c[2] in ("fichero", "fichero_b64"):
            item.update(ruta=str(c[3]))
        try:
            r = capturar_una(c)
        except Exception as e:                       # noqa: BLE001 - se dice el motivo, sin el valor
            r = (nombre, None, None, f"no se pudo leer: {type(e).__name__}")
        _, valor, _, err = r
        if err or not valor:
            item.update(estado="fallo", motivo=str(err or "la variable está vacía o no existe")[:200])
            salida.append(item)
            continue
        texto = valor if isinstance(valor, str) else valor[0][1]
        actual = (ahora.get(nombre.upper() if seccion == "services" else nombre.lower()) or {}).get("huella")
        if actual and coincide_huella(str(actual), valor, pim)[0]:
            item["estado"] = "igual"
            salida.append(item)
            continue
        if not esp:
            # 0.9.9: sin huella en el registro no hay con qué comparar; se da la de la máquina para poder guardarla
            # (los seis secretos de mytvtime que llegaron con los datos del 22-12 sin `origen.huella`).
            item.update(estado="sin_huella", huella_nueva=_huellas.hp(texto.rstrip("\n"), pim))
            salida.append(item)
            continue
        # Sigue como el día en que se importó y la bóveda tiene otro: lo cambió la bóveda y falta aplicarlo.
        coincide, _ = coincide_huella(esp, valor, pim)
        item["estado"] = ("sin_aplicar" if actual else "igual") if coincide else "distinta"
        if not coincide:
            item["huella_nueva"] = _huellas.hp(texto.rstrip("\n"), pim)
        salida.append(item)
    return {"ok": True, "motivo": "", "secretos": salida}


def _seccion_de(mapa: dict, nombre: str) -> str:
    for s in ("services", "infrastructure"):
        if nombre in (mapa.get(s) or {}):
            return s
    return "services"


def _main_comparar() -> int:
    try:
        pedido = json.loads(sys.stdin.read(4096) or "null")
    except ValueError:
        pedido = None
    if not isinstance(pedido, dict):
        print(json.dumps({"ok": False, "motivo": "la petición tiene que ser un objeto JSON", "secretos": []}))
        return 2
    r = comparar_ct(str(pedido.get("ct") or ""))
    print(json.dumps(r, ensure_ascii=False))
    return 0 if r["ok"] else 1


# ── 0.7.2: importar un .env entero ──────────────────────────────────────────────────────────────────────────

LINEA_ENV = re.compile(r"(export[ \t]+)?([A-Za-z_][A-Za-z0-9_]{0,127})=(.*)")
# 0.15.0: en un Secret de Kubernetes todo es un secreto, y sus claves se llaman también `admin-password` o `tls.crt`.
LINEA_SECRET = re.compile(r"()((?=[^=]{1,128}=)[A-Za-z_][A-Za-z0-9_]*(?:[.-][A-Za-z0-9_]+)*)=(.*)")
SECRETO_OK = re.compile(r"[a-z0-9_]{1,64}")
MAX_IMPORTAR = 256 << 10


class NoSeImporta(Exception):
    pass


def _comillas(v: str) -> str:
    """La comilla que envuelve el valor («"» o «'»), o "" si no la tiene."""
    for q in ('"', "'"):
        if len(v) >= 2 and v.startswith(q) and v.endswith(q):
            return q
    return ""


def exigir_importable(texto: str) -> None:
    """Lo que nunca puede venir de una máquina (auditoría 2026-12). Una referencia `${SECRET:x}` escrita allí acabaría en
    la plantilla y la entrega le llevaría ese secreto. Se mira el texto ENTERO: también vale en un comentario con un
    espacio delante, en una línea sin «=» o en una variable repetida. No se dice qué secreto pide: se dice la línea."""
    for n, linea in enumerate(lineas(texto), 1):
        if "${SECRET:" in linea.upper():
            raise NoSeImporta(f"la línea {n} lleva una referencia a un secreto de la bóveda (${{SECRET:…}}). Un fichero "
                              "de una máquina no debería tenerla: mira quién la puso antes de importar nada")
    if tiene_separador_raro(texto):
        raise NoSeImporta("el fichero lleva saltos de línea que no son normales (por ejemplo U+2028): límpialo en la "
                          "máquina antes de importarlo")


def lineas_raras(texto: str, linea_env=LINEA_ENV) -> list:
    """Los números de las líneas que no son ni VARIABLE=valor, ni un comentario, ni una línea vacía."""
    return [n for n, l in enumerate(lineas(texto.replace("\r\n", "\n")), 1)
            if l.strip() and not l.lstrip().startswith("#") and not linea_env.fullmatch(l)]


def variables_de_env(texto: str, linea_env=LINEA_ENV) -> list:
    """[{nombre, gestionable, motivo}] en el orden del fichero. Gestionable = se puede guardar como secreto: nombre en
    mayúsculas (en un Secret, cualquiera), una sola vez, sin `export` y con un valor de una línea."""
    vistas, salida = {}, []
    exigir_importable(texto)
    for linea in lineas(texto.replace("\r\n", "\n")):
        m = linea_env.fullmatch(linea)
        if not m or linea.startswith("#"):
            continue
        nombre = m.group(2)
        if nombre in vistas:
            vistas[nombre]["gestionable"], vistas[nombre]["motivo"] = False, "está más de una vez"
            continue
        motivo = ("lleva «export»" if m.group(1) else
                  "el nombre no está en mayúsculas" if linea_env is LINEA_ENV
                  and not re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", nombre) else
                  "el nombre es demasiado largo" if len(nombre) > 64 else
                  "está vacía" if not m.group(3).strip() else "")
        vistas[nombre] = {"nombre": nombre, "gestionable": not motivo, "motivo": motivo}
        salida.append(vistas[nombre])
    return salida


def plantilla_importada(texto: str, secretos: dict, linea_env=LINEA_ENV) -> tuple:
    """El .env de un servicio que ya existe -> (plantilla, {VAR: valor}). Las líneas de `secretos` ({VAR: nombre del
    secreto}) pasan a `VAR=${SECRET:nombre}` (con las comillas que tenían); las demás se quedan tal cual: son
    configuración, y la persona lo ha decidido así. Los comentarios de la máquina no pasan: el render nunca los entrega,
    y uno como `# CLAVE_VIEJA=…` se guardaba en claro y se subía al remoto (auditoría 2026-12). NoSeImporta si una
    variable pedida no se puede gestionar."""
    disponibles = {v["nombre"]: v for v in variables_de_env(texto, linea_env)}
    for var, nombre in secretos.items():
        v = disponibles.get(var)
        if v is None:
            raise NoSeImporta(f"{var} no está en el fichero")
        if not v["gestionable"]:
            raise NoSeImporta(f"{var} no se puede guardar como secreto: {v['motivo']}")
        if not SECRETO_OK.fullmatch(nombre):
            raise NoSeImporta(f"nombre de secreto no válido para {var}")
    salida, valores = [], {}
    for linea in lineas(texto.replace("\r\n", "\n")):
        if linea.lstrip().startswith("#"):
            continue
        m = linea_env.fullmatch(linea)
        if m and not linea.startswith("#") and m.group(2) in secretos:
            crudo = m.group(3)
            q = _comillas(crudo)
            valores[m.group(2)] = crudo[1:-1] if q else crudo
            salida.append(f"{m.group(2)}={q}${{SECRET:{secretos[m.group(2)]}}}{q}")
        else:
            salida.append(linea)
    return "\n".join(salida) + "\n", valores


def _leer_env_entero(ct: str, ruta: str) -> str:
    t = _transporte_orden()
    if t is not None:
        texto = _leer_por_orden(t, ct, ruta)
        if texto is None:
            raise NoSeImporta(f"{ruta} no existe")
        return texto
    texto = ejecutar_script(ct, script_fichero(ruta))
    if texto.strip() == "NOACCESIBLE":
        raise NoSeImporta(f"{ruta} no existe o no se puede leer")
    return texto


def importar_env(pedido) -> dict:
    """{ct, ruta, secretos?} -> sin `secretos`, los nombres de sus variables; con ellos, la plantilla y la huella con
    pimienta de cada valor que se guardará. Nunca un valor."""
    if not isinstance(pedido, dict):
        return {"ok": False, "motivo": "la petición tiene que ser un objeto"}
    ct, ruta, secretos = str(pedido.get("ct") or ""), pedido.get("ruta") or "", pedido.get("secretos")
    if not DONDE_OK.fullmatch(ct) or not RUTA_OK.match(ruta):
        return {"ok": False, "motivo": "destino o ruta no válidos"}
    if secretos is not None and (not isinstance(secretos, dict) or not secretos or len(secretos) > 300
                                 or not all(isinstance(k, str) and isinstance(v, str) for k, v in secretos.items())):
        return {"ok": False, "motivo": "secretos: un objeto {VARIABLE: nombre} no vacío"}
    forma = LINEA_SECRET if ruta.startswith("/kubernetes/") else LINEA_ENV
    try:
        texto = _leer_env_entero(ct, ruta)
        if len(texto) > MAX_IMPORTAR:
            raise NoSeImporta("el fichero es demasiado grande para importarlo")
        if secretos is None:
            return {"ok": True, "variables": variables_de_env(texto, forma)}
        pim = _huellas.cargar_pimienta()
        if pim is None:
            raise NoSeImporta("sin la pimienta de las huellas no se puede comprobar lo que se guarda")
        plantilla, valores = plantilla_importada(texto, secretos, forma)
        # La misma regla que la captura (`valor_env` y la huella de `coincide_huella`): lo que se declara es lo que
        # luego se comprueba al escribir.
        huellas = {var: _huellas.hp((valor_env(texto, var) or "").rstrip("\n"), pim) for var in valores}
        return {"ok": True, "plantilla": plantilla, "huellas": huellas, "raras": lineas_raras(texto, forma)}
    except (NoSeImporta, ErrorRemoto) as e:
        return {"ok": False, "motivo": str(e)[:300]}
    finally:
        texto = None


def _main_importar() -> int:
    import json as _json
    try:
        pedido = _json.loads(sys.stdin.read(64 << 10) or "null")
    except ValueError:
        pedido = None
    r = importar_env(pedido)
    print(_json.dumps(r, ensure_ascii=False))
    return 0 if r["ok"] else 1


def _main_huella() -> int:
    import json as _json
    try:
        pedido = _json.loads(sys.stdin.read(4096) or "null")
    except ValueError:
        print(_json.dumps({"ok": False, "motivo": "la petición no es JSON"}))
        return 2
    if not isinstance(pedido, dict):
        print(_json.dumps({"ok": False, "motivo": "la petición tiene que ser un objeto"}))
        return 2
    r = huella_de_captura(pedido.get("ct"), pedido.get("ruta"), pedido.get("var"),
                          pedido.get("seccion") or "services", str(pedido.get("tipo") or "env_key"))
    print(_json.dumps(r, ensure_ascii=False))
    return 0 if r["ok"] else 1


def _orden(guest) -> tuple[str, str]:
    """-> (nodo al que se entra por ssh, orden remota que recibe el guion por stdin).

    La topología sale de `boveda.yaml`. Un guest sin nodo declarado y sin
    `nodo_por_defecto` falla con ErrorDatos: antes se suponía nodo1."""
    t = _datos.datos().topologia
    nodo = t.nodo_de(guest)
    if t.es_vm(guest):
        return nodo, f"qm guest exec {guest} --pass-stdin 1 -- sh -s"
    return nodo, f"pct exec {guest} -- sh -s"


def _ssh(nodo: str, orden: str, entrada: str, tiempo: int) -> subprocess.CompletedProcess:
    """El único camino de ssh del traslado, con el mismo argv que el original.
    Las pruebas cambian esta función y no cada `subprocess.run`."""
    return subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", nodo, orden],
                          input=entrada, capture_output=True, text=True, timeout=tiempo)


class ErrorRemoto(Exception):
    """Una orden remota que no dio su salida: ssh, pct/qm, el tiempo agotado o un guion que
    acabó mal.

    POR QUÉ EXISTE (heredado del traslado, arreglado en el 3d-i): `ejecutar_script` devolvía
    stdout+stderr sin mirar el código de salida, y «TIMEOUT» o «ssh: connection refused» se
    trataban como el valor del secreto. Sin `origen.huella` se guardaban en el vault. Ahora
    no hay valor, hay un error, y el error cuenta como fallo.
    """


def _resumen(texto: str) -> str:
    """La primera línea útil de un error, acotada. Nunca se toca un valor: ssh y pct solo
    dan nombres de guest y de ruta."""
    for linea in (texto or "").splitlines():
        if linea.strip():
            return linea.strip()[:200]
    return "sin mensaje"


def _ssh_salida(guest, script: str) -> str:
    """Ejecuta el guion en el guest y devuelve SU salida estándar, o lanza ErrorRemoto.

    Con el código de salida distinto de 0, la salida no es el valor: es un error de ssh, de
    pct o del propio guion, y se trata así en todos los extractores."""
    nodo, orden = _orden(guest)
    try:
        r = _ssh(nodo, orden, script, 90)
    except subprocess.TimeoutExpired as e:
        raise ErrorRemoto("sin respuesta en 90 s") from e
    except OSError as e:
        raise ErrorRemoto(f"no se pudo lanzar ssh: {e}") from e
    if r.returncode != 0:
        raise ErrorRemoto(f"la orden devolvió {r.returncode}: {_resumen(r.stderr)}")
    return r.stdout


def ejecutar_script(guest: str, script: str) -> str:
    raw = _ssh_salida(guest, script)
    # qm guest exec devuelve un sobre JSON con exitcode y out-data; pct exec, la salida tal cual.
    if _datos.datos().topologia.es_vm(guest) and raw.strip().startswith("{"):
        try:
            resp = json.loads(raw)
        except ValueError:
            return raw
        if resp.get("exitcode", 0) != 0:
            raise ErrorRemoto(f"el comando del guest acabó con código {resp.get('exitcode')}")
        if "out-data" not in resp:
            # Antes se devolvía el sobre entero como si fuera el valor (el envoltorio que se
            # guardó en el vault el 2026-08-28).
            raise ErrorRemoto("qm guest exec no devolvió salida")
        return resp["out-data"]
    return raw


# ── Extractores ──────────────────────────────────────────────────────────────
# Cada uno devuelve un script shell que se envía por stdin al guest.
# Los scripts usan heredocs con comillas simples para evitar el escapado
# de comillas a través de bash → ssh → pct exec → sh (lección de censar.sh).

def script_env_key(ruta: str, clave: str) -> str:
    return f"""[ -r {C(ruta)} ] || {{ echo NOACCESIBLE; exit 0; }}
while IFS= read -r l; do
  case "$l" in \\#*|"") continue;; *=*) ;; *) continue;; esac
  n="${{l%%=*}}"; v="${{l#*=}}"
  v="${{v%\\\"}}"; v="${{v#\\\"}}"; v="${{v%\\'}}"; v="${{v#\\'}}"
  [ "$n" = {C(clave)} ] && printf '%s\\n' "$v" && exit 0
done < {C(ruta)}
echo NOENCONTRADO
"""


def script_php_key(ruta: str, clave: str) -> str:
    return f"""[ -r {C(ruta)} ] || {{ echo NOACCESIBLE; exit 0; }}
grep -nE {C(clave)} {C(ruta)} 2>/dev/null | while IFS= read -r l; do
  v=$(printf '%s' "$l" | sed -E "s/.*=>[[:space:]]*'//; s/'.*//")
  [ -n "$v" ] && printf '%s\\n' "$v" && exit 0
done
echo NOENCONTRADO
"""


def script_fichero(ruta: str) -> str:
    return f"""[ -r {C(ruta)} ] || {{ echo NOACCESIBLE; exit 0; }}
cat {C(ruta)}
"""


def script_fichero_b64(ruta: str) -> str:
    return f"""[ -r {C(ruta)} ] || {{ echo NOACCESIBLE; exit 0; }}
head -c {MAX_BINARIO + 1} {C(ruta)} | base64 | tr -d '\\n'; echo
"""


def script_yaml_array_password(ruta: str) -> str:
    return f"""[ -r {C(ruta)} ] || {{ echo NOACCESIBLE; exit 0; }}
grep -A0 'password:' {C(ruta)} 2>/dev/null | head -1 | sed -E 's/.*password:[[:space:]]*//' | tr -d '"' | tr -d "'"
"""


def script_yaml_apr1(ruta: str, linea: int) -> str:
    """El elemento `admin:<hash>` de la lista de basicAuth de Traefik, entero.

    `linea` ya no se usa y se queda por el formato del mapa: desde 2026-09 los
    usuarios van en lista y el elemento cambia de línea cada vez que el fichero
    crece (el 2026-11-13 estaba en la 182 y el mapa decía 163). Se guarda con
    `admin:` delante porque eso es lo que `escribir-destino.py --formato
    yaml_lista` vuelve a escribir. El nombre del tipo es histórico: hoy el hash
    es bcrypt.
    """
    return f"""[ -r {C(ruta)} ] || {{ echo NOACCESIBLE; exit 0; }}
sed -nE 's/^[[:space:]]*-[[:space:]]*"?(admin:[^"]*)"?[[:space:]]*$/\\1/p' {C(ruta)} | head -1
"""


_PY_CLAVE_JSON = 'import json,sys; d=json.load(sys.stdin); print(d.get(sys.argv[1],"NOENCONTRADO"))'


def script_docker_json_key(contenedor: str, ruta: str, clave: str) -> str:
    # La clave va como argumento de python, no dentro de su código: un nombre con comillas
    # cerraría el programa.
    return (f"docker exec -i {C(contenedor)} sh -c {C('cat ' + C(ruta))} 2>/dev/null"
            f" | python3 -c {C(_PY_CLAVE_JSON)} {C(clave)} 2>/dev/null || echo NOENCONTRADO\n")


def script_docker_php_key(contenedor: str, ruta: str, clave: str) -> str:
    return (f"docker exec -i {C(contenedor)} sh -c {C('grep -E ' + C(clave) + ' ' + C(ruta) + ' 2>/dev/null')}"
            f" | sed -E \"s/.*=>[[:space:]]*'//; s/'.*//\" | head -1\n")


# ── Tabla de captura ─────────────────────────────────────────────────────────
# CÓMO se extrae cada secreto de producción. Desde el 2026-10-09 NO se escribe
# aquí: es el campo `captura` de cada secreto en el registro, y la lista se DERIVA
# de él. Antes era una cuarta lista paralela al mapa, y divergió: healthchecks_api_key
# estaba en el mapa y no aquí, y el .env de healthchecks renderizaba vacío a tres
# saltos de la causa.
#
# Formato del campo (el de la tupla de siempre, sin el nombre):
#   [ct, tipo, ...parámetros del tipo..., fichero del vault]

def _capturas_del_mapa(mapa: dict) -> list:
    salida = []
    for seccion in ("services", "infrastructure"):
        for nombre, e in (mapa.get(seccion) or {}).items():
            c = (e or {}).get("captura") if isinstance(e, dict) else None
            if c:
                salida.append((nombre, *c))
    return salida


def _mapa() -> dict:
    return yaml.safe_load(_datos.datos().mapa.read_text()) or {}


def capturas() -> list:
    return _capturas_del_mapa(_mapa())


def capturar_por_nombre(nombre: str, solo_ct: str = None):
    """Captura un secreto por su nombre del mapa. Devuelve (valor, error).
    valor es str o lista[(ruta, contenido)] para multi_fichero.
    error es str o None."""
    c = {x[0]: x for x in capturas()}.get(nombre)
    if c is None:
        return (None, f"no hay entrada de captura para '{nombre}'")
    r = capturar_una(c, solo_ct)
    if r is None:
        return (None, "filtrado por CT")
    _, valor, dest, err = r
    if err:
        return (None, err)
    return (valor, None)


def extraer_pw_de_url(url: str) -> str:
    m = re.search(r'://[^:/]+:([^@/]+)@', url)
    return m.group(1) if m else ""


def capturar_una(c, solo_ct=None):
    """-> (nombre, valor, destino, error) o None si el filtro de CT lo deja fuera.

    Un ErrorRemoto es un error de captura, nunca un valor: sale como «FALLO» y no se escribe.
    """
    try:
        return _capturar_una(c, solo_ct)
    except ErrorRemoto as e:
        return (c[0], None, c[-1], f"ERROR: {e}")


# ── 0.5: con nodos conectados, por la orden forzada ─────────────────────────
# El nodo no ejecuta guiones (`pct exec … sh -s` se rechaza): la bóveda lee el fichero con `leer_adoptar` (dentro de
# las carpetas permitidas del nodo) y saca el valor aquí, con las mismas reglas que los guiones de arriba.

def _transporte_orden():
    """La orden forzada si el motor tiene nodos conectados; None si entra por ssh como siempre."""
    from ..conectores import elegir as _elegir
    from ..conectores import operaciones as _op
    try:
        t = _elegir.conector()
    except _op.ErrorOrden as e:
        raise ErrorRemoto(str(e)) from e
    return t if isinstance(t, _op.Orden) else None


def _leer_por_orden(t, ct: str, ruta: str) -> str | None:
    """El contenido del fichero (texto) o None si no existe. ErrorRemoto si el nodo no deja."""
    crudo = _bytes_por_orden(t, ct, ruta)
    return None if crudo is None else crudo.decode("utf-8", "surrogateescape")


def _bytes_por_orden(t, ct: str, ruta: str) -> bytes | None:
    from ..conectores import operaciones as _op
    try:
        return t.leer_adoptar(t.lugar(ct), ruta)
    except _op.NoExiste:
        return None
    except _op.ErrorOrden as e:
        raise ErrorRemoto(f"el nodo no dejó leer {ruta}: {e}") from e


def valor_env(texto: str, clave: str) -> str | None:
    """Como `script_env_key`: la primera línea `CLAVE=valor` (sin comentarios), sin una comilla doble y una simple
    en cada borde."""
    for l in texto.splitlines():
        if not l or l.startswith("#") or "=" not in l:
            continue
        n, v = l.split("=", 1)
        if n != clave:
            continue
        for q in ('"', "'"):
            v = v[:-1] if v.endswith(q) else v
            v = v[1:] if v.startswith(q) else v
        return v
    return None


def valor_entrecomillado(texto: str, clave: str) -> tuple:
    """`clave "valor"`, `clave = 'valor'`, `"clave": "valor"` -> (valor, error). Si la clave sale con valores distintos no
    se elige uno: se dice. Una expresión (`"${…}"`) o una barra de escape tampoco se interpretan: lo que se guardaría no
    sería el valor que usa el programa."""
    patron = re.compile(r"(?<![\w.-])" + re.escape(clave) + r"""["']?[ \t]*[=:]?[ \t]*(["'])(.*?)\1""")
    vistos = []
    for l in lineas(texto.replace("\r\n", "\n")):
        if l.lstrip().startswith(("#", "//", "/*", "*")):
            continue
        for m in patron.finditer(l):
            if m.group(2) not in vistos:
                vistos.append(m.group(2))
    if not vistos:
        return None, "NOENCONTRADO"
    if len(vistos) > 1:
        return None, f"«{clave}» sale con {len(vistos)} valores distintos en el fichero: no se sabe cuál es"
    if not vistos[0]:
        return None, "NOENCONTRADO"
    if "\\" in vistos[0] or "${" in vistos[0]:
        return None, f"«{clave}» no es un texto tal cual (lleva una expresión o una barra de escape): dalo de alta a mano"
    return vistos[0], None


def en_base64(datos: bytes) -> tuple:
    """Un fichero entero en una línea -> (texto, error)."""
    if not datos:
        return None, "el fichero está vacío"
    if len(datos) > MAX_BINARIO:
        return None, f"el fichero pasa de {MAX_BINARIO >> 10} KiB: no es para el vault"
    return base64.b64encode(datos).decode("ascii"), None


def valor_php(texto: str, clave: str) -> str | None:
    """Como `script_php_key`: la primera línea que casa con `clave` y tiene `=> '…'`."""
    for l in texto.splitlines():
        if re.search(clave, l):
            v = re.sub(r".*=>[ \t]*'", "", l, count=1)
            v = v.split("'", 1)[0]
            if v:
                return v
    return None


def valor_yaml_seccion(texto: str, seccion: str, campo: str) -> str | None:
    dentro = False
    for l in texto.splitlines():
        if l == seccion + ":":
            dentro = True
            continue
        if re.match(r"[a-zA-Z]", l):
            dentro = False
        if dentro and (campo + ":") in l:
            return re.sub(r"^[^:]*:[ \t]*", "", l, count=1)
    return None


def valor_yaml_pw(texto: str) -> str | None:
    for l in texto.splitlines():
        if "password:" in l:
            return re.sub(r".*password:[ \t]*", "", l, count=1).replace('"', "").replace("'", "")
    return None


def valor_yaml_apr1(texto: str) -> str | None:
    for l in texto.splitlines():
        m = re.fullmatch(r'[ \t]*-[ \t]*"?(admin:[^"]*)"?[ \t]*', l)
        if m:
            return m.group(1)
    return None


def _capturar_por_orden(c, t):
    nombre, ct, tipo, destino_fich = c[0], c[1], c[2], c[-1]

    def leer(ruta):
        texto = _leer_por_orden(t, ct, ruta)
        if texto is None:
            raise _NoAccesible()
        return texto

    try:
        if tipo in ("env_key", "env_url_pw"):
            v = valor_env(leer(c[3]), c[4])
            if v is None:
                return (nombre, None, destino_fich, "NOENCONTRADO")
            return (nombre, extraer_pw_de_url(v) if tipo == "env_url_pw" else v, destino_fich, None)
        if tipo == "fichero":
            return (nombre, leer(c[3]).replace("\r\n", "\n").replace("\r", "\n"), destino_fich, None)
        if tipo == "fichero_b64":
            crudo = _bytes_por_orden(t, ct, c[3])
            if crudo is None:
                raise _NoAccesible()
            v, error = en_base64(crudo)
            return (nombre, v, destino_fich, error)
        if tipo == "entrecomillado":
            v, error = valor_entrecomillado(leer(c[3]), c[4])
            return (nombre, v, destino_fich, error)
        if tipo == "yaml_seccion":
            v = valor_yaml_seccion(leer(c[3]), c[4], c[5])
            return (nombre, v.strip(), destino_fich, None) if v and v.strip() else \
                (nombre, None, destino_fich, f"no se pudo leer {c[5]} de la seccion {c[4]} en {c[3]}")
        if tipo in ("yaml_pw", "yaml_apr1"):
            v = valor_yaml_pw(leer(c[3])) if tipo == "yaml_pw" else valor_yaml_apr1(leer(c[3]))
            return (nombre, v.strip(), destino_fich, None) if v and v.strip() else \
                (nombre, None, destino_fich, "NOACCESIBLE")
        if tipo == "multi_fichero":
            res = []
            for ruta in c[3]:
                texto = _leer_por_orden(t, ct, ruta)
                if texto and texto.strip():
                    res.append((ruta, texto.strip()))
            return (nombre, res, destino_fich, None) if res else (nombre, None, destino_fich, "NOACCESIBLE")
    except _NoAccesible:
        return (nombre, None, destino_fich, "NOACCESIBLE")
    # docker_json y docker_php leen dentro de un contenedor: la orden forzada no lo hace sin un programa declarado.
    return (nombre, None, destino_fich,
            f"ERROR: la captura «{tipo}» no va por la orden forzada del nodo (aún solo por ssh)")


class _NoAccesible(Exception):
    pass


def _capturar_una(c, solo_ct=None):
    nombre, ct = c[0], c[1]
    if solo_ct and ct != solo_ct:
        return None
    tipo = c[2]
    destino_fich = c[-1]
    t = _transporte_orden()
    if t is not None:
        return _capturar_por_orden(c, t)

    if tipo == "env_key":
        ruta, clave = c[3], c[4]
        script = script_env_key(ruta, clave)
        raw = ejecutar_script(ct, script)
        if "NOACCESIBLE" in raw or "NOENCONTRADO" in raw:
            return (nombre, None, destino_fich, raw.strip())
        valor = raw.strip().splitlines()[-1] if raw.strip() else ""
        return (nombre, valor, destino_fich, None)

    elif tipo == "env_url_pw":
        ruta, var, rol = c[3], c[4], c[5]
        script = script_env_key(ruta, var)
        raw = ejecutar_script(ct, script)
        if "NOACCESIBLE" in raw or "NOENCONTRADO" in raw:
            return (nombre, None, destino_fich, raw.strip())
        url = raw.strip().splitlines()[-1] if raw.strip() else ""
        valor = extraer_pw_de_url(url)
        return (nombre, valor, destino_fich, None)

    elif tipo == "fichero":
        ruta = c[3]
        script = script_fichero(ruta)
        raw = ejecutar_script(ct, script)
        if "NOACCESIBLE" in raw:
            return (nombre, None, destino_fich, "NOACCESIBLE")
        # No hacer strip: sha256sum del censo hasha el fichero tal cual,
        # incluido el salto de línea final. Pero SSH puede añadir \r.
        valor = raw.replace("\r\n", "\n").replace("\r", "\n")
        # quitamos solo el \n final añadido por el canal SSH si hay dos
        if valor.endswith("\n\n"):
            valor = valor[:-1]
        return (nombre, valor, destino_fich, None)

    elif tipo == "fichero_b64":
        raw = ejecutar_script(ct, script_fichero_b64(c[3])).strip()
        if raw == "NOACCESIBLE":
            return (nombre, None, destino_fich, "NOACCESIBLE")
        try:
            v, error = en_base64(base64.b64decode(raw, validate=True))
        except (binascii.Error, ValueError):
            v, error = None, "la máquina no devolvió base64"
        return (nombre, v, destino_fich, error)

    elif tipo == "entrecomillado":
        raw = ejecutar_script(ct, script_fichero(c[3]))
        if raw.strip() == "NOACCESIBLE":
            return (nombre, None, destino_fich, "NOACCESIBLE")
        v, error = valor_entrecomillado(raw, c[4])
        return (nombre, v, destino_fich, error)

    elif tipo == "docker_json":
        cont, ruta, clave = c[3], c[4], c[5]
        script = script_docker_json_key(cont, ruta, clave)
        raw = _ssh_salida(ct, script).strip()
        if raw in ("NOENCONTRADO", ""):
            return (nombre, None, destino_fich, "NOENCONTRADO")
        return (nombre, raw, destino_fich, None)

    elif tipo == "docker_php":
        cont, ruta, clave = c[3], c[4], c[5]
        script = script_docker_php_key(cont, ruta, clave)
        raw = _ssh_salida(ct, script).strip()
        if not raw:
            return (nombre, None, destino_fich, "NOENCONTRADO")
        return (nombre, raw, destino_fich, None)

    elif tipo == "yaml_seccion":
        # Un valor bajo una seccion concreta de un YAML plano.
        #
        # Con awk y no con python-yaml: el CT 124 NO tiene el modulo yaml, y el
        # primer intento devolvia 116 caracteres identicos para los dos tokens
        # —el texto del error— que la herramienta habria guardado tan contenta.
        #
        # Y con seccion y no con un grep suelto: las dos secciones del fichero
        # comparten el nombre del campo, asi que un grep devuelve siempre el
        # primero. Es exactamente como el token de nodo1 acabó guardado como si
        # fuera el de nodo2.
        ruta, seccion, campo = c[3], c[4], c[5]
        # Sección y campo van en el entorno del awk (no en el programa) y la ruta entre
        # comillas. `index` en vez de /campo:/: el campo es un nombre literal, no una regex.
        script = (
            f"SEC={C(seccion + ':')} CAMPO={C(campo)} awk "
            "'BEGIN {sec = ENVIRON[\"SEC\"]; campo = ENVIRON[\"CAMPO\"]}\n"
            "$0==sec {f=1; next} /^[a-zA-Z]/ {f=0}\n"
            "f && index($0, campo \":\") {sub(/^[^:]*:[[:space:]]*/,\"\"); print; exit}' "
            f"{C(ruta)} 2>/dev/null || echo NOACCESIBLE\n"
        )
        raw = ejecutar_script(ct, script)
        if "NOACCESIBLE" in raw or not raw.strip():
            return (nombre, None, destino_fich,
                    f"no se pudo leer {campo} de la seccion {seccion} en {ruta}")
        return (nombre, raw.strip(), destino_fich, None)

    elif tipo == "yaml_pw":
        ruta = c[3]
        script = script_yaml_array_password(ruta)
        raw = ejecutar_script(ct, script)
        if "NOACCESIBLE" in raw or not raw.strip():
            return (nombre, None, destino_fich, raw.strip() or "NOACCESIBLE")
        return (nombre, raw.strip(), destino_fich, None)

    elif tipo == "yaml_apr1":
        ruta, linea = c[3], c[4]
        script = script_yaml_apr1(ruta, linea)
        raw = ejecutar_script(ct, script)
        if "NOACCESIBLE" in raw or not raw.strip():
            return (nombre, None, destino_fich, raw.strip() or "NOACCESIBLE")
        return (nombre, raw.strip(), destino_fich, None)

    elif tipo == "multi_fichero":
        rutas = c[3]
        resultados = []
        for ruta in rutas:
            script = script_fichero(ruta)
            raw = ejecutar_script(ct, script)
            if "NOACCESIBLE" not in raw and raw.strip():
                resultados.append((ruta, raw.strip()))
        if not resultados:
            return (nombre, None, destino_fich, "NOACCESIBLE")
        return (nombre, resultados, destino_fich, None)

    return None


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if "--huella" in args:
        return _main_huella()
    if "--importar" in args:
        return _main_importar()
    if "--comparar" in args:
        return _main_comparar()
    escribir = "--escribir" in args
    solo_ct = None
    for a in args:
        if a.startswith("--ct="):
            solo_ct = a.split("=")[1]
        if a == "--ct" and args.index(a) + 1 < len(args):
            solo_ct = args[args.index(a) + 1]
    # --secreto NOMBRE (se puede repetir): solo esas entradas. La bóveda adopta variables de un CT
    # sin volver a capturar las demás de ese CT: si una de ellas cambió en la máquina, no debe
    # impedir importar las nuevas (0.9.7).
    solo_secretos = {args[i + 1] for i, a in enumerate(args) if a == "--secreto" and i + 1 < len(args)}

    d = _datos.datos()
    sops_dir = d.servicios.parent

    # NO se comprueba que el vault viejo esté abierto, y es deliberado: este
    # script captura de PRODUCCIÓN y escribe en vault/sops/. No lee un solo
    # byte de secrets/. Exigir el vault abierto obligaba a dejar el material
    # en claro en disco sin necesidad — justo lo que la migración retira, y
    # justo lo que la copia a PBS de las 04:30 se llevaría con keep-all=1.
    if not sops_dir.exists():
        sys.exit(f"No existe {sops_dir}: el vault vigente vive en vault/sops/. ¿Clon incompleto?")

    mapa = _mapa()
    capturas_del_mapa = _capturas_del_mapa(mapa)

    # ── Coherencia entre el mapa y CAPTURAS ──────────────────────────────────
    # La lista de capturas se deriva del registro, pero cada secreto necesita
    # `captura` para saber CÓMO se extrae. Un secreto con origen y sin `captura`
    # no se puede capturar: se dice aquí, ruidosamente, en vez de que el render
    # falle tres saltos más tarde sin decir por qué.
    en_capturas = {c[0] for c in capturas_del_mapa}
    faltan_en_capturas = []
    for sec in ("services", "infrastructure"):
        for n, ent in (mapa.get(sec) or {}).items():
            org = ent.get("origen") or {}
            if org.get("fichero") or not org.get("clave") or org.get("clave") == "-":
                continue          # está en el vault viejo, o no es un secreto
            if n not in en_capturas:
                faltan_en_capturas.append((n, org.get("ct") or org.get("vm") or "?"))
    if faltan_en_capturas:
        print(f"\n  {ROJO}El mapa declara secretos sin campo `captura` (no se sabe extraerlos):{FIN_}")
        for n, ct in faltan_en_capturas:
            print(f"    {n:<38} guest {ct}")
        print(f"  {AMAR}Añade `captura: [ct, tipo, ...]` a su entrada del mapa, o el")
        print(f"  render del servicio fallará sin decir por qué.{FIN_}\n")

    esperadas = {}
    for sec in ("services", "infrastructure"):
        for n, ent in (mapa.get(sec) or {}).items():
            org = ent.get("origen") or {}
            if org.get("huella"):
                esperadas[n] = str(org["huella"])

    capturados = {"services": {}, "infrastructure": {}}
    ok = fallo = 0

    print(f"\n{'═'*72}\n  Captura de secretos desde producción\n{'═'*72}")

    for c in capturas_del_mapa:
        nombre = c[0]
        if solo_secretos and nombre not in solo_secretos:
            continue
        ct = c[1]
        r = capturar_una(c, solo_ct)
        if r is None:
            continue
        nombre, valor, dest, err = r

        if err:
            print(f"  {ROJO}FALLO   {FIN_} {nombre:<38} CT{ct}  {err}")
            fallo += 1
            continue
        if valor is None or (isinstance(valor, str) and not valor):
            print(f"  {ROJO}VACÍO   {FIN_} {nombre:<38} CT{ct}")
            fallo += 1
            continue

        huella = h(valor) if isinstance(valor, str) else h(valor[0][1])
        esp = esperadas.get(nombre)
        # Para ficheros, comparar también sin el salto de línea final
        # (sha256sum del censo incluye el \n final del fichero)
        huella_stripped = h(valor.rstrip("\n")) if isinstance(valor, str) else h(valor[0][1].rstrip("\n"))
        if esp and len(esp) == LONGITUD_HMAC:
            coincide, forma = coincide_huella(esp, valor, _huellas.cargar_pimienta())
            if coincide:
                print(f"  {VERDE}OK      {FIN_} {nombre:<38} CT{ct}  {esp}  (con pimienta)")
                ok += 1
                capturados[dest][nombre] = valor
            else:
                motivo = "sin pimienta: no se puede comprobar" if forma == "hmac-sin-pimienta" else "distinta"
                print(f"  {AMAR}HUELLA≠ {FIN_} {nombre:<38} CT{ct}  {motivo} (huella con pimienta)")
                fallo += 1
        elif esp and (huella == esp or huella_stripped == esp):
            marca = f"{huella_stripped}" if huella_stripped == esp and huella != esp else f"{huella}"
            print(f"  {VERDE}OK      {FIN_} {nombre:<38} CT{ct}  {marca}  {len(valor) if isinstance(valor, str) else len(valor[0][1])} car.")
            ok += 1
            capturados[dest][nombre] = valor
        elif esp:
            print(f"  {AMAR}HUELLA≠ {FIN_} {nombre:<38} CT{ct}  capturado={huella} esperada={esp}")
            fallo += 1
        elif escribir:
            # Sin huella declarada no hay forma de saber si lo capturado es el secreto o
            # una respuesta cualquiera. Con --escribir, eso no entra en el vault.
            print(f"  {ROJO}SIN HUELLA{FIN_} {nombre:<38} CT{ct}  el mapa no declara origen.huella: no se escribe")
            fallo += 1
        else:
            print(f"  {GRIS}SIN ESP {FIN_} {nombre:<38} CT{ct}  {huella}  {len(valor) if isinstance(valor, str) else len(valor[0][1])} car.")
            ok += 1
            capturados[dest][nombre] = valor

    print(f"\n{'─'*72}")
    print(f"  capturados: {ok} · fallos: {fallo}")

    if not escribir:
        print("\n  Informe únicamente. Añade --escribir para guardar los valores.")
        return 1 if fallo else 0

    if fallo:
        print(f"  {ROJO}No se escribe nada con fallos pendientes.{FIN_}")
        return 1

    # ── Escritura ────────────────────────────────────────────────────────────
    # FUSIONAR, NUNCA TRUNCAR.
    #
    # La versión anterior hacía  path.open("w")  y escribía solo lo capturado.
    # Con --ct 124 eso dejaba el fichero con 6 secretos y BORRABA los otros
    # cuarenta y tantos, además de dejarlos en claro. El daño no se veía hasta
    # el siguiente render, y para entonces el fichero cifrado ya no existía.
    #
    # Ahora se descifra lo que hay, se fusiona, y se vuelve a cifrar. Si no se
    # puede descifrar —en la VM 111 solo está la clave 'operador', así que
    # infrastructure.sops.yaml NO se abre aquí— se aborta sin tocar nada.
    for destino, nuevos in capturados.items():
        if not nuevos:
            continue
        path = d.servicios if destino == "services" else d.infra
        if not fusionar_y_cifrar(path, nuevos, destino):
            # Esto es verdad en todos los casos: el fichero solo se reemplaza cuando ya está cifrado.
            print(f"  {GRIS}{path.name} no se ha modificado.{FIN_}")
            return 1

    print(f"\n  {VERDE}Hecho. Los ficheros quedan cifrados.{FIN_}")
    return 0


def fusionar_y_cifrar(path, nuevos: dict, destino: str) -> bool:
    """Mete 'nuevos' en el fichero SOPS conservando todo lo que ya tenía."""
    existente = {}

    if path.exists() and path.stat().st_size > 0:
        crudo = path.read_text(errors="replace")
        if "ENC[" in crudo or "sops:" in crudo:
            r = subprocess.run(["sops", "-d", str(path)],
                               capture_output=True, text=True, timeout=30)
            if r.returncode != 0:
                print(f"\n  {ROJO}No se puede descifrar {path.name}.{FIN_}")
                print(f"  {AMAR}Sin descifrarlo no se puede fusionar, y sobrescribirlo")
                print(f"  destruiría lo que ya guarda. Hace falta la clave que lo abre.{FIN_}")
                print(f"  {GRIS}{r.stderr.strip()[:200]}{FIN_}")
                return False
            texto = r.stdout
        else:
            texto = crudo
        existente = _parsear(texto, destino)

    # Normalizar ANTES de fusionar. Las claves ya guardadas están en
    # MAYÚSCULAS (así las escribe _serializar) y los nombres capturados vienen
    # en minúsculas desde el mapa. Sin normalizar, el dict se queda con las dos
    # variantes y el fichero acaba con la misma clave repetida dos veces —
    # comprobado: GRAFANA_ADMIN_PW y compañía salieron duplicadas.
    if destino == "services":
        existente = {k.upper(): v for k, v in existente.items()}
        nuevos = {k.upper(): v for k, v in nuevos.items()}

    malos = _validar({**existente, **nuevos}, destino)
    if malos:
        print(f"\n  {ROJO}Valores MULTILINEA en un fichero .env: {', '.join(malos)}{FIN_}")
        print(f"  {AMAR}services solo admite una linea por valor. Muevelos a")
        print(f"  infrastructure en ops/vault-mapa.yaml y vuelve a capturar.{FIN_}")
        print(f"  {GRIS}No se ha tocado {path.name}.{FIN_}")
        return False

    combinado = dict(existente)
    pisados = [k for k in nuevos if k in existente]
    combinado.update(nuevos)

    print(f"\n  {GRIS}{path.name}: {len(existente)} existentes + "
          f"{len(nuevos)} capturados = {len(combinado)}"
          f"{f' ({len(pisados)} actualizados)' if pisados else ''}{FIN_}")

    motivo = _cifrar.guardar(path, _serializar(combinado, destino), _datos.datos().raiz)
    if motivo:
        print(f"  {ROJO}FALLO AL CIFRAR {path.name}: {motivo}{FIN_}")
        return False
    return True


def _parsear(texto: str, destino: str) -> dict:
    if destino == "services":
        d = {}
        for l in lineas(texto):
            # Se decide con la linea recortada, se parte la original: recortar
            # la linea entera borra los espacios finales del valor.
            if not l.strip() or l.strip().startswith("#") or "=" not in l:
                continue
            k, v = l.split("=", 1)
            d[k.strip()] = v
        return d
    return yaml.safe_load(texto) or {}


def _expandir_multifichero(d: dict) -> dict:
    """Un secreto que son VARIOS ficheros se guarda como una clave por fichero.

    vault-poblar.py ya lo hacia asi (nombre_fichero: contenido) y este script
    lo volcaba como una lista de listas de YAML. Dos formatos para el mismo
    dato en el mismo fichero: al fusionar convivian los dos y el render cogia
    uno u otro segun el orden. Se unifica en el formato de vault-poblar."""
    fuera = {}
    for nombre, valor in d.items():
        if isinstance(valor, list):
            for ruta, contenido in valor:
                clave = f"{nombre}_{pathlib.Path(ruta).name}".replace(".", "_").replace("-", "_")
                fuera[clave] = contenido
        else:
            fuera[nombre] = valor
    return fuera


def _validar(d: dict, destino: str) -> list:
    """Devuelve los nombres que NO caben en el destino.

    La regla del mapa es explicita: services es un .env y solo admite valores
    de UNA linea; lo multilinea va a infrastructure. Sin esta comprobacion, un
    valor con saltos —las cookies de Instagram en formato Netscape— se escribe
    igual, sops falla al cifrar por formato dotenv invalido, y el fichero se
    queda EN CLARO. Paso de verdad el 2026-08-23."""
    if destino != "services":
        return []
    # Solo importan los saltos INTERNOS. Un fichero de token acaba en \n casi
    # siempre —un token de PVE son 36 caracteres mas el salto— y eso no lo hace
    # multilinea. Rechazarlo bloqueaba capturas legitimas.
    return [k for k, v in d.items()
            if isinstance(v, str) and ("\n" in v.rstrip("\n") or tiene_separador_raro(v.rstrip("\r\n")))]


def _serializar(d: dict, destino: str) -> str:
    if destino != "services":
        d = _expandir_multifichero(d)
    if destino == "services":
        # Normalizar AQUI tambien, no solo en fusionar_y_cifrar: si el dict
        # llega con 'clave' y 'CLAVE', escribir k.upper() produce la misma
        # clave dos veces en el fichero. Gana la ultima, como en un .env.
        norm = {}
        for k, v in d.items():
            # El salto final se quita al guardar: un .env no puede llevarlo.
            # Quien despliegue un fichero de token debe volver a anadirlo.
            norm[k.upper()] = v.rstrip("\r\n") if isinstance(v, str) else v
        cab = "# Cifrado con SOPS. Ver .sops.yaml para los destinatarios.\n"
        return cab + "".join(f"{k}={v}\n" for k, v in sorted(norm.items()))

    # YAML: yaml.safe_dump se encarga del entrecomillado. La version anterior
    # hacía f'{n}: "{v}"' a mano, que se rompe con cualquier valor que lleve
    # una comilla dentro.
    # Subclase propia. La version anterior hacia
    #   volcador = yaml.SafeDumper; volcador.add_representer(...)
    # que NO crea una copia: muta la clase global del proceso, asi que
    # cualquier otro yaml.safe_dump del mismo proceso heredaba el representer.
    class _Volcador(yaml.SafeDumper):
        pass

    def _multilinea(dumper, data):
        estilo = "|" if "\n" in data else None
        return dumper.represent_scalar("tag:yaml.org,2002:str", data, style=estilo)

    _Volcador.add_representer(str, _multilinea)
    return yaml.dump(d, Dumper=_Volcador, default_flow_style=False,
                     allow_unicode=True, sort_keys=True)


if __name__ == "__main__":
    sys.exit(main())
