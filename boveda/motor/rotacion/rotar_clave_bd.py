#!/usr/bin/env python3
"""Rota la contraseña de un rol de PostgreSQL, de punta a punta.

Trasladado tal cual de las herramientas de antes (`ops/rotar-clave-bd.py`, paso 3c del plan de la bóveda completa). Lo que cambia:
las rutas salen de `boveda.motor.datos`, las herramientas que llama son módulos del paquete y la
paridad se mide con el arnés `ops/paridad/paridad.py`. Los textos que imprime no cambian, aunque
citen `ops/…`: son instrucciones para quien usa las herramientas de antes.

Con el vault como FUENTE, rotar ya no es editar el .env del contenedor: es
cambiar el valor en el vault y desplegar. El script anterior
(ops/rotacion/rotar-secretos-adr0009.sh) escribia los .env directamente en los
nodos, saltandose el vault; se RETIRO el 2026-08-25 porque usarlo hoy pondria en
produccion valores que el vault desconoce. Esta en el historial de git.

ORDEN DE LAS OPERACIONES, que es lo único que importa aquí:

  1. Generar la contraseña nueva
  2. Escribirla en el vault           ← reversible: git checkout y ya está
  3. ALTER ROLE en PostgreSQL         ← el servicio SIGUE vivo: PostgreSQL no
                                        corta las conexiones abiertas
  4. Desplegar el .env y reiniciar    ← el servicio coge la nueva
  5. Verificar con una consulta real
  6. Si algo falla: ALTER ROLE de vuelta y restaurar el .env

Entre 3 y 4 hay una ventana en la que las conexiones NUEVAS fallarían. Dura lo
que tarda el despliegue. Por eso 3 va inmediatamente antes de 4 y no al revés.

NO IMPRIME NI UNA CONTRASEÑA. Solo huellas y longitudes. Los valores viajan por
stdin, nunca como argumento: en argv los vería cualquiera con `ps`. Desde la 0.7.2, por las
operaciones del transporte (nodo con orden forzada, destino o ssh), no por guiones propios.

    python3 ops/rotar-clave-bd.py --rol app --ensayo
    python3 ops/rotar-clave-bd.py --rol app --aplicar
"""
import argparse, hashlib, secrets, string, subprocess, sys

from .. import datos as _datos
from . import _orden



def _sops():
    """El vault de servicios de la bóveda (BOVEDA_DATOS). Se lee al llamar."""
    return _datos.datos().servicios

VERDE, ROJO, AMAR, GRIS, FIN = "\033[32m", "\033[31m", "\033[33m", "\033[90m", "\033[0m"

# Qué bases rota este guion lo dice `bases_de_datos` de boveda.yaml (boveda/motor/datos.py), no el código:
#   postgres: rol -> (clave_vault, ct_servicio, base[, ct_de_la_bd, contenedor_docker, rol_real])
#   mysql:    rol -> (clave_vault, ct_servicio, base, host_del_usuario)
# Sin `ct_de_la_bd`, la base vive en el clúster compartido (`postgres_ct`). Un servicio con su propio Postgres
# en un contenedor lo dice con `ct_bd` y `contenedor`: un ALTER ROLE contra el clúster compartido no le llegaría.
# `rol` existe porque el nombre de la entrada no siempre es el del rol (hay servicios que se conectan como el
# superusuario `postgres`: mala práctica, pero rotar la contraseña no es el momento de cambiarlo).


def _bases():
    return _datos.datos().bases


def roles() -> dict:
    return _bases().postgres


def roles_mysql() -> dict:
    return _bases().mysql


def ct_pg() -> str:
    ct = _bases().postgres_ct
    if not ct:
        raise _datos.ErrorDatos("falta bases_de_datos.postgres_ct en boveda.yaml (el CT del clúster de PostgreSQL)")
    return ct


def h(v: str) -> str:
    return hashlib.sha256(v.encode()).hexdigest()[:10]


def generar() -> str:
    """32 caracteres alfanuméricos.

    Solo alfanuméricos a propósito: estas contraseñas se incrustan dentro de
    un DATABASE_URL, y un '/', '@', '#' o ':' rompería el parseo de la URL sin
    dar un error claro — daría un fallo de autenticación desconcertante.
    """
    alfabeto = string.ascii_letters + string.digits
    return "".join(secrets.choice(alfabeto) for _ in range(32))


# 0.7.2: los cuatro pasos remotos van por las OPERACIONES del transporte (`postgres_rol`, `postgres_probar`,
# `mysql_usuario`, `mysql_probar`), las mismas para un nodo con orden forzada, un destino de «Destinos» o el ssh de
# siempre. Antes eran guiones por `ssh … pct exec … sh -s`, que la orden forzada rechaza: con nodos conectados no se
# podía rotar una base (bloqueo A2 de docs/DISENO-0.7.md). Los guiones están en conectores/orden_forzada.py, con el
# mismo cuidado que tenían aquí: la contraseña por stdin y el hash guardado como único testigo del cambio.
_CONECTOR = []


def _conector():
    from ...conectores import elegir as _elegir
    if not _CONECTOR:
        _CONECTOR.append(_elegir.conector())
    return _CONECTOR[0]


def _op(accion: str, ct, *args, clave: str) -> bool:
    """Una operación de base en `ct`. -> True si se hizo (o conecta). Un fallo se dice sin el valor."""
    from ...conectores import operaciones as _op_
    c = _conector()
    try:
        r = getattr(c, accion)(c.lugar(ct), *args, clave.encode())
    except _op_.ErrorOrden as e:
        print(f"  {ROJO}{accion} en {ct}: {e}{FIN}")
        return False
    return True if r is None else bool(r)


def mysql_cambiar(ct, rol, host, clave) -> bool:
    """ALTER USER en MariaDB/MySQL. El testigo del éxito es que el hash de mysql.user CAMBIE: un eco miente si la
    orden no llega (con el servicio de fotos mintió seis veces seguidas)."""
    return _op("mysql_usuario", ct, rol, host, clave=clave)


def mysql_comprobar(ct, rol, base, clave) -> bool:
    """Conecta de verdad: una línea que sea EXACTAMENTE 42."""
    return _op("mysql_probar", ct, base, rol, clave=clave)


def leer_vault() -> dict:
    r = subprocess.run(["sops", "-d", str(_sops())], capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        sys.exit(f"No se puede descifrar {_sops().name}: {r.stderr.strip()[:200]}")
    d = {}
    for l in r.stdout.splitlines():
        if l.strip() and not l.strip().startswith("#") and "=" in l:
            k, v = l.split("=", 1)
            d[k.strip()] = v
    return d


def escribir_vault(claves: dict) -> bool:
    # Los bytes CIFRADOS de antes de tocar nada. Si `sops -e` falla, el fichero
    # se queda en claro en disco: hasta el 2026-11-14 solo se imprimía un
    # `git checkout` y el vault seguía descifrado hasta que alguien leyera el
    # aviso. Ahora se devuelve tal cual estaba, sin depender de git ni de la
    # clave (lo que ya hacía vault-poner). Lo encontró el traslado del paso 3c.
    original = _sops().read_bytes()
    tmp = _sops().with_suffix(".rotando")
    cab = "# Cifrado con SOPS. Ver .sops.yaml para los destinatarios.\n"
    tmp.write_text(cab + "".join(f"{k}={v}\n" for k, v in sorted(claves.items())))
    tmp.chmod(0o600)
    tmp.replace(_sops())
    r = subprocess.run(["sops", "-e", "-i", str(_sops())], cwd=_datos.datos().raiz,
                       capture_output=True, text=True, timeout=60)
    if r.returncode != 0 or "ENC[" not in _sops().read_text(errors="replace"):
        _sops().write_bytes(original)
        if _sops().read_bytes() != original:
            print(f"  {ROJO}El vault NO quedó cifrado y NO SE PUDO RESTAURAR. "
                  f"Hazlo a mano YA: git checkout -- {_sops()}{FIN}")
        else:
            print(f"  {ROJO}El vault NO quedó cifrado.{FIN} Se ha devuelto tal y como estaba: "
                  f"no se ha quedado en claro.")
        return False
    return True


def alterar_rol(rol: str, clave: str, ct_bd=None, contenedor=None) -> bool:
    """ALTER ROLE, nativo o dentro de un contenedor Docker (`contenedor`). La contraseña va por stdin y el único
    testigo que vale es que el hash guardado CAMBIE (con el de fotos, un ALTER que no llegaba decía que sí)."""
    return _op("postgres_rol", ct_bd or ct_pg(), contenedor, rol, clave=clave)


def comprobar_conexion(rol: str, base: str, clave: str, ct_bd=None, contenedor=None) -> bool:
    """Conecta de verdad con la contraseña: es la prueba, no el healthcheck. Una línea que sea EXACTAMENTE «1»."""
    return _op("postgres_probar", ct_bd or ct_pg(), contenedor, base, rol, clave=clave)


def propagar_formatos(clave_vault: str, nueva: str) -> list:
    """Escribe el secreto en los destinos que NO son .env. Devuelve los que fallaron ([] si todos).

    POR QUE EXISTE: el deployer escribe ficheros .env enteros y nada mas. Los
    destinos con `formato` —php, yaml, pem, fichero— no los toca. El camino de
    MySQL ya los propagaba; el de PostgreSQL NO, y nadie lo noto hasta rotar
    pg_nextcloud el 2026-08-25: la base y el .env quedaron con la contrasena
    nueva y el config.php con la vieja. Nextcloud lee el config.php, asi que
    quedo sin base de datos.

    Lo grave no es el olvido: es que la rotacion IMPRIMIO EXITO. El paso 4
    comprueba que PostgreSQL acepta la contrasena nueva, y la aceptaba — el que
    no podia entrar era el servicio. Un verificador que solo pregunta al motor
    de base de datos no ve rota la aplicacion.

    Sigue con los demas aunque uno falle: la vuelta atrás la llama para devolver
    TODOS a la contraseña anterior, y parar en el primero dejaría los siguientes
    con la nueva.
    """
    import yaml as _y
    mapa = _y.safe_load((_datos.datos().mapa).read_text())
    ent = (mapa.get("services") or {}).get(clave_vault.lower()) or {}
    destinos = [d for d in (ent.get("destinos") or [])
                if isinstance(d, dict) and d.get("formato")]
    fallidos = []
    for d in destinos:
        cmd = [sys.executable, "-m", "boveda.motor.escritores",
               "--ct", str(d["ct"]), "--ruta", d["fichero"],
               "--formato", d["formato"], "--clave", d["var"]]
        if d.get("dentro"):
            cmd += ["--dentro", d["dentro"]]
        r = subprocess.run(cmd, cwd=_datos.datos().raiz, env=_orden.entorno(), input=nueva,
                           capture_output=True, text=True, timeout=200)
        print("      " + (r.stdout or r.stderr).strip()[:150])
        if r.returncode != 0:
            fallidos.append(f"CT{d['ct']} {d['fichero']}")
    return fallidos


def restaurar_vault(original: bytes) -> bool:
    """Devuelve el vault a los BYTES que tenía antes de la rotación.

    POR QUE NO `git checkout`: devuelve lo último que se commiteó, que no es
    necesariamente lo que había antes de rotar (un cambio sin commitear se
    perdería sin avisar). Los bytes de antes son exactos y no dependen de git.
    """
    try:
        _sops().write_bytes(original)
    except OSError as e:
        print(f"  {ROJO}No se pudo restaurar el vault ({e}). Hazlo a mano YA.{FIN}")
        return False
    return True


def rotar_mysql(a) -> int:
    clave_vault, ct, base, host = roles_mysql()[a.rol]
    print(f"\n{'═'*72}\n  Rotar {a.rol} (MySQL) · vault:{clave_vault} · CT{ct} · base {base}\n{'═'*72}")
    vault = leer_vault()
    if clave_vault not in vault:
        print(f"  {ROJO}{clave_vault} no está en el vault.{FIN}"); return 1
    vieja, nueva = vault[clave_vault], generar()
    print(f"  actual: {h(vieja)}  {len(vieja)} car.")
    print(f"  nueva:  {h(nueva)}  {len(nueva)} car.")

    if not mysql_comprobar(ct, a.rol, base, vieja):
        print(f"  {ROJO}La contraseña ACTUAL no conecta. Se aborta.{FIN}"); return 1
    print(f"  {VERDE}✓{FIN} la actual conecta — punto de partida verificado")
    if not a.aplicar:
        print(f"\n  {GRIS}Ensayo. Añade --aplicar para rotar de verdad.{FIN}\n"); return 0

    # 0.9.9: el resultado de propagar_formatos se leía al revés (es la lista de los que FALLARON): con todo bien
    # salía con error y la contraseña ya cambiada; con un destino fallido decía «Rotado». Ahora sigue el mismo
    # camino que PostgreSQL: se mira todo, y si algo falla se devuelve la anterior al servidor, al vault (con los
    # bytes de antes, no con `git checkout`, que perdía lo no guardado) y a los destinos con formato.
    print(f"\n  1/4 escribiendo en el vault...")
    original = _sops().read_bytes()     # para deshacer exacto, si hace falta
    vault[clave_vault] = nueva
    if not escribir_vault(vault):
        return 1
    print(f"      {VERDE}✓{FIN}")

    print(f"  2/4 SET PASSWORD en MariaDB...")
    if not mysql_cambiar(ct, a.rol, host, nueva):
        if restaurar_vault(original):
            print(f"      {AMAR}vault restaurado. Nada ha cambiado.{FIN}")
        return 1
    print(f"      {VERDE}✓{FIN}")

    print(f"  3/4 propagando a los destinos con formato...")
    fallidos = propagar_formatos(clave_vault, nueva)
    for f in fallidos:
        print(f"  {ROJO}Fallo al escribir {f}.{FIN}")

    print(f"  4/4 comprobando la conexión con la contraseña nueva...")
    ok_conn = mysql_comprobar(ct, a.rol, base, nueva)
    if ok_conn and not fallidos:
        print(f"\n  {VERDE}Rotado.{FIN} {a.rol}: {h(vieja)} → {h(nueva)}\n")
        return 0

    motivo = "destinos con formato" if fallidos else "conexión"
    print(f"\n  {ROJO}Falló ({motivo}). Revirtiendo...{FIN}")
    # Primero el servidor: si no vuelve a la anterior, no se toca nada más (el vault y los destinos escritos con la
    # nueva son los que cuadran con él).
    if not mysql_cambiar(ct, a.rol, host, vieja):
        print(f"  {ROJO}NO SE PUDO devolver la contraseña anterior a MariaDB.{FIN}")
        print(f"  {AMAR}Se deja TODO con la NUEVA, que es la que tiene el servidor: el vault y los")
        print(f"  destinos ya la llevan. Revisa a mano antes de tocar nada más.{FIN}")
        return 1
    print(f"  {VERDE}✓{FIN} contraseña anterior restaurada en MariaDB")
    pendientes = []
    if restaurar_vault(original):
        print(f"  {VERDE}✓{FIN} vault restaurado (bytes de antes de la rotación)")
    else:
        pendientes.append("el vault sigue con la contraseña NUEVA: restáuralo a mano")
    fallidos_vuelta = propagar_formatos(clave_vault, vieja)
    for f in fallidos_vuelta:
        pendientes.append(f"destino con formato sigue con la NUEVA: {f}")
    if not fallidos_vuelta:
        print(f"  {VERDE}✓{FIN} destinos con formato devueltos a la anterior")
    if pendientes:
        print(f"  {ROJO}NO DESHECHO, revisa a mano:{FIN}")
        for p in pendientes:
            print(f"    - {p}")
    return 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rol", required=True, choices=sorted(set(roles()) | set(roles_mysql())))
    ap.add_argument("--aplicar", action="store_true")
    a = ap.parse_args()

    if a.rol in roles_mysql():
        return rotar_mysql(a)
    spec = roles()[a.rol]
    clave_vault, ct, base = spec[0], spec[1], spec[2]
    ct_bd = spec[3] if len(spec) > 3 else None
    contenedor = spec[4] if len(spec) > 4 else None
    rol_real = spec[5] if len(spec) > 5 else a.rol
    print(f"\n{'═'*72}\n  Rotar {a.rol} · vault:{clave_vault} · CT{ct} · base {base}\n{'═'*72}")

    vault = leer_vault()
    if clave_vault not in vault:
        return print(f"  {ROJO}{clave_vault} no está en el vault.{FIN}") or 1

    vieja = vault[clave_vault]
    nueva = generar()
    print(f"  actual: {h(vieja)}  {len(vieja)} car.")
    print(f"  nueva:  {h(nueva)}  {len(nueva)} car.")

    if not comprobar_conexion(rol_real, base, vieja, ct_bd, contenedor):
        print(f"  {ROJO}La contraseña ACTUAL no conecta. Algo no cuadra: se aborta.{FIN}")
        return 1
    print(f"  {VERDE}✓{FIN} la actual conecta — punto de partida verificado")

    if not a.aplicar:
        print(f"\n  {GRIS}Ensayo. Añade --aplicar para rotar de verdad.{FIN}\n")
        return 0

    print(f"\n  1/4 escribiendo en el vault...")
    original = _sops().read_bytes()     # para deshacer exacto, si hace falta
    vault[clave_vault] = nueva
    if not escribir_vault(vault):
        return 1
    print(f"      {VERDE}✓{FIN} vault cifrado")

    print(f"  2/4 ALTER ROLE en PostgreSQL...")
    if not alterar_rol(rol_real, nueva, ct_bd, contenedor):
        if restaurar_vault(original):
            print(f"      {AMAR}vault restaurado. Nada ha cambiado.{FIN}")
        return 1
    print(f"      {VERDE}✓{FIN} contraseña cambiada en el servidor")

    print(f"  3/4 desplegando al CT{ct}...")
    r = subprocess.run([sys.executable, "-m", "boveda.motor.desplegador", ct,
                        "--aplicar", "--desatendido"],
                       cwd=_datos.datos().raiz, capture_output=True, text=True, timeout=400, env=_orden.entorno())
    ok_deploy = r.returncode == 0
    for l in r.stdout.splitlines():
        # Se muestran tambien las lineas de detalle (las que empiezan con
        # sangria): sin ellas, un UNHEALTHY no dice QUE contenedor falla, y
        # depurarlo obliga a reproducir el fallo a ciegas.
        if any(x in l for x in ("backup:", "desplegado", "HEALTHY", "UNHEALTHY",
                                "IDENTICO", "ERROR", "Exited", "Restarting",
                                "Created", "Dead", "unhealthy")):
            print(f"      {GRIS}{l.strip()}{FIN}")

    fallidos_formatos = propagar_formatos(clave_vault, nueva)
    for f in fallidos_formatos:
        print(f"  {ROJO}Fallo al escribir {f}.{FIN}")

    print(f"  4/4 comprobando la conexión con la contraseña nueva...")
    ok_conn = comprobar_conexion(rol_real, base, nueva, ct_bd, contenedor)

    if ok_deploy and ok_conn and not fallidos_formatos:
        print(f"\n  {VERDE}Rotado. {a.rol}: {len(vieja)} → {len(nueva)} caracteres.{FIN}")
        print(f"  {GRIS}Commitea el vault: git add {_sops().relative_to(_datos.datos().raiz)} && git commit{FIN}\n")
        return 0

    motivo = ("despliegue" if not ok_deploy else
              "destinos con formato" if fallidos_formatos else "conexión")
    print(f"\n  {ROJO}Falló ({motivo}). Revirtiendo...{FIN}")

    # Orden de la vuelta atrás: PostgreSQL primero. Si no se puede devolver la
    # contraseña anterior, NO se toca nada más: el servidor ya tiene la nueva, y
    # el vault y los destinos que están escritos con la nueva son los que cuadran
    # con él. Revertir el vault aquí dejaría al servidor y al vault en desacuerdo.
    if not alterar_rol(rol_real, vieja, ct_bd, contenedor):
        print(f"  {ROJO}NO SE PUDO devolver la contraseña anterior a PostgreSQL.{FIN}")
        print(f"  {AMAR}Se deja TODO con la NUEVA, que es la que tiene el servidor: el vault y los")
        print(f"  destinos ya la llevan. Revisa a mano antes de tocar nada más.{FIN}")
        return 1
    print(f"  {VERDE}✓{FIN} contraseña anterior restaurada en PostgreSQL")

    # Después, lo que lee el resto: el vault (de donde despliega), los destinos
    # con formato (que el desplegador NO toca) y, por último, el .env del CT.
    pendientes = []
    if restaurar_vault(original):
        print(f"  {VERDE}✓{FIN} vault restaurado (bytes de antes de la rotación)")
    else:
        pendientes.append("el vault sigue con la contraseña NUEVA: restáuralo a mano")
    fallidos_vuelta = propagar_formatos(clave_vault, vieja)
    for f in fallidos_vuelta:
        pendientes.append(f"destino con formato sigue con la NUEVA: {f}")
    if not fallidos_vuelta:
        print(f"  {VERDE}✓{FIN} destinos con formato devueltos a la anterior")
    r = subprocess.run([sys.executable, "-m", "boveda.motor.desplegador", ct,
                        "--aplicar", "--desatendido"],
                       cwd=_datos.datos().raiz, capture_output=True, text=True, timeout=400, env=_orden.entorno())
    if r.returncode != 0:
        pendientes.append(f"el .env del CT{ct} sigue con la NUEVA: ./ops/desplegar-secretos.sh {ct} --aplicar")
    else:
        print(f"  {VERDE}✓{FIN} CT{ct} redesplegado con la contraseña anterior")
    if pendientes:
        print(f"  {ROJO}NO DESHECHO, revisa a mano:{FIN}")
        for p in pendientes:
            print(f"    - {p}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
