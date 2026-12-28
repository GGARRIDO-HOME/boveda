"""Los despliegues del registro (`despliegues:` de ops/vault-mapa.yaml), en Python puro.

Lo comparten el registro (que lo lee el desplegador) y la web (que valida el
programa que acaba de editar). Por eso no importa nada del motor: la web no
puede cargar código del motor (tests/test_motor_nucleo.py, «el motor no entra
en el proceso de la web»).

Campos del esquema 1 (docs/ESQUEMA.md):
  ct, env, unidad, secundario   — los de siempre.
  reinicio                      — compose (por defecto), systemd, kubernetes o ninguno.
  prueba_funcional              — solo en programas: HTTP dentro del CT, contra loopback.
Sin los campos opcionales el comportamiento es el de siempre.
"""
import re

NOMBRE_OK = re.compile(r"^[a-z0-9][a-z0-9-]*$")
# Sin guion inicial: el deployer la usa sin comillas (`systemctl restart $unidad`) y
# `--help` pasaría por una unidad (revisión de la bóveda v1, 2026-11-04).
UNIDAD_OK = re.compile(r"^[A-Za-z0-9@_][A-Za-z0-9@_.-]*$")
REINICIOS = ("compose", "systemd", "kubernetes", "ninguno")
# 0.15.0: el .env de un servicio que corre en Kubernetes es un Secret: /kubernetes/ESPACIO/SECRET, en la máquina que tiene
# `kubectl` (docs/KUBERNETES.md). La misma forma que `orden_forzada.RUTA_KUBERNETES`.
RAIZ_KUBERNETES = "/kubernetes/"
SECRET_OK = re.compile(r"/kubernetes/[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?/[a-z0-9](?:[a-z0-9.-]{0,180}[a-z0-9])?")
PRUEBA_CLAVES = ("tipo", "url", "espera", "timeout")
# Solo loopback: la prueba la lanza el desplegador DENTRO del guest (pct exec), así
# que la web nunca hace la petición y no hay SSRF desde el host ni desde la web.
PRUEBA_URL_OK = re.compile(r"^http://(?:127\.0\.0\.1|localhost)(?::[0-9]{1,5})?(?:/[A-Za-z0-9._~%/-]*)?$")
RUTA_MALA = set("*?[]'\"$` \\\n\r\0")
# 0.4.15: un programa puede vivir en una máquina con nombre de `topologia` (docs/MAQUINAS.md), no solo en un CT. La
# misma forma que acepta la web (seguridad.MAQUINA); que esté declarada lo comprueba quien conoce boveda.yaml.
MAQUINA_OK = re.compile(r"[a-z][a-z0-9.-]{0,62}")


def destino_ok(ct) -> bool:
    """Un CT (entero positivo, no booleano) o el nombre de una máquina."""
    if isinstance(ct, bool):
        return False
    return (isinstance(ct, int) and ct > 0) or (isinstance(ct, str) and bool(MAQUINA_OK.fullmatch(ct)))


class ErrorDespliegues(ValueError):
    pass


def prueba(nombre: str, pf) -> dict:
    """`prueba_funcional` de un programa, normalizada."""
    if not isinstance(pf, dict):
        raise ErrorDespliegues(f"{nombre}: `prueba_funcional` de un programa es un diccionario "
                               f"({', '.join(PRUEBA_CLAVES)})")
    sobra = sorted(str(k) for k in pf if k not in PRUEBA_CLAVES)
    if sobra:
        raise ErrorDespliegues(f"{nombre}: `prueba_funcional` no admite {', '.join(sobra)}")
    if pf.get("tipo") != "http":
        raise ErrorDespliegues(f"{nombre}: `prueba_funcional.tipo` tiene que ser http")
    url = pf.get("url")
    if not isinstance(url, str) or len(url) > 200 or not PRUEBA_URL_OK.match(url):
        raise ErrorDespliegues(f"{nombre}: `prueba_funcional.url` tiene que ser http://127.0.0.1 o localhost, "
                               f"con puerto y ruta sin comillas, $ ni espacios: {url!r}")
    puerto = re.search(r":([0-9]+)", url.split("//", 1)[1].split("/", 1)[0])
    if puerto and not 1 <= int(puerto.group(1)) <= 65535:
        raise ErrorDespliegues(f"{nombre}: `prueba_funcional.url` con un puerto que no existe")
    espera = pf.get("espera", 200)
    if not (isinstance(espera, int) and not isinstance(espera, bool) and 100 <= espera <= 599):
        raise ErrorDespliegues(f"{nombre}: `prueba_funcional.espera` es un código HTTP (100 a 599)")
    timeout = pf.get("timeout", 15)
    if not (isinstance(timeout, int) and not isinstance(timeout, bool) and 1 <= timeout <= 60):
        raise ErrorDespliegues(f"{nombre}: `prueba_funcional.timeout` son segundos (1 a 60)")
    return {"tipo": "http", "url": url, "espera": espera, "timeout": timeout}


def _kubernetes(nombre: str, e: dict, env: str, reinicio: str) -> None:
    if not SECRET_OK.fullmatch(env):
        raise ErrorDespliegues(f"{nombre}: con `reinicio: kubernetes`, `env` es /kubernetes/ESPACIO/SECRET: {env!r}")
    if reinicio not in ("kubernetes", "ninguno"):
        raise ErrorDespliegues(f"{nombre}: un Secret de Kubernetes lleva `reinicio: kubernetes` (o `ninguno`)")
    if not isinstance(e["ct"], str):
        raise ErrorDespliegues(f"{nombre}: `ct` es la máquina de «Destinos» donde está kubectl, no un número")
    if e.get("unidad") is not None:
        raise ErrorDespliegues(f"{nombre}: `unidad` no tiene sentido en Kubernetes: se reinicia lo que usa el Secret")


def normalizar(crudo) -> dict:
    """La sección `despliegues` tal como está en el registro -> {nombre: {ct, env,
    secundario, unidad, reinicio, prueba}} en el orden del mapa. Lanza ErrorDespliegues."""
    if isinstance(crudo, dict) and not crudo:
        return {}       # 0.4.13: `despliegues: {}` es un registro sin programas (p. ej. tras retirar el último)
    if not isinstance(crudo, dict):
        raise ErrorDespliegues("el mapa no tiene sección `despliegues`")
    salida, principal, secundario, ficheros = {}, {}, {}, {}
    for nombre, e in crudo.items():
        if not NOMBRE_OK.match(str(nombre)):
            raise ErrorDespliegues(f"nombre de servicio inválido: {nombre!r}")
        if not isinstance(e, dict) or not destino_ok(e.get("ct")):
            raise ErrorDespliegues(f"{nombre}: falta `ct` (un CT o el nombre de una máquina de boveda.yaml)")
        env = e.get("env")
        if not isinstance(env, str) or not env.startswith("/") or any(c in env for c in RUTA_MALA):
            raise ErrorDespliegues(f"{nombre}: `env` tiene que ser una ruta absoluta sin comodines ni comillas: {env!r}")
        unidad = e.get("unidad")
        if unidad is not None and not UNIDAD_OK.match(str(unidad)):
            raise ErrorDespliegues(f"{nombre}: `unidad` inválida: {unidad!r}")
        reinicio = e.get("reinicio", "compose")
        if reinicio not in REINICIOS:
            raise ErrorDespliegues(f"{nombre}: `reinicio` tiene que ser uno de {', '.join(REINICIOS)}: {reinicio!r}")
        if env.startswith(RAIZ_KUBERNETES) or reinicio == "kubernetes":
            _kubernetes(nombre, e, env, reinicio)
        if reinicio == "ninguno" and unidad is not None:
            raise ErrorDespliegues(f"{nombre}: `unidad` no tiene sentido con `reinicio: ninguno`")
        pf = prueba(nombre, e["prueba_funcional"]) if "prueba_funcional" in e else None
        if pf is not None and reinicio == "ninguno":
            raise ErrorDespliegues(f"{nombre}: una `prueba_funcional` necesita un reinicio: el proceso que prueba "
                                   f"tiene que haber cargado el .env nuevo")
        # 0.8.7: un CT tiene un programa principal (el del healthcheck y el --rollback) y tantos secundarios como
        # ficheros haga falta entregar en él; antes, uno solo. Lo que no puede haber es dos programas que escriban el
        # mismo fichero: el segundo pisaría al primero en cada entrega.
        es_sec = bool(e.get("secundario", False))
        if (e["ct"], env) in ficheros:
            raise ErrorDespliegues(f"CT {e['ct']}: {ficheros[(e['ct'], env)]} y {nombre} escriben el mismo "
                                   f"fichero {env}")
        ficheros[(e["ct"], env)] = nombre
        if es_sec:
            secundario.setdefault(e["ct"], []).append(nombre)
        elif e["ct"] in principal:
            raise ErrorDespliegues(f"CT {e['ct']}: dos servicios principales ({principal[e['ct']]} y {nombre}); "
                                   f"marca uno como `secundario: true`")
        else:
            principal[e["ct"]] = nombre
        salida[nombre] = {"ct": e["ct"], "env": env, "secundario": es_sec, "unidad": unidad,
                          "reinicio": reinicio, "prueba": pf}
    for ct, nombres in secundario.items():
        if ct not in principal:
            raise ErrorDespliegues(f"{nombres[0]} es secundario en el CT {ct}, pero ese CT no tiene servicio principal")
    return salida
