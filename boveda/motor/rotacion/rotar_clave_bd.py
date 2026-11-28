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
stdin de ssh, nunca como argumento: en argv los vería cualquiera con `ps`.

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


def remoto(guest: str, script: str, entrada: str = "") -> subprocess.CompletedProcess:
    """Ejecuta un script dentro de un guest, por stdin. Nunca por argv.

    El nodo sale de la topología de los datos: antes era `nodo1` escrito aquí.
    """
    return subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", _datos.datos().topologia.nodo_de(guest),
         f"pct exec {guest} -- sh -s"],
        input=script + entrada, capture_output=True, text=True, timeout=90)


def mysql_cambiar(ct, rol, host, clave) -> bool:
    """SET PASSWORD en MariaDB/MySQL.

    Mismo cuidado que con PostgreSQL: la contrasena va dentro del script que
    viaja por stdin, nunca por argv. Y el testigo del exito NO es un echo: se
    comprueba que el hash guardado en mysql.user CAMBIE. Un echo miente si la
    orden no llega, y con el servicio de fotos mintio seis veces seguidas."""
    script = (
        "set -e\nexport LC_ALL=C\n"
        f"H() {{ mysql -N -B -e \"select authentication_string from mysql.user "
        f"where user='{rol}' and host='{host}'\" 2>/dev/null | tail -1; }}\n"
        "ANTES=$(H)\n"
        f"mysql -e \"ALTER USER '{rol}'@'{host}' IDENTIFIED BY '{clave}'\" 2>&1\n"
        "mysql -e 'FLUSH PRIVILEGES' 2>&1\n"
        "DESPUES=$(H)\n"
        "[ \"$ANTES\" != \"$DESPUES\" ] && echo CAMBIADO || echo 'ERROR: el hash no cambio'\n")
    r = remoto(ct, script)
    if "CAMBIADO" not in r.stdout:
        print(f"  {ROJO}ALTER USER falló: {(r.stdout + r.stderr).strip()[:250]}{FIN}")
        return False
    return True


def mysql_comprobar(ct, rol, base, clave) -> bool:
    """Conecta de verdad. Se busca una linea que sea EXACTAMENTE 42, no que
    la contenga: un mensaje de error con un 42 dentro pasaria."""
    script = ("export LC_ALL=C\n"
              f"mysql -u {rol} -p'{clave}' -N -B -e 'select 42' {base} 2>&1 | tail -2\n")
    r = remoto(ct, script)
    return any(l.strip() == "42" for l in (r.stdout + r.stderr).splitlines())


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
    """La contraseña va por stdin dentro del script, jamás en la línea de órdenes."""
    if contenedor:
        # PostgreSQL dentro de un contenedor Docker (el de fotos), no nativo.
        # SIN `docker exec -i`: el script viaja por stdin hacia `sh -s` y un
        # -i se comeria lo que quede de el. El SQL se deja en un fichero
        # temporal con umask 077 y se ejecuta con -f, asi la contrasena
        # tampoco pasa por argv, donde la veria cualquiera con `ps`.
        script = (
            "set -e\n"
            "export LC_ALL=C LANG=C\n"
            # -i AQUI SI: el heredoc conecta su contenido al stdin de ESTE
            # comando, no al del script. Sin -i, docker no reenvia nada, el
            # `cat` escribe un fichero VACIO, psql sale con 0 sobre un fichero
            # vacio y el `echo ALTERADO` de abajo miente. Asi paso cuatro veces
            # con el de fotos: el ALTER no cambiaba nada y decia que si.
            f"docker exec -i {contenedor} sh -c 'umask 077; cat > /tmp/.r.sql' <<'SQL'\n"
            f"ALTER ROLE {rol} WITH PASSWORD '{clave}';\n"
            "SQL\n"
            f"H() {{ docker exec {contenedor} psql -U postgres -tAc \"select md5(rolpassword) from pg_authid where rolname='{rol}'\" 2>/dev/null | tail -1; }}\n"
            "ANTES=$(H)\n"
            f"docker exec {contenedor} psql -U postgres -q -v ON_ERROR_STOP=1 -f /tmp/.r.sql\n"
            f"docker exec {contenedor} rm -f /tmp/.r.sql\n"
            "DESPUES=$(H)\n"
            # El unico testigo que vale: el hash guardado tiene que CAMBIAR.
            "[ \"$ANTES\" != \"$DESPUES\" ] && echo ALTERADO || echo 'ERROR: el hash no cambio'\n")
    else:
        script = (
            "set -e\n"
            "export LC_ALL=C LANG=C\n"
            f"su - postgres -c \"psql -q -v ON_ERROR_STOP=1 -f -\" <<'SQL'\n"
            f"ALTER ROLE {rol} WITH PASSWORD '{clave}';\n"
            "SQL\n"
            "echo ALTERADO\n")
    r = remoto(ct_bd or ct_pg(), script)
    if "ALTERADO" not in r.stdout:
        print(f"  {ROJO}ALTER ROLE falló: {(r.stdout + r.stderr).strip()[:300]}{FIN}")
        return False
    return True


def comprobar_conexion(rol: str, base: str, clave: str, ct_bd=None, contenedor=None) -> bool:
    """Conecta de verdad con la contraseña. Es la prueba, no el healthcheck.

    LC_ALL=C no es decorativo: sin él, perl escupe cuatro líneas de aviso de
    locale que se mezclan con la salida de psql. La primera version miraba solo
    la primera línea y daba por fallida una conexión que funcionaba.
    Y se busca una línea que sea EXACTAMENTE '1', no que la contenga: un
    mensaje de error con un 1 dentro pasaría."""
    if contenedor:
        script = ("export LC_ALL=C LANG=C\n"
                  f"docker exec -e PGPASSWORD='{clave}' {contenedor} "
                  f"psql -h 127.0.0.1 -U {rol} -d {base} -tAc 'select 1' 2>&1\n")
    else:
        script = ("export LC_ALL=C LANG=C\n"
                  f"PGPASSWORD='{clave}' psql -h 127.0.0.1 -U {rol} -d {base} "
                  "-tAc 'select 1' 2>&1\n")
    r = remoto(ct_bd or ct_pg(), script)
    return any(l.strip() == "1" for l in (r.stdout + r.stderr).splitlines())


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

    print(f"\n  1/4 escribiendo en el vault...")
    vault[clave_vault] = nueva
    if not escribir_vault(vault): return 1
    print(f"      {VERDE}✓{FIN}")

    print(f"  2/4 SET PASSWORD en MariaDB...")
    if not mysql_cambiar(ct, a.rol, host, nueva):
        subprocess.run(["git", "checkout", "--", str(_sops())], cwd=_datos.datos().raiz)
        print(f"      {AMAR}vault restaurado. Nada ha cambiado.{FIN}"); return 1
    print(f"      {VERDE}✓{FIN}")

    print(f"  3/4 propagando a los destinos con formato...")
    if not propagar_formatos(clave_vault, nueva):
        return 1

    print(f"  4/4 comprobando la conexión con la contraseña nueva...")
    if not mysql_comprobar(ct, a.rol, base, nueva):
        print(f"\n  {ROJO}No conecta con la nueva. Revirtiendo...{FIN}")
        mysql_cambiar(ct, a.rol, host, vieja)
        subprocess.run(["git", "checkout", "--", str(_sops())], cwd=_datos.datos().raiz)
        return 1
    print(f"\n  {VERDE}Rotado.{FIN} {a.rol}: {h(vieja)} → {h(nueva)}\n")
    return 0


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
