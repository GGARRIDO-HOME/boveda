"""El registro de la bóveda: qué secretos hay, dónde vive cada uno y qué
servicio vive en qué guest con qué .env.

Trasladado de las herramientas de antes (`ops/lib/registro.py`, paso 2a). Lo de `despliegues`
es tal cual; lo nuevo es `validar`, que comprueba el registro entero contra el
esquema 1 (docs/ESQUEMA.md), y que la ruta del mapa sale de `boveda.motor.datos`.

POR QUÉ EXISTE `despliegues` (fase 0 del plan de la bóveda, 2026-10-09): ese
dato estaba repetido en CT_SVC/CT_RUTA/CT_SVC2/CT_RUTA2/UNIDAD de
desplegar-secretos.sh y en SERVICIOS de vault-ensayo.py, y comprobar-coherencia
existía para cazar cuándo divergían. Ahora vive en la sección `despliegues` del
registro y todo lo demás lo DERIVA de aquí.

    python -m boveda.motor.registro --bash      # asignaciones para el deployer
    python -m boveda.motor.registro --ensayo    # nombre ct ruta, una por línea
    python -m boveda.motor.registro --rutas     # rutas de .env, ordenadas
    python -m boveda.motor.registro --validar   # el registro entero contra el esquema 1

Si el registro tiene un error, sale con 1 y no imprime nada por stdout: el
deployer hace `eval` de esta salida y una tabla a medias desplegaría a medias.
"""
from __future__ import annotations

import pathlib
import re
import shlex
import sys

from .. import despliegues as _desp
from . import datos as _datos

ESQUEMA = 1
SECRETO_OK = re.compile(r"^[a-z0-9][a-z0-9_]*\Z")
NODO_OK = re.compile(r"^[a-z][a-z0-9-]{0,62}\Z")
MODO_FICHERO_OK = re.compile(r"^0[0-7]{3}\Z")
DUENO_OK = re.compile(r"^[a-z_][a-z0-9_-]{0,31}\Z")
BASE_OK = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_-]{0,62}\Z")
# Campos de un destino que acaban DENTRO de órdenes remotas (verificación,
# ensayo, escritores) que corren como root en el guest. Hasta el 2026-11-14 el
# esquema solo rechazaba saltos de línea, y una comilla o un `$` en `fichero` o
# `var` habría ejecutado lo que siguiera (heredado del motor viejo; el traslado
# del 3a lo encontró). Son los juegos de caracteres de los escritores, que ya
# cubrían todo el registro real.
RUTA_DESTINO_OK = re.compile(r"^/[A-Za-z0-9_./@+-]+\Z")
VAR_OK = re.compile(r"^[A-Za-z0-9_.:=@+-]+\Z")
SECCION_OK = re.compile(r"^[A-Za-z0-9_.-]+\Z")
SERVICIO_OK = re.compile(r"^[a-z0-9][a-z0-9_-]*\Z")
MODOS_ROTACION = ("interna", "externa", "postgres", "mysql", "no_rotar", "derivada", "manual")
FORMATOS = ("fichero", "pem", "env_ml", "yaml", "yaml_lista", "php", "postfix_sasl", "postgres_fila",
            "clave_ssh", "authorized_keys", "wireguard", "wireguard_par")
# 0.7.3: los formatos que solo valen para un secreto con `tipo` (y cuál), y lo que llevan.
FORMATOS_DE_TIPO = {"clave_ssh": "ssh", "authorized_keys": "ssh", "wireguard": "wireguard",
                    "wireguard_par": "wireguard"}
FICHERO_ENTERO = ("fichero", "pem", "clave_ssh")       # los que fijan modo y dueño
USUARIO_SSH_OK = re.compile(r"^[a-z_][a-z0-9_.-]{0,31}\Z")
SECCIONES_SECRETOS = ("services", "infrastructure")
SECCIONES_LISTA = ("por_revocar", "fuera_de_alcance", "falsos_positivos")
SECCIONES = ("esquema", *SECCIONES_SECRETOS, "en_base_de_datos", *SECCIONES_LISTA, "despliegues")
RUTA_MALA = set("*?[]'\"$` \\\n\r\0")


class ErrorRegistro(Exception):
    pass


def claves_repetidas(texto: str) -> list:
    """[(ruta, clave, línea primera, línea que vale)] de cada clave escrita dos veces en el mismo sitio del YAML. PyYAML
    se queda con la última sin decirlo: un `destinos` repetido borra de la vista los destinos del primero (auditoría
    2026-12)."""
    import yaml
    salida = []

    def mirar(nodo, ruta):
        if isinstance(nodo, yaml.MappingNode):
            vistas: dict = {}
            for k, v in nodo.value:
                nombre = str(k.value)
                if nombre in vistas:
                    salida.append(("/".join(ruta), nombre, vistas[nombre], k.start_mark.line + 1))
                vistas[nombre] = k.start_mark.line + 1
                mirar(v, (*ruta, nombre))
        elif isinstance(nodo, yaml.SequenceNode):
            for x in nodo.value:
                mirar(x, ruta)

    mirar(yaml.compose(texto, Loader=yaml.SafeLoader), ())
    return salida


def _mapa(mapa: pathlib.Path | None) -> pathlib.Path:
    return mapa or _datos.datos().mapa


def _leer(mapa: pathlib.Path | None) -> dict:
    import yaml
    try:
        crudo = yaml.safe_load(_mapa(mapa).read_text())
    except yaml.YAMLError as e:
        raise ErrorRegistro(f"el registro no es YAML válido: {e}") from None
    if crudo is None:
        return {}
    if not isinstance(crudo, dict):
        raise ErrorRegistro("el registro tiene que ser un diccionario")
    return crudo


def _despliegues(datos: dict) -> dict:
    """La sección `despliegues` validada. La regla vive en boveda/despliegues.py, que
    también usa la web; aquí solo cambia la excepción."""
    try:
        return _desp.normalizar(datos.get("despliegues"))
    except _desp.ErrorDespliegues as e:
        raise ErrorRegistro(str(e)) from None


def despliegues(mapa: pathlib.Path | None = None) -> dict:
    """-> {nombre: {ct, env, secundario, unidad, reinicio, prueba}} en el orden del mapa, validado."""
    return _despliegues(_leer(mapa))


def reinicia_el_dueno(mapa: pathlib.Path | None = None) -> set:
    """0.16.1: {(ct, servicio)} con `reinicio: ninguno`. La bóveda escribe su .env y no lo reinicia: hasta que lo haga su dueño
    sigue con el valor anterior, y eso no es un fallo de quien rota."""
    return {(str(e["ct"]), n) for n, e in despliegues(mapa).items() if e["reinicio"] == "ninguno"}


def tablas_deployer(mapa: pathlib.Path | None = None) -> dict:
    """Las tablas de bash del desplegador. 0.8.7: con varios secundarios en un CT, CT_SVC2/CT_RUTA2 dan el primero;
    todos están en secundarios_por_ct()."""
    d = despliegues(mapa)
    t = {"CT_SVC": {}, "CT_RUTA": {}, "CT_SVC2": {}, "CT_RUTA2": {}, "UNIDAD": {}}
    for nombre, e in d.items():
        ct = str(e["ct"])
        if e["secundario"]:
            t["CT_SVC2"].setdefault(ct, nombre)
            t["CT_RUTA2"].setdefault(ct, e["env"])
        else:
            t["CT_SVC"][ct] = nombre
            t["CT_RUTA"][ct] = e["env"]
        if e["unidad"]:
            t["UNIDAD"][nombre] = e["unidad"]
    return t


def secundarios_por_ct(mapa: pathlib.Path | None = None) -> dict:
    """0.8.7: CT -> [(programa, ruta)] de sus secundarios, en el orden del mapa."""
    s = {}
    for nombre, e in despliegues(mapa).items():
        if e["secundario"]:
            s.setdefault(str(e["ct"]), []).append((nombre, e["env"]))
    return s


def bash(mapa: pathlib.Path | None = None) -> str:
    t = tablas_deployer(mapa)
    lineas = ["declare -A CT_SVC CT_RUTA CT_SVC2 CT_RUTA2 UNIDAD"]
    for tabla, filas in t.items():
        for clave, valor in filas.items():
            lineas.append(f"{tabla}[{shlex.quote(clave)}]={shlex.quote(valor)}")
    return "\n".join(lineas)


def servicios_ensayo(mapa: pathlib.Path | None = None) -> list:
    return [(n, e["ct"], e["env"]) for n, e in despliegues(mapa).items()]


def rutas_env(mapa: pathlib.Path | None = None) -> list:
    return sorted({e["env"] for e in despliegues(mapa).values()})


# ── esquema 1: el registro entero ────────────────────────────────────────────

def _destino(donde: str, d) -> list[str]:
    if not isinstance(d, dict):
        return [f"{donde}: un destino tiene que ser un diccionario"]
    p = []
    if "destino" in d:
        # 0.7.2: el diseño proponía `destino:` como sinónimo de `ct:`. Se descartó (docs/DISENO-0.7.md, «Decisiones
        # tomadas»): veinte lectores del mapa miran `ct`, y uno que no conociera el sinónimo dejaría ese destino sin
        # entregar ni rotar sin decir nada. Se rechaza con el motivo, para que nadie lo escriba creyendo que vale.
        p.append(f"{donde}: `destino:` no existe en el mapa; escribe `ct:` con el número del CT o el nombre de la "
                 "máquina (vale para los dos)")
    ct = d.get("ct")
    if ct is not None and not ((isinstance(ct, int) and not isinstance(ct, bool) and ct > 0)
                               or (isinstance(ct, str) and NODO_OK.match(ct))):
        p.append(f"{donde}: `ct` es un número de guest o el nombre de un nodo: {ct!r}")
    formato = d.get("formato")
    if formato is not None and formato not in FORMATOS:
        p.append(f"{donde}: formato desconocido {formato!r} (los hay: {', '.join(FORMATOS)})")
    for campo in ("var", "servicio", "plantilla", "seccion", "clave", "escritura", "nota"):
        if campo in d and not isinstance(d[campo], str):
            p.append(f"{donde}: `{campo}` tiene que ser texto")
    for campo, patron in (("var", VAR_OK), ("clave", VAR_OK), ("seccion", SECCION_OK), ("servicio", SERVICIO_OK)):
        if isinstance(d.get(campo), str) and not patron.match(d[campo]):
            p.append(f"{donde}: `{campo}` con caracteres no permitidos (ni comillas, ni $, ni espacios): {d[campo]!r}")
    fichero = d.get("fichero")
    # En el esquema 1 `fichero` dice tres cosas (docs/ESQUEMA.md): una ruta, el
    # nombre de la base en `postgres_fila`, y una descripción cuando la
    # escritura es a mano. Cada una se comprueba como lo que es.
    manual = str(d.get("escritura") or "").startswith("manual")
    if fichero is not None:
        if not isinstance(fichero, str) or not fichero or set(fichero) & set("\n\r\0"):
            p.append(f"{donde}: `fichero` tiene que ser texto de una línea")
        elif formato == "postgres_fila":
            if not BASE_OK.match(fichero):
                p.append(f"{donde}: en postgres_fila `fichero` es el nombre de la base: {fichero!r}")
        elif formato == "authorized_keys":
            if not USUARIO_SSH_OK.match(fichero):
                p.append(f"{donde}: en authorized_keys `fichero` es el usuario cuyas claves se gestionan: {fichero!r}")
        elif not manual and (not RUTA_DESTINO_OK.match(fichero) or ".." in fichero.split("/")):
            p.append(f"{donde}: `fichero` tiene que ser una ruta absoluta sin comillas, $, espacios ni `..` "
                     f"(o `escritura: manual…`): {fichero!r}")
    modo = d.get("modo")
    if modo is not None and not (isinstance(modo, str) and MODO_FICHERO_OK.match(modo)):
        p.append(f"{donde}: `modo` es un modo octal entre comillas, como '0600': {modo!r}")
    dueno = d.get("dueno")
    if dueno is not None:
        if not (isinstance(dueno, str) and DUENO_OK.match(dueno)):
            p.append(f"{donde}: `dueno` es un usuario de sistema (minúsculas, cifras, _ y -): {dueno!r}")
        elif formato not in FICHERO_ENTERO:
            p.append(f"{donde}: `dueno` solo vale en un fichero entero (formato fichero, pem o clave_ssh)")
    if formato in ("authorized_keys", "wireguard_par", "clave_ssh", "wireguard") and not fichero:
        p.append(f"{donde}: el formato {formato} necesita `fichero`")
    if formato == "wireguard_par" and not (isinstance(d.get("clave"), str) and d["clave"]):
        p.append(f"{donde}: wireguard_par necesita `clave`: la marca del [Peer] (`# boveda: CLAVE`)")
    if formato in ("authorized_keys", "clave_ssh", "wireguard") and d.get("clave"):
        p.append(f"{donde}: el formato {formato} no lleva `clave`")
    if formato == "authorized_keys" and "dentro" in d:
        p.append(f"{donde}: authorized_keys no va dentro de un contenedor")
    if formato is None and ct is not None and "var" not in d and "fichero" not in d:
        p.append(f"{donde}: un destino .env necesita `var`")
    return p


def _derivada(donde: str, e: dict) -> list[str]:
    """`herramienta` y `usuario` solo tienen sentido en una `derivada` con basicAuth.

    Sin `herramienta` una derivada sigue siendo lo que era (se dan los pasos, no se
    genera): el mapa actual no la declara y no se rompe por eso. Con ella, la bóveda
    genera la contraseña y el hash, y entonces los destinos tienen que poder recibir
    una línea `usuario:hash` entera (yaml_lista) o un fichero; un .env no.
    """
    from .rotacion.derivada import HERRAMIENTAS, USUARIO_OK
    tiene = "herramienta" in e or "usuario" in e
    if not tiene:
        return []
    if e.get("rotacion") != "derivada":
        return [f"{donde}: `herramienta` y `usuario` solo van en una `derivada`"]
    p = []
    if e.get("herramienta") not in HERRAMIENTAS:
        p.append(f"{donde}: `herramienta` tiene que ser uno de {', '.join(HERRAMIENTAS)}: {e.get('herramienta')!r}")
    if not isinstance(e.get("usuario"), str) or not USUARIO_OK.match(e["usuario"]):
        p.append(f"{donde}: `usuario` es obligatorio con `herramienta` (letras, cifras, ._-; sin «:»)")
    for i, d in enumerate(e.get("destinos") or []):
        if isinstance(d, dict) and d.get("formato") not in ("yaml_lista", "fichero"):
            p.append(f"{donde}.destinos[{i}]: una derivada con `herramienta` solo va a yaml_lista o fichero "
                     f"(recibe la línea usuario:hash entera)")
    return p


def _tipo(donde: str, seccion: str, e: dict) -> list[str]:
    """0.7.3: `tipo` (ssh, wireguard) dice que el valor es una clave y cómo se genera al rotar; `publica`, su parte
    pública (no es secreta: se enseña y con ella se comprueba authorized_keys sin descifrar). Los formatos de clave
    solo van en un secreto de su tipo."""
    from .claves import TIPOS
    tipo = e.get("tipo")
    p = []
    if tipo is not None:
        if tipo not in TIPOS:
            p.append(f"{donde}: `tipo` tiene que ser uno de {', '.join(TIPOS)}: {tipo!r}")
        if seccion != "services":
            p.append(f"{donde}: una clave con `tipo` va en services (la bóveda la tiene que poder descifrar)")
        pub = e.get("publica")
        if not isinstance(pub, str) or not pub or set(pub) & set("\n\r\0") or len(pub) > 16384:
            p.append(f"{donde}: una clave con `tipo` lleva su `publica` (una línea)")
    elif "publica" in e:
        p.append(f"{donde}: `publica` solo va en un secreto con `tipo`")
    for i, d in enumerate(e.get("destinos") or []):
        f = d.get("formato") if isinstance(d, dict) else None
        if f in FORMATOS_DE_TIPO and FORMATOS_DE_TIPO[f] != tipo:
            p.append(f"{donde}.destinos[{i}]: el formato {f} solo va en un secreto de tipo {FORMATOS_DE_TIPO[f]}")
    return p


def _entrada(seccion: str, nombre, e) -> list[str]:
    donde = f"{seccion}.{nombre}"
    if not isinstance(nombre, str) or not SECRETO_OK.match(nombre):
        return [f"{seccion}: nombre de secreto inválido {nombre!r} (minúsculas, cifras y _)"]
    if not isinstance(e, dict):
        return [f"{donde}: tiene que ser un diccionario"]
    p = []
    if e.get("rotacion") not in MODOS_ROTACION:
        p.append(f"{donde}: `rotacion` tiene que ser uno de {', '.join(MODOS_ROTACION)}: {e.get('rotacion')!r}")
    destinos = e.get("destinos", [])
    if not isinstance(destinos, list):
        p.append(f"{donde}: `destinos` tiene que ser una lista")
    else:
        for i, d in enumerate(destinos):
            p += _destino(f"{donde}.destinos[{i}]", d)
    for campo in ("es_secreto", "critico", "requiere_clave_infra", "no_rotar"):
        if campo in e and not isinstance(e[campo], bool):
            p.append(f"{donde}: `{campo}` es sí o no")
    if "captura" in e and not isinstance(e["captura"], list):
        p.append(f"{donde}: `captura` tiene que ser una lista")
    p += _derivada(donde, e)
    p += _tipo(donde, seccion, e)
    if "procedimiento" in e and not isinstance(e["procedimiento"], str):
        p.append(f"{donde}: `procedimiento` tiene que ser texto")
    if "proveedor" in e and not isinstance(e["proveedor"], str):
        p.append(f"{donde}: `proveedor` tiene que ser texto")
    pf = e.get("prueba_funcional")
    if pf is not None and not isinstance(pf, (str, dict)):
        p.append(f"{donde}: `prueba_funcional` es un texto o un diccionario")
    if isinstance(pf, dict) and pf.get("tipo") is not None and not isinstance(pf.get("tipo"), str):
        p.append(f"{donde}: `prueba_funcional.tipo` tiene que ser texto")
    return p


def validar(datos: dict) -> list[str]:
    """Lo que el registro incumple del esquema 1. Vacía, si vale.

    No dice si el registro es VERDAD (eso lo dicen el ensayo y verificar-vivo):
    dice si las herramientas lo pueden leer sin adivinar."""
    if not isinstance(datos, dict):
        return ["el registro tiene que ser un diccionario"]
    p = []
    esquema = datos.get("esquema", ESQUEMA)
    if esquema != ESQUEMA:
        return [f"esquema {esquema!r}: esta versión de la bóveda solo entiende el esquema {ESQUEMA}"]
    for s in sorted(set(map(str, datos)) - set(SECCIONES)):
        p.append(f"sección desconocida «{s}»")
    vistos: dict[str, str] = {}
    for seccion in SECCIONES_SECRETOS:
        crudo = datos.get(seccion) or {}
        if not isinstance(crudo, dict):
            p.append(f"`{seccion}` tiene que ser un diccionario")
            continue
        for nombre, e in crudo.items():
            p += _entrada(seccion, nombre, e)
            if nombre in vistos:
                p.append(f"{nombre} está en {vistos[nombre]} y en {seccion}")
            vistos[nombre] = seccion
    bd = datos.get("en_base_de_datos") or {}
    if not isinstance(bd, dict):
        p.append("`en_base_de_datos` tiene que ser un diccionario")
    else:
        for nombre, e in bd.items():
            if not isinstance(e, dict) or not isinstance(e.get("base"), str):
                p.append(f"en_base_de_datos.{nombre}: necesita `base` (texto)")
                continue
            # `secreto` une la copia con un secreto: rotarlo abre un paso manual que
            # bloquea el cierre hasta que una persona lo marque (ver boveda_cli).
            if "secreto" in e:
                if not isinstance(e["secreto"], str) or e["secreto"] not in vistos:
                    p.append(f"en_base_de_datos.{nombre}: `secreto` tiene que ser un secreto de services o infrastructure")
            if "pasos" in e and not isinstance(e["pasos"], str):
                p.append(f"en_base_de_datos.{nombre}: `pasos` tiene que ser texto")
    for seccion in SECCIONES_LISTA:
        crudo = datos.get(seccion) or []
        if not isinstance(crudo, list) or not all(isinstance(i, dict) for i in crudo):
            p.append(f"`{seccion}` tiene que ser una lista de diccionarios")
    if datos.get("despliegues") is not None:
        try:
            _despliegues(datos)
        except ErrorRegistro as e:
            p.append(f"despliegues: {e}")
    return p


def cargar(mapa: pathlib.Path | None = None) -> dict:
    """El registro leído y validado. Lanza ErrorRegistro con todo lo que incumple."""
    datos = _leer(mapa)
    problemas = validar(datos)
    if problemas:
        raise ErrorRegistro("el registro no cumple el esquema 1:\n  " + "\n  ".join(problemas))
    return datos


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    try:
        if "--bash" in argv:
            print(bash())
        elif "--ensayo" in argv:
            print("\n".join(f"{n} {ct} {ruta}" for n, ct, ruta in servicios_ensayo()))
        elif "--rutas" in argv:
            print("\n".join(rutas_env()))
        elif "--validar" in argv:
            problemas = validar(_leer(None))
            for linea in problemas:
                print(f"✗ {linea}")
            if problemas:
                return 1
            print(f"✓ el registro cumple el esquema {ESQUEMA}")
        else:
            print(__doc__)
            return 2
    except (ErrorRegistro, _datos.ErrorDatos, OSError) as e:
        print(f"registro: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
