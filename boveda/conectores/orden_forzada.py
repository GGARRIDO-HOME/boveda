#!/usr/bin/env python3
"""Orden forzada de la bóveda: lo único que la clave SSH de la bóveda puede ejecutar en un nodo Proxmox.

POR QUÉ EXISTE (paso 2c del plan de la bóveda completa, 2026-11-14): hoy el motor manda guiones
de shell enteros por `ssh NODO "pct exec CT -- sh -c '…'"` con una clave que es root en el nodo.
En producción la bóveda tendrá su propia clave, y en `authorized_keys` irá con
`command="python3 …/orden_forzada.py",restrict,from="<IP del CT>"`. Así esa clave NUNCA abre una
shell ni un `pct exec` libre: solo puede pedir una de las operaciones de la tabla `OPERACIONES`,
y solo sobre los CTs, rutas, contenedores, unidades y bases que dice `/etc/boveda/orden-forzada.json`.

MODO MÁQUINA (0.7.1, docs/DESTINOS.md): el mismo programa es el receptor de un destino, una máquina
Linux cualquiera. Lo marca `"modo": "maquina"` en los límites: las operaciones de servicio van al objetivo
`local` (sin `pct`), las del receptor siguen con `nodo`, la configuración firmada lleva una entrada `maquina`
con la forma de un CT, la lista negra es `LISTA_NEGRA_MAQUINA` (y ningún `.ssh` ni `.gnupg` en la ruta) y el
cerrojo es `CERROJO_MAQUINA`.

KUBERNETES (0.15.0, docs/KUBERNETES.md): en una máquina que tiene `kubectl`, un `Secret` se lee y se escribe como si fuera
el `.env` `/kubernetes/ESPACIO/SECRET`. Solo si los límites dan ese espacio de nombres, y solo los que dice la configuración.

Se ejecuta copiado como fichero suelto, en el nodo: solo biblioteca estándar, sin el paquete. La
misma tabla y los mismos guiones los importa el lado cliente (`boveda/conectores/operaciones.py`) y
los ejecutan también los conectores «tal cual» (`proxmox`, `local`): hay UNA sola definición de cada
operación, y cambia solo quién la lleva al guest (paso 10.9).

Fallos que cierra cada guarda, o que cerraría si faltara:
- Un CT o una ruta «parecida» a una permitida (`.env.bak`, `.envx`, `…/x`) → la lista es de rutas
  EXACTAS, no de prefijos. La única excepción son las copias `RUTA.bak-AAAAMMDD-HHMMSS` de una ruta
  permitida, y solo para LEER (una copia para un rollback).
- Un argumento con `$`, comillas, `;` o un salto de línea → la orden entera tiene que pasar
  `RAW_OK` y cada argumento su tipo. Ningún valor pasa jamás por una shell: los datos llegan a
  `sh -c` como parámetros posicionales (`sh -c 'guion' _ ARG…`), y el guion no se construye con ellos.
- Un fichero que se escribe encima de un cambio ajeno → `escribir` exige la huella del contenido
  anterior (`previo`), o `nuevo` si el fichero no debe existir.
- Un propietario que la lista no dice → `dueno` tiene que ser el de la configuración de esa ruta
  (o `-`, que significa «no tocar el dueño»). Igual para el modo.
- Un contenido que no llega o llega vacío → `[ -s ]` en el CT y rechazo antes de ejecutar nada.
- Un destino que es un enlace simbólico (el CT lo redirige a otro fichero) → la escritura es por renombrado
  (`mktemp` en el mismo directorio y `mv -T` sobre el destino): el renombrado sustituye el enlace y nunca
  escribe a través de él. Lo mismo con la copia previa `RUTA.bak-<sello>`, y la retención solo mira copias
  con el patrón del sello, sin seguir enlaces. No hace falta que el directorio sea de root.
  Efecto declarado: el renombrado cambia el inodo; un fichero montado suelto en un contenedor sigue viendo
  el viejo hasta recrear el servicio.
- Un contenido cortado a medias → la huella del contenido se anuncia en la orden y se comprueba antes de
  escribir nada (código 2).
- Una consulta de Postgres que casa con varias filas → `UPDATE … AND (SELECT count(*) …) = 1`: no cambia
  nada, y psql va con `-q`, así que su etiqueta «UPDATE n» no se lee como respuesta.
- Un `cat >` sobre el destino (que seguiría un enlace que haya en él, o que rompería un bind mount de un solo
  fichero) → la escritura es por descriptor y renombrado: el renombrado cambia el inodo (declarado en
  docs/ORDEN-FORZADA.md, con qué servicios recrear después).
- Una salida desmedida del CT (un CT comprometido puede devolver lo que quiera) → tope de tamaño
  al leer, y el cliente vuelve a comprobarlo.
- Un valor en argv (visible con `ps` en el nodo) → el valor de `postgres_fila` va por stdin, a un
  fichero de `/dev/shm` que lee `pg_read_file`. La sentencia la construye este programa con
  identificadores validados; no la recibe hecha.
- Un enlace intermedio en la ruta de un fichero del nodo (aunque su destino quede dentro de una raíz) → `leer` y
  `escribir` se niegan antes de ejecutar nada: cada componente de la ruta dada se mira con lstat (revisión 0.3.0,
  ronda 3, N-C2).
- Un fichero de configuración escribible por otros → se niega a cargarlo (fallo cerrado).
- Un cerrojo del desplegador que no es de la bóveda → `cerrojo_tomar` no sobrescribe (noclobber), y
  `cerrojo_soltar` solo lo quita si lo pide quien lo tomó (o si está vacío y huérfano).
- Una configuración que se elige por el entorno → la ruta la fija el argumento de `command=`, no
  `BOVEDA_ORDEN_CONFIG`.

Códigos de salida: 0 ok · 2 rechazada antes de ejecutar nada · 3 no existe · 4 el comando del CT
falló · 5 salida demasiado grande · 6 comprobación posterior falló (vacío, huella distinta,
enlace simbólico, base sin fila) · 7 el fichero cambió desde la lectura · 8 configuración no válida ·
9 el cerrojo lo tiene otro.

Registro: una línea por operación (operación, objetivo, argumentos y resultado) en el fichero que
dice `registro` de la configuración, o en syslog si no lo dice. NUNCA contenidos.
"""
import base64
import binascii
import calendar
import fcntl
import fnmatch
import hashlib
import json
import os
import re
import secrets
import shlex
import shutil
import stat
import subprocess
import sys
import syslog
import tempfile
import threading
import time

CONFIG_DEFECTO = "/etc/boveda/orden-forzada.json"
RUTA_BINARIOS_DEFECTO = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
TOPE_ENTRADA = 1 << 20          # un .env o un PEM caben de sobra en 1 MiB
TOPE_SALIDA = 1 << 20           # tope de `leer`: lo que el cliente acepta leer de un CT
TOPE_SALIDA_TEXTO = 64 << 10    # tope de las órdenes que devuelven texto corto
TOPE_CONFIG = 1 << 20
TIEMPO = 120                    # segundos: un CT colgado no deja la orden abierta
# 0.5: VM por el agente de QEMU (`qm guest exec`). Ensayado en nodo5 (PVE 9.2, qga 10.0): sobre JSON con `exitcode`,
# `exited`, `out-data` y `out-truncated`; stdin y salida de 1 MiB enteros; con `--timeout` el proceso SIGUE VIVO en
# la VM, así que dentro va `timeout -k 5`. Un sobre sin `exited` o sin `exitcode` es un fallo (4).
TIEMPO_VM = 110                 # dentro de la VM; el `--timeout` de qm es TIEMPO_VM + 5
TOPE_SOBRE_VM = 6 << 20         # el JSON de qm (con escapes) de una salida de TOPE_SALIDA
PVE_DEFECTO = "/etc/pve"        # lxc/ID.conf -> CT de este nodo; qemu-server/ID.conf -> VM de este nodo
# 0.5: verbos de solo lectura para adoptar y para buscar copias (docs/ORDEN-FORZADA.md § 0.5).
BUSCAR_MAX = 500                # ficheros que devuelve `buscar`
BUSCAR_PROFUNDIDAD = 6
TOPE_HUELLAS = 2000             # huellas por petición de `huellas_copias`
COSECHA_FICHERO = 512 << 10     # `huellas_copias`: un fichero más grande no se mira
COSECHA_CT = 32 << 20           # lo que se lee de un CT en una petición
COSECHA_VM = 700 << 10          # de una VM (el sobre de qm tiene que caber)
RAICES_BUSQUEDA_EXTRA = ("/var/www",)
# 0.7.2: dónde explora la bóveda un destino en modo libre, que no tiene raíces propias (en restringido, las suyas).
RAICES_EXPLORAR_LIBRE = ("/opt", "/srv", "/home", "/root", "/var/www")   # además de las raíces de los límites, solo para huellas de copias
# Ficheros del propio nodo donde ya apareció una copia (motor/copias.py, 2026-08-25).
# Sin /root/.pgpass (revisión de seguridad de la 0.5, M1): su contraseña no sale como valor entero y solo servía de
# oráculo sobre un fichero de root.
FICHEROS_COPIAS_NODO = ("/etc/postfix/sasl_passwd", "/etc/postfix/main.cf", "/etc/aliases")
TOPE_TROZOS = 20000             # valores por fichero que se comparan (M2)
TOPE_RESULTADOS = 4000          # líneas «HUELLA DÓNDE» que devuelve huellas_copias (H2)
# El cerrojo del desplegador (las herramientas de antes, `ops/desplegar-secretos.sh`): en el nodo. La configuración puede
# cambiarla (clave `cerrojo`, para las pruebas del taller); si no la pone, es esta.
CERROJO = "/run/lock/homelab-secrets.lock"

# ── 0.7.1: el receptor en una máquina cualquiera (modo `maquina`, docs/DESTINOS.md) ──────────────────────
# El mismo programa, instalado en un VPS o en un servidor sin Proxmox. Los límites dicen `"modo": "maquina"`; entonces
# no hay CT ni VM: el objetivo de cada operación de servicio es `local` (la propia máquina, y sus contenedores Docker),
# las operaciones del nodo (cerrojo, configurar, inventario) siguen yendo a `nodo`, y la configuración firmada lleva
# una sola entrada `maquina` con la forma de la de un CT. A diferencia de un CT, aquí el receptor VE el sistema de
# ficheros: las rutas se comprueban también resueltas, componente a componente, como las del nodo.
VERSION_RECEPTOR = "0.15.0"
# La más antigua que no hace falta poner al día: la 0.15.0 solo añade Kubernetes, y quien no lo usa no gana nada pegando
# otra vez la línea en cada máquina. Súbela cuando un cambio del receptor les haga falta a todas.
RECEPTOR_AL_DIA = "0.9.10"
MODO_MAQUINA = "maquina"
OBJETIVO_LOCAL = "local"
CERROJO_MAQUINA = "/run/lock/boveda.lock"

OK, RECHAZO, NO_EXISTE, FALLO, DEMASIADA, COMPROBACION, CAMBIO, CONFIG_MALA, OCUPADO = 0, 2, 3, 4, 5, 6, 7, 8, 9
FIRMA = 10                      # 0.9.2: la operación necesita la firma de una passkey registrada en esta máquina

RAW_OK = re.compile(r"[A-Za-z0-9_./@+=:\- ]{1,4096}")
RUTA = re.compile(r"/[A-Za-z0-9_./@+-]{1,255}")
MODO = re.compile(r"0[0-7]{3}")
NOMBRE_DUENO = r"[a-z_][a-z0-9_.-]{0,31}"
# Dueño de la configuración: «usuario» o «usuario:grupo».
DUENO_CFG = re.compile(NOMBRE_DUENO + r"(:" + NOMBRE_DUENO + r")?")
# Valor de una ruta en la configuración: «0600» o «0640 root:adm». Sin dueño, no se toca el dueño.
MODO_CFG = re.compile(r"(-|0[0-7]{3})( " + DUENO_CFG.pattern + r")?")
DUENO_ARG = re.compile(r"-|" + DUENO_CFG.pattern)
# Modo: «0600», o «-» para formatos parciales (yaml, env_linea…), que no cambian el modo del fichero.
MODO_ARG = re.compile(r"-|0[0-7]{3}")
PREVIO = re.compile(r"nuevo|[0-9a-f]{64}")
SELLO = re.compile(r"[0-9]{8}-[0-9]{6}")
SUFIJO_COPIA = re.compile(r"\.bak-[0-9]{8}-[0-9]{6}")
CONTENEDOR = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}")
UNIDAD = re.compile(r"[A-Za-z0-9@_][A-Za-z0-9@_.-]{0,127}")
BASE = re.compile(r"[A-Za-z0-9_]{1,63}")
RELACION = re.compile(r"[a-z_][a-z0-9_]{0,62}(\.[a-z_][a-z0-9_]{0,62})?")
IDENT = re.compile(r"[a-z_][a-z0-9_]{0,62}")
# 0.7.3: authorized_keys. El usuario del sistema cuyas claves se gestionan, el comentario de la línea que lleva la
# bóveda (`boveda:<secreto>`, distinto de los de su propia clave: «boveda» y «boveda-libre») y la clave pública que
# llega por stdin, sin opciones: «tipo blob».
USUARIO_SSH = re.compile(NOMBRE_DUENO)
COMENTARIO_AUT = re.compile(r"boveda:[a-z0-9_]{1,64}")
ACCION_AUT = re.compile(r"poner|anadir")
# 0.7.3, `entrada`: la clave con la que la bóveda entra en esta máquina (la línea de root con la orden forzada).
ACCION_ENTRADA = re.compile(r"leer|anadir|dejar")
# 0.9.3: el catálogo de root
NOMBRE_CLAVE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}")
ACCION_SERVICIO = re.compile(r"reiniciar|parar|arrancar")
ACCION_USUARIO = re.compile(r"crear|bloquear|desbloquear")
ACCION_ROOT_AUT = re.compile(r"anadir|quitar")
PROGRAMA_REAL = "/usr/local/lib/boveda/orden_forzada.py"
MAX_CLAVES_ENTRADA = 2          # la de ahora y la nueva, mientras dura una rotación
# 0.9.0: en un nodo de Proxmox, /root/.ssh/authorized_keys es un enlace a este fichero (pmxcfs). Solo este destino,
# escrito LITERALMENTE (como `instalar_nodo.DESTINOS_AK`): cualquier otro enlace se niega.
AK_PROXMOX = "/etc/pve/priv/authorized_keys"
TIPOS_CLAVE_AUT = (b"ssh-ed25519", b"ecdsa-sha2-nistp256", b"ecdsa-sha2-nistp384", b"ecdsa-sha2-nistp521", b"ssh-rsa")
LINEA_AUT = re.compile(rb"(" + b"|".join(TIPOS_CLAVE_AUT) + rb") ([A-Za-z0-9+/]{16,8192}={0,2})\n?")
CONDICION = re.compile(r"[a-z_][a-z0-9_]{0,62}=[0-9]{1,18}")
NODO = re.compile(r"[a-z][a-z0-9-]{0,62}")
QUIEN = re.compile(r"[A-Za-z0-9@._:-]{1,120}")
# Prueba funcional: solo HTTP en loopback, dentro del propio CT.
URL_PRUEBA = re.compile(r"http://(127\.0\.0\.1|localhost)(:[0-9]{1,5})?(/[A-Za-z0-9_./@+=-]{0,200})?")
SEGUNDOS = re.compile(r"[1-9][0-9]?")
# Salida de `escribir`: «HUELLA MODO USUARIO:GRUPO», tal como lo devuelve stat tras escribir.
ESCRITURA_SALIDA = re.compile(r"([0-9a-f]{64}) ([0-7]{3,4}) ([A-Za-z0-9_.-]{1,32}:[A-Za-z0-9_.-]{1,32})")
# La respuesta de `postgres_fila`: «sha256 HUELLA».
HUELLA_SOLA = re.compile(r"sha256 ([0-9a-f]{64})")
# Formato de lo que el envoltorio devuelve al cliente: «sha256 HUELLA MODO DUEÑO» (el cliente lo valida).
HUELLA_LINEA = re.compile(r"sha256 ([0-9a-f]{64}) ([0-7]{3,4}) ([A-Za-z0-9_.-]{1,32}:[A-Za-z0-9_.-]{1,32})")
NOMBRE_OPERACION = re.compile(r"[a-z_]{1,20}")

# ── configuración firmada (verbo `configurar`, fase E de la 0.3.0) ───────────────────────────────────
# La bóveda firma la configuración con su clave de firma (`ssh-keygen -Y sign`, espacio de nombres
# ESPACIO_FIRMA). El nodo la verifica con el firmante fijado al instalarlo (principal PRINCIPAL_FIRMA) y la
# acepta solo si cabe entera en los límites duros y es más nueva que la instalada (`serie`, dentro del
# contenido firmado). Los límites y el firmante viven junto a la configuración, en el mismo directorio.
OPERACION_CONFIGURAR = "configurar"
ESPACIO_FIRMA = "boveda-orden-forzada"
PRINCIPAL_FIRMA = "boveda-nodos"
LIMITES_NOMBRE = "orden-forzada-limites.json"
FIRMANTE_NOMBRE = "orden-forzada-firmante"
CERROJO_CONFIG = ".orden-forzada.lock"
CONFIG_PREVIA_SUFIJO = ".previo"       # copia de la configuración anterior: RUTA_CONFIG + ".previo"
TOPE_NUEVA_CONFIG = 256 << 10          # el contenido firmado (la configuración entera)
TOPE_FIRMA = 8 << 10                   # una firma SSH de ed25519 pesa unos cientos de bytes
TOPE_ENVOLTORIO = TOPE_NUEVA_CONFIG + TOPE_FIRMA + (16 << 10)   # JSON que los envuelve (escapes incluidos)
SERIE_MAX = 2 ** 53                    # cabe en un JSON leído por cualquier parser

# ── límites: lo que NINGÚN límite puede abrir ─────────────────────────────────────────────────────────
# Patrones de directorio o fichero, componente a componente, con comodines de shell (`cron*` cubre cron.d,
# crontab…): cubren todo lo que cuelga de ellos. En el NODO se comparan la ruta tal cual y la RESUELTA (con
# todos sus enlaces, y las entradas sin comodín también resueltas: en Debian /lib es /usr/lib). Dentro de un
# CT solo por forma, porque el nodo no ve ese sistema de ficheros.
LISTA_NEGRA_NODO = (
    # Revisión 0.3.0, ronda 3 (N-C4). Lo que el root del sistema ejecuta o carga sin que nadie lo pida: los guiones
    # que sourcean los init.d (/etc/default), el de arranque (/etc/rc.local), las unidades transitorias (/run/systemd),
    # la base de paquetes (/var/lib/dpkg: sus guiones se ejecutan en la siguiente operación con apt o dpkg) y el
    # sistema de ficheros del clúster, donde está la configuración que sincroniza pmxcfs (/var/lib/pve-cluster).
    "/run/systemd", "/etc/default", "/etc/rc.local", "/var/lib/dpkg", "/var/lib/pve-cluster",
    "/etc/boveda", "/etc/pve", "/root", "/usr/local/lib/boveda",
    "/etc/cron*", "/var/spool/cron", "/etc/systemd", "/lib/systemd", "/usr/lib/systemd",
    "/etc/ssh", "/etc/sudoers*", "/etc/profile*", "/etc/ld.so*", "/etc/pam.d",
    "/etc/passwd", "/etc/shadow", "/etc/group", "/boot",
    # Revisión 0.3.0, ronda 2: paquetes, red, arranque de servicios, módulos, sudo, vzdump y los programas que van
    # primero en el PATH de la orden (/usr/local/bin y /usr/local/sbin).
    "/etc/logrotate.d", "/etc/apt", "/etc/network", "/etc/init.d", "/etc/udev", "/etc/modprobe.d",
    "/etc/update-motd.d", "/etc/sudo.conf", "/etc/vzdump.conf", "/usr/local/bin", "/usr/local/sbin",
)
LISTA_NEGRA_CT = (
    "/etc/cron*", "/var/spool/cron", "/etc/systemd", "/lib/systemd", "/usr/lib/systemd",
    "/etc/ssh", "/root/.ssh", "/etc/sudoers*", "/etc/profile*", "/etc/ld.so*", "/etc/pam.d",
    "/etc/passwd", "/etc/shadow", "/etc/group",
    # Lo mismo que en el nodo: en un CT el root también es root.
    "/etc/logrotate.d", "/etc/apt", "/etc/network", "/etc/init.d", "/etc/udev", "/etc/modprobe.d",
    "/etc/update-motd.d", "/etc/sudo.conf", "/etc/vzdump.conf", "/usr/local/bin", "/usr/local/sbin",
    # N-C4: lo mismo que en el nodo (guiones de root que se ejecutan o se cargan, y la base de paquetes).
    "/etc/default", "/etc/rc.local", "/var/lib/dpkg", "/run/systemd",
)
# 0.7.1: en una máquina, lo de un CT más lo propio de la bóveda (su receptor y sus límites), el arranque y las claves de
# cualquier usuario. Sin /root entero (como en un CT): en un VPS los servicios viven a menudo en /root/app.
LISTA_NEGRA_MAQUINA = LISTA_NEGRA_CT + (
    "/etc/boveda", "/usr/local/lib/boveda", "/boot", "/home/*/.ssh", "/etc/pve", "/var/lib/pve-cluster",
)
# Directorios del sistema. Una raíz de límites no puede ser uno de ellos NI un padre de ninguno: `/etc` entero
# abriría cron, sudo, la propia orden y los paquetes; `/` abriría todo. Solo se admiten subdirectorios concretos
# (`/etc/postfix`, `/etc/ssl/private`). Vale igual en el nodo y en los CT: el root de un CT también es root.
# N-C4 (ronda 3): /run, /dev, /proc y /sys son sistemas de ficheros del núcleo y de systemd; /var/lib es el estado de
# paquetes y servicios (dpkg, pmxcfs…), y su raíz abriría de golpe todo lo que cuelga de él. Sus subdirectorios
# concretos siguen admitidos como raíz, como cualquier otro, si la lista negra no los cubre.
DIRECTORIOS_SISTEMA = ("/etc", "/usr", "/var", "/lib", "/bin", "/sbin", "/boot", "/root",
                       "/run", "/dev", "/proc", "/sys", "/var/lib")


def _patron(ruta: str, patron: str) -> bool:
    """¿`ruta` cae dentro de `patron`? Componente a componente, con comodines de shell."""
    rc = [c for c in ruta.split("/") if c]
    pc = [c for c in patron.split("/") if c]
    return len(rc) >= len(pc) and all(fnmatch.fnmatchcase(r, p) for r, p in zip(rc, pc))


def _entradas_nodo(lista=LISTA_NEGRA_NODO) -> tuple:
    """La lista negra del nodo (o la de una máquina) más la resolución real de cada entrada sin comodín."""
    salida = []
    for p in lista:
        salida.append(p)
        if not any(c in p for c in "*?["):
            salida.append(os.path.realpath(p))
    return tuple(dict.fromkeys(salida))


# Auditoría 2026-12: en el nodo, de /etc/postfix solo se toca el mapa de contraseñas (y sus copias). Con `main.cf` se
# elige de dónde carga Postfix sus programas (`daemon_directory`), y al recargar los ejecuta root: quien controlase la
# bóveda se hacía root en el nodo sin pasar por la firma. La lista es de lo que SÍ, no de lo que no: `main.cf` y
# `master.cf` no son los únicos ficheros a los que Postfix obedece. La carpeta sigue valiendo como raíz.
CARPETA_POSTFIX = "/etc/postfix"
FICHERO_POSTFIX = re.compile(r"sasl_passwd(?:[._-][A-Za-z0-9._-]*)?")


def _postfix_ajeno(ruta: str) -> bool:
    return ruta.startswith(CARPETA_POSTFIX + "/") and not FICHERO_POSTFIX.fullmatch(ruta[len(CARPETA_POSTFIX) + 1:])


def bloqueada(ruta: str, nodo: bool) -> bool:
    """¿La ruta cae en la lista negra? En el nodo se mira también la ruta RESUELTA (todos los enlaces)."""
    if nodo:
        rutas = {ruta, os.path.realpath(ruta)}
        return any(_postfix_ajeno(x) for x in rutas) or any(_patron(x, p) for x in rutas for p in _entradas_nodo())
    return any(_patron(ruta, p) for p in LISTA_NEGRA_CT)


# 0.7.1: en una máquina, un usuario puede tener su casa en cualquier sitio (`git` en /srv/git): sus claves no se tocan
# en ninguna carpeta, ni por la ruta dada ni por la resuelta.
COMPONENTES_VETADOS_MAQUINA = (".ssh", ".gnupg")


def bloqueada_maquina(ruta: str) -> bool:
    """0.7.1: la lista negra de una máquina, sobre la ruta dada y sobre la RESUELTA (el receptor ve su disco), y
    cualquier carpeta de claves de un usuario (COMPONENTES_VETADOS_MAQUINA) esté donde esté."""
    rutas = {ruta, os.path.realpath(ruta)}
    if any(c in COMPONENTES_VETADOS_MAQUINA for x in rutas for c in x.split("/")):
        return True
    return any(_patron(x, p) for x in rutas for p in _entradas_nodo(LISTA_NEGRA_MAQUINA))


def _dentro(ruta: str, base: str) -> bool:
    """¿`ruta` es `base` o cuelga de él? Por componentes, nunca por cadena."""
    return ruta == base or ruta.startswith(base + "/")


def _raiz_del_sistema(raiz: str) -> bool:
    """¿La raíz es un directorio del sistema, o un padre de alguna entrada concreta de la lista negra o del sistema?
    Un padre así abre también lo que está bloqueado dentro. Las entradas con comodín no entran aquí: las cubre
    `bloqueada`, que compara la propia raíz contra el patrón."""
    concretas = [p for p in (*DIRECTORIOS_SISTEMA, *LISTA_NEGRA_NODO, *LISTA_NEGRA_CT)
                 if not any(c in p for c in "*?[")]
    return any(_dentro(p, raiz) for p in concretas)


# B3 (ronda 4, informe §2 «bloquear enteros /proc, /sys, /dev, /run y /usr en el nodo»): en el NODO ninguna raíz puede
# caer dentro de estos árboles ni ser uno de ellos. Solo el nodo: un CT tiene su propio /proc, /run, /usr...
SUBARBOLES_NODO_VETADOS = ("/proc", "/sys", "/dev", "/usr", "/run")


def raiz_valida(valor, nodo: bool) -> bool:
    """Una raíz de límites: ruta absoluta, distinta de `/`, que no caiga en la lista negra, que no sea un directorio
    del sistema ni padre de uno, y (en el nodo) que ni ella ni su ruta RESUELTA caigan en un árbol del sistema."""
    if not ruta_ok(valor) or valor == "/" or bloqueada(valor, nodo) or _raiz_del_sistema(valor):
        return False
    if not nodo:
        return True
    resuelta = os.path.realpath(valor)
    if _raiz_del_sistema(resuelta):
        return False
    return not any(_dentro(r, base) for r in (valor, resuelta) for base in SUBARBOLES_NODO_VETADOS)


def raiz_valida_maquina(valor) -> bool:
    """0.7.1: una raíz de una máquina. Como la de un CT (no es `/`, ni un directorio del sistema ni padre de uno), con
    la lista negra de máquina, y además, como en el nodo, ni ella ni su ruta resuelta caen en un árbol del sistema."""
    if not ruta_ok(valor) or valor == "/" or bloqueada_maquina(valor) or _raiz_del_sistema(valor):
        return False
    resuelta = os.path.realpath(valor)
    if _raiz_del_sistema(resuelta):
        return False
    return not any(_dentro(r, base) for r in (valor, resuelta) for base in SUBARBOLES_NODO_VETADOS)


def ruta_ok(valor) -> bool:
    """Ruta absoluta, sin `..`, sin `//`, sin barra final. Lo mismo para la configuración y para la orden."""
    return (isinstance(valor, str) and RUTA.fullmatch(valor) is not None
            and ".." not in valor.split("/") and "//" not in valor and not valor.endswith("/"))


def _entero_o_nodo(valor) -> bool:
    """«nodo», un número de guest o, en una máquina (0.7.1), «local». Qué vale en cada sitio lo dicen los límites."""
    return valor in ("nodo", OBJETIVO_LOCAL) or re.fullmatch(r"[0-9]{1,9}", valor or "") is not None


# 0.15.0: un Secret de Kubernetes, como la ruta de un .env: /kubernetes/ESPACIO/SECRET. No existe en el disco.
KUBERNETES = "/kubernetes/"
ESPACIO_KUBERNETES = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
RUTA_KUBERNETES = re.compile(r"/kubernetes/(" + ESPACIO_KUBERNETES.pattern + r")/([a-z0-9](?:[a-z0-9.-]{0,180}[a-z0-9])?)")

HUELLA_HEX = re.compile(r"[0-9a-f]{64}")
HOST_MYSQL = re.compile(r"[A-Za-z0-9%][A-Za-z0-9%._-]{0,59}")
# 0.7.2: una contraseña de base de datos que se escribe por las operaciones. Va por stdin, nunca por argv, y dentro de
# una sentencia SQL entre comillas simples: solo caracteres que no pueden cerrarla ni escapar (las que genera la bóveda
# para una base son alfanuméricas, ver motor/rotacion/rotar_clave_bd.generar).
CLAVE_BD = re.compile(rb"[A-Za-z0-9._~+-]{12,128}")


def _contenedor_o_nada(valor) -> bool:
    return valor == "-" or CONTENEDOR.fullmatch(valor or "") is not None


VALIDOS = {
    "objetivo": _entero_o_nodo,
    "ruta": ruta_ok,
    "dir": ruta_ok,
    "modo": MODO_ARG.fullmatch,
    "previo": PREVIO.fullmatch,
    "dueno": DUENO_ARG.fullmatch,
    "sello": SELLO.fullmatch,
    "contenedor": CONTENEDOR.fullmatch,
    "unidad": UNIDAD.fullmatch,
    "base": BASE.fullmatch,
    "relacion": RELACION.fullmatch,
    "columna": IDENT.fullmatch,
    "condicion": CONDICION.fullmatch,
    "quien": QUIEN.fullmatch,
    "huella": HUELLA_HEX.fullmatch,
    "contenedor_o_nada": _contenedor_o_nada,
    "rol": IDENT.fullmatch,
    "host_mysql": HOST_MYSQL.fullmatch,
    "url": URL_PRUEBA.fullmatch,
    "segundos": SEGUNDOS.fullmatch,
    "usuario": USUARIO_SSH.fullmatch,
    "comentario": COMENTARIO_AUT.fullmatch,
    "accion": ACCION_AUT.fullmatch,
    "accion_entrada": ACCION_ENTRADA.fullmatch,
    "indice": lambda v: bool(re.fullmatch(r"(0|[1-9][0-9]{0,2})", v)),
    "destino": lambda v: bool(NODO.fullmatch(v)) and v not in ("local", "nodo"),
    "nombre_clave": NOMBRE_CLAVE.fullmatch,
    "accion_servicio": ACCION_SERVICIO.fullmatch,
    "accion_usuario": ACCION_USUARIO.fullmatch,
    "accion_root_aut": ACCION_ROOT_AUT.fullmatch,
    "ruta_kubernetes": lambda v: ruta_ok(v) and RUTA_KUBERNETES.fullmatch(v) is not None,
}

# operación -> (tipos de argumento, ¿lleva contenido por stdin?)
OPERACIONES = {
    # 0.5, solo lectura (no dependen de la configuración firmada, sí de los límites del nodo).
    "inventario": (("objetivo",), False),
    "buscar": (("objetivo",), False),
    "leer_adoptar": (("objetivo", "ruta"), False),
    "huellas_copias": (("objetivo",), True),
    # 0.7.2, solo lectura: los proyectos de docker compose y las unidades de systemd que corren (Explorar).
    "servicios": (("objetivo",), False),
    # 0.7.2, solo lectura con la configuración firmada: lo que necesita «¿usa el proceso vivo lo que dice el vault?»
    # (motor/verificacion/vivo.py). Por stdin, los NOMBRES de las variables que se miran.
    "vivo": (("objetivo",), True),
    "leer": (("objetivo", "ruta"), False),
    "escribir": (("objetivo", "ruta", "modo", "previo", "dueno", "sello", "huella"), True),
    "leer_dentro": (("objetivo", "contenedor", "ruta"), False),
    "escribir_dentro": (("objetivo", "contenedor", "ruta", "modo", "previo", "dueno", "sello", "huella"), True),
    "recrear": (("objetivo", "dir"), False),
    "reiniciar": (("objetivo", "unidad"), False),
    "estado": (("objetivo", "unidad"), False),
    "en_fallo": (("objetivo",), False),
    "contenedores": (("objetivo",), False),
    "prueba_http": (("objetivo", "url", "segundos"), False),
    "postgres_fila": (("objetivo", "base", "relacion", "columna", "condicion", "huella"), True),
    "postgres_estado": (("objetivo", "base", "relacion", "columna", "condicion"), False),
    # 0.7.2: la contraseña de un rol de base de datos (rotación de modo postgres/mysql). La nueva va por stdin.
    "postgres_rol": (("objetivo", "contenedor_o_nada", "rol", "huella"), True),
    "postgres_probar": (("objetivo", "contenedor_o_nada", "base", "rol"), True),
    "mysql_usuario": (("objetivo", "rol", "host_mysql", "huella"), True),
    "mysql_probar": (("objetivo", "base", "rol"), True),
    "postfix_recargar": (("objetivo", "ruta"), False),
    # 0.7.3: la línea de una clave pública en `authorized_keys` de un usuario de los límites (`ssh_usuarios`), y las
    # líneas de la bóveda que tiene. La clave llega por stdin.
    "autorizar": (("objetivo", "usuario", "comentario", "accion"), True),
    "autorizadas": (("objetivo", "usuario"), False),
    # 0.9.1, nivel `lectura`: por usuario, las claves privadas de su ~/.ssh (solo la pública o la huella) y las líneas
    # de su authorized_keys (tipo, clave pública, from=, si lleva command=, comentario). Nunca una privada.
    "claves_listar": (("objetivo",), False),
    # 0.7.3: rotar la clave con la que la bóveda entra en una máquina (solo `local`, en modo máquina): leer las suyas,
    # añadir otra con las MISMAS opciones (`command=`, `restrict`, `from=`) o dejar solo una. La clave, por stdin.
    "entrada": (("objetivo", "accion_entrada"), True),
    # 0.9.2: otra operación, firmada por una passkey de las que registró la consola (ver `verificar_firmada`).
    "firmada": (("objetivo", "indice"), True),
    # 0.7.4: «Darle acceso directo»: instala en un CT de este nodo el receptor de una máquina, con las raíces de los CT
    # de estos límites, el mismo firmante y el mismo `from=`, y la clave de stdin. El CT pasa a ser un destino.
    "dar_acceso": (("objetivo", "destino"), True),
    # 0.9.3: el catálogo de root (ver `ejecutar_root`). Solo con el nivel `root` y dentro de `firmada`.
    "root_clave_generar": (("objetivo", "usuario", "nombre_clave"), False),
    "root_clave_borrar": (("objetivo", "usuario", "nombre_clave"), False),
    "root_autorizar": (("objetivo", "usuario", "accion_root_aut"), True),
    "root_fichero_leer": (("objetivo", "ruta"), False),
    "root_fichero_escribir": (("objetivo", "ruta", "modo", "previo", "dueno", "sello", "huella"), True),
    "root_servicio": (("objetivo", "unidad", "accion_servicio"), False),
    "root_usuario": (("objetivo", "usuario", "accion_usuario"), False),
    # 0.15.0, Kubernetes: qué hay en un Secret (nombres), quién lo usa y cómo está; y reiniciar lo que lo usa.
    "kubernetes_estado": (("objetivo", "ruta_kubernetes"), False),
    "kubernetes_reiniciar": (("objetivo", "ruta_kubernetes"), False),
    "cerrojo_tomar": (("objetivo", "quien"), False),
    "cerrojo_leer": (("objetivo",), False),
    "cerrojo_soltar": (("objetivo", "quien"), False),
    # Solo `configurar nodo`: el contenido firmado va por stdin (ver `_leer_envoltorio`).
    OPERACION_CONFIGURAR: (("objetivo",), True),
}
OPERACIONES_DE_LECTURA_LIBRE = {"inventario", "buscar", "leer_adoptar", "huellas_copias", "servicios", "claves_listar"}

# 0.9.1: el nivel de cada objetivo (un CT o VM, el propio nodo, o `local` en una máquina) lo fijan los límites, desde la
# consola (`instalar_nodo.py --nivel OBJ=NIVEL`). Sin decir nada, `secretos`: lo de siempre. La configuración firmada
# puede BAJARLO (la bóveda renuncia), nunca subirlo.
NIVELES = ("lectura", "secretos", "root")
NIVEL_DEFECTO = "secretos"
# Lo que basta con `lectura`: mirar, sin escribir nada.
OPERACIONES_DE_NIVEL_LECTURA = {"inventario", "buscar", "leer_adoptar", "huellas_copias", "servicios", "claves_listar",
                                "vivo", "leer", "leer_dentro", "estado", "en_fallo", "contenedores", "prueba_http",
                                "postgres_estado", "autorizadas", "kubernetes_estado"}
# Lo que no depende del nivel: el cerrojo, recibir la configuración y la propia clave de entrada (que no amplía nada).
OPERACIONES_SIN_NIVEL = {"cerrojo_tomar", "cerrojo_leer", "cerrojo_soltar", "configurar", "entrada", "firmada"}
# 0.9.3: las del catálogo de root: nivel `root` y siempre con la firma de una passkey (`necesita_firma`).
OPERACIONES_DE_ROOT = {"root_clave_generar", "root_clave_borrar", "root_autorizar", "root_fichero_leer",
                       "root_fichero_escribir", "root_servicio", "root_usuario"}
OPERACIONES_DE_CT = {"buscar", "leer_adoptar", "servicios", "vivo",
                     "reiniciar", "estado", "en_fallo", "contenedores", "prueba_http", "recrear",
                     "leer_dentro", "escribir_dentro", "postgres_fila", "postgres_estado",
                     "postgres_rol", "postgres_probar", "mysql_usuario", "mysql_probar",
                     "autorizar", "autorizadas", "kubernetes_estado", "kubernetes_reiniciar"}
OPERACIONES_DE_CLAVE_BD = {"postgres_rol", "postgres_probar", "mysql_usuario", "mysql_probar"}
OPERACIONES_DE_NODO = {"inventario", "postfix_recargar", "cerrojo_tomar", "cerrojo_leer", "cerrojo_soltar",
                       OPERACION_CONFIGURAR}
OPERACIONES_DE_ESCRITURA = {"escribir", "escribir_dentro"}

# Los guiones se ejecutan con `sh -c GUION _ ARG…`: los datos son $1, $2…, nunca texto del guion.
# Lectura por descriptor (N-C): el nombre se abre UNA vez, sin seguir enlaces, y lo que se lee sale del
# descriptor. Tras abrir, el nombre tiene que seguir siendo el mismo inodo; si no, falla cerrado (6).
GUION_LEER = r'''
[ -L "$1" ] && exit 6
[ -f "$1" ] || exit 3
exec 3< "$1" || exit 6
[ -f /proc/$$/fd/3 ] && [ ! -L "$1" ] && [ "$(stat -c %d:%i -- "$1")" = "$(stat -L -c %d:%i /proc/$$/fd/3)" ] || exit 6
exec cat <&3
'''

GUION_ESCRIBIR = r'''
umask 077
ruta=$1
modo=$2
previo=$3
dueno=$4
sello=$5
want=$6
d=$(dirname -- "$ruta")
tmp=""
tmpc=""
# Si el guion muere a mitad, el temporal no se queda con el secreto dentro: el trap lo quita (rm no sigue enlaces).
trap 'rm -f -- "$tmp" "$tmpc" 2>/dev/null' EXIT
trap 'exit 6' INT TERM HUP
# Escritura por descriptor y renombrado. El temporal se nombra al azar sin crearlo (mktemp -u) y se crea
# EXCLUSIVAMENTE con noclobber: si alguien ha puesto algo en ese nombre, la creación falla. A partir de ahí
# todo se hace por el descriptor (/proc/$$/fd/N): nunca por nombre hasta el renombrado. Así un enlace que
# se ponga en el nombre no recibe ningún dato ni cambia modo o dueño ajenos. El renombrado (mv -T, rename(2))
# sustituye lo que haya en el destino, enlaces incluidos. Tras el renombrado se comprueba que el destino es
# el inodo que se escribió; si no, falla cerrado. Requiere /proc/PID/fd (si la imagen no lo tiene, cierra).
[ -d /proc/$$/fd ] || exit 6
command -v mktemp >/dev/null 2>&1 && command -v mv >/dev/null 2>&1 || exit 6
existe=0
if [ "$previo" = nuevo ]; then
  if [ -e "$ruta" ] || [ -L "$ruta" ]; then exit 7; fi
else
  [ -f "$ruta" ] && [ ! -L "$ruta" ] || exit 7
  # Un solo descriptor de lectura sobre $ruta. Todo lo que se lee de él (huella previa, copia, modo y dueño)
  # sale de /proc/$$/fd/5, nunca del nombre. Tras abrirlo, sin seguir enlaces, el nombre tiene que seguir siendo
  # ese inodo. (Un FIFO puesto en el nombre entre la comprobación y la apertura bloquea la apertura: es un
  # cuelgue, no una escritura ajena; ver la documentación.)
  exec 5< "$ruta" || exit 7
  [ -f /proc/$$/fd/5 ] && [ ! -L "$ruta" ] && [ "$(stat -c %d:%i -- "$ruta")" = "$(stat -L -c %d:%i /proc/$$/fd/5)" ] || exit 7
  [ "$(sha256sum /proc/$$/fd/5 | cut -c1-64)" = "$previo" ] || exit 7
  existe=1
fi
# Restos de temporales de escrituras muertas (sin seguir enlaces: rm no sigue).
for x in "$d"/.boveda-escritura.???????? "$d"/.boveda-copia.????????; do
  if [ -e "$x" ] || [ -L "$x" ]; then rm -f -- "$x"; fi
done
if [ "$existe" = 1 ]; then
  # Copia previa .bak-<sello>, por el mismo camino (descriptor 4 y renombrado sobre el nombre de la copia).
  copia="$ruta.bak-$sello"
  tmpc=$(mktemp -u -- "$d/.boveda-copia.XXXXXXXX") || exit 6
  set -C
  exec 4> "$tmpc" || exit 6
  set +C
  cat /proc/$$/fd/5 >&4 && chmod 600 /proc/$$/fd/4 || { exec 4>&-; rm -f -- "$tmpc"; exit 6; }
  idc=$(stat -L -c %d:%i /proc/$$/fd/4) || { exec 4>&-; rm -f -- "$tmpc"; exit 6; }
  exec 4>&-
  mv -T -- "$tmpc" "$copia" || { rm -f -- "$tmpc"; exit 6; }
  [ ! -L "$copia" ] && [ "$(stat -c %d:%i -- "$copia")" = "$idc" ] || exit 6
  # Retención: solo copias del patrón del sello (catorce dígitos). Un enlace se quita sin seguirlo.
  regulares=0
  for v in "$ruta".bak-[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]-[0-9][0-9][0-9][0-9][0-9][0-9]; do
    if [ -L "$v" ]; then rm -f -- "$v"; elif [ -f "$v" ]; then regulares=$((regulares + 1)); fi
  done
  n=0
  for v in "$ruta".bak-[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]-[0-9][0-9][0-9][0-9][0-9][0-9]; do
    [ -f "$v" ] && [ ! -L "$v" ] || continue
    n=$((n + 1))
    [ "$n" -le $((regulares - 2)) ] || continue
    # Borrado simple: rm no sigue enlaces. El borrado seguro no garantiza nada en tmpfs, ZFS ni sistemas con copia
    # en escritura, y además sigue enlaces, así que no se usa.
    rm -f -- "$v"
  done
fi
tmp=$(mktemp -u -- "$d/.boveda-escritura.XXXXXXXX") || exit 6
set -C
exec 3> "$tmp" || exit 6
set +C
cat >&3 || { exec 3>&-; rm -f -- "$tmp"; exit 6; }
# Modo y dueño finales: justo antes de la huella y del renombrado (el temporal es 0600 mientras se escribe).
# Lo que se conserva del fichero que hay (modo y dueño): un formato parcial no los cambia.
if [ "$existe" = 1 ]; then
  orig=$(stat -L -c '%a %u %g' /proc/$$/fd/5) || { exec 3>&-; rm -f -- "$tmp"; exit 6; }
  exec 5<&-
  set -- $orig
  chown "$2:$3" /proc/$$/fd/3 2>/dev/null
  chmod "$1" /proc/$$/fd/3 || { exec 3>&-; rm -f -- "$tmp"; exit 6; }
fi
[ -s /proc/$$/fd/3 ] || { exec 3>&-; rm -f -- "$tmp"; exit 6; }
if [ "$modo" != - ]; then chmod "$modo" /proc/$$/fd/3 || { exec 3>&-; rm -f -- "$tmp"; exit 6; }; fi
if [ "$dueno" != - ]; then chown "$dueno" /proc/$$/fd/3 || { exec 3>&-; rm -f -- "$tmp"; exit 6; }; fi
# La huella del contenido que quedó en el descriptor, antes de renombrar: un contenido cortado no se instala.
got=$(sha256sum /proc/$$/fd/3 | cut -c1-64)
[ "$got" = "$want" ] || { exec 3>&-; rm -f -- "$tmp"; exit 6; }
idf=$(stat -L -c %d:%i /proc/$$/fd/3) || { exec 3>&-; rm -f -- "$tmp"; exit 6; }
# El informe sale del descriptor (mismo inodo que quedará en el destino), no del nombre.
informe="$got $(stat -L -c '%a %U:%G' /proc/$$/fd/3)" || { exec 3>&-; rm -f -- "$tmp"; exit 6; }
exec 3>&-
mv -T -- "$tmp" "$ruta" || { rm -f -- "$tmp"; exit 6; }
# Tras el renombrado: el destino tiene que ser el inodo escrito (no un enlace que se pusiera en el nombre).
[ ! -L "$ruta" ] && [ "$(stat -c %d:%i -- "$ruta")" = "$idf" ] || exit 6
echo "$informe"
'''

GUION_RECREAR = r'''
set -f
d=$1
shift
# 0.7.2: los cuatro nombres que acepta docker compose (compose.yaml es el de hoy), en su orden de preferencia.
base=
for n in compose.yaml compose.yml docker-compose.yaml docker-compose.yml; do
  if [ -f "$d/$n" ]; then base=$n; break; fi
done
[ -n "$base" ] || exit 3
cd -- "$d" || exit 4
id=$(docker compose ps -q 2>/dev/null | head -n 1)
ficheros=
if [ -n "$id" ]; then
  ficheros=$(docker inspect --format '{{index .Config.Labels "com.docker.compose.project.config_files"}}' "$id" 2>/dev/null)
fi
if [ -n "$ficheros" ]; then
  viejo=$IFS
  IFS=,
  for f in $ficheros; do set -- "$@" -f "$f"; done
  IFS=$viejo
else
  set -- -f "$base"
fi
exec docker compose "$@" up -d --force-recreate
'''

GUION_REINICIAR = 'exec systemctl restart "$1"'
GUION_ESTADO = 'systemctl is-active "$1" 2>/dev/null\nexit 0'
GUION_EN_FALLO = "systemctl --failed --plain --no-legend --no-pager 2>/dev/null | cut -d ' ' -f 1\nexit 0"
GUION_POSTFIX = 'postmap "$1" || exit 4\nsystemctl reload postfix 2>/dev/null || systemctl restart postfix'

# 0.7.3: `authorized_keys` de un usuario. La parte que toca el fichero corre COMO ESE USUARIO (runuser o setpriv): un
# usuario que cambie su `.ssh` por un enlace a la de root entre la comprobación y el `mv` solo puede escribir donde ya
# podía. Solo se tocan las líneas «tipo blob COMENTARIO» con el comentario exacto de este secreto; las demás quedan
# tal cual y en su orden. Si la clave ya está en otra línea (la de la propia bóveda con su `command=`, o una que puso
# la persona), se niega (7): no se cambian las restricciones de una línea ajena. `poner` deja una sola línea con ese
# comentario (en el sitio de la primera); `anadir` añade la nueva al final y conserva las otras (la rotación quita la
# vieja después). `leer` da las líneas de la bóveda. Códigos: 3 no existe el usuario, 5 no hay cómo cambiar de
# usuario, 9 `.ssh` o el fichero no son lo que deben (un enlace, un directorio).
GUION_AUTORIZAR_DENTRO = r'''
set -u
umask 077
d="$1/.ssh"; f="$d/authorized_keys"
[ -L "$d" ] && exit 9
if [ ! -d "$d" ]; then
  [ "$3" = leer ] && exit 0
  [ -e "$d" ] && exit 9
  mkdir -m 700 "$d" || exit 4
fi
[ -L "$f" ] && exit 9
src=/dev/null
if [ -e "$f" ]; then [ -f "$f" ] || exit 9; src=$f; fi
if [ "$3" = leer ]; then
  awk 'NF == 3 && $3 ~ /^boveda:[a-z0-9_]+$/' "$src"; exit 0
fi
t=$(mktemp "$d/.boveda-XXXXXX") || exit 4
awk -v c="$2" -v l="$4" -v a="$3" '
BEGIN { split(l, k, " "); b = k[2]; p = 0; aj = 0 }
NF == 3 && $3 == c { if (a == "poner") { if (!p) { print l " " c; p = 1 } next } if ($2 == b) next; print; next }
{ for (i = 1; i <= NF; i++) if ($i == b) aj = 1; print }
END { if (aj) exit 7; if (!p) print l " " c }' "$src" > "$t" || { r=$?; rm -f "$t"; exit $r; }
chmod 600 "$t" && mv -f "$t" "$f" || { rm -f "$t"; exit 4; }
awk -v c="$2" 'NF == 3 && $3 == c' "$f"
'''
GUION_AUTORIZAR = (r"""
set -u
u=$1; c=$2; a=$3; l=
if [ "$a" != leer ]; then l=$(head -c 9000) || exit 4; fi
ent=$(getent passwd "$u") || exit 3
h=$(printf '%s\n' "$ent" | cut -d: -f6)
case "$h" in /?*) ;; *) exit 3 ;; esac
g=""" + "'" + GUION_AUTORIZAR_DENTRO.replace("'", "'\\''") + "'" + r"""
if [ "$(id -u "$u")" = 0 ]; then
  sh -c "$g" _ "$h" "$c" "$a" "$l"
elif command -v runuser >/dev/null 2>&1; then
  runuser -u "$u" -- sh -c "$g" _ "$h" "$c" "$a" "$l"
elif command -v setpriv >/dev/null 2>&1; then
  setpriv --reuid="$(id -u "$u")" --regid="$(id -g "$u")" --init-groups -- sh -c "$g" _ "$h" "$c" "$a" "$l"
else
  exit 5
fi
""")

# Estado de los contenedores para el healthcheck: `docker ps -a` y el contador de reinicios de cada
# uno. Sin Docker, dice SIN_DOCKER y el cliente mira la unidad de systemd. Una línea «SIN_DOCKER» o
# «DOCKER», las de `nombre<TAB>estado`, «--REINICIOS--» y las de `nombre cuenta`.
GUION_CONTENEDORES = r'''
command -v docker >/dev/null 2>&1 || { echo SIN_DOCKER; exit 0; }
echo DOCKER
docker ps -a --format '{{.Names}}\t{{.Status}}' || exit 4
echo --REINICIOS--
docker ps -q | xargs -r docker inspect --format '{{.Name}} {{.RestartCount}}' 2>/dev/null | sort
exit 0
'''

# La prueba funcional: el código HTTP que devuelve la URL de loopback, desde dentro del CT.
GUION_PRUEBA = r'''
curl -s -o /dev/null -w '%{http_code}' -m "$2" "$1" 2>/dev/null || true
'''

# El temporal se crea EXCLUSIVAMENTE (set -C) y se escribe, se pone dueño y modo, por el descriptor 3, igual que
# GUION_ESCRIBIR: un enlace puesto en ese nombre no recibe el valor ni cambia de dueño. La limpieza (trap) se
# arma solo después de crearlo, para no borrar un nombre que no era nuestro.
GUION_POSTGRES = r'''
umask 077
tmp=$1
base=$2
sql=$3
[ -d /proc/$$/fd ] || exit 6
set -C
exec 3> "$tmp" || exit 6
set +C
trap 'rm -f -- "$tmp" 2>/dev/null' EXIT
cat >&3 || exit 6
chown postgres /proc/$$/fd/3 2>/dev/null
chmod 400 /proc/$$/fd/3 || exit 6
exec 3>&-
runuser -u postgres -- psql -d "$base" -v ON_ERROR_STOP=1 -X -q -tA -c "$sql"
rc=$?
rm -f -- "$tmp"
exit $rc
'''

# Solo lectura: cuántas filas casan y la longitud del valor. El valor no sale del CT.
GUION_POSTGRES_ESTADO = r'''
runuser -u postgres -- psql -d "$1" -X -q -tA -c "$2"
'''

# El cerrojo: `$1` es la ruta. `cerrojo_tomar` no sobrescribe (noclobber); lo que escribe es quién lo toma.
GUION_CERROJO_TOMAR = r'''
set -C
printf '%s\n' "$2" > "$1"
'''
# Los dos guiones del cerrojo abren el nombre por descriptor, como GUION_LEER (N-C).
GUION_CERROJO_LEER = r'''
[ -L "$1" ] && exit 6
[ -f "$1" ] || exit 3
exec 3< "$1" || exit 6
[ -f /proc/$$/fd/3 ] && [ ! -L "$1" ] && [ "$(stat -c %d:%i -- "$1")" = "$(stat -L -c %d:%i /proc/$$/fd/3)" ] || exit 6
stat -L -c %s /proc/$$/fd/3 || exit 4
exec cat <&3
'''
GUION_CERROJO_SOLTAR = r'''
[ -L "$1" ] && exit 6
[ -e "$1" ] || exit 0
[ -f "$1" ] || exit 6
exec 3< "$1" || exit 6
[ -f /proc/$$/fd/3 ] && [ ! -L "$1" ] && [ "$(stat -c %d:%i -- "$1")" = "$(stat -L -c %d:%i /proc/$$/fd/3)" ] || exit 6
if [ -s /proc/$$/fd/3 ] && [ "$(cat <&3)" != "$2" ]; then exit 9; fi
rm -f -- "$1"
'''

# 0.5: los nombres que buscan `buscar` y `huellas_copias` (los de motor/copias.py, más claves y compose).
NOMBRES_BUSCAR = ("-name '.env' -o -name '.env.*' -o -name '*.env' -o -name '*.env.*' -o -name 'docker-compose*.y*ml' "
                  "-o -name 'compose*.y*ml' -o -name '*.conf' -o -name '*.ini' -o -name '*.toml' -o -name 'config.php' "
                  "-o -name 'sasl_passwd' -o -name '.pgpass' -o -name '*.pem' -o -name '*.key'")
NOMBRES_COSECHA = NOMBRES_BUSCAR + " -o -name '*.yaml' -o -name '*.yml' -o -name '*.json'"

# `leer_adoptar` (revisión de seguridad de la 0.5, H1): como GUION_LEER, y además la ruta RESUELTA del descriptor
# abierto tiene que ser la dada. Un enlace en cualquier componente (`/opt/x` -> `/etc`) la cambia y se niega (6):
# solo se lee lo que de verdad está dentro de las raíces. También cierra la carrera entre comprobar y abrir.
GUION_LEER_ADOPTAR = r'''
[ -L "$1" ] && exit 6
[ -f "$1" ] || exit 3
exec 3< "$1" || exit 6
[ -f /proc/$$/fd/3 ] && [ "$(readlink -f /proc/$$/fd/3)" = "$1" ] || exit 6
exec cat <&3
'''

# `buscar`: tamaño, fecha y ruta de los ficheros con aspecto de secretos, dentro de las raíces. Sin contenidos.
# $1 profundidad, $2 máximo, el resto las raíces. Un enlace como raíz no se sigue; find no sigue enlaces.
GUION_BUSCAR = r'''
prof=$1
max=$2
shift 2
for r in "$@"; do
  [ -d "$r" ] && [ ! -L "$r" ] && [ "$(readlink -f "$r")" = "$r" ] || continue
  find "$r" -xdev -maxdepth "$prof" -type f \( @NOMBRES@ \) -size -1024k 2>/dev/null
done | head -n "$max" | while IFS= read -r f; do
  stat -c '%s %Y %n' -- "$f" 2>/dev/null
done
exit 0
'''.replace("@NOMBRES@", NOMBRES_BUSCAR)

# 0.7.2, contraseñas de bases de datos. La contraseña llega por stdin y se queda en una variable del shell: `printf`
# es una orden interna (no se ejecuta, no sale en `ps`) y la sentencia va a psql/mysql por su stdin. El testigo del
# cambio NO es un eco: el hash guardado tiene que cambiar (así se aprendió en las herramientas de antes: un ALTER que
# no llegaba decía que sí). $1 contenedor o «-», $2 rol. Códigos: 0 hecho, 4 no cambió o no se pudo, 2 clave no válida.
GUION_POSTGRES_ROL = r'''
export LC_ALL=C LANG=C
pw=$(cat)
case "$pw" in ""|*[!A-Za-z0-9._~+-]*) exit 2;; esac
psql_root() {
  if [ "$1" = - ]; then su postgres -s /bin/sh -c 'psql -X -q -tA -v ON_ERROR_STOP=1 -f -'
  else docker exec -i "$1" psql -X -U postgres -q -tA -v ON_ERROR_STOP=1 -f -; fi
}
H() { printf "select md5(rolpassword) from pg_authid where rolname = '%s';\n" "$2" | psql_root "$1" 2>/dev/null | tail -1; }
antes=$(H "$1" "$2")
[ -n "$antes" ] || exit 4
printf "ALTER ROLE %s WITH PASSWORD '%s';\n" "$2" "$pw" | psql_root "$1" >/dev/null 2>&1 || exit 4
despues=$(H "$1" "$2")
[ -n "$despues" ] && [ "$antes" != "$despues" ] || exit 4
echo CAMBIADO
'''

# Conectar de verdad con la contraseña: la prueba, no un healthcheck. Se busca una línea que sea EXACTAMENTE «1».
# $1 contenedor o «-», $2 base, $3 rol. La contraseña va en el entorno de psql, que solo ve root y ese proceso.
GUION_POSTGRES_PROBAR = r'''
export LC_ALL=C LANG=C
pw=$(cat)
case "$pw" in ""|*[!A-Za-z0-9._~+-]*) exit 2;; esac
if [ "$1" = - ]; then
  r=$(PGPASSWORD="$pw" psql -X -h 127.0.0.1 -U "$3" -d "$2" -tAc 'select 1' 2>/dev/null)
else
  r=$(printf '%s' "$pw" | docker exec -i "$1" sh -c 'PGPASSWORD=$(cat) psql -X -h 127.0.0.1 -U "$1" -d "$2" -tAc "select 1"' _ "$3" "$2" 2>/dev/null)
fi
printf '%s\n' "$r" | grep -qx 1 || exit 4
echo CONECTA
'''

# MariaDB/MySQL por el socket de root. $1 rol, $2 host.
GUION_MYSQL_USUARIO = r'''
export LC_ALL=C LANG=C
pw=$(cat)
case "$pw" in ""|*[!A-Za-z0-9._~+-]*) exit 2;; esac
H() { printf "select authentication_string from mysql.user where user = '%s' and host = '%s';\n" "$1" "$2" | mysql -N -B 2>/dev/null | tail -1; }
antes=$(H "$1" "$2")
[ -n "$antes" ] || exit 4
printf "ALTER USER '%s'@'%s' IDENTIFIED BY '%s';\nFLUSH PRIVILEGES;\n" "$1" "$2" "$pw" | mysql >/dev/null 2>&1 || exit 4
despues=$(H "$1" "$2")
[ -n "$despues" ] && [ "$antes" != "$despues" ] || exit 4
echo CAMBIADO
'''

# $1 base, $2 rol. Se busca una línea que sea EXACTAMENTE «42».
GUION_MYSQL_PROBAR = r'''
export LC_ALL=C LANG=C
pw=$(cat)
case "$pw" in ""|*[!A-Za-z0-9._~+-]*) exit 2;; esac
r=$(MYSQL_PWD="$pw" mysql -u "$2" -N -B -e 'select 42' "$1" 2>/dev/null)
printf '%s\n' "$r" | grep -qx 42 || exit 4
echo CONECTA
'''

# 0.7.2, `servicios`: los proyectos de docker compose (de las etiquetas que pone compose a cada contenedor) y las
# unidades de systemd que corren. Nombres y rutas, nunca el entorno ni el contenido de nada. Cada línea va marcada
# (D o S) y separada por tabuladores; quien la recibe la valida campo a campo (`servicios_de`).
GUION_SERVICIOS = r'''
if command -v docker >/dev/null 2>&1; then
  docker ps --format '{{.Label "com.docker.compose.project"}}\t{{.Label "com.docker.compose.project.working_dir"}}\t{{.Label "com.docker.compose.project.config_files"}}\t{{.Names}}' 2>/dev/null | sed 's/^/D\t/'
fi
if command -v systemctl >/dev/null 2>&1; then
  systemctl list-units --type=service --state=running --no-legend --plain 2>/dev/null | while read -r u _; do
    printf 'S\t%s\n' "$u"
  done
fi
exit 0
'''

# 0.7.2, `vivo`: el entorno de los contenedores que corren (una línea JSON por contenedor: nombre, carpeta de compose y
# entorno), cuándo arrancó cada unidad activa y cuándo cambió cada fichero. $1 es cuántas unidades vienen; luego las unidades y
# los ficheros. Lo que sale se filtra en `vivo_de`: solo los contenedores y las variables que tocan.
GUION_VIVO = r'''
n=$1
shift
if command -v docker >/dev/null 2>&1; then
  for c in $(docker ps -q 2>/dev/null); do
    docker inspect --format '{"n":{{json .Name}},"d":{{json (index .Config.Labels "com.docker.compose.project.working_dir")}},"e":{{json .Config.Env}}}' "$c" 2>/dev/null | sed 's/^/C\t/'
  done
fi
i=0
for a in "$@"; do
  if [ "$i" -lt "$n" ]; then
    e=
    if systemctl is-active --quiet "$a" 2>/dev/null; then
      ts=$(systemctl show -p ActiveEnterTimestamp --value "$a" 2>/dev/null)
      case "$ts" in ""|n/a) ;; *) e=$(date -d "$ts" +%s 2>/dev/null) ;; esac
    fi
    printf 'U\t%s\t%s\n' "$a" "$e"
  else
    printf 'F\t%s\t%s\n' "$a" "$(stat -c %Y -- "$a" 2>/dev/null)"
  fi
  i=$((i + 1))
done
exit 0
'''
VARIABLE_VIVO = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}")
MAX_VIVO_VARIABLES = 500
MAX_VIVO_CONTENEDORES = 100

# `huellas_copias` en un guest: el entorno de cada contenedor Docker y los ficheros candidatos, en base64, para que
# el NODO los trocee y compare con las huellas. Lo leído no sale del nodo: al cliente solo van las huellas que casan.
# $1 tope total, $2 tope por fichero (bytes), el resto las raíces. «#MAS» si quedó algo sin mirar.
GUION_COSECHA = r'''
total=$1
porf=$2
shift 2
command -v base64 >/dev/null 2>&1 || exit 4
if command -v docker >/dev/null 2>&1; then
  for c in $(docker ps -q 2>/dev/null); do
    printf '#D:%s\n' "$c"
    docker inspect --format '{{range .Config.Env}}{{println .}}{{end}}' "$c" 2>/dev/null | base64 | tr -d '\n'
    echo
  done
fi
for r in "$@"; do
  [ -d "$r" ] && [ ! -L "$r" ] && [ "$(readlink -f "$r")" = "$r" ] || continue
  find "$r" -xdev -maxdepth 6 -type f \( @NOMBRES@ \) -size -"$porf"c 2>/dev/null
done | head -n 2000 | {
  usado=0
  while IFS= read -r f; do
    t=$(stat -c %s -- "$f" 2>/dev/null) || continue
    usado=$((usado + t))
    if [ "$usado" -gt "$total" ]; then echo "#MAS"; break; fi
    printf '#F:%s\n' "$f"
    base64 < "$f" 2>/dev/null | tr -d '\n'
    echo
  done
}
exit 0
'''.replace("@NOMBRES@", NOMBRES_COSECHA)


class Parada(Exception):
    """Corta la orden con un código de salida. Nada de lo que se haya hecho se deshace."""

    def __init__(self, codigo: int, motivo: str):
        super().__init__(motivo)
        self.codigo = codigo


class ConfiguracionNoValida(Parada):
    def __init__(self, motivo: str):
        super().__init__(CONFIG_MALA, motivo)


def interpretar(raw):
    """La orden de `SSH_ORIGINAL_COMMAND` -> (operación, argumentos). Lanza Parada si no vale.

    Primero la forma (solo caracteres de la lista), después la operación, el número de argumentos
    y el tipo de cada uno. Nada se ejecuta antes de que esto pase."""
    if not isinstance(raw, str) or not RAW_OK.fullmatch(raw):
        raise Parada(RECHAZO, "orden con caracteres no permitidos")
    try:
        partes = shlex.split(raw)
    except ValueError:
        raise Parada(RECHAZO, "orden mal formada")
    if not partes:
        raise Parada(RECHAZO, "orden vacía")
    op, args = partes[0], partes[1:]
    if op not in OPERACIONES:
        raise Parada(RECHAZO, "operación desconocida")
    tipos, _ = OPERACIONES[op]
    if len(args) != len(tipos):
        raise Parada(RECHAZO, f"{op} espera {len(tipos)} argumentos y llegaron {len(args)}")
    for tipo, valor in zip(tipos, args):
        if not VALIDOS[tipo](valor):
            raise Parada(RECHAZO, f"argumento no válido ({tipo})")
    if args[0] == "nodo" and op in OPERACIONES_DE_CT:
        raise Parada(RECHAZO, "esa operación solo va a un CT")
    if args[0] != "nodo" and op in OPERACIONES_DE_NODO:
        raise Parada(RECHAZO, "esa operación va al nodo")
    return op, args


def validar_configuracion(c):
    """La configuración, o ConfiguracionNoValida. Es la misma función que usa el generador del cliente,
    así que lo que el cliente escribe siempre se puede cargar aquí."""
    if not isinstance(c, dict):
        raise ConfiguracionNoValida("la configuración tiene que ser un diccionario")
    claves = {"version", "serie", "nodo", "cts", "nodo_ficheros", "postfix_mapa", "ruta_binarios", "registro",
              "cerrojo", "maquina", "niveles"}
    if set(c) - claves:
        raise ConfiguracionNoValida(f"claves desconocidas: {', '.join(sorted(set(c) - claves))}")
    if c.get("version") != 1:
        raise ConfiguracionNoValida("version tiene que ser 1")
    if "nodo" in c and not (isinstance(c["nodo"], str) and NODO.fullmatch(c["nodo"])):
        raise ConfiguracionNoValida("nodo: nombre no válido")
    if "serie" in c and not _serie_ok(c["serie"]):
        raise ConfiguracionNoValida("serie: entero no negativo")
    for nombre in ("nodo_ficheros",):
        if nombre in c:
            _validar_ficheros(c[nombre], nombre)
    if "postfix_mapa" in c and not ruta_ok(c["postfix_mapa"]):
        raise ConfiguracionNoValida("postfix_mapa: ruta no válida")
    if "registro" in c and not ruta_ok(c["registro"]):
        raise ConfiguracionNoValida("registro: ruta no válida")
    if "cerrojo" in c and not ruta_ok(c["cerrojo"]):
        raise ConfiguracionNoValida("cerrojo: ruta no válida")
    if "ruta_binarios" in c:
        rb = c["ruta_binarios"]
        if not isinstance(rb, str) or not rb or any(not p.startswith("/") or ".." in p.split("/") or not p
                                                    for p in rb.split(":")):
            raise ConfiguracionNoValida("ruta_binarios: lista de directorios absolutos separados por :")
    cts = c.get("cts", {})
    if not isinstance(cts, dict):
        raise ConfiguracionNoValida("cts tiene que ser un diccionario")
    for ct, e in cts.items():
        if not isinstance(ct, str) or not re.fullmatch(r"[0-9]{1,9}", ct) or not isinstance(e, dict):
            raise ConfiguracionNoValida(f"CT no válido: {ct!r}")
        _validar_ct(ct, e)
    if "niveles" in c:
        # 0.9.1: la bóveda renuncia a un nivel (solo bajarlo: comprobar_limites lo mira contra los límites).
        _validar_niveles(c["niveles"], "maquina" in c, "la configuración")
    if "maquina" in c:
        # 0.7.1: lo que la bóveda puede tocar en una máquina: la misma forma que un CT.
        if not isinstance(c["maquina"], dict):
            raise ConfiguracionNoValida("maquina tiene que ser un diccionario")
        _validar_ct("de la máquina", {k: v for k, v in c["maquina"].items() if k != "kubernetes"})
        if "kubernetes" in c["maquina"]:
            _validar_kubernetes(c["maquina"])
    return c


def _validar_kubernetes(e) -> None:
    """0.15.0: {ruta del Secret: programa} de la entrada `maquina`. Cada uno está también en `ficheros`."""
    k = e["kubernetes"]
    if not isinstance(k, dict) or not k or not all(
            isinstance(r, str) and RUTA_KUBERNETES.fullmatch(r) and r in e.get("ficheros", {})
            and isinstance(u, str) and UNIDAD.fullmatch(u) for r, u in k.items()) or len(set(k.values())) != len(k):
        raise ConfiguracionNoValida("kubernetes es /kubernetes/ESPACIO/SECRET -> programa, y cada uno va también en ficheros")


def _validar_ficheros(f, donde):
    if not isinstance(f, dict):
        raise ConfiguracionNoValida(f"{donde} tiene que ser un diccionario ruta -> modo")
    for ruta, modo in f.items():
        if not ruta_ok(ruta) or not isinstance(modo, str) or not MODO_CFG.fullmatch(modo):
            raise ConfiguracionNoValida(f"{donde}: entrada no válida ({ruta!r})")


def _validar_ct(ct, e):
    claves = {"ficheros", "directorios_compose", "unidades", "contenedores", "postgres", "roles", "autorizadas"}
    if set(e) - claves:
        raise ConfiguracionNoValida(f"CT {ct}: claves desconocidas {sorted(set(e) - claves)}")
    _validar_ficheros(e.get("ficheros", {}), f"CT {ct}.ficheros")
    for d in e.get("directorios_compose", []):
        if not ruta_ok(d):
            raise ConfiguracionNoValida(f"CT {ct}: directorio no válido ({d!r})")
    for u in e.get("unidades", []):
        if not isinstance(u, str) or not UNIDAD.fullmatch(u):
            raise ConfiguracionNoValida(f"CT {ct}: unidad no válida ({u!r})")
    for cont, f in e.get("contenedores", {}).items():
        if not isinstance(cont, str) or not CONTENEDOR.fullmatch(cont):
            raise ConfiguracionNoValida(f"CT {ct}: contenedor no válido ({cont!r})")
        _validar_ficheros(f, f"CT {ct}.contenedores.{cont}")
    for base, rels in e.get("postgres", {}).items():
        if not isinstance(base, str) or not BASE.fullmatch(base) or not isinstance(rels, dict):
            raise ConfiguracionNoValida(f"CT {ct}: base no válida ({base!r})")
        for rel, t in rels.items():
            if not RELACION.fullmatch(rel) or not isinstance(t, dict) or set(t) - {"columnas", "condiciones"}:
                raise ConfiguracionNoValida(f"CT {ct}: relación no válida ({rel!r})")
            for k in ("columnas", "condiciones"):
                for col in t.get(k, []):
                    if not isinstance(col, str) or not IDENT.fullmatch(col):
                        raise ConfiguracionNoValida(f"CT {ct}: columna no válida ({col!r})")
    if "roles" in e:
        _validar_roles(ct, e["roles"])
    aut = e.get("autorizadas", {})
    if not isinstance(aut, dict) or not all(
            isinstance(u, str) and USUARIO_SSH.fullmatch(u) and isinstance(cs, list) and cs
            and all(isinstance(x, str) and COMENTARIO_AUT.fullmatch(x) for x in cs) for u, cs in aut.items()):
        raise ConfiguracionNoValida(f"CT {ct}: autorizadas es usuario -> [boveda:secreto]")


def _validar_roles(ct, roles):
    """0.7.2: los roles de base de datos cuya contraseña puede cambiar la bóveda en este CT o máquina.
    {"postgres": {rol: {"contenedor": "-"|nombre, "base": base}}, "mysql": {"rol@host": {"base": base}}}."""
    if not isinstance(roles, dict) or set(roles) - {"postgres", "mysql"}:
        raise ConfiguracionNoValida(f"CT {ct}: roles lleva postgres y mysql")
    for rol, x in (roles.get("postgres") or {}).items():
        if not (isinstance(rol, str) and IDENT.fullmatch(rol) and isinstance(x, dict) and set(x) == {"contenedor", "base"}
                and _contenedor_o_nada(x["contenedor"]) and isinstance(x["base"], str) and BASE.fullmatch(x["base"])):
            raise ConfiguracionNoValida(f"CT {ct}: rol de PostgreSQL no válido ({rol!r})")
    for usuario, x in (roles.get("mysql") or {}).items():
        rol, _, host = usuario.partition("@") if isinstance(usuario, str) else ("", "", "")
        if not (IDENT.fullmatch(rol) and HOST_MYSQL.fullmatch(host) and isinstance(x, dict) and set(x) == {"base"}
                and isinstance(x["base"], str) and BASE.fullmatch(x["base"])):
            raise ConfiguracionNoValida(f"CT {ct}: usuario de MySQL no válido ({usuario!r})")


def _serie_ok(valor) -> bool:
    return isinstance(valor, int) and not isinstance(valor, bool) and 0 <= valor <= SERIE_MAX


def _leer_seguro(ruta, nombre: str, tope: int = TOPE_CONFIG) -> bytes:
    """Lee un fichero de configuración del nodo con las mismas garantías para todos: regular, sin escritura
    para grupo u otros, de root (o del usuario que ejecuta, en pruebas) y en un directorio que tampoco lo sea.
    Fallo cerrado: cualquier cosa que no encaje es ConfiguracionNoValida. `nombre` sale en el motivo."""
    try:
        st = os.stat(ruta)
    except OSError:
        raise ConfiguracionNoValida(f"no se puede leer {nombre}")
    if not os.path.isfile(ruta):
        raise ConfiguracionNoValida(f"{nombre} no es un fichero regular")
    if st.st_mode & 0o022:
        raise ConfiguracionNoValida(f"{nombre} es escribible por grupo u otros")
    # Que no sea escribible por otros no basta: un fichero 0644 de otro usuario lo
    # cambia su dueño, y un directorio escribible deja sustituirlo entero.
    duenos = {0, os.geteuid()}
    if st.st_uid not in duenos:
        raise ConfiguracionNoValida(f"{nombre} no es de root")
    try:
        sd = os.stat(os.path.dirname(os.path.abspath(ruta)))
    except OSError:
        raise ConfiguracionNoValida(f"no se puede comprobar el directorio de {nombre}")
    if sd.st_mode & 0o022 or sd.st_uid not in duenos:
        raise ConfiguracionNoValida(f"el directorio de {nombre} es escribible por otros")
    try:
        with open(ruta, "rb") as f:
            crudo = f.read(tope + 1)
    except OSError:
        raise ConfiguracionNoValida(f"no se puede leer {nombre}")
    if len(crudo) > tope:
        raise ConfiguracionNoValida(f"{nombre} demasiado grande")
    return crudo


def _json(crudo: bytes, nombre: str):
    try:
        return json.loads(crudo.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise ConfiguracionNoValida(f"{nombre} no es JSON válido")


def cargar_configuracion(ruta):
    """Lee y valida la configuración. Fallo cerrado: si algo no encaja, no se ejecuta nada."""
    return validar_configuracion(_json(_leer_seguro(ruta, "la configuración"), "la configuración"))


# ── configuración firmada: límites duros, firma y `configurar` ──────────────────────────────────────

def validar_limites(l):
    """Los límites duros del nodo: el nombre del nodo, qué guest (CT o VM), qué raíces de ruta de los guest y qué
    raíces de ruta DEL NODO puede traer cualquier configuración. Las del nodo van vacías salvo que se pidan.

    `cts`: la lista de guest de antes, o «todos» (0.5, decisión D1): cualquier CT o VM de este nodo salvo los de
    `excluidos` (la propia bóveda, por ejemplo). `pve`: dónde mirar si un id es CT o VM (por defecto /etc/pve; otra
    ruta solo en las pruebas).

    0.7.1: con `"modo": "maquina"`, los límites de una máquina sin Proxmox (`_validar_limites_maquina`)."""
    if isinstance(l, dict) and l.get("modo") == MODO_MAQUINA:
        return _validar_limites_maquina(l)
    if not isinstance(l, dict) or set(l) - {"version", "nodo", "cts", "excluidos", "raices", "raices_nodo", "pve",
                                            "ssh_usuarios", "niveles", "passkeys"} \
            or l.get("version") != 1:
        raise ConfiguracionNoValida("los límites: forma no válida (version 1, nodo, cts, excluidos, raices, "
                                    "raices_nodo)")
    if not isinstance(l.get("nodo"), str) or not NODO.fullmatch(l["nodo"]):
        raise ConfiguracionNoValida("los límites: nodo tiene que ser el nombre del nodo")
    cts, raices, raices_nodo = l.get("cts"), l.get("raices"), l.get("raices_nodo")
    if cts != "todos" and (not isinstance(cts, list) or not cts
                           or not all(isinstance(c, str) and re.fullmatch(r"[0-9]{1,9}", c) for c in cts)):
        raise ConfiguracionNoValida("los límites: cts tiene que ser «todos» o una lista de CT")
    excl = l.get("excluidos", [])
    if not isinstance(excl, list) or not all(isinstance(c, str) and re.fullmatch(r"[1-9][0-9]{0,8}", c) for c in excl):
        raise ConfiguracionNoValida("los límites: excluidos tiene que ser una lista de CT o VM")
    if "pve" in l and not ruta_ok(l["pve"]):
        raise ConfiguracionNoValida("los límites: pve tiene que ser una ruta absoluta")
    if not isinstance(raices, list) or not raices or not all(raiz_valida(r, False) for r in raices):
        raise ConfiguracionNoValida("los límites: raices tiene que ser una lista de rutas absolutas de los CT")
    if not isinstance(raices_nodo, list) or not all(raiz_valida(r, True) for r in raices_nodo):
        raise ConfiguracionNoValida("los límites: raices_nodo tiene que ser una lista (puede estar vacía) de rutas "
                                    "absolutas del nodo")
    _validar_ssh_usuarios(l)
    if "niveles" in l:
        _validar_niveles(l["niveles"], False, "los límites")
    if "passkeys" in l:
        validar_passkeys(l["passkeys"])
    return l


def _validar_ssh_usuarios(l):
    """0.7.3: los usuarios cuyo `authorized_keys` puede tocar la bóveda (solo sus líneas `boveda:*`). Opcional."""
    u = l.get("ssh_usuarios", [])
    if not isinstance(u, list) or not all(isinstance(x, str) and USUARIO_SSH.fullmatch(x) for x in u) \
            or len(set(u)) != len(u):
        raise ConfiguracionNoValida("los límites: ssh_usuarios tiene que ser una lista de usuarios del sistema")


def _validar_limites_maquina(l):
    """Los límites de una máquina: versión, modo, su nombre y sus raíces (de su propio disco). Nada más."""
    if not {"version", "modo", "nodo", "raices"} <= set(l) <= {"version", "modo", "nodo", "raices", "ssh_usuarios",
                                                                "niveles", "passkeys", "kubernetes"} \
            or l.get("version") != 1:
        raise ConfiguracionNoValida("los límites de la máquina: forma no válida (version 1, modo, nodo, raices)")
    if not isinstance(l["nodo"], str) or not NODO.fullmatch(l["nodo"]):
        raise ConfiguracionNoValida("los límites: nodo tiene que ser el nombre de la máquina")
    raices = l["raices"]
    if not isinstance(raices, list) or not (raices or l.get("kubernetes")) or not all(raiz_valida_maquina(r) for r in raices):
        raise ConfiguracionNoValida("los límites de la máquina: raices tiene que ser una lista de rutas absolutas que "
                                    "no sean del sistema")
    _validar_ssh_usuarios(l)
    if "kubernetes" in l:
        validar_limites_kubernetes(l["kubernetes"])
    if "niveles" in l:
        _validar_niveles(l["niveles"], True, "los límites")
    if "passkeys" in l:
        validar_passkeys(l["passkeys"])
    return l


def _validar_niveles(niveles, maquina: bool, donde: str) -> None:
    """0.9.1: {objetivo: nivel}. En una máquina, `local` y `nodo`; en un nodo, `nodo` y números de CT o VM."""
    if not isinstance(niveles, dict) or len(niveles) > 1000:
        raise ConfiguracionNoValida(f"{donde}: niveles tiene que ser un diccionario")
    for obj, n in niveles.items():
        bueno = obj in ("local", "nodo") if maquina else (obj == "nodo" or re.fullmatch(r"[1-9][0-9]{0,8}", str(obj)))
        if not isinstance(obj, str) or not bueno or n not in NIVELES:
            raise ConfiguracionNoValida(f"{donde}: nivel no válido para {obj!r} (lectura, secretos o root)")


def nivel_de(limites, objetivo: str, cfg=None) -> str:
    """El nivel con el que la bóveda trabaja en `objetivo`: el de los límites, o menos si la configuración lo baja."""
    n = (limites.get("niveles") or {}).get(objetivo, NIVEL_DEFECTO)
    bajado = ((cfg or {}).get("niveles") or {}).get(objetivo)
    if bajado in NIVELES and NIVELES.index(bajado) < NIVELES.index(n):
        n = bajado
    return n


def nivel_necesario(op: str):
    if op in OPERACIONES_SIN_NIVEL:
        return None
    if op in OPERACIONES_DE_ROOT:
        return "root"
    return "lectura" if op in OPERACIONES_DE_NIVEL_LECTURA else "secretos"


def exigir_nivel(limites, cfg, op: str, objetivo: str) -> None:
    necesita = nivel_necesario(op)
    if necesita is None:
        return
    tiene = nivel_de(limites, objetivo, cfg)
    if NIVELES.index(tiene) < NIVELES.index(necesita):
        raise Parada(RECHAZO, f"{op} necesita el nivel «{necesita}» en {objetivo} y tiene «{tiene}»: se sube desde la "
                              f"consola (instalar_nodo.py --nivel {objetivo}={necesita})")


# ── 0.9.2: la orden firmada por la passkey de la persona (docs/DISENO-0.9.md §2) ─────────────────────────────────
#
# La consola registra en los límites la parte pública de una o varias passkeys (`instalar_nodo.py --passkey …`). Una
# operación que la necesita (`necesita_firma`) solo se hace dentro de `firmada OBJETIVO INDICE`, con un sobre por
# stdin: {"lote": base64 del lote, "firma": {"id", "authenticatorData", "clientDataJSON", "signature"} en base64url,
# "contenido": base64 de lo que la operación lleva por stdin}. El lote es JSON:
#   {"v": 1, "tipo": "boveda-lote", "emitido": epoch, "caduca": epoch, "nonce": 32 hex,
#    "ordenes": [{"nodo": NOMBRE, "op": OP, "args": [...], "contenido": sha256 hex}]}
# y la passkey firmó como reto sha256(lote) (WebAuthn, `navigator.credentials.get`). Aquí se comprueba todo, sin
# librerías: el tipo y el origen de clientDataJSON, el rpIdHash y los bits UP y UV de authenticatorData, la firma
# ES256 (P-256) o RS256, que el lote no haya caducado ni dure más de MAX_VIDA_LOTE, que la orden INDICE sea para esta
# máquina (su `nodo` de los límites) y que (nonce, INDICE) no se haya usado antes. Lo que hace una orden firmada
# queda en el registro con el nombre de la passkey.

MAX_PASSKEYS = 10
MAX_VIDA_LOTE = 600            # segundos entre `emitido` y `caduca`
HOLGURA_RELOJ = 120            # lo que puede ir adelantado el reloj de la bóveda
MAX_ORDENES_LOTE = 200
TOPE_SOBRE = TOPE_ENTRADA * 4 // 3 + (256 << 10)
FIRMAS_USADAS = "/var/lib/boveda/firmas-usadas.json"
B64U = re.compile(r"[A-Za-z0-9_-]{1,8192}")
RP_ID = re.compile(r"(?=.{1,253}\Z)[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?")
ORIGEN = re.compile(r"https://[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?(?::[0-9]{1,5})?|http://localhost(?::[0-9]{1,5})?")
NOMBRE_PASSKEY = re.compile(r"[A-Za-z0-9 ._-]{1,40}")
NONCE = re.compile(r"[0-9a-f]{32}")


def _de_b64u(texto: str) -> bytes:
    if not isinstance(texto, str) or not B64U.fullmatch(texto) and texto != "":
        raise ValueError("base64url no válido")
    return base64.urlsafe_b64decode(texto + "=" * (-len(texto) % 4))


def b64u(datos: bytes) -> str:
    return base64.urlsafe_b64encode(datos).rstrip(b"=").decode("ascii")


def validar_passkeys(pks) -> None:
    """Las passkeys de los límites: [{id, alg, x, y | n, e, rp_id, origen, nombre}], partes públicas en base64url."""
    if not isinstance(pks, list) or len(pks) > MAX_PASSKEYS:
        raise ConfiguracionNoValida(f"los límites: passkeys tiene que ser una lista de hasta {MAX_PASSKEYS}")
    vistos = set()
    for pk in pks:
        try:
            ok = _passkey_ok(pk)
        except (ValueError, TypeError, binascii.Error):
            ok = False
        if not ok or pk["id"] in vistos:
            raise ConfiguracionNoValida("los límites: una passkey no tiene la forma esperada (o está repetida)")
        vistos.add(pk["id"])


def _passkey_ok(pk) -> bool:
    if not isinstance(pk, dict) or not isinstance(pk.get("id"), str) or not B64U.fullmatch(pk["id"]) \
            or len(pk["id"]) > 1024 or not isinstance(pk.get("rp_id"), str) or not RP_ID.fullmatch(pk["rp_id"]) \
            or not isinstance(pk.get("origen"), str) or not ORIGEN.fullmatch(pk["origen"]) \
            or not isinstance(pk.get("nombre"), str) or not NOMBRE_PASSKEY.fullmatch(pk["nombre"]):
        return False
    if pk.get("alg") == -7:
        if set(pk) != {"id", "alg", "x", "y", "rp_id", "origen", "nombre"}:
            return False
        x, y = int.from_bytes(_de_b64u(pk["x"]), "big"), int.from_bytes(_de_b64u(pk["y"]), "big")
        return len(_de_b64u(pk["x"])) == 32 and len(_de_b64u(pk["y"])) == 32 and _p256_en_curva(x, y)
    if pk.get("alg") == -257:
        if set(pk) != {"id", "alg", "n", "e", "rp_id", "origen", "nombre"}:
            return False
        n, e = int.from_bytes(_de_b64u(pk["n"]), "big"), int.from_bytes(_de_b64u(pk["e"]), "big")
        return 2048 <= n.bit_length() <= 4096 and e in (3, 65537)
    return False


def huella_passkey(pk: dict) -> str:
    """La huella que enseñan la web y la consola para comprobar que es la misma passkey."""
    canon = json.dumps(pk, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    return "SHA256:" + base64.b64encode(hashlib.sha256(canon).digest()).decode().rstrip("=")


# P-256 (secp256r1), FIPS 186-4 D.1.2.3. Coordenadas jacobianas (X, Y, Z): x = X/Z², y = Y/Z³; Z = 0 es el infinito.
_P = 0xffffffff00000001000000000000000000000000ffffffffffffffffffffffff
_B = 0x5ac635d8aa3a93e7b3ebbd55769886bc651d06b0cc53b0f63bce3c3e27d2604b
_N = 0xffffffff00000000ffffffffffffffffbce6faada7179e84f3b9cac2fc632551
_G = (0x6b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296,
      0x4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5, 1)


def _p256_en_curva(x: int, y: int) -> bool:
    return 0 <= x < _P and 0 <= y < _P and (y * y - (x * x * x - 3 * x + _B)) % _P == 0


def _doblar(p):
    X, Y, Z = p
    if Z == 0 or Y == 0:
        return (0, 1, 0)
    YY = Y * Y % _P
    S = 4 * X * YY % _P
    M = 3 * (X - Z * Z) * (X + Z * Z) % _P
    X3 = (M * M - 2 * S) % _P
    return (X3, (M * (S - X3) - 8 * YY * YY) % _P, 2 * Y * Z % _P)


def _sumar(p, q):
    if p[2] == 0:
        return q
    if q[2] == 0:
        return p
    Z1Z1, Z2Z2 = p[2] * p[2] % _P, q[2] * q[2] % _P
    U1, U2 = p[0] * Z2Z2 % _P, q[0] * Z1Z1 % _P
    S1, S2 = p[1] * q[2] * Z2Z2 % _P, q[1] * p[2] * Z1Z1 % _P
    if U1 == U2:
        return _doblar(p) if S1 == S2 else (0, 1, 0)
    H, R = (U2 - U1) % _P, (S2 - S1) % _P
    HH = H * H % _P
    HHH, V = H * HH % _P, U1 * HH % _P
    X3 = (R * R - HHH - 2 * V) % _P
    return (X3, (R * (V - X3) - S1 * HHH) % _P, H * p[2] * q[2] % _P)


def _por(k: int, p):
    r = (0, 1, 0)
    for bit in bin(k)[2:]:
        r = _doblar(r)
        if bit == "1":
            r = _sumar(r, p)
    return r


def _der_firma(sig: bytes):
    """SEQUENCE {INTEGER r, INTEGER s} en DER estricto. -> (r, s) o None."""
    if len(sig) < 8 or sig[0] != 0x30 or sig[1] != len(sig) - 2 or sig[1] > 0x7f:
        return None
    i, vals = 2, []
    for _ in range(2):
        if i + 2 > len(sig) or sig[i] != 0x02:
            return None
        n = sig[i + 1]
        cuerpo = sig[i + 2:i + 2 + n]
        if not 0 < n <= 33 or len(cuerpo) != n or cuerpo[0] & 0x80 or (n > 1 and cuerpo[0] == 0
                                                                        and not cuerpo[1] & 0x80):
            return None
        vals.append(int.from_bytes(cuerpo, "big"))
        i += 2 + n
    return tuple(vals) if i == len(sig) else None


def es256_valida(x: int, y: int, mensaje: bytes, firma_der: bytes) -> bool:
    rs = _der_firma(firma_der)
    if rs is None or not _p256_en_curva(x, y):
        return False
    r, s = rs
    if not (1 <= r < _N and 1 <= s < _N):
        return False
    e = int.from_bytes(hashlib.sha256(mensaje).digest(), "big")
    w = pow(s, -1, _N)
    p = _sumar(_por(e * w % _N, _G), _por(r * w % _N, (x, y, 1)))
    if p[2] == 0:
        return False
    zi = pow(p[2], -1, _P)
    return p[0] * zi * zi % _P % _N == r


_DIGEST_SHA256 = bytes.fromhex("3031300d060960864801650304020105000420")


def rs256_valida(n: int, e: int, mensaje: bytes, firma: bytes) -> bool:
    k = (n.bit_length() + 7) // 8
    if n.bit_length() < 2048 or e not in (3, 65537) or len(firma) != k:
        return False
    s = int.from_bytes(firma, "big")
    if s >= n:
        return False
    relleno = k - 3 - len(_DIGEST_SHA256) - 32
    return pow(s, e, n).to_bytes(k, "big") == (b"\x00\x01" + b"\xff" * relleno + b"\x00" + _DIGEST_SHA256
                                               + hashlib.sha256(mensaje).digest())


def firma_webauthn_valida(pk: dict, reto: bytes, firma: dict) -> str:
    """Comprueba una aserción WebAuthn de `pk` sobre `reto`. -> "" si vale, o el motivo por el que no."""
    try:
        datos_aut = _de_b64u(firma["authenticatorData"])
        cliente_crudo = _de_b64u(firma["clientDataJSON"])
        sig = _de_b64u(firma["signature"])
        cliente = json.loads(cliente_crudo.decode("utf-8"))
    except (KeyError, TypeError, ValueError, binascii.Error, UnicodeDecodeError):
        return "la firma no tiene la forma de WebAuthn"
    if not isinstance(cliente, dict) or cliente.get("type") != "webauthn.get":
        return "la firma no es de una petición webauthn.get"
    if cliente.get("challenge") != b64u(reto):
        return "la firma es de otro lote"
    if cliente.get("origin") != pk["origen"] or cliente.get("crossOrigin") is True:
        return "la firma viene de otro origen"
    if len(datos_aut) < 37 or datos_aut[:32] != hashlib.sha256(pk["rp_id"].encode()).digest():
        return "la firma es de otro sitio (rpId)"
    if datos_aut[32] & 0x05 != 0x05:
        return "la passkey no comprobó a la persona (UP y UV)"
    mensaje = datos_aut + hashlib.sha256(cliente_crudo).digest()
    if pk["alg"] == -7:
        ok = es256_valida(int.from_bytes(_de_b64u(pk["x"]), "big"), int.from_bytes(_de_b64u(pk["y"]), "big"),
                          mensaje, sig)
    else:
        ok = rs256_valida(int.from_bytes(_de_b64u(pk["n"]), "big"), int.from_bytes(_de_b64u(pk["e"]), "big"),
                          mensaje, sig)
    return "" if ok else "la firma no es de esa passkey"


def passkeys_publicas(limites) -> list:
    """Lo que dice el inventario de las passkeys registradas: id y nombre."""
    return [{"id": pk["id"], "nombre": pk["nombre"]} for pk in limites.get("passkeys") or []]


def necesita_firma(op: str, args, limites) -> bool:
    """Lo que solo se hace con la firma de una passkey: el catálogo de root (0.9.3), dar acceso directo a un CT (instala
    allí una clave que se queda; 0.9.10) y, si la consola registró passkeys, cambiar la clave con la que entra la
    bóveda."""
    if op in OPERACIONES_DE_ROOT or op == "dar_acceso":
        return True
    return op == "entrada" and args[1] != "leer" and bool(limites.get("passkeys"))


def _ruta_firmas(ruta_config: str) -> str:
    """Las firmas ya usadas: en /var/lib/boveda; en las pruebas (otra configuración), a su lado."""
    if ruta_config == CONFIG_DEFECTO:
        return FIRMAS_USADAS
    return os.path.join(os.path.dirname(os.path.abspath(ruta_config)), "firmas-usadas.json")


def _gastar_firma(ruta: str, nonce: str, indice: int, caduca: int, ahora: int) -> None:
    """Apunta (nonce, índice) como usado, con un cerrojo; Parada si ya lo estaba. Lo caducado se olvida."""
    os.makedirs(os.path.dirname(ruta), mode=0o700, exist_ok=True)
    with open(ruta + ".cerrojo", "a") as c:
        fcntl.flock(c, fcntl.LOCK_EX)
        try:
            with open(ruta, encoding="utf-8") as f:
                usadas = json.load(f)
            if not isinstance(usadas, dict):
                usadas = {}
        except FileNotFoundError:
            usadas = {}
        except (OSError, ValueError):
            raise Parada(FALLO, "el registro de firmas usadas está roto: no se acepta ninguna hasta arreglarlo")
        usadas = {k: v for k, v in usadas.items() if isinstance(v, int) and v >= ahora - HOLGURA_RELOJ}
        clave = f"{nonce}:{indice}"
        if clave in usadas:
            raise Parada(FIRMA, "esa orden firmada ya se usó")
        usadas[clave] = caduca
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(ruta), prefix=".firmas-")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(usadas, f, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, ruta)


def verificar_firmada(limites, objetivo: str, indice: int, sobre: bytes, ruta_config: str, ahora=None):
    """El sobre de `firmada` -> (op, args, contenido, passkey). Parada(FIRMA) si algo no cuadra; no ejecuta nada."""
    ahora = int(time.time() if ahora is None else ahora)
    pks = {pk["id"]: pk for pk in limites.get("passkeys") or []}
    if not pks:
        raise Parada(FIRMA, "esta máquina no tiene passkeys registradas: se registran desde su consola")
    try:
        d = json.loads((sobre or b"").decode("utf-8"))
        lote_crudo = base64.b64decode(d["lote"], validate=True)
        contenido = base64.b64decode(d.get("contenido") or "", validate=True)
        firma = d["firma"]
        lote = json.loads(lote_crudo.decode("utf-8"))
    except (KeyError, TypeError, ValueError, binascii.Error, UnicodeDecodeError, AttributeError):
        raise Parada(FIRMA, "el sobre de la orden firmada no tiene la forma esperada")
    if not isinstance(firma, dict) or firma.get("id") not in pks:
        raise Parada(FIRMA, "la firma es de una passkey que esta máquina no tiene registrada")
    pk = pks[firma["id"]]
    motivo = firma_webauthn_valida(pk, hashlib.sha256(lote_crudo).digest(), firma)
    if motivo:
        raise Parada(FIRMA, motivo)
    if not (isinstance(lote, dict) and lote.get("v") == 1 and lote.get("tipo") == "boveda-lote"
            and isinstance(lote.get("emitido"), int) and isinstance(lote.get("caduca"), int)
            and isinstance(lote.get("nonce"), str) and NONCE.fullmatch(lote["nonce"])
            and isinstance(lote.get("ordenes"), list) and 0 < len(lote["ordenes"]) <= MAX_ORDENES_LOTE):
        raise Parada(FIRMA, "el lote firmado no tiene la forma esperada")
    if not lote["emitido"] <= lote["caduca"] <= lote["emitido"] + MAX_VIDA_LOTE \
            or lote["emitido"] > ahora + HOLGURA_RELOJ:
        raise Parada(FIRMA, "el lote firmado tiene unas fechas que no valen")
    if ahora > lote["caduca"]:
        raise Parada(FIRMA, "la orden firmada caducó: fírmala otra vez")
    if indice >= len(lote["ordenes"]):
        raise Parada(FIRMA, "el lote no tiene esa orden")
    o = lote["ordenes"][indice]
    if not isinstance(o, dict) or set(o) != {"nodo", "op", "args", "contenido"} or o["nodo"] != limites.get("nodo"):
        raise Parada(FIRMA, "esa orden firmada es para otra máquina")
    if not isinstance(o["op"], str) or o["op"] in ("firmada", OPERACION_CONFIGURAR) \
            or not isinstance(o["args"], list) or not all(isinstance(a, str) for a in o["args"]):
        raise Parada(FIRMA, "esa orden firmada no es una operación que se pueda firmar")
    op, args = interpretar(shlex.join([o["op"], *o["args"]]))
    if args[0] != objetivo:
        raise Parada(FIRMA, "esa orden firmada es para otro objetivo")
    if not isinstance(o["contenido"], str) or hashlib.sha256(contenido).hexdigest() != o["contenido"]:
        raise Parada(FIRMA, "el contenido no es el firmado")
    _gastar_firma(_ruta_firmas(ruta_config), lote["nonce"], indice, lote["caduca"], ahora)
    return op, args, (contenido if OPERACIONES[op][1] else None), pk


# ── 0.9.3: el catálogo de root (docs/DISENO-0.9.md §3) ───────────────────────────────────────────────────────────
#
# Operaciones fijas, con sus argumentos validados; no hay «ejecutar un comando». Solo con el nivel `root` en ese
# objetivo y SIEMPRE dentro de `firmada` (necesita_firma): la bóveda sola no puede, le falta el dedo de la persona.
# Lo que ni el root de la bóveda toca, para que el techo siga en la consola: los límites, el firmante, las passkeys y
# el propio receptor (/etc/boveda, /usr/local/lib/boveda, /var/lib/boveda) y la línea con la que entra la bóveda.
# Los ficheros authorized_keys no se escriben enteros: se cambian línea a línea con `root_autorizar`, que no deja
# tocar esa línea ni repetir su clave. Las rutas se miran aquí y otra vez en la máquina con los enlaces ya resueltos.

PROTEGIDAS_ROOT = ("/etc/boveda", "/usr/local/lib/boveda", "/var/lib/boveda", "/etc/pve/priv")
NOMBRES_PROTEGIDOS_ROOT = ("authorized_keys", "authorized_keys2")
NO_SE_PARAN = ("ssh", "sshd", "ssh.socket", "sshd.socket", "pveproxy", "pvedaemon", "pve-cluster")
OPCION_FROM = re.compile(r"[0-9A-Fa-f:.,/*!-]{1,500}")
OPCION_COMMAND = re.compile(r"[A-Za-z0-9 /._=:,@+-]{1,300}")
COMENTARIO_ROOT = re.compile(r"boveda:[A-Za-z0-9_.-]{1,60}")


def ruta_protegida(ruta: str) -> bool:
    r = os.path.normpath(ruta)
    return os.path.basename(r) in NOMBRES_PROTEGIDOS_ROOT or any(r == p or r.startswith(p + "/")
                                                                  for p in PROTEGIDAS_ROOT)


# Delante de leer o escribir con root: la ruta ($1), con los enlaces resueltos EN LA MÁQUINA, no cae en lo protegido
# (9). El guion de detrás vuelve a negarse a seguir un enlace en el último tramo.
GUION_ROOT_GUARDA = r'''
case "$1" in /*) ;; *) exit 2 ;; esac
rg_d=$(readlink -f -- "$(dirname -- "$1")") || exit 3
[ -n "$rg_d" ] || exit 3
rg_r="$rg_d/$(basename -- "$1")"
if [ -L "$1" ]; then rg_r=$(readlink -f -- "$1") || exit 3; fi
case "$rg_r" in */authorized_keys|*/authorized_keys2) exit 9 ;; esac
for rg_p in /etc/boveda /usr/local/lib/boveda /var/lib/boveda /etc/pve/priv; do
  case "$rg_r" in "$rg_p"|"$rg_p"/*) exit 9 ;; esac
done
'''


def _como_usuario(dentro: str, nargs: int, leer_stdin: bool = False) -> str:
    """Un guion que corre `dentro` como el usuario $1, con su home delante: `dentro` recibe HOME, los `nargs`
    argumentos de detrás del usuario ($2…) y, al final, lo leído de stdin (o «-»). Como GUION_AUTORIZAR: root lo corre tal cual; otro, con runuser o setpriv."""
    pasa = " ".join(f'"${i}"' for i in range(2, nargs + 2))
    return (r"""
set -u
u=$1
""" + ('l=$(head -c 9000) || exit 4\n' if leer_stdin else 'l=-\n') + r"""
ent=$(getent passwd "$u") || exit 3
h=$(printf '%s\n' "$ent" | cut -d: -f6)
case "$h" in /?*) ;; *) exit 3 ;; esac
g=""" + "'" + dentro.replace("'", "'\\''") + "'" + f"""
if [ "$(id -u "$u")" = 0 ]; then
  sh -c "$g" _ "$h" {pasa} "$l"
elif command -v runuser >/dev/null 2>&1; then
  runuser -u "$u" -- sh -c "$g" _ "$h" {pasa} "$l"
elif command -v setpriv >/dev/null 2>&1; then
  setpriv --reuid="$(id -u "$u")" --regid="$(id -g "$u")" --init-groups -- sh -c "$g" _ "$h" {pasa} "$l"
else
  exit 5
fi
""")


# Genera una Ed25519 en ~U/.ssh/NOMBRE, como ese usuario: la privada no sale de la máquina. Sale «tipo blob».
# 7: ya hay algo con ese nombre (no se pisa), 9: ~/.ssh es un enlace, 5: falta ssh-keygen.
GUION_ROOT_CLAVE_GENERAR = _como_usuario(r'''
set -u
umask 077
d="$1/.ssh"
[ -L "$d" ] && exit 9
[ -d "$d" ] || mkdir -m 700 -- "$d" || exit 4
f="$d/$2"
if [ -e "$f" ] || [ -L "$f" ] || [ -e "$f.pub" ] || [ -L "$f.pub" ]; then exit 7; fi
command -v ssh-keygen >/dev/null 2>&1 || exit 5
ssh-keygen -q -t ed25519 -N "" -C "boveda:$2" -f "$f" </dev/null >/dev/null 2>&1 || exit 4
head -n 1 -- "$f.pub" | cut -d" " -f1,2
''', 1)

# Borra ~U/.ssh/NOMBRE y su .pub. 3: no está.
GUION_ROOT_CLAVE_BORRAR = _como_usuario(r'''
set -u
d="$1/.ssh"
[ -L "$d" ] && exit 9
f="$d/$2"
[ -f "$f" ] && [ ! -L "$f" ] || exit 3
[ -L "$f.pub" ] && exit 9
rm -f -- "$f" "$f.pub" || exit 4
echo borrada
''', 1)

# authorized_keys de un usuario (root también; en Proxmox, el de root es un enlace a /etc/pve/priv y se sigue solo a
# ese). $2 anadir|quitar, $3 la línea entera (anadir) o «tipo blob» (quitar). La clave se compara campo a campo, nunca
# por trozos. 8: es la clave de una línea de la orden forzada (la de la bóveda): ni se quita ni se repite.
GUION_ROOT_AUTORIZAR = _como_usuario(r'''
set -u
umask 077
d="$1/.ssh"; f="$d/authorized_keys"; a=$2; l=$3
[ -L "$d" ] && exit 9
[ -d "$d" ] || mkdir -m 700 -- "$d" || exit 4
if [ -L "$f" ]; then
  [ "$(readlink -- "$f")" = /etc/pve/priv/authorized_keys ] || exit 9
  f=/etc/pve/priv/authorized_keys
fi
if [ -e "$f" ]; then [ -f "$f" ] || exit 9; else : > "$f" || exit 4; fi
b=$(printf '%s\n' "$l" | awk '{for (i = 1; i < NF; i++) if ($i ~ /^(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp(256|384|521))$/) {print $(i + 1); exit}}')
[ -n "$b" ] || exit 2
tiene() { awk -v b="$b" -v s="$1" '(s == "" || index($0, s)) {for (i = 1; i <= NF; i++) if ($i == b) e = 1} END {exit !e}' "$f"; }
if tiene /usr/local/lib/boveda/orden_forzada.py; then exit 8; fi
if [ "$a" = anadir ] && tiene ""; then echo ya; exit 0; fi
if [ "$a" = quitar ] && ! tiene ""; then exit 3; fi
t=$(mktemp -- "$d/.boveda-XXXXXX") || exit 4
if [ "$a" = anadir ]; then
  { cat -- "$f"; if [ -s "$f" ] && [ -n "$(tail -c 1 -- "$f")" ]; then echo; fi; printf '%s\n' "$l"; } > "$t" || { rm -f -- "$t"; exit 4; }
else
  awk -v b="$b" '{k = 1; for (i = 1; i <= NF; i++) if ($i == b) k = 0} k' "$f" > "$t" || { rm -f -- "$t"; exit 4; }
fi
cat -- "$t" > "$f" && chmod 600 -- "$f" && rm -f -- "$t" || { rm -f -- "$t"; exit 4; }
echo hecho
''', 1, leer_stdin=True)

GUION_ROOT_SERVICIO = r'''
set -u
command -v systemctl >/dev/null 2>&1 || exit 5
case "$2" in reiniciar) v=restart ;; parar) v=stop ;; arrancar) v=start ;; *) exit 2 ;; esac
systemctl cat -- "$1" >/dev/null 2>&1 || exit 3
systemctl "$v" -- "$1" || exit 4
systemctl is-active -- "$1" 2>/dev/null || true
'''

GUION_ROOT_USUARIO = r'''
set -u
u=$1
case "$2" in
  crear)
    getent passwd "$u" >/dev/null 2>&1 && exit 7
    command -v useradd >/dev/null 2>&1 || exit 5
    useradd --create-home --shell /bin/bash -- "$u" || exit 4 ;;
  bloquear)
    getent passwd "$u" >/dev/null 2>&1 || exit 3
    usermod --lock --expiredate 1 -- "$u" || exit 4 ;;
  desbloquear)
    getent passwd "$u" >/dev/null 2>&1 || exit 3
    usermod --unlock --expiredate "" -- "$u" || exit 4 ;;
  *) exit 2 ;;
esac
echo hecho
'''


def linea_root_autorizar(datos: bytes) -> bytes:
    """El stdin de `root_autorizar … anadir`: JSON {"clave": "tipo blob", "comentario": "boveda:NOMBRE", "from",
    "command", "restrict"} -> la línea de authorized_keys, armada aquí con lo validado."""
    try:
        d = json.loads((datos or b"").decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise Parada(RECHAZO, "root_autorizar: el contenido no es JSON")
    if not isinstance(d, dict) or set(d) - {"clave", "comentario", "from", "command", "restrict"}:
        raise Parada(RECHAZO, "root_autorizar: campos no válidos")
    clave = " ".join(str(d.get("clave") or "").split()[:2])
    if not linea_autorizable(clave.encode()):
        raise Parada(RECHAZO, "root_autorizar: eso no es una clave pública «tipo blob»")
    opciones = ["restrict"] if d.get("restrict") is True else []
    if d.get("from"):
        if not isinstance(d["from"], str) or not OPCION_FROM.fullmatch(d["from"]):
            raise Parada(RECHAZO, "root_autorizar: from no válido (IP o redes separadas por comas)")
        opciones.append(f'from="{d["from"]}"')
    if d.get("command"):
        if not isinstance(d["command"], str) or not OPCION_COMMAND.fullmatch(d["command"]) \
                or PROGRAMA_REAL in d["command"]:
            raise Parada(RECHAZO, "root_autorizar: command no válido (sin comillas ni saltos, y no el receptor)")
        opciones.append(f'command="{d["command"]}"')
    comentario = d.get("comentario") or ""
    if comentario and (not isinstance(comentario, str) or not COMENTARIO_ROOT.fullmatch(comentario)):
        raise Parada(RECHAZO, "root_autorizar: el comentario es «boveda:NOMBRE»")
    return " ".join(([",".join(opciones)] if opciones else []) + [clave] + ([comentario] if comentario else [])).encode()


MOTIVOS_ROOT = {2: (RECHAZO, "argumentos no válidos"), 3: (NO_EXISTE, "no existe"),
                5: (FALLO, "falta una herramienta en la máquina (ssh-keygen, runuser, systemctl o useradd)"),
                7: (CAMBIO, "ya existe: no se pisa"),
                8: (RECHAZO, "es la clave con la que entra la bóveda: esa se cambia con la rotación de la clave de "
                             "entrada"),
                9: (RECHAZO, "ni el root de la bóveda toca eso (los límites, el receptor, authorized_keys o un enlace)")}


def ejecutar_root(cfg, limites, op, args, entrada):
    """Las operaciones del catálogo de root, con el nivel y la firma ya comprobados en `ejecutar`."""
    tipo = None if args[0] in ("nodo", OBJETIVO_LOCAL) else tipo_de_guest(limites, args[0])
    traduce = None
    if op in ("root_fichero_leer", "root_fichero_escribir"):
        if ruta_protegida(args[1]):
            raise Parada(RECHAZO, f"{args[1]}: {MOTIVOS_ROOT[9][1]}")
        if op == "root_fichero_leer":
            guion, gargs, ent, traduce = GUION_ROOT_GUARDA + GUION_LEER, [args[1]], None, "leer"
        else:
            if not entrada:
                raise Parada(RECHAZO, "contenido vacío")
            if hashlib.sha256(entrada).hexdigest() != args[-1]:
                raise Parada(RECHAZO, "el contenido no es el anunciado (cortado o alterado)")
            guion, gargs, ent, traduce = GUION_ROOT_GUARDA + GUION_ESCRIBIR, args[1:7], entrada, "escribir"
    elif op == "root_clave_generar":
        guion, gargs, ent = GUION_ROOT_CLAVE_GENERAR, [args[1], args[2]], None
    elif op == "root_clave_borrar":
        guion, gargs, ent = GUION_ROOT_CLAVE_BORRAR, [args[1], args[2]], None
    elif op == "root_autorizar":
        if args[2] == "anadir":
            ent = linea_root_autorizar(entrada)
        else:
            ent = " ".join((entrada or b"").decode("ascii", "replace").split()[:2]).encode()
            if not linea_autorizable(ent):
                raise Parada(RECHAZO, "root_autorizar quitar: la clave va como «tipo blob»")
        guion, gargs = GUION_ROOT_AUTORIZAR, [args[1], args[2]]
    elif op == "root_servicio":
        if args[2] == "parar" and args[1].removesuffix(".service") in NO_SE_PARAN:
            raise Parada(RECHAZO, f"{args[1]} no se para desde la bóveda: te quedarías sin entrar")
        guion, gargs, ent = GUION_ROOT_SERVICIO, [args[1], args[2]], None
    elif op == "root_usuario":
        if args[1] == "root":
            raise Parada(RECHAZO, "root no se crea ni se bloquea desde la bóveda")
        guion, gargs, ent = GUION_ROOT_USUARIO, [args[1], args[2]], None
    else:
        raise Parada(RECHAZO, "operación desconocida")
    rc, salida = _correr(cfg, args[0], guion, gargs, ent, TOPE_SALIDA_TEXTO, tipo=tipo)
    if rc == 9 or (rc == 2 and traduce):
        raise Parada(*MOTIVOS_ROOT[9 if rc == 9 else 2])
    if traduce:
        return traducir(traduce, rc, salida, ent)
    if rc != 0:
        codigo, texto = MOTIVOS_ROOT.get(rc, (FALLO, f"falló (código {rc})"))
        raise Parada(codigo, f"{op}: {texto}")
    if op == "root_clave_generar" and not linea_autorizable(salida.strip()):
        raise Parada(FALLO, "la clave se generó pero su parte pública no tiene la forma esperada")
    return salida


def es_maquina(l) -> bool:
    """¿Son los límites de una máquina (0.7.1) y no los de un nodo de Proxmox?"""
    return isinstance(l, dict) and l.get("modo") == MODO_MAQUINA


def guest_en_limites(l, guest: str) -> bool:
    """¿Puede la bóveda llegar a este guest según los límites? (Que exista en el nodo se mira aparte.)"""
    if guest in l.get("excluidos", []):
        return False
    return l["cts"] == "todos" or guest in l["cts"]


def tipo_de_guest(l, guest: str) -> str:
    """«ct» o «vm», según el fichero de configuración de Proxmox de ESTE nodo (/etc/pve/lxc es un enlace al directorio
    del nodo local: un guest de otro nodo del clúster no está). Parada(RECHAZO) si no es de este nodo, o si los
    límites no lo permiten."""
    # Sin ceros delante (M3): «0140» no es «140» para los excluidos, pero Proxmox no tiene ese fichero; se niega antes.
    if not re.fullmatch(r"[1-9][0-9]{0,8}", guest or "") or not guest_en_limites(l, guest):
        raise Parada(RECHAZO, "CT o VM no permitido en este nodo")
    pve = l.get("pve", PVE_DEFECTO)
    if os.path.isfile(os.path.join(pve, "lxc", guest + ".conf")):
        return "ct"
    if os.path.isfile(os.path.join(pve, "qemu-server", guest + ".conf")):
        return "vm"
    raise Parada(RECHAZO, "no es un CT ni una VM de este nodo")


def cargar_limites(ruta):
    return validar_limites(_json(_leer_seguro(ruta, "los límites"), "los límites"))


def comprobar_limites(c, l):
    """La configuración ENTERA cabe en los límites, o ConfiguracionNoValida. Las rutas se comparan con su
    raíz por prefijo de directorio (no por cadena), y las que el nodo puede ver se resuelven por completo:
    un enlace que escape de la raíz no pasa. Las rutas que están dentro de un CT no las ve el nodo: se
    comprueban por su forma (raíz y `..`), no por su contenido."""
    for obj, n in (c.get("niveles") or {}).items():
        if NIVELES.index(n) > NIVELES.index(nivel_de(l, obj)):
            raise ConfiguracionNoValida(f"la configuración pide el nivel «{n}» en {obj}, más que los límites: el nivel "
                                        "solo se sube desde la consola")
    if es_maquina(l):
        return _comprobar_limites_maquina(c, l)
    raices, raices_nodo = l["raices"], l.get("raices_nodo", [])

    def dentro(ruta: str, donde: str, *, igual: bool = False) -> None:
        # `igual`: una carpeta de compose puede ser la propia raíz (0.5.6: `/root/n8n-docker`, porque `/root` entero no
        # puede ser raíz). Un fichero, nunca: tiene que colgar de ella.
        if not ruta_ok(ruta) or not any(ruta.startswith(r + "/") or (igual and ruta == r) for r in raices):
            raise ConfiguracionNoValida(f"fuera de los límites del nodo: {donde} ({ruta!r})")
        if bloqueada(ruta, nodo=False):
            raise ConfiguracionNoValida(f"ruta bloqueada: {donde} ({ruta!r})")

    def dentro_del_nodo(ruta: str, donde: str) -> None:
        if not ruta_ok(ruta) or not any(ruta.startswith(r + "/") for r in raices_nodo):
            raise ConfiguracionNoValida(f"fuera de los límites del nodo: {donde} ({ruta!r})")
        real = os.path.realpath(ruta)
        if not any(real.startswith(os.path.realpath(r) + "/") for r in raices_nodo):
            raise ConfiguracionNoValida(f"el enlace {donde} ({ruta!r}) sale de los límites del nodo")
        if bloqueada(ruta, nodo=True):
            raise ConfiguracionNoValida(f"ruta bloqueada en el nodo: {donde} ({ruta!r})")

    for ct, e in c.get("cts", {}).items():
        if not guest_en_limites(l, ct):
            raise ConfiguracionNoValida(f"el CT {ct} no está en los límites del nodo")
        _autorizadas_en_limites(e, l, f"CT {ct}")
        for ruta in e.get("ficheros", {}):
            dentro(ruta, f"CT {ct}")
        for d in e.get("directorios_compose", []):
            dentro(d, f"CT {ct}, directorio", igual=True)
        for cont, f in e.get("contenedores", {}).items():
            for ruta in f:
                dentro(ruta, f"CT {ct}, contenedor {cont}")
    for ruta in c.get("nodo_ficheros", {}):
        dentro_del_nodo(ruta, "nodo")
    for clave in ("postfix_mapa", "registro", "cerrojo"):
        if clave in c:
            dentro_del_nodo(c[clave], clave)
    # Los binarios que corren como root: solo los del sistema, nunca un directorio que pueda escribir la bóveda.
    if "ruta_binarios" in c:
        ajenos = [p for p in c["ruta_binarios"].split(":") if p not in RUTA_BINARIOS_DEFECTO.split(":")]
        if ajenos:
            raise ConfiguracionNoValida("ruta_binarios: directorios fuera de los del sistema")


def _autorizadas_en_limites(e, l, donde: str) -> None:
    fuera = sorted(set(e.get("autorizadas", {})) - set(l.get("ssh_usuarios", [])))
    if fuera:
        raise ConfiguracionNoValida(f"{donde}: los límites no dejan gestionar las claves SSH de {', '.join(fuera)}")


def _comprobar_limites_maquina(c, l):
    """0.7.1: la configuración de una máquina cabe en sus límites. Sin CT ni ficheros de nodo; lo de `maquina` dentro de
    sus raíces, con la ruta RESUELTA también dentro (la máquina ve su disco) y fuera de su lista negra. Las rutas dentro
    de un contenedor Docker no las ve: van por su forma, como en un CT."""
    raices = l["raices"]
    if c.get("cts") or c.get("nodo_ficheros"):
        raise ConfiguracionNoValida("una máquina no tiene CT ni ficheros de nodo: lo suyo va en «maquina»")

    def colgada(ruta: str, base: str, igual: bool) -> bool:
        return ruta.startswith(base + "/") or (igual and ruta == base)

    def dentro(ruta: str, donde: str, *, igual: bool = False, resuelta: bool = True) -> None:
        if donde == "fichero" and de_kubernetes(ruta):          # 0.15.0: no está en el disco: manda su espacio de nombres
            if not RUTA_KUBERNETES.fullmatch(ruta) or not espacio_permitido(l, ruta):
                raise ConfiguracionNoValida(f"los límites de la máquina no dan ese espacio de nombres de Kubernetes ({ruta!r})")
            return
        if not ruta_ok(ruta) or not any(colgada(ruta, r, igual) for r in raices):
            raise ConfiguracionNoValida(f"fuera de los límites de la máquina: {donde} ({ruta!r})")
        if resuelta and not any(colgada(os.path.realpath(ruta), os.path.realpath(r), igual) for r in raices):
            raise ConfiguracionNoValida(f"el enlace {donde} ({ruta!r}) sale de los límites de la máquina")
        if (bloqueada_maquina(ruta) if resuelta else bloqueada(ruta, nodo=False)):
            raise ConfiguracionNoValida(f"ruta bloqueada en la máquina: {donde} ({ruta!r})")

    e = c.get("maquina", {})
    _autorizadas_en_limites(e, l, "la máquina")
    for ruta in e.get("ficheros", {}):
        dentro(ruta, "fichero")
    for d in e.get("directorios_compose", []):
        dentro(d, "directorio", igual=True)
    for cont, f in e.get("contenedores", {}).items():
        for ruta in f:
            dentro(ruta, f"contenedor {cont}", resuelta=False)
    for clave in ("postfix_mapa", "registro", "cerrojo"):
        if clave in c:
            dentro(c[clave], clave)
    if "ruta_binarios" in c:
        ajenos = [p for p in c["ruta_binarios"].split(":") if p not in RUTA_BINARIOS_DEFECTO.split(":")]
        if ajenos:
            raise ConfiguracionNoValida("ruta_binarios: directorios fuera de los del sistema")


def _leer_envoltorio(entrada: bytes):
    """El envoltorio de stdin: {"contenido": <texto exacto firmado>, "firma": <firma SSH>}. -> (bytes, bytes)."""
    try:
        obj = json.loads(entrada.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise Parada(RECHAZO, "envoltorio no válido")
    if not isinstance(obj, dict) or set(obj) != {"contenido", "firma"} \
            or not isinstance(obj["contenido"], str) or not isinstance(obj["firma"], str):
        raise Parada(RECHAZO, "envoltorio no válido")
    try:
        contenido, firma = obj["contenido"].encode("utf-8"), obj["firma"].encode("utf-8")
    except UnicodeEncodeError:
        raise Parada(RECHAZO, "envoltorio no válido")
    if not contenido or len(contenido) > TOPE_NUEVA_CONFIG or not firma or len(firma) > TOPE_FIRMA:
        raise Parada(RECHAZO, "tamaño de la configuración o de la firma no válido")
    return contenido, firma


def verificar_firma(firmante: str, contenido: bytes, firma: bytes, ruta_binarios: str) -> None:
    """`ssh-keygen -Y verify` contra el firmante fijado, con el principal y el espacio de nombres propios.
    Sin git. Lanza Parada(RECHAZO) si la firma no es de esa clave, de ese espacio o de ese contenido."""
    d = tempfile.mkdtemp(prefix="boveda-firma-")          # 0700, de root
    try:
        ruta_firma = os.path.join(d, "firma")
        fd = os.open(ruta_firma, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(firma)
        env = {"PATH": ruta_binarios, "LANG": "C", "LC_ALL": "C"}
        try:
            rc, _salida, _error, excedida = correr_con_tope(
                ["ssh-keygen", "-Y", "verify", "-f", firmante, "-I", PRINCIPAL_FIRMA,
                 "-n", ESPACIO_FIRMA, "-s", ruta_firma], contenido, 4096, env=env)
        except OSError:
            raise Parada(FALLO, "no se pudo lanzar ssh-keygen")
    finally:
        shutil.rmtree(d, ignore_errors=True)
    if rc != 0 or excedida:
        raise Parada(RECHAZO, "firma no válida para este nodo")


def _escribir_atomico(ruta: str, datos: bytes, modo: int) -> None:
    """Escritura atómica: temporal en el mismo directorio, fsync y renombrado. Nunca queda a medias."""
    directorio = os.path.dirname(ruta)
    fd, tmp = tempfile.mkstemp(dir=directorio, prefix=".tmp-orden-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(datos)
            f.flush()
            os.fchmod(f.fileno(), modo)
            os.fsync(f.fileno())
        os.replace(tmp, ruta)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    dfd = os.open(directorio, os.O_RDONLY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


def configurar(cfg, ruta_config: str, entrada: bytes) -> bytes:
    """`configurar nodo`: acepta una configuración NUEVA firmada por la bóveda.

    En orden: el envoltorio; los límites y el firmante (sin ellos, el nodo no acepta nada); la firma; la forma
    de la configuración; que cabe entera en los límites; que su `serie` es mayor que la instalada, con un
    cerrojo para que dos envíos no se pisen. Solo entonces se escribe: la configuración anterior va a
    `RUTA.previo`, la nueva se escribe de forma atómica, y se vuelve a cargar; si no carga, se restaura.
    Devuelve «serie N huella H» (sin contenido)."""
    contenido, firma = _leer_envoltorio(entrada)
    base = os.path.dirname(os.path.abspath(ruta_config))
    ruta_limites = os.path.join(base, LIMITES_NOMBRE)
    ruta_firmante = os.path.join(base, FIRMANTE_NOMBRE)
    if not (os.path.lexists(ruta_limites) and os.path.lexists(ruta_firmante)):
        raise Parada(CONFIG_MALA, "el nodo no tiene límites ni firmante: no acepta configuraciones nuevas")
    try:
        limites = cargar_limites(ruta_limites)
        _leer_seguro(ruta_firmante, "el firmante", tope=64 << 10)
    except ConfiguracionNoValida as e:
        raise Parada(CONFIG_MALA, str(e))
    verificar_firma(ruta_firmante, contenido, firma, cfg.get("ruta_binarios", RUTA_BINARIOS_DEFECTO))
    try:
        nueva = validar_configuracion(json.loads(contenido.decode("utf-8")))
    except (UnicodeDecodeError, ValueError):
        raise Parada(CONFIG_MALA, "la configuración firmada no es JSON válido")
    except ConfiguracionNoValida as e:
        raise Parada(CONFIG_MALA, str(e))
    if "serie" not in nueva:
        raise Parada(CONFIG_MALA, "la configuración firmada no tiene serie")
    # Un envoltorio firmado para OTRO nodo no vale aquí, aunque la firma sea buena y la serie sea mayor.
    if nueva.get("nodo") != limites["nodo"]:
        raise Parada(RECHAZO, "la configuración firmada es para otro nodo (o no dice cuál)")
    try:
        comprobar_limites(nueva, limites)
    except ConfiguracionNoValida as e:
        raise Parada(CONFIG_MALA, str(e))
    fd = os.open(os.path.join(base, CERROJO_CONFIG), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            actual = cargar_configuracion(ruta_config)
        except ConfiguracionNoValida as e:
            raise Parada(CONFIG_MALA, f"la configuración instalada no carga: {e}")
        if nueva["serie"] <= actual.get("serie", -1):
            raise Parada(RECHAZO, "la configuración no es más nueva que la instalada")
        anterior = _leer_seguro(ruta_config, "la configuración")
        _escribir_atomico(ruta_config + CONFIG_PREVIA_SUFIJO, anterior, 0o600)
        _escribir_atomico(ruta_config, contenido, 0o644)
        try:
            cargar_configuracion(ruta_config)
        except ConfiguracionNoValida:
            _escribir_atomico(ruta_config, anterior, 0o644)
            raise Parada(FALLO, "la configuración escrita no carga: se restauró la anterior")
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)
    huella = hashlib.sha256(contenido).hexdigest()
    return f"serie {nueva['serie']} huella {huella[:16]}\n".encode()


# ── ejecución: qué guion corre cada operación, y cómo se traduce lo que devuelve ────────────────

def ejecucion(op, args):
    """Para una operación ya validada: (guion, argumentos del guion, tope de salida, contenedor o None).

    Es la única definición de cómo se hace cada operación. La usan el envoltorio (en el nodo) y los
    conectores «tal cual» (`proxmox`, `local`), que mandan el mismo guion con `sh -c`."""
    if op == "leer":
        return GUION_LEER, [args[1]], TOPE_SALIDA, None
    if op == "leer_dentro":
        return GUION_LEER, [args[2]], TOPE_SALIDA, args[1]
    if op == "escribir":
        return GUION_ESCRIBIR, args[1:7], TOPE_SALIDA_TEXTO, None
    if op == "escribir_dentro":
        return GUION_ESCRIBIR, [args[2], *args[3:8]], TOPE_SALIDA_TEXTO, args[1]
    if op == "recrear":
        return GUION_RECREAR, [args[1]], TOPE_SALIDA_TEXTO, None
    if op == "reiniciar":
        return GUION_REINICIAR, [args[1]], TOPE_SALIDA_TEXTO, None
    if op == "estado":
        return GUION_ESTADO, [args[1]], TOPE_SALIDA_TEXTO, None
    if op == "en_fallo":
        return GUION_EN_FALLO, [], TOPE_SALIDA_TEXTO, None
    if op == "contenedores":
        return GUION_CONTENEDORES, [], TOPE_SALIDA_TEXTO, None
    if op == "prueba_http":
        return GUION_PRUEBA, [args[1], args[2]], TOPE_SALIDA_TEXTO, None
    if op == "postgres_estado":
        cond_col, cond_val = args[4].split("=")
        sql = (f"SELECT count(*), coalesce(max(length({args[3]})), 0) FROM {args[2]} "
               f"WHERE {cond_col} = {cond_val}")
        return GUION_POSTGRES_ESTADO, [args[1], sql], TOPE_SALIDA_TEXTO, None
    if op == "postgres_fila":
        # La sentencia la construyen aquí los identificadores ya validados; el valor no entra en ella.
        tmp = "/dev/shm/.boveda-" + secrets.token_hex(8)
        return GUION_POSTGRES, [tmp, args[1], sentencia_postgres(tmp, args[2], args[3], args[4])], \
            TOPE_SALIDA_TEXTO, None
    if op == "postgres_rol":
        return GUION_POSTGRES_ROL, [args[1], args[2]], TOPE_SALIDA_TEXTO, None
    if op == "postgres_probar":
        return GUION_POSTGRES_PROBAR, [args[1], args[2], args[3]], TOPE_SALIDA_TEXTO, None
    if op == "mysql_usuario":
        return GUION_MYSQL_USUARIO, [args[1], args[2]], TOPE_SALIDA_TEXTO, None
    if op == "mysql_probar":
        return GUION_MYSQL_PROBAR, [args[1], args[2]], TOPE_SALIDA_TEXTO, None
    if op == "postfix_recargar":
        return GUION_POSTFIX, [args[1]], TOPE_SALIDA_TEXTO, None
    if op == "autorizar":
        return GUION_AUTORIZAR, [args[1], args[2], args[3]], TOPE_SALIDA_TEXTO, None
    if op == "autorizadas":
        return GUION_AUTORIZAR, [args[1], "-", "leer"], TOPE_SALIDA_TEXTO, None
    if op == "cerrojo_tomar":
        return GUION_CERROJO_TOMAR, [CERROJO, args[1]], TOPE_SALIDA_TEXTO, None
    if op == "cerrojo_leer":
        return GUION_CERROJO_LEER, [CERROJO], TOPE_SALIDA_TEXTO, None
    if op == "cerrojo_soltar":
        return GUION_CERROJO_SOLTAR, [CERROJO, args[1]], TOPE_SALIDA_TEXTO, None
    raise Parada(RECHAZO, "operación desconocida")


def sentencia_postgres(tmp, relacion, columna, condicion):
    cond_col, cond_val = condicion.split("=")
    # La cuenta va en el WHERE: si la condición no casa con exactamente una fila, no se cambia ninguna.
    return (f"UPDATE {relacion} SET {columna} = pg_read_file('{tmp}') "
            f"WHERE {cond_col} = {cond_val} AND (SELECT count(*) FROM {relacion} "
            f"WHERE {cond_col} = {cond_val}) = 1 "
            f"RETURNING encode(sha256(convert_to({columna}::text, 'UTF8')), 'hex')")


def traducir(op, rc, salida, contenido=None):
    """Lo que devuelve el guion (código y salida) -> lo que la operación devuelve, o Parada.

    Lo usan el envoltorio y los conectores «tal cual»: el código de salida significa lo mismo en
    los dos sitios. `contenido` es lo que se envió por stdin (escribir y postgres_fila lo comprueban)."""
    if op in ("leer", "leer_dentro"):
        if rc == 3:
            raise Parada(NO_EXISTE, "no existe")
        if rc != 0:
            raise Parada(COMPROBACION if rc == 6 else FALLO, "el CT no dejó leer el fichero")
        return salida
    if op in OPERACIONES_DE_ESCRITURA:
        if rc == 6:
            raise Parada(COMPROBACION, "el CT no dejó escribir (vacío, copia fallida, o falta mktemp/mv en el contenedor)")
        if rc == 7:
            raise Parada(CAMBIO, "el fichero cambió desde que se leyó")
        if rc != 0:
            raise Parada(FALLO, "no se pudo escribir el fichero")
        return _comprobar_escritura(salida, contenido)
    if op == "postgres_fila":
        if rc != 0:
            raise Parada(FALLO, "el UPDATE falló")
        return _comprobar_postgres(salida, contenido)
    if op == "recrear":
        if rc == 3:
            raise Parada(NO_EXISTE, "el directorio no tiene compose.yaml ni docker-compose.yml")
        if rc != 0:
            raise Parada(FALLO, "docker compose no recreó el servicio")
        return b""
    if op == "reiniciar":
        if rc != 0:
            raise Parada(FALLO, "systemctl no reinició la unidad")
        return b""
    if op == "postgres_estado":
        if rc != 0:
            raise Parada(FALLO, "no se pudo consultar la base")
        return salida
    if op == "estado":
        return salida                                       # el estado es lo que diga; el cliente lo valida
    if op == "en_fallo":
        return salida
    if op == "contenedores":
        if rc != 0:
            raise Parada(FALLO, "no se pudo mirar los contenedores")
        return salida
    if op == "prueba_http":
        return salida                                       # un código que no responde es 000, no un fallo
    if op in ("postgres_rol", "mysql_usuario"):
        if rc == 2:
            raise Parada(RECHAZO, "contraseña no válida para una base")
        if rc != 0 or salida.strip() != b"CAMBIADO":
            raise Parada(FALLO, "la contraseña del rol no cambió (el hash guardado es el mismo, o no se pudo leer)")
        return b"CAMBIADO\n"
    if op in ("postgres_probar", "mysql_probar"):
        if rc == 2:
            raise Parada(RECHAZO, "contraseña no válida para una base")
        if rc != 0 or salida.strip() != b"CONECTA":
            raise Parada(COMPROBACION, "no conecta con esa contraseña")
        return b"CONECTA\n"
    if op == "postfix_recargar":
        if rc != 0:
            raise Parada(FALLO, "postmap o postfix no recargaron")
        return b""
    if op in ("autorizar", "autorizadas"):
        if rc == 3:
            raise Parada(NO_EXISTE, "ese usuario no existe")
        if rc == 5:
            raise Parada(FALLO, "no hay runuser ni setpriv para escribir como ese usuario")
        if rc == 7:
            raise Parada(RECHAZO, "esa clave ya está en authorized_keys en una línea que no es de la bóveda")
        if rc == 9:
            raise Parada(RECHAZO, ".ssh o authorized_keys no es un directorio o un fichero normal (¿un enlace?)")
        if rc != 0:
            raise Parada(FALLO, "no se pudo escribir authorized_keys")
        return lineas_autorizadas(salida, contenido)
    if op == "cerrojo_tomar":
        if rc != 0:
            raise Parada(OCUPADO, "el cerrojo lo tiene otro")
        return b""
    if op == "cerrojo_leer":
        if rc == 3:
            raise Parada(NO_EXISTE, "no hay cerrojo")
        if rc != 0:
            raise Parada(FALLO, "no se pudo leer el cerrojo")
        return salida
    if op == "cerrojo_soltar":
        if rc == 9:
            raise Parada(OCUPADO, "el cerrojo es de otro despliegue")
        if rc != 0:
            raise Parada(FALLO, "no se pudo soltar el cerrojo")
        return b""
    raise Parada(RECHAZO, "operación desconocida")


def linea_autorizable(entrada) -> bool:
    """La clave pública que llega por stdin: «tipo blob», sin opciones, y el tipo de dentro del blob es el de fuera."""
    m = LINEA_AUT.fullmatch(entrada or b"")
    if not m:
        return False
    try:
        blob = base64.b64decode(m.group(2), validate=True)
    except (binascii.Error, ValueError):
        return False
    n = int.from_bytes(blob[:4], "big") if len(blob) >= 4 else 0
    return 4 + n <= len(blob) and blob[4:4 + n] == m.group(1)


# ── 0.7.3: la clave con la que entra la bóveda ──────────────────────────────────────────────────────

def _linea_de_entrada(ruta_config: str):
    """La línea de root con la orden forzada de la bóveda, como la escribe `instalar_nodo` (LINEA_AK), para ESTA
    configuración. -> expresión con (from, tipo, blob)."""
    orden = f"python3 -I {PROGRAMA_REAL} {ruta_config}"
    return re.compile(r'command="' + re.escape(orden) + r'",restrict,from="([0-9A-Fa-f:.]{2,45})" ('
                      + "|".join(re.escape(t.decode()) for t in TIPOS_CLAVE_AUT) + r') ([A-Za-z0-9+/]{16,8192}={0,2})'
                      r' boveda')


def _ruta_entrada(ruta_config: str) -> str:
    """authorized_keys de root: el de la raíz donde está la configuración (`/etc/boveda/…` -> `/root/.ssh/…`). Así las
    pruebas, con su configuración en otra raíz, nunca tocan el de verdad."""
    base = os.path.dirname(os.path.abspath(ruta_config))            # …/etc/boveda
    raiz = os.path.dirname(os.path.dirname(base))
    return os.path.join(raiz, "root", ".ssh", "authorized_keys")


def _ruta_entrada_real(ruta_config: str, nodo: bool) -> str:
    """0.9.0: el fichero que se lee y escribe. En una máquina, `_ruta_entrada` tal cual (un enlace se niega después).
    En un nodo, si es un enlace a AK_PROXMOX (literal), ese fichero dentro de la misma raíz; otro enlace, no."""
    ruta = _ruta_entrada(ruta_config)
    if not nodo or not os.path.islink(ruta):
        return ruta
    if os.readlink(ruta) != AK_PROXMOX:
        raise Parada(RECHAZO, f"{ruta} es un enlace a otro sitio que no es {AK_PROXMOX}: no se toca")
    raiz = os.path.dirname(os.path.dirname(os.path.dirname(ruta)))          # <raíz>/root/.ssh/authorized_keys
    return os.path.join(raiz, AK_PROXMOX.lstrip("/"))


def huella_de_entrada(entrada) -> str:
    """La huella SHA256 (la de `ssh-keygen -lf`) de la clave de stdin, para el registro. «?» si no es una clave."""
    m = LINEA_AUT.fullmatch(entrada or b"")
    if not m:
        return "?"
    digest = hashlib.sha256(base64.b64decode(m.group(2))).digest()
    return "SHA256:" + base64.b64encode(digest).decode("ascii").rstrip("=")


def _de_quien_es(ruta: str, directorio: bool) -> None:
    try:
        st = os.lstat(ruta)
    except FileNotFoundError:
        raise Parada(NO_EXISTE, "no hay authorized_keys de root: la bóveda no entra por aquí")
    if stat.S_ISLNK(st.st_mode) or not (stat.S_ISDIR(st.st_mode) if directorio else stat.S_ISREG(st.st_mode)):
        raise Parada(RECHAZO, f"{ruta} es un enlace o no es {'un directorio' if directorio else 'un fichero'}: "
                              "no se toca")
    if st.st_uid != os.geteuid() or st.st_mode & 0o022:
        raise Parada(RECHAZO, f"{ruta} no es solo de root: no se toca")


def claves_de_entrada(accion: str, entrada, ruta_config: str, nodo: bool = False) -> bytes:
    """`entrada local leer|anadir|dejar` (una máquina) o `entrada nodo …` (0.9.0, un nodo de Proxmox): las claves con
    las que la bóveda entra aquí (las líneas con SU orden forzada), «tipo blob» por línea. `anadir` suma la de stdin
    con las mismas opciones que la que hay (nunca más de MAX_CLAVES_ENTRADA); `dejar` deja solo la de stdin y quita las
    otras de la bóveda. Las demás líneas, tal cual: las de la persona y las del clúster no se tocan."""
    ruta = _ruta_entrada_real(ruta_config, nodo)
    _de_quien_es(os.path.dirname(ruta), True)
    _de_quien_es(ruta, False)
    patron = _linea_de_entrada(ruta_config)
    nueva = None
    if accion != "leer":
        if not linea_autorizable(entrada):
            raise Parada(RECHAZO, "eso no es una clave pública «tipo blob» sin opciones")
        nueva = LINEA_AUT.fullmatch(entrada).group(1, 2)
        nueva = (nueva[0].decode(), nueva[1].decode())
    fd = os.open(os.path.join(os.path.dirname(os.path.abspath(ruta_config)), CERROJO_CONFIG),
                 os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            crudo = _leer_seguro(ruta, "authorized_keys de root", tope=TOPE_ENTRADA)
        except ConfiguracionNoValida as e:
            raise Parada(RECHAZO, f"{e}: no se toca")
        lineas = crudo.decode("utf-8", "surrogateescape").splitlines(keepends=True)
        suyas = [(i, patron.fullmatch(l.rstrip("\n"))) for i, l in enumerate(lineas)]
        suyas = [(i, m) for i, m in suyas if m]
        salida = lineas
        if nueva is not None:
            esta = [i for i, m in suyas if m.group(2, 3) == nueva]
            otra = [l for i, l in enumerate(lineas) if i not in {j for j, _ in suyas}
                    and not l.lstrip().startswith("#") and re.search(r"(^|\s)" + re.escape(nueva[1]) + r"(\s|$)", l)]
            if otra:
                raise Parada(CAMBIO, "esa clave ya está en authorized_keys de root en una línea que no es de la bóveda")
            if not suyas:
                raise Parada(NO_EXISTE, "authorized_keys de root no tiene la línea de la bóveda")
            if accion == "anadir" and not esta:
                if len(suyas) >= MAX_CLAVES_ENTRADA:
                    raise Parada(RECHAZO, f"ya hay {len(suyas)} claves de la bóveda: termina la rotación antes")
                desde = suyas[0][1].group(1)
                orden = f"python3 -I {PROGRAMA_REAL} {ruta_config}"
                linea = f'command="{orden}",restrict,from="{desde}" {nueva[0]} {nueva[1]} boveda\n'
                if not patron.fullmatch(linea.rstrip("\n")):
                    raise Parada(FALLO, "la línea nueva no tiene la forma de la de la bóveda")
                salida = [*lineas]
                if salida and not salida[-1].endswith("\n"):
                    salida[-1] += "\n"
                salida.append(linea)
            elif accion == "dejar":
                if not esta:
                    raise Parada(RECHAZO, "esa clave no es una de las de la bóveda aquí: no se quita ninguna")
                quitar = {i for i, m in suyas if m.group(2, 3) != nueva}
                salida = [l for i, l in enumerate(lineas) if i not in quitar]
            if salida != lineas:
                _escribir_atomico(ruta, "".join(salida).encode("utf-8", "surrogateescape"), 0o600)
        quedan = [patron.fullmatch(l.rstrip("\n")) for l in salida]
        return "".join(f"{m.group(2)} {m.group(3)}\n" for m in quedan if m).encode()
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


# ── 0.7.4: darle acceso directo a un CT ─────────────────────────────────────────────────────────────

# Corre en el CT (`pct exec`). Por stdin, un tar con orden_forzada.py, instalar_nodo.py, clave.pub y firmante.pub.
# $1 nombre del destino, $2 IP de la bóveda (`from=`), $3 raíces separadas por comas. Instala como `--maquina` y
# devuelve «CLAVE tipo blob» (la clave de servidor ed25519 del CT). 20 sin python3 · 21 sin sshd · 22 sin tar ·
# 23 sin clave de servidor ed25519 · 4 la instalación falló («ERROR …», la primera línea de instalar_nodo).
GUION_DAR_ACCESO = r'''
set -u
[ ! -e /etc/boveda/LIMITES ] || exit 24
command -v python3 >/dev/null 2>&1 || exit 20
{ command -v sshd >/dev/null 2>&1 || [ -x /usr/sbin/sshd ]; } || exit 21
command -v tar >/dev/null 2>&1 || exit 22
d=$(mktemp -d) || exit 4
trap 'rm -rf "$d"' EXIT
tar -xf - -C "$d" || exit 4
if ! python3 -I "$d/instalar_nodo.py" --maquina "$1" --clave-pub "$d/clave.pub" --firmante-pub "$d/firmante.pub" \
     --ip-boveda "$2" --raices "$3" > "$d/salida" 2>&1; then
  printf 'ERROR '; grep -m 1 'instalar_nodo' "$d/salida" | head -c 300; echo; exit 4
fi
k=/etc/ssh/ssh_host_ed25519_key.pub
[ -f "$k" ] || exit 23
printf 'CLAVE '; head -c 1000 "$k" | head -n 1
'''.replace("LIMITES", LIMITES_NOMBRE)
FALTA_EN_EL_CT = {20: "el CT no tiene python3", 21: "el CT no tiene servidor SSH (sshd)", 22: "el CT no tiene tar",
                  23: "el CT no tiene clave de servidor ed25519 (/etc/ssh/ssh_host_ed25519_key.pub)",
                  24: "ese CT ya tiene el receptor de la bóveda: sus carpetas y su clave de entrada se cambian en su "
                      "consola, con la línea de «Destinos»"}


def _tar(ficheros: dict) -> bytes:
    import io
    import tarfile
    salida = io.BytesIO()
    with tarfile.open(fileobj=salida, mode="w", format=tarfile.USTAR_FORMAT) as t:
        for nombre, datos in ficheros.items():
            info = tarfile.TarInfo(nombre)
            info.size, info.mode, info.mtime = len(datos), 0o644, 0
            t.addfile(info, io.BytesIO(datos))
    return salida.getvalue()


def _desde_de_la_boveda(ruta_config: str) -> str:
    """El `from=` de la línea con la que la bóveda entra en ESTE nodo: el CT la tendrá igual (no se amplía nada)."""
    ruta = _ruta_entrada(ruta_config)
    try:
        with open(ruta, "rb") as f:                   # en Proxmox es un enlace a /etc/pve/priv: solo se lee
            crudo = f.read(TOPE_ENTRADA + 1)
    except OSError:
        raise Parada(NO_EXISTE, "no puedo leer authorized_keys de root de este nodo")
    patron = _linea_de_entrada(ruta_config)
    for l in crudo.decode("utf-8", "replace").splitlines():
        m = patron.fullmatch(l)
        if m:
            return m.group(1)
    raise Parada(NO_EXISTE, "este nodo no tiene la línea de la bóveda en authorized_keys de root")


def dar_acceso(cfg, limites, ct: str, nombre: str, entrada, ruta_config: str) -> bytes:
    """`dar_acceso CT NOMBRE`: el receptor de una máquina en un CT de este nodo, con lo que este nodo ya permite (las
    raíces de sus CT, su firmante y el `from=` de la bóveda) y la clave pública de stdin. -> JSON con la versión del
    receptor y la clave de servidor del CT (así la bóveda no tiene que fiarse de la primera conexión)."""
    if tipo_de_guest(limites, ct) != "ct":
        raise Parada(RECHAZO, "en una VM no se da acceso directo desde el nodo: dala de alta con la línea de «Destinos»")
    if not linea_autorizable(entrada):
        raise Parada(RECHAZO, "eso no es una clave pública «tipo blob» sin opciones")
    raices = limites.get("raices") or []
    if not raices or not all(raiz_valida_maquina(r) for r in raices):
        raise Parada(RECHAZO, "las raíces de los CT de este nodo no valen para una máquina")
    base = os.path.dirname(os.path.abspath(__file__))
    ficheros = {}
    for n in ("orden_forzada.py", "instalar_nodo.py"):
        try:
            ficheros[n] = _leer_seguro(os.path.join(base, n), n)
        except ConfiguracionNoValida:
            raise Parada(NO_EXISTE, "este nodo no tiene el instalador junto al receptor: vuelve a pegar en su Shell "
                                    "la orden de «Nodos» para ponerlo al día")
    try:
        firmante = _leer_seguro(os.path.join(os.path.dirname(os.path.abspath(ruta_config)), FIRMANTE_NOMBRE),
                                "el firmante", tope=64 << 10).decode("ascii").split("\n")[0].split()
    except (ConfiguracionNoValida, UnicodeDecodeError):
        raise Parada(NO_EXISTE, "este nodo no tiene firmante: no aceptaría la configuración del CT")
    if len(firmante) != 3 or not linea_autorizable(f"{firmante[1]} {firmante[2]}".encode()):
        raise Parada(CONFIG_MALA, "el firmante de este nodo no tiene la forma esperada")
    ficheros["firmante.pub"] = f"{firmante[1]} {firmante[2]} firmante\n".encode()
    ficheros["clave.pub"] = entrada.rstrip(b"\n") + b" boveda\n"
    desde = _desde_de_la_boveda(ruta_config)
    rc, salida = _correr(cfg, ct, GUION_DAR_ACCESO, [nombre, desde, ",".join(raices)], _tar(ficheros),
                         TOPE_SALIDA_TEXTO, None, "ct")
    texto = salida.decode("utf-8", "replace")
    if rc in FALTA_EN_EL_CT:
        raise Parada(NO_EXISTE, FALTA_EN_EL_CT[rc])
    if rc != 0:
        error = next((l[6:] for l in texto.splitlines() if l.startswith("ERROR ")), "")
        error = re.sub(r"[^\w\s¿?¡!.,:;()«»/+=-]", "", error)[:200]
        raise Parada(FALLO, f"la instalación en el CT falló: {error or f'código {rc}'}")
    clave = next((l[6:].split()[:2] for l in texto.splitlines() if l.startswith("CLAVE ")), [])
    if len(clave) != 2 or clave[0] != "ssh-ed25519" or not linea_autorizable(" ".join(clave).encode()):
        raise Parada(COMPROBACION, "el CT no devolvió una clave de servidor ed25519 válida")
    return (json.dumps({"receptor": VERSION_RECEPTOR, "clave_servidor": " ".join(clave)}, sort_keys=True)
            + "\n").encode()


def lineas_autorizadas(salida: bytes, contenido=None) -> bytes:
    """Las líneas de la bóveda que devolvió el guion, comprobadas; con `contenido` (autorizar), la clave tiene que
    estar entre ellas."""
    lineas = [l for l in salida.decode("ascii", errors="replace").split("\n") if l]
    for l in lineas:
        partes = l.split(" ")
        if len(partes) != 3 or not COMENTARIO_AUT.fullmatch(partes[2]) \
                or not linea_autorizable(" ".join(partes[:2]).encode()):
            raise Parada(COMPROBACION, "authorized_keys devolvió una línea que no es de la bóveda")
    if contenido is not None and contenido.strip().decode("ascii") not in {" ".join(l.split(" ")[:2]) for l in lineas}:
        raise Parada(COMPROBACION, "la clave no quedó en authorized_keys")
    return "".join(l + "\n" for l in lineas).encode("ascii")


def _comprobar_escritura(salida: bytes, contenido) -> bytes:
    """La huella que devuelve el CT tiene que ser la del contenido enviado, con el modo y el dueño reales."""
    texto = salida.decode("ascii", errors="replace").strip()
    m = ESCRITURA_SALIDA.fullmatch(texto)
    if not m or contenido is None or m.group(1) != hashlib.sha256(contenido).hexdigest():
        raise Parada(COMPROBACION, "la huella que devolvió el CT no coincide")
    return f"sha256 {m.group(1)} {m.group(2)} {m.group(3)}\n".encode("ascii")


def _comprobar_postgres(salida: bytes, contenido) -> bytes:
    lineas = salida.decode("ascii", errors="replace").split()
    if len(lineas) != 1:
        raise Parada(COMPROBACION, "el UPDATE no afectó a exactamente una fila")
    if contenido is None or not HUELLA_HEX.fullmatch(lineas[0]) \
            or lineas[0] != hashlib.sha256(contenido).hexdigest():
        raise Parada(COMPROBACION, "la huella que devolvió el CT no coincide")
    return f"sha256 {lineas[0]}\n".encode("ascii")


# ── el envoltorio: permisos de la configuración, y ejecución ─────────────────────────────────────

def correr_con_tope(argv, entrada, tope_salida, tiempo=TIEMPO, env=None):
    """Ejecuta `argv` sin shell. Devuelve (rc, salida, error, excedida). Corta si la salida pasa del tope.

    Se usa en el nodo (con binarios de `ruta_binarios`) y en el cliente (con `ssh`)."""
    p = subprocess.Popen(argv, stdin=subprocess.PIPE if entrada is not None else subprocess.DEVNULL,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, close_fds=True)
    cronometro = threading.Timer(tiempo, p.kill)
    cronometro.start()
    hilos = []
    if entrada is not None:
        def alimentar():
            try:
                p.stdin.write(entrada)
            except OSError:
                pass
            finally:
                try:
                    p.stdin.close()
                except OSError:
                    pass
        hilos.append(threading.Thread(target=alimentar, daemon=True))
    error = bytearray()

    def leer_error():
        while True:
            trozo = p.stderr.read(4096)
            if not trozo:
                break
            if len(error) < 4096:
                error.extend(trozo[:4096 - len(error)])
    hilos.append(threading.Thread(target=leer_error, daemon=True))
    for h in hilos:
        h.start()
    salida = bytearray()
    excedida = False
    while True:
        trozo = p.stdout.read(65536)
        if not trozo:
            break
        salida.extend(trozo)
        if len(salida) > tope_salida:
            excedida = True
            p.kill()
            break
    rc = p.wait()
    cronometro.cancel()
    for h in hilos:
        h.join(timeout=5)
    p.stdout.close()
    return rc, bytes(salida), bytes(error), excedida


def _ct(cfg, objetivo):
    if objetivo == OBJETIVO_LOCAL:
        # 0.7.1: en una máquina, lo que se puede tocar es la entrada `maquina` de su configuración.
        if not isinstance(cfg.get("maquina"), dict):
            raise Parada(RECHAZO, "esta máquina no tiene nada configurado para eso")
        return cfg["maquina"]
    if objetivo == "nodo" or objetivo not in cfg.get("cts", {}):
        raise Parada(RECHAZO, "CT no permitido en este nodo")
    return cfg["cts"][objetivo]


def _permiso_fichero(cfg, objetivo, ruta, modo=None, dueno=None, contenedor=None, copia=False):
    """¿Está la ruta en la lista exacta (y, si hay modo o dueño, con esos)? Lanza Parada si no.

    `copia=True` (solo para leer): la ruta puede ser `RUTA.bak-AAAAMMDD-HHMMSS` de una ruta listada."""
    entrada = cfg.get("maquina", {}) if objetivo == OBJETIVO_LOCAL else cfg.get("cts", {}).get(objetivo, {})
    if contenedor is not None:
        mapa = entrada.get("contenedores", {}).get(contenedor)
        if mapa is None:
            raise Parada(RECHAZO, "contenedor no permitido")
    elif objetivo == "nodo":
        mapa = cfg.get("nodo_ficheros", {})
    else:
        mapa = entrada.get("ficheros", {})
    base = ruta
    if copia and ruta not in mapa:
        m = SUFIJO_COPIA.search(ruta)
        if m and m.end() == len(ruta):
            base = ruta[:m.start()]
    if base not in mapa:
        raise Parada(RECHAZO, "ruta no permitida")
    if objetivo == "nodo" and contenedor is None and bloqueada(ruta, nodo=True):
        raise Parada(RECHAZO, "ruta bloqueada en el nodo")
    if objetivo == OBJETIVO_LOCAL and contenedor is None and bloqueada_maquina(ruta):
        raise Parada(RECHAZO, "ruta bloqueada en la máquina")
    if copia and base != ruta:
        return                                              # una copia se lee; no lleva modo ni dueño
    modo_cfg, _, dueno_cfg = mapa[ruta].partition(" ")
    if modo is not None and modo != "-" and modo_cfg != modo:
        raise Parada(RECHAZO, "modo no permitido para esa ruta")
    if dueno is not None and (dueno_cfg or "-") != dueno:
        raise Parada(RECHAZO, "dueño no permitido para esa ruta")


def comprobar_fichero_nodo(ruta: str, raices_nodo, duenos=None, maquina: bool = False) -> None:
    """Antes de CADA operación sobre un fichero del nodo, con el disco tal como está AHORA, no como estaba al
    configurar: un enlace o un directorio que alguien pone después de `configurar` no tiene que llevar la escritura
    fuera de sus raíces. Lanza Parada(RECHAZO) si:
      - la ruta DADA tiene un componente que es un enlace simbólico. Cada componente, desde `/` hasta el fichero, se mira
        con lstat (sin seguir nada), y un enlace intermedio dentro de una raíz tampoco pasa (revisión 0.3.0, ronda 3,
        N-C2). Así la ruta resuelta es la dada;
      - la ruta RESUELTA no cae dentro de una raíz del nodo;
      - la ruta o la resuelta caen en la lista negra del nodo;
      - algún componente de la ruta (desde `/` hasta el fichero) no es de root, no es un directorio ni un fichero
        regular, o es escribible por grupo u otros sin ser un directorio con sticky (como /tmp, que solo aparece en las
        pruebas). Solo el último componente puede no existir (escritura nueva).
    `duenos` por defecto: root y el usuario que ejecuta (como en `_leer_seguro`, para que las pruebas corran sin root).
    0.7.1, `maquina`: las raíces son las de la máquina, la lista negra es la suya, y el FICHERO (el último componente)
    puede ser de cualquiera: en un VPS un .env suele ser del usuario del servicio, y se escribe por renombrado, sin
    seguirlo. Sus directorios siguen teniendo que ser de root: si no, su dueño podría cambiarlos por un enlace.
    Lo que queda sin cerrar: un cambio entre esta comprobación y el guion (microsegundos). El guion vuelve a mirar el
    último componente por descriptor (`GUION_ESCRIBIR`), así que ahí no hay ventana."""
    duenos = {0, os.geteuid()} if duenos is None else set(duenos)
    if not raices_nodo:
        raise Parada(RECHAZO, "el nodo no tiene raíces propias: no toca ningún fichero del nodo")
    if not ruta_ok(ruta):
        raise Parada(RECHAZO, "ruta del nodo no válida")
    resuelta = os.path.realpath(ruta)      # sin enlaces en la ruta dada (lo mira el bucle), es la misma ruta
    if not any(resuelta.startswith(os.path.realpath(r) + "/") for r in raices_nodo):
        raise Parada(RECHAZO, f"el fichero {'de la máquina' if maquina else 'del nodo'} sale de sus raíces (su ruta "
                              "resuelta: ¿un enlace?)")
    if maquina and (bloqueada_maquina(ruta) or bloqueada_maquina(resuelta)):
        raise Parada(RECHAZO, "ruta bloqueada en la máquina")
    if not maquina and (bloqueada(ruta, nodo=True) or bloqueada(resuelta, nodo=True)):
        raise Parada(RECHAZO, "ruta bloqueada en el nodo")
    partes = [p for p in ruta.split("/") if p]
    componentes = ["/"] + ["/" + "/".join(partes[:i + 1]) for i in range(len(partes))]
    for i, comp in enumerate(componentes):
        ultimo = i == len(componentes) - 1
        try:
            st = os.lstat(comp)
        except FileNotFoundError:
            if ultimo:
                return                     # el fichero aún no existe (escritura nueva): sus padres ya se comprobaron
            raise Parada(RECHAZO, f"componente de la ruta que no existe: {comp}")
        if stat.S_ISLNK(st.st_mode):
            raise Parada(RECHAZO, f"componente de la ruta que es un enlace: {comp}")
        if not (stat.S_ISDIR(st.st_mode) or (ultimo and stat.S_ISREG(st.st_mode))):
            raise Parada(RECHAZO, f"componente de la ruta que no es fichero ni directorio: {comp}")
        if maquina and ultimo and stat.S_ISREG(st.st_mode):
            return                         # el fichero de un servicio: de quien sea (se sustituye, no se sigue)
        escribible_por_otros = st.st_mode & 0o022 and not (stat.S_ISDIR(st.st_mode) and st.st_mode & stat.S_ISVTX)
        if st.st_uid not in duenos or escribible_por_otros:
            raise Parada(RECHAZO, f"componente de la ruta que no es de root o es escribible por otros: {comp}")


def _modo_que_queda(ruta: str, modo: str) -> int:
    """El modo con el que quedará el fichero: con «-», el que ya tiene (o ninguno, si es nuevo)."""
    if modo != "-":
        return int(modo, 8)
    try:
        return os.lstat(ruta).st_mode
    except OSError:
        return 0


def _raices_nodo(ruta_config: str):
    """Las raíces del nodo, de los límites que están al lado de la configuración (los ya validados)."""
    base = os.path.dirname(os.path.abspath(ruta_config))
    try:
        return cargar_limites(os.path.join(base, LIMITES_NOMBRE))["raices_nodo"]
    except ConfiguracionNoValida as e:
        raise Parada(CONFIG_MALA, str(e))


def permisos(cfg, op, args):
    """Lo que la configuración del nodo tiene que decir para que la operación se haga. Lanza Parada."""
    objetivo = args[0]
    if op == "leer":
        _permiso_fichero(cfg, objetivo, args[1], copia=True)
    elif op == "escribir":
        _permiso_fichero(cfg, objetivo, args[1], args[2], args[4])
    elif op == "leer_dentro":
        _ct(cfg, objetivo)
        _permiso_fichero(cfg, objetivo, args[2], contenedor=args[1], copia=True)
    elif op == "escribir_dentro":
        _ct(cfg, objetivo)
        _permiso_fichero(cfg, objetivo, args[2], args[3], args[5], contenedor=args[1])
    elif op == "recrear":
        if args[1] not in _ct(cfg, objetivo).get("directorios_compose", []):
            raise Parada(RECHAZO, "directorio no permitido")
    elif op in ("reiniciar", "estado"):
        if args[1] not in _ct(cfg, objetivo).get("unidades", []):
            raise Parada(RECHAZO, "unidad no permitida")
    elif op in ("en_fallo", "contenedores", "prueba_http", "vivo"):
        _ct(cfg, objetivo)
    elif op in ("kubernetes_estado", "kubernetes_reiniciar"):
        if args[1] not in _ct(cfg, objetivo).get("kubernetes", {}):
            raise Parada(RECHAZO, "Secret no permitido")
    elif op in ("postgres_fila", "postgres_estado"):
        _permiso_postgres(cfg, objetivo, args[1:5])
    elif op in ("postgres_rol", "postgres_probar"):
        rol = args[2] if op == "postgres_rol" else args[3]
        r = _ct(cfg, objetivo).get("roles", {}).get("postgres", {}).get(rol)
        if r is None or r.get("contenedor", "-") != args[1] or (op == "postgres_probar" and r.get("base") != args[2]):
            raise Parada(RECHAZO, "rol de PostgreSQL no permitido aquí")
    elif op in ("mysql_usuario", "mysql_probar"):
        usuarios = _ct(cfg, objetivo).get("roles", {}).get("mysql", {})
        if op == "mysql_usuario" and f"{args[1]}@{args[2]}" not in usuarios:
            raise Parada(RECHAZO, "usuario de MySQL no permitido aquí")
        if op == "mysql_probar" and not any(u.split("@")[0] == args[2] and x.get("base") == args[1]
                                            for u, x in usuarios.items()):
            raise Parada(RECHAZO, "usuario de MySQL no permitido aquí")
    elif op == "autorizar":
        if args[2] not in _ct(cfg, objetivo).get("autorizadas", {}).get(args[1], []):
            raise Parada(RECHAZO, "esa clave no se gestiona en authorized_keys de ese usuario aquí")
    elif op == "autorizadas":
        if args[1] not in _ct(cfg, objetivo).get("autorizadas", {}):
            raise Parada(RECHAZO, "las claves de ese usuario no se gestionan aquí")
    elif op == "postfix_recargar":
        if args[1] != cfg.get("postfix_mapa"):
            raise Parada(RECHAZO, "mapa de postfix no permitido en este nodo")
    # los cerrojos son fijos del nodo: no hay nada que comprobar en la configuración


def _permiso_postgres(cfg, objetivo, args):
    base, relacion, columna, condicion = args
    rels = _ct(cfg, objetivo).get("postgres", {}).get(base)
    if rels is None or relacion not in rels:
        raise Parada(RECHAZO, "base o relación no permitida")
    cols = rels[relacion]
    cond_col = condicion.split("=")[0]
    if columna not in cols.get("columnas", []) or cond_col not in cols.get("condiciones", []):
        raise Parada(RECHAZO, "columna o condición no permitida")


# 0.5.2: en una VM, el guion va por stdin, delante de la entrada. Prueba real en nodo5 (2026-11-26): un argumento de
# 5.000 caracteres en `qm guest exec` falla («QEMU guest agent is not running», rc 255) y deja el agente colgado un
# rato; uno de 500 pasa, y stdin aguanta 1 MB. El arranque, corto, lee EXACTAMENTE los bytes del guion (dd de byte en
# byte: no se come la entrada que va detrás), comprueba que llegaron todos y lo ejecuta con los argumentos; lo que
# queda en stdin (el valor, si lo hay) es la entrada del guion, como con `pct exec`.
ARRANQUE_VM = ('g=$(dd bs=1 count="$1" 2>/dev/null) && [ "$(( $(printf %s "$g" | wc -c) ))" -eq "$1" ] || exit 6; '
               'shift; eval "$g"')


def guion_vm(guion: str) -> bytes:
    """Los bytes del guion que van por stdin a una VM (sin el salto final, que `$(...)` quitaría)."""
    return guion.rstrip("\n").encode("utf-8")


def argv_de(objetivo, tipo, guion, args, contenedor=None, con_entrada=False):
    """La orden entera, sin shell: el guion corre en el nodo, en un CT (`pct exec`) o en una VM (`qm guest exec`, con
    `timeout` dentro porque el de qm deja el proceso vivo), y dentro de un contenedor si se pide. En una VM el guion
    no va como argumento sino por stdin (ARRANQUE_VM): `_correr` lo pone delante de la entrada."""
    docker = ["docker", "exec", "-i", contenedor] if contenedor is not None else []
    if objetivo not in ("nodo", OBJETIVO_LOCAL) and tipo == "vm":
        interior = docker + ["sh", "-c", ARRANQUE_VM, "_", str(len(guion_vm(guion))), *args]
        return (["qm", "guest", "exec", objetivo, "--timeout", str(TIEMPO_VM + 5), "--pass-stdin", "1"]
                + ["--", "timeout", "-k", "5", str(TIEMPO_VM)] + interior)
    interior = docker + ["sh", "-c", guion, "_", *args]
    if objetivo in ("nodo", OBJETIVO_LOCAL):
        return interior                     # el nodo, o la propia máquina (0.7.1): sin pct exec
    return ["pct", "exec", objetivo, "--"] + interior


def sobre_vm(crudo: bytes, tope: int):
    """El JSON de `qm guest exec` -> (código, salida). Lanza Parada si no es el sobre de un proceso terminado."""
    try:
        d = json.loads(crudo.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise Parada(FALLO, "la VM no devolvió el sobre de qm guest exec")
    if (not isinstance(d, dict) or d.get("exited") not in (1, True) or not isinstance(d.get("exitcode"), int)
            or isinstance(d.get("exitcode"), bool)):
        raise Parada(FALLO, "el proceso de la VM no terminó a tiempo (o el agente no respondió)")
    if d.get("out-truncated") not in (None, 0, False):
        raise Parada(DEMASIADA, "la salida de la VM vino cortada")
    salida = d.get("out-data", "")
    if not isinstance(salida, str):
        raise Parada(FALLO, "la VM devolvió una salida no válida")
    datos = salida.encode("utf-8", "surrogateescape")
    if len(datos) > tope:
        raise Parada(DEMASIADA, "la salida pasa del tope")
    return d["exitcode"], datos


def _correr(cfg, objetivo, guion, args, entrada, tope, contenedor=None, tipo="ct"):
    env = {"PATH": cfg.get("ruta_binarios", RUTA_BINARIOS_DEFECTO), "LANG": "C", "LC_ALL": "C"}
    argv = argv_de(objetivo, tipo, guion, args, contenedor, con_entrada=entrada is not None)
    vm = objetivo not in ("nodo", OBJETIVO_LOCAL) and tipo == "vm"
    if vm:
        entrada = guion_vm(guion) + (entrada or b"")
    try:
        rc, salida, _error, excedida = correr_con_tope(argv, entrada, TOPE_SOBRE_VM if vm else tope, env=env)
    except OSError:
        raise Parada(FALLO, "no se pudo lanzar el comando del CT")
    if excedida:
        raise Parada(DEMASIADA, "la salida pasa del tope")
    if vm:
        if rc != 0:
            raise Parada(FALLO, "qm guest exec falló (¿agente parado?)")
        return sobre_vm(salida, tope)
    return rc, salida


def _limites(ruta_config: str):
    base = os.path.dirname(os.path.abspath(ruta_config))
    try:
        return cargar_limites(os.path.join(base, LIMITES_NOMBRE))
    except ConfiguracionNoValida as e:
        raise Parada(CONFIG_MALA, str(e))


def ejecutar(op, args, cfg, entrada, ruta_config=CONFIG_DEFECTO, firmada=None):
    """Hace la operación ya interpretada y validada. Devuelve lo que se escribe en stdout. `firmada`: la passkey que
    la firmó (0.9.2), si llegó dentro de `firmada`."""
    if op == OPERACION_CONFIGURAR:
        return configurar(cfg, ruta_config, entrada)
    if op == "firmada":
        raise Parada(RECHAZO, "una orden firmada se abre en main, no aquí")
    limites = _limites(ruta_config)
    maquina = es_maquina(limites)
    objetivo_valido(limites, op, args[0])
    exigir_nivel(limites, cfg, op, args[0])           # 0.9.1
    if necesita_firma(op, args, limites) and firmada is None:
        raise Parada(FIRMA, f"{op} necesita la firma de tu passkey en esta máquina (orden firmada desde la web)")
    if op in OPERACIONES_DE_ROOT:
        return ejecutar_root(cfg, limites, op, args, entrada)
    if op in OPERACIONES_DE_LECTURA_LIBRE:
        return lectura_libre(op, args, cfg, entrada, limites, ruta_config)
    permisos(cfg, op, args)
    # 0.5: el guest tiene que ser de este nodo y caber en los límites AHORA (no solo al configurar); el nodo decide
    # si es CT o VM.
    tipo = None if args[0] in ("nodo", OBJETIVO_LOCAL) else tipo_de_guest(limites, args[0])
    if args[0] == "nodo" and op in ("leer", "escribir"):
        # En cada operación sobre el nodo, el disco de ahora: no lo que había al configurar (N4).
        comprobar_fichero_nodo(args[1], _raices_nodo(ruta_config))
        if op == "escribir" and _modo_que_queda(args[1], args[2]) & 0o111:
            raise Parada(RECHAZO, "en el nodo no se escribe un fichero ejecutable")
    if op in ("kubernetes_estado", "kubernetes_reiniciar") or (op in ("leer", "escribir") and de_kubernetes(args[1])):
        return hacer_kubernetes(Kubectl(cfg, limites, ruta_config), op, args, entrada)
    if args[0] == OBJETIVO_LOCAL and op in ("leer", "escribir"):
        # 0.7.1: lo mismo en una máquina, con sus raíces y su lista negra.
        comprobar_fichero_nodo(args[1], limites["raices"], maquina=True)
    if op == "vivo":
        return hacer_vivo(cfg, args[0], entrada, tipo, limites, ruta_config)
    if op == "dar_acceso":
        if maquina:
            raise Parada(RECHAZO, "dar acceso directo es cosa de un nodo de Proxmox")
        return dar_acceso(cfg, limites, args[0], args[1], entrada, ruta_config)
    if op == "entrada":
        # 0.9.0: también en un nodo («entrada nodo»), con la misma regla: la línea nueva copia la de ahora y nunca hay
        # más de dos de la bóveda. Una máquina dice «local»; un nodo, «nodo». Al revés, no.
        if args[0] != (OBJETIVO_LOCAL if maquina else "nodo"):
            raise Parada(RECHAZO, "la clave de entrada es «entrada local» en una máquina y «entrada nodo» en un nodo")
        return claves_de_entrada(args[1], entrada, ruta_config, nodo=not maquina)
    if op in ("autorizar", "autorizadas") and args[1] not in limites.get("ssh_usuarios", []):
        # 0.7.3: los usuarios cuyas claves puede tocar la bóveda los pone la persona en la máquina, no la configuración.
        raise Parada(RECHAZO, "los límites de esta máquina no dejan gestionar las claves de ese usuario")
    if op == "autorizar" and not linea_autorizable(entrada):
        raise Parada(RECHAZO, "eso no es una clave pública «tipo blob» sin opciones")
    guion, gargs, tope, cont = ejecucion(op, args)
    if op.startswith("cerrojo_"):
        # La ruta del cerrojo es la de la configuración del nodo (por defecto, la del desplegador; en una máquina, la
        # de la bóveda).
        gargs = [cfg.get("cerrojo", CERROJO_MAQUINA if maquina else CERROJO), *gargs[1:]]
    if op in OPERACIONES_DE_ESCRITURA and not entrada:
        raise Parada(RECHAZO, "contenido vacío")
    if op in OPERACIONES_DE_CLAVE_BD and not CLAVE_BD.fullmatch(entrada or b""):
        raise Parada(RECHAZO, "la contraseña de la base tiene que ser de 12 a 128 caracteres de A-Z a-z 0-9 . _ ~ + -")
    if op in OPERACIONES_DE_ESCRITURA or op in ("postgres_fila", "postgres_rol", "mysql_usuario"):
        # La huella anunciada: un contenido cortado a medias no es el anunciado y no se escribe nada.
        if hashlib.sha256(entrada or b"").hexdigest() != args[-1]:
            raise Parada(RECHAZO, "el contenido no es el anunciado (cortado o alterado)")
    if op == "postgres_fila" and (not entrada or _no_utf8(entrada)):
        raise Parada(RECHAZO, "el valor tiene que ser texto UTF-8 no vacío")
    rc, salida = _correr(cfg, args[0], guion, gargs, entrada, tope, cont, tipo)
    return traducir(op, rc, salida, entrada)


def objetivo_valido(limites, op, objetivo) -> None:
    """0.7.1: qué objetivo vale según qué sea esta máquina. En un nodo de Proxmox, «local» no existe. En una máquina no
    hay CT ni VM, y «nodo» solo sirve para las operaciones del nodo (cerrojo, configurar, inventario, postfix)."""
    if es_maquina(limites):
        if objetivo not in ("nodo", OBJETIVO_LOCAL):
            raise Parada(RECHAZO, "esta máquina no es un nodo de Proxmox: no tiene CT ni VM")
        if objetivo == "nodo" and op not in OPERACIONES_DE_NODO:
            raise Parada(RECHAZO, "en una máquina, esa operación va a «local»")
    elif objetivo == OBJETIVO_LOCAL:
        raise Parada(RECHAZO, "«local» solo vale en una máquina sin Proxmox")


# ── 0.5: lectura para adoptar, inventario y huellas de copias ────────────────────────────────────────

def lectura_libre(op, args, cfg, entrada, limites, ruta_config=CONFIG_DEFECTO):
    """Los verbos que no dependen de la configuración firmada (no escriben nada), sí de los límites del nodo."""
    maquina = es_maquina(limites)
    if op == "inventario":
        return inventario_maquina(cfg, limites) if maquina else inventario(cfg, limites)
    if op == "huellas_copias":
        _anotar_huellas(cfg, args[0], len(_huellas_pedidas(entrada)))
    if op == "huellas_copias" and args[0] == "nodo":
        return huellas_en_nodo(_huellas_pedidas(entrada))
    if op == "claves_listar":
        tipo = None if args[0] in ("nodo", OBJETIVO_LOCAL) else tipo_de_guest(limites, args[0])
        rc, salida = _correr(cfg, args[0], GUION_CLAVES_LISTAR, [], None, TOPE_SALIDA_TEXTO * 4, tipo=tipo)
        if rc != 0:
            raise Parada(FALLO, "no se pudieron listar las claves")
        return claves_listadas(salida)
    tipo = OBJETIVO_LOCAL if maquina else tipo_de_guest(limites, args[0])
    if op == "buscar":
        rc, salida = _correr(cfg, args[0], GUION_BUSCAR, [str(BUSCAR_PROFUNDIDAD), str(BUSCAR_MAX), *limites["raices"]],
                             None, TOPE_SALIDA, tipo=tipo)
        if rc != 0:
            raise Parada(FALLO, "no se pudo buscar en el guest")
        encontrados = filtrar_busqueda(salida, limites["raices"], maquina=maquina)
        return encontrados + (buscar_en_kubernetes(Kubectl(cfg, limites, ruta_config)) if limites.get("kubernetes") else b"")
    if op == "servicios":
        rc, salida = _correr(cfg, args[0], GUION_SERVICIOS, [], None, TOPE_SALIDA_TEXTO * 4, tipo=tipo)
        if rc != 0:
            raise Parada(FALLO, "no se pudieron listar los servicios")
        return servicios_de(salida, limites["raices"], maquina=maquina)
    if op == "leer_adoptar":
        ruta = args[1]
        if maquina and de_kubernetes(ruta):
            if not RUTA_KUBERNETES.fullmatch(ruta) or not espacio_permitido(limites, ruta):
                raise Parada(RECHAZO, "los límites no dan ese espacio de nombres")
            return hacer_kubernetes(Kubectl(cfg, limites, ruta_config), "leer", args, None)
        if not any(ruta.startswith(r + "/") for r in limites["raices"]) or bloqueada(ruta, nodo=False) \
                or (maquina and bloqueada_maquina(ruta)):
            raise Parada(RECHAZO, "ruta fuera de las carpetas permitidas")
        if maquina:
            comprobar_fichero_nodo(ruta, limites["raices"], maquina=True)
        rc, salida = _correr(cfg, args[0], GUION_LEER_ADOPTAR, [ruta], None, TOPE_SALIDA, tipo=tipo)
        return traducir("leer", rc, salida)
    if op == "huellas_copias":
        pedidas = _huellas_pedidas(entrada)
        total = COSECHA_VM if tipo == "vm" else COSECHA_CT
        raices = [*limites["raices"], *(r for r in RAICES_BUSQUEDA_EXTRA if r not in limites["raices"])]
        rc, salida = _correr(cfg, args[0], GUION_COSECHA, [str(total), str(COSECHA_FICHERO), *raices], None,
                             total * 4 // 3 + (1 << 20), tipo=tipo)
        if rc != 0:
            raise Parada(FALLO, "no se pudo mirar el guest (¿falta base64?)")
        if limites.get("kubernetes"):
            salida += cosecha_kubernetes(Kubectl(cfg, limites, ruta_config))
            raices.append(KUBERNETES.rstrip("/"))
        return huellas_en_cosecha(salida, pedidas, raices, maquina=maquina)
    raise Parada(RECHAZO, "operación desconocida")


# 0.9.1: `claves_listar`. Por cada usuario de /etc/passwd con ~/.ssh: sus privadas (solo la pública de al lado, o la
# huella de ssh-keygen; NUNCA el contenido) y las líneas de su authorized_keys (sin enlaces, salvo el de root de Proxmox).
# Lo que sale se vuelve a validar campo a campo en `claves_listadas`.
GUION_CLAVES_LISTAR = r'''
set -u
awk -F: 'NF >= 6 {print $1 " " $6}' /etc/passwd 2>/dev/null | head -n 500 | while read -r u h; do
  d="$h/.ssh"
  [ -d "$d" ] && [ ! -L "$d" ] || continue
  for f in "$d"/*; do
    [ -f "$f" ] && [ ! -L "$f" ] || continue
    case "$f" in *.pub|*/authorized_keys|*/authorized_keys2|*/known_hosts*|*/config) continue;; esac
    head -c 64 "$f" 2>/dev/null | grep -q "PRIVATE KEY" || continue
    if [ -f "$f.pub" ] && [ ! -L "$f.pub" ]; then
      printf 'PRIV %s %s %s\n' "$u" "$f" "$(head -n 1 "$f.pub" | cut -d' ' -f1,2)"
    elif command -v ssh-keygen >/dev/null 2>&1; then
      printf 'PRIVH %s %s %s\n' "$u" "$f" "$(ssh-keygen -l -f "$f" 2>/dev/null | cut -d' ' -f2)"
    else
      printf 'PRIVH %s %s ?\n' "$u" "$f"
    fi
  done
  for a in "$d/authorized_keys" "$d/authorized_keys2"; do
    if [ -L "$a" ]; then [ "$(readlink "$a")" = /etc/pve/priv/authorized_keys ] || continue; fi
    [ -f "$a" ] || continue
    head -c 1048576 "$a" | awk -v u="$u" '
      /^[ \t]*(#|$)/ { next }
      {
        if (!match($0, /(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp256|ecdsa-sha2-nistp384|ecdsa-sha2-nistp521|sk-ssh-ed25519@openssh.com|sk-ecdsa-sha2-nistp256@openssh.com) [A-Za-z0-9+\/=]+/)) next
        opc = substr($0, 1, RSTART - 1); clave = substr($0, RSTART, RLENGTH); com = substr($0, RSTART + RLENGTH)
        sub(/^[ \t]+/, "", com); gsub(/[ \t]+/, "_", com); if (com == "") com = "-"
        desde = "-"
        if (match(opc, /from="[^"]*"/)) desde = substr(opc, RSTART + 6, RLENGTH - 7)
        cmd = (opc ~ /command=/) ? "si" : "no"
        print "AUT " u " " clave " " desde " " cmd " " com
      }'
  done
done
'''
TIPOS_LISTAR = ("ssh-ed25519", "ssh-rsa", "ecdsa-sha2-nistp256", "ecdsa-sha2-nistp384", "ecdsa-sha2-nistp521",
                "sk-ssh-ed25519@openssh.com", "sk-ecdsa-sha2-nistp256@openssh.com")
BLOB_LISTAR = re.compile(r"[A-Za-z0-9+/]{16,8192}={0,2}")
HUELLA_SHA256_TXT = re.compile(r"SHA256:[A-Za-z0-9+/]{43}")
DESDE_LISTAR = re.compile(r"[0-9A-Fa-f:.,/*!?-]{1,500}")
COMENTARIO_LISTAR = re.compile(r"[\x21-\x7e]{1,100}")
MAX_CLAVES_LISTAR = 2000


def claves_listadas(salida: bytes) -> bytes:
    """Lo que devuelve GUION_CLAVES_LISTAR, validado -> JSON {"privadas": [...], "autorizadas": [...]}. Una línea que no
    tiene la forma exacta se descarta: si una privada se colara en la salida, no tendría la forma de ninguna."""
    privadas, autorizadas = [], []
    for linea in salida.decode("utf-8", "replace").splitlines():
        p = linea.split(" ")
        if len(p) == 5 and p[0] == "PRIV" and USUARIO_SSH.fullmatch(p[1]) and ruta_ok(p[2]) and p[3] in TIPOS_LISTAR \
                and BLOB_LISTAR.fullmatch(p[4]):
            privadas.append({"usuario": p[1], "ruta": p[2], "tipo": p[3], "blob": p[4]})
        elif len(p) == 4 and p[0] == "PRIVH" and USUARIO_SSH.fullmatch(p[1]) and ruta_ok(p[2]):
            privadas.append({"usuario": p[1], "ruta": p[2], "huella": p[3] if HUELLA_SHA256_TXT.fullmatch(p[3]) else ""})
        elif len(p) == 7 and p[0] == "AUT" and USUARIO_SSH.fullmatch(p[1]) and p[2] in TIPOS_LISTAR \
                and BLOB_LISTAR.fullmatch(p[3]) and (p[4] == "-" or DESDE_LISTAR.fullmatch(p[4])) and p[5] in ("si", "no"):
            autorizadas.append({"usuario": p[1], "tipo": p[2], "blob": p[3], "desde": "" if p[4] == "-" else p[4],
                                "command": p[5] == "si",
                                "comentario": p[6] if p[6] != "-" and COMENTARIO_LISTAR.fullmatch(p[6]) else ""})
    return (json.dumps({"privadas": privadas[:MAX_CLAVES_LISTAR], "autorizadas": autorizadas[:MAX_CLAVES_LISTAR]},
                       sort_keys=True) + "\n").encode()


PROYECTO_COMPOSE = re.compile(r"[a-z0-9][a-z0-9_-]{0,62}")
MAX_SERVICIOS = 200             # proyectos de compose y unidades de systemd que devuelve `servicios`


def _ruta_visible(ruta: str, maquina: bool) -> bool:
    return ruta_ok(ruta) and not bloqueada(ruta, nodo=False) and not (maquina and bloqueada_maquina(ruta))


def servicios_de(salida: bytes, raices, maquina: bool = False) -> bytes:
    """Lo que devuelve GUION_SERVICIOS, validado campo a campo -> JSON {"compose": [{proyecto, dir, ficheros,
    contenedores, dentro}], "systemd": [unidad]}. `dentro` dice si el directorio del proyecto está en las raíces (si no,
    se ve pero no se puede importar). Una ruta de la lista negra no sale; una línea rara se descarta."""
    proyectos, unidades = {}, []
    for linea in salida.decode("utf-8", "replace").splitlines():
        campos = linea.split("\t")
        if campos[0] == "S" and len(campos) == 2 and UNIDAD.fullmatch(campos[1]) and campos[1].endswith(".service"):
            if campos[1] not in unidades and len(unidades) < MAX_SERVICIOS:
                unidades.append(campos[1])
            continue
        if campos[0] != "D" or len(campos) != 5:
            continue
        proyecto, directorio, ficheros, nombre = campos[1:]
        if not PROYECTO_COMPOSE.fullmatch(proyecto) or not CONTENEDOR.fullmatch(nombre) \
                or not _ruta_visible(directorio, maquina):
            continue
        lista = [f for f in ficheros.split(",") if f]
        if not lista or len(lista) > 8 or not all(_ruta_visible(f, maquina) for f in lista):
            continue
        p = proyectos.get(proyecto)
        if p is None:
            if len(proyectos) >= MAX_SERVICIOS:
                continue
            p = proyectos[proyecto] = {"proyecto": proyecto, "dir": directorio, "ficheros": lista, "contenedores": [],
                                       "dentro": any(_dentro(directorio, r) for r in raices)}
        if p["dir"] == directorio and nombre not in p["contenedores"] and len(p["contenedores"]) < 50:
            p["contenedores"].append(nombre)
    return (json.dumps({"compose": sorted(proyectos.values(), key=lambda p: p["proyecto"]),
                        "systemd": sorted(unidades)}, sort_keys=True) + "\n").encode()


def variables_pedidas(entrada) -> set:
    """Los nombres de variable que `vivo` mira (por stdin, uno por línea)."""
    nombres = (entrada or b"").decode("ascii", "replace").split()
    if not nombres or len(nombres) > MAX_VIVO_VARIABLES or not all(VARIABLE_VIVO.fullmatch(n) for n in nombres):
        raise Parada(RECHAZO, f"vivo espera de 1 a {MAX_VIVO_VARIABLES} nombres de variable por stdin")
    return set(nombres)


def vivo_de(salida: bytes, pedidas: set, directorios=None, contenedores=None, unidades=(), ficheros=()) -> bytes:
    """Lo que devuelve GUION_VIVO -> JSON {"contenedores": [{nombre, entorno: {VAR: base64}}], "unidades": {u: epoch},
    "ficheros": {ruta: epoch}}. Solo los contenedores de las carpetas de compose o de la lista de contenedores de la
    configuración (con `directorios=None`, todos: un destino libre, donde la bóveda ya tiene una shell), solo las
    variables pedidas y solo las unidades y ficheros que se preguntaron. Una línea rara se descarta."""
    import base64
    conts, us, fs = [], {}, {}
    unidades, ficheros = set(unidades), set(ficheros)
    for linea in salida.decode("utf-8", "surrogateescape").splitlines():
        tipo, _, resto = linea.partition("\t")
        if tipo == "C":
            try:
                d = json.loads(resto)
            except ValueError:
                continue
            if not isinstance(d, dict) or not isinstance(d.get("n"), str):
                continue
            nombre, carpeta = d["n"].lstrip("/"), d.get("d") if isinstance(d.get("d"), str) else ""
            if not CONTENEDOR.fullmatch(nombre) or len(conts) >= MAX_VIVO_CONTENEDORES:
                continue
            if directorios is not None and carpeta not in directorios and nombre not in (contenedores or ()):
                continue
            entorno = {}
            for e in d.get("e") or []:
                if isinstance(e, str):
                    k, _, v = e.partition("=")
                    if k in pedidas:
                        entorno[k] = base64.b64encode(v.encode("utf-8", "surrogateescape")).decode()
            conts.append({"nombre": nombre, "entorno": entorno})
        elif tipo in ("U", "F"):
            nombre, _, epoch = resto.partition("\t")
            if nombre in (unidades if tipo == "U" else ficheros):
                (us if tipo == "U" else fs)[nombre] = int(epoch) if re.fullmatch(r"[0-9]{1,12}", epoch) else None
    return (json.dumps({"contenedores": conts, "unidades": us, "ficheros": fs}, sort_keys=True) + "\n").encode()


def hacer_vivo(cfg, objetivo, entrada, tipo, limites=None, ruta_config=CONFIG_DEFECTO) -> bytes:
    """`vivo` con lo que dice la configuración firmada de ese CT o máquina."""
    ct = _ct(cfg, objetivo)
    pedidas = variables_pedidas(entrada)
    kube = ct.get("kubernetes") or {}
    unidades = [u for u in ct.get("unidades", []) if isinstance(u, str) and u not in kube.values()][:MAX_SERVICIOS]
    ficheros = [f for f in (ct.get("ficheros") or {}) if isinstance(f, str) and f not in kube][:MAX_SERVICIOS]
    rc, salida = _correr(cfg, objetivo, GUION_VIVO, [str(len(unidades)), *unidades, *ficheros], None, TOPE_SALIDA,
                         None, tipo)
    if rc != 0:
        raise Parada(FALLO, "no se pudo mirar el proceso vivo")
    if kube:
        salida += vivo_kubernetes(Kubectl(cfg, limites, ruta_config), kube)
    return vivo_de(salida, pedidas, set(ct.get("directorios_compose", [])), set(ct.get("contenedores") or {}),
                   [*unidades, *kube.values()], [*ficheros, *kube])


def _anotar_huellas(cfg, objetivo, n: int) -> None:
    """M1: cuántas huellas se preguntaron (el abuso del oráculo se ve en el registro del nodo)."""
    try:
        _registrar(cfg.get("registro"), "huellas_copias", objetivo, [f"n={n}"], "pedidas")
    except OSError:
        pass


def filtrar_busqueda(salida: bytes, raices, maquina: bool = False) -> bytes:
    """Solo las líneas «TAMAÑO FECHA RUTA» bien formadas, dentro de las raíces y fuera de la lista negra (la de una
    máquina, si lo es)."""
    lineas = []
    for linea in salida.decode("utf-8", "replace").splitlines():
        partes = linea.split(" ", 2)
        if len(partes) != 3 or not re.fullmatch(r"[0-9]{1,12}", partes[0]) \
                or not re.fullmatch(r"[0-9]{1,12}", partes[1]):
            continue
        ruta = partes[2]
        if ruta_ok(ruta) and any(ruta.startswith(r + "/") for r in raices) and not bloqueada(ruta, nodo=False) \
                and not (maquina and bloqueada_maquina(ruta)):
            lineas.append(linea)
    return ("\n".join(lineas[:BUSCAR_MAX]) + ("\n" if lineas else "")).encode()


def _huellas_pedidas(entrada) -> set:
    lineas = (entrada or b"").decode("ascii", "replace").split()
    if not lineas or len(lineas) > TOPE_HUELLAS or not all(HUELLA_HEX.fullmatch(h) for h in lineas):
        raise Parada(RECHAZO, f"huellas_copias espera de 1 a {TOPE_HUELLAS} huellas sha256 por stdin")
    return set(lineas)


def trozos(texto: str) -> set:
    """Los valores que puede tener un fichero de configuración: la línea entera, lo que va tras el primer `=` o
    `:`, y cada palabra; sin espacios, comillas ni comas en los bordes. Los de menos de 6 caracteres no cuentan."""
    salida = set()
    for linea in texto.splitlines():
        linea = linea.strip()
        if not linea or linea.startswith("#"):
            continue
        candidatos = {linea, *linea.split()}
        for sep in ("=", ":"):
            if sep in linea:
                candidatos.add(linea.split(sep, 1)[1])
        for c in candidatos:
            c = c.strip().strip(",;").strip().strip("\"'").strip()
            if len(c) >= 6:
                salida.add(c)
    return salida


def _casan(texto: str, pedidas: set) -> list:
    if len(texto) > COSECHA_FICHERO:
        texto = texto[:COSECHA_FICHERO]                      # M2: lo que el guest diga, nunca más del tope
    candidatos = list(trozos(texto))[:TOPE_TROZOS]
    return sorted({h for h in (hashlib.sha256(t.encode("utf-8", "surrogateescape")).hexdigest()
                               for t in candidatos) if h in pedidas})


def huellas_en_cosecha(salida: bytes, pedidas: set, raices=None, maquina: bool = False) -> bytes:
    """La cosecha del guest («#F:ruta» o «#D:contenedor» y su base64) -> «HUELLA DÓNDE» de lo que casa, y una última
    línea «COMPLETO» o «INCOMPLETO». Nada de lo leído sale de aquí. Lo que dice el guest se trata como hostil (revisión
    de seguridad de la 0.5, H2, M2, L4): un contenedor es un id hexadecimal, una ruta tiene que estar dentro de las
    raíces, un fichero no pasa del tope y el resultado está acotado."""
    import base64
    lineas = salida.decode("utf-8", "replace").splitlines()
    resultado, completo, i = set(), True, 0
    tope_b64 = COSECHA_FICHERO * 4 // 3 + 8
    while i < len(lineas):
        l = lineas[i]
        if l == "#MAS":
            completo = False
            i += 1
            continue
        if (l.startswith("#F:") or l.startswith("#D:")) and i + 1 < len(lineas):
            nombre, b64 = l[3:], lineas[i + 1]
            i += 2
            if l.startswith("#D:"):
                if not re.fullmatch(r"[0-9a-f]{6,64}", nombre):
                    completo = False
                    continue
                donde = "docker:" + nombre
            else:
                if not ruta_ok(nombre) or (raices is not None and not any(nombre.startswith(r + "/") for r in raices)):
                    completo = False
                    continue
                if maquina and (bloqueada(nombre, nodo=False) or bloqueada_maquina(nombre)):
                    continue                     # 0.7.2: lo vetado en una máquina no se mira (ni dice dónde)
                donde = nombre
            if len(b64) > tope_b64:
                completo = False
                continue
            try:
                texto = base64.b64decode(b64, validate=True).decode("utf-8", "surrogateescape")
            except ValueError:
                completo = False
                continue
            for h in _casan(texto, pedidas):
                resultado.add(f"{h} {donde}")
                if len(resultado) >= TOPE_RESULTADOS:
                    return ("\n".join(sorted(resultado)) + "\nINCOMPLETO\n").encode()
            continue
        i += 1
    return ("\n".join([*sorted(resultado), "COMPLETO" if completo else "INCOMPLETO"]) + "\n").encode()


def huellas_en_nodo(pedidas: set) -> bytes:
    """Los ficheros fijos del propio nodo (FICHEROS_COPIAS_NODO), leídos aquí sin seguir enlaces."""
    resultado = []
    for ruta in FICHEROS_COPIAS_NODO:
        try:
            fd = os.open(ruta, os.O_RDONLY | os.O_NOFOLLOW)
        except OSError:
            continue
        with os.fdopen(fd, "rb") as f:
            datos = f.read(COSECHA_FICHERO + 1)
        if len(datos) > COSECHA_FICHERO:
            continue
        resultado += [f"{h} {ruta}" for h in _casan(datos.decode("utf-8", "surrogateescape"), pedidas)]
    resultado.append("COMPLETO")
    return ("\n".join(resultado) + "\n").encode()


def inventario(cfg, limites) -> bytes:
    """Los CT y VM de este nodo: id, tipo, nombre, estado, agente (VM), y si la bóveda puede llegar. Sin contenidos.
    -> JSON {"guests": [...], "fallos": [...]}.

    `fallos` (0.9.10, auditoría 2026-12): lo que no se ha podido preguntar. Sin él, un `pct list` que fallaba o un
    /etc/pve que no se podía leer daban un inventario con todo «desconocido», o vacío, igual que el de un nodo sin
    máquinas; y la búsqueda de copias salía en verde sin haber mirado ninguna."""
    env = {"PATH": cfg.get("ruta_binarios", RUTA_BINARIOS_DEFECTO), "LANG": "C", "LC_ALL": "C"}
    pve = limites.get("pve", PVE_DEFECTO)
    # Una máquina sin Proxmox (un host que solo tiene ficheros propios) no tiene CT ni VM: ahí el vacío es la verdad.
    proxmox = os.path.isdir(pve) or any(shutil.which(b, path=env["PATH"]) for b in ("pct", "qm"))
    estados, fallos = {}, []
    for orden, col in ((["pct", "list"], 1), (["qm", "list"], 2)):
        try:
            rc, salida, _e, excedida = correr_con_tope(orden, None, TOPE_SALIDA_TEXTO, tiempo=30, env=env)
        except OSError:
            rc, salida, excedida = 127, b"", False
        if rc != 0 or excedida:
            fallos.append(f"{' '.join(orden)}: " + ("no acabó" if rc < 0 else f"código {rc}"))
        for linea in salida.decode("utf-8", "replace").splitlines()[1:]:
            partes = linea.split()
            if len(partes) > col and partes[0].isdigit():
                estados[partes[0]] = partes[col]
    guests = []
    for tipo, sub, clave in (("ct", "lxc", "hostname"), ("vm", "qemu-server", "name")):
        try:
            nombres = sorted(os.listdir(os.path.join(pve, sub)), key=lambda n: (len(n), n))
        except OSError:
            fallos.append(f"no se pudo leer {pve}/{sub}")
            continue
        for n in nombres:
            gid = n[:-5] if n.endswith(".conf") else ""
            if not re.fullmatch(r"[0-9]{1,9}", gid):
                continue
            conf = {}
            try:
                with open(os.path.join(pve, sub, n), encoding="utf-8", errors="replace") as f:
                    for linea in f.read(TOPE_CONFIG).splitlines():
                        if linea.startswith("["):
                            break                               # lo que sigue son instantáneas
                        k, _, v = linea.partition(":")
                        conf.setdefault(k.strip(), v.strip())
            except OSError:
                pass
            nombre = conf.get(clave, "")
            g = {"id": gid, "tipo": tipo, "nombre": nombre if NODO.fullmatch(nombre or "-") or
                 re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,62}", nombre or "") else "",
                 "estado": estados.get(gid, "desconocido") if re.fullmatch(r"[a-z]{1,20}", estados.get(gid, "x"))
                 else "desconocido",
                 "permitido": guest_en_limites(limites, gid), "nivel": nivel_de(limites, gid, cfg)}
            if tipo == "vm":
                agente = conf.get("agent", "")
                activado = agente.startswith("1") or "enabled=1" in agente
                g["agente"] = "no"
                if activado:
                    g["agente"] = "activado"
                    if g["estado"] == "running" and g["permitido"]:
                        try:
                            rc, _s, _e, _x = correr_con_tope(["qm", "agent", gid, "ping"], None, 4096, tiempo=10,
                                                             env=env)
                            if rc == 0:
                                g["agente"] = "responde"
                        except OSError:
                            pass
            guests.append(g)
    return (json.dumps({"nodo": limites["nodo"], "receptor": VERSION_RECEPTOR, "guests": guests,
                        "fallos": fallos if proxmox else [], "passkeys": passkeys_publicas(limites),
                        "nivel": nivel_de(limites, "nodo", cfg)}, sort_keys=True) + "\n").encode()


MAX_CONTENEDORES_INVENTARIO = 500


def inventario_maquina(cfg, limites) -> bytes:
    """0.7.1: el inventario de una máquina: su nombre, la versión del receptor y sus contenedores Docker (nombre y
    estado), si los hay. Sin contenidos. -> JSON {"nodo", "modo", "receptor", "docker", "contenedores"}."""
    env = {"PATH": cfg.get("ruta_binarios", RUTA_BINARIOS_DEFECTO), "LANG": "C", "LC_ALL": "C"}
    contenedores, docker = [], False
    if shutil.which("docker", path=env["PATH"]):
        try:
            rc, salida, _e, excedida = correr_con_tope(["docker", "ps", "-a", "--format", "{{.Names}} {{.State}}"],
                                                       None, TOPE_SALIDA_TEXTO, tiempo=30, env=env)
        except OSError:
            rc, excedida = 1, False
        if rc == 0 and not excedida:
            docker = True
            for linea in salida.decode("utf-8", "replace").splitlines():
                nombre, _, estado = linea.strip().partition(" ")
                if CONTENEDOR.fullmatch(nombre) and re.fullmatch(r"[a-z]{1,20}", estado):
                    contenedores.append({"nombre": nombre, "estado": estado})
    return (json.dumps({"nodo": limites["nodo"], "modo": MODO_MAQUINA, "receptor": VERSION_RECEPTOR, "docker": docker,
                        "passkeys": passkeys_publicas(limites), "nivel": nivel_de(limites, OBJETIVO_LOCAL, cfg),
                        **({"kubernetes": limites["kubernetes"]["espacios"]} if limites.get("kubernetes") else {}),
                        "contenedores": contenedores[:MAX_CONTENEDORES_INVENTARIO]}, sort_keys=True) + "\n").encode()


# ── 0.15.0: Kubernetes (docs/KUBERNETES.md) ──────────────────────────────────────────────────────────
#
# Un Secret es, para la bóveda, el .env de un servicio: `leer` da sus claves como líneas VARIABLE=valor y `escribir` recibe
# el texto entero. Aquí se traduce y se llama a `kubectl` en esta máquina, con el kubeconfig que fijaron los límites.
#   - El valor va siempre por stdin; en la orden de kubectl solo hay nombres.
#   - Se cambia lo que cambia, con el `resourceVersion` de lo leído: si alguien tocó el Secret entre medias, la API lo rechaza.
#   - Una clave que no cabe en un .env (un binario, un nombre raro) ni se manda ni se toca: se dice que está.
#   - Lo que crea otro (`ownerReferences`: External Secrets, Sealed Secrets…) y lo inmutable no se escribe.
#   - De kubectl nunca se repite el error: podría llevar un valor. Se dice de qué clase es.

ESPACIOS_VETADOS = ("kube-*",)
KUBECONFIGS = ("/etc/rancher/k3s/k3s.yaml", "/etc/rancher/rke2/rke2.yaml", "/etc/kubernetes/admin.conf")   # si no se dice otro
CLAVE_COMO_ENV = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:[.-][A-Za-z0-9_]+)*")
CLAVE_DE_SECRET = re.compile(r"[A-Za-z0-9._-]{1,253}")
TIPOS_AJENOS = ("kubernetes.io/service-account-token", "helm.sh/release.v1", "bootstrap.kubernetes.io/token")
CARGAS = ("deployment", "statefulset", "daemonset")          # lo que se sabe reiniciar
MARCA_FUERA = "# boveda: esta clave no cabe en un .env y no se toca: "
TOPE_KUBECTL = 16 << 20
MAX_SECRETS = 500
COPIAS_KUBERNETES = "copias-kubernetes"      # junto a la configuración: 0700, un fichero 0600 por copia, las dos últimas
RAZON = re.compile(r"[A-Za-z]{1,60}")
QUIEN_GESTIONA = re.compile(r"[A-Za-z0-9._/:-]{1,200}")


def de_kubernetes(ruta) -> bool:
    return isinstance(ruta, str) and ruta.startswith(KUBERNETES)


def espacio_vetado(espacio: str) -> bool:
    return any(fnmatch.fnmatchcase(espacio, p) for p in ESPACIOS_VETADOS)


def validar_limites_kubernetes(k) -> None:
    """{"espacios": «todos» o una lista, "kubeconfig": ruta}. Los del sistema (kube-*) no se pueden dar, ni con «todos»."""
    if not isinstance(k, dict) or set(k) != {"espacios", "kubeconfig"} or not ruta_ok(k["kubeconfig"]):
        raise ConfiguracionNoValida("los límites: kubernetes lleva espacios y kubeconfig")
    e = k["espacios"]
    if e != "todos" and (not isinstance(e, list) or not e or len(set(map(str, e))) != len(e) or not all(
            isinstance(x, str) and ESPACIO_KUBERNETES.fullmatch(x) and not espacio_vetado(x) for x in e)):
        raise ConfiguracionNoValida("los límites: los espacios de nombres son «todos» o una lista, sin los del sistema (kube-*)")


def espacio_permitido(limites, ruta: str) -> bool:
    k, m = limites.get("kubernetes"), RUTA_KUBERNETES.match(ruta)
    return bool(k and m) and not espacio_vetado(m.group(1)) and (k["espacios"] == "todos" or m.group(1) in k["espacios"])


class Kubectl:
    """`kubectl` de esta máquina, con el kubeconfig de los límites. Solo salen datos ya leídos (JSON) o una Parada."""

    def __init__(self, cfg, limites, ruta_config=CONFIG_DEFECTO):
        self.limites = limites
        self.base = os.path.dirname(os.path.abspath(ruta_config))
        self.env = {"PATH": cfg.get("ruta_binarios", RUTA_BINARIOS_DEFECTO), "LANG": "C", "LC_ALL": "C",
                    "HOME": self.base, "KUBECACHEDIR": os.path.join(self.base, "cache-kubectl")}

    def correr(self, *args, entrada=None, tiempo=60) -> bytes:
        if not self.limites.get("kubernetes"):
            raise Parada(RECHAZO, "esta máquina no se dio de alta con Kubernetes")
        programa = [p for p in ("kubectl", "k3s") if shutil.which(p, path=self.env["PATH"])][:1]
        if not programa:
            raise Parada(FALLO, "no encuentro kubectl en esta máquina")
        argv = [shutil.which(programa[0], path=self.env["PATH"]), *(["kubectl"] if programa == ["k3s"] else []),
                "--kubeconfig", self.limites["kubernetes"]["kubeconfig"], "--request-timeout=30s", *args]
        try:
            rc, salida, error, excedida = correr_con_tope(argv, entrada, TOPE_KUBECTL, tiempo=tiempo, env=self.env)
        except OSError:
            raise Parada(FALLO, "no se pudo lanzar kubectl")
        if excedida:
            raise Parada(DEMASIADA, "el clúster devuelve demasiado: da menos espacios de nombres")
        if rc != 0:
            raise self._parada(error.decode("utf-8", "replace"))
        return salida

    @staticmethod
    def _parada(error: str) -> Parada:
        for marca, codigo, motivo in (
                ("(Conflict)", CAMBIO, "el Secret cambió desde la lectura"),
                ("(AlreadyExists)", CAMBIO, "el Secret ya existe"),
                ("(Forbidden)", FALLO, "el clúster no da permiso para eso a este kubeconfig"),
                ("(Unauthorized)", FALLO, "el clúster no acepta este kubeconfig"),
                ("(NotFound)", FALLO, "no existe en el clúster (¿el espacio de nombres?)"),
                ("(Invalid)", FALLO, "el clúster no admite ese cambio")):
            if marca in error:
                return Parada(codigo, motivo)
        return Parada(FALLO, "kubectl falló (¿clúster parado, o kubeconfig que no es?)")

    def json(self, *args) -> dict:
        crudo = self.correr(*args, "-o", "json")
        if not crudo.strip():
            return {}                        # --ignore-not-found
        try:
            d = json.loads(crudo.decode("utf-8"))
        except ValueError:
            d = None
        if not isinstance(d, dict):
            raise Parada(FALLO, "kubectl no devolvió un JSON")
        return d


def _donde(ruta: str) -> tuple:
    m = RUTA_KUBERNETES.fullmatch(ruta)
    return m.group(1), m.group(2)


def _como_env(v: bytes):
    """El valor de una clave, como va detrás de «CLAVE=» en un .env, o None si no cabe. Entre comillas dobles y escapado solo
    si hace falta (saltos, comillas en las puntas, espacios en las puntas): así, lo que se lee es exactamente lo que hay."""
    try:
        s = v.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if any(ord(c) < 32 and c not in "\n\t" or c in "\x7f\x85\u2028\u2029" for c in s):
        return None
    if "\n" in s or s[:1] in ('"', "'") or s[-1:] in ('"', "'") or s != s.strip():
        return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'
    return s


def _de_env(s: str) -> bytes:
    """Lo contrario de `_como_env`. Admite también las comillas simples de un .env escrito a mano (literal)."""
    if len(s) >= 2 and s[0] == s[-1] == "'":
        s = s[1:-1]
    elif len(s) >= 2 and s[0] == s[-1] == '"':
        s = re.sub(r'\\(["\\n])', lambda m: "\n" if m.group(1) == "n" else m.group(1), s[1:-1])
    return s.encode("utf-8")


def datos_de_secret(o: dict) -> dict:
    """{clave: bytes} de un Secret."""
    try:
        return {k: base64.b64decode(v or "", validate=True) for k, v in (o.get("data") or {}).items()
                if CLAVE_DE_SECRET.fullmatch(k)}
    except (TypeError, ValueError, AttributeError):
        raise Parada(FALLO, "el Secret no tiene la forma esperada")


def env_de_datos(datos: dict) -> tuple:
    """-> (texto del .env, ordenado; claves que no caben). Las que no caben salen como un comentario, sin su valor."""
    lineas, fuera = [], []
    for k in sorted(datos):
        v = _como_env(datos[k]) if CLAVE_COMO_ENV.fullmatch(k) and len(k) <= 128 else None
        if v is None:
            fuera.append(k)
        else:
            lineas.append(f"{k}={v}")
    lineas += [MARCA_FUERA + k for k in fuera]
    return ("\n".join(lineas or ["# boveda: este Secret no tiene claves"]) + "\n", fuera)


def datos_de_env(texto: str) -> dict:
    """{clave: bytes} de un .env. Parada si algo no se entiende: una línea mal leída sería un valor mal escrito."""
    datos = {}
    for n, linea in enumerate(texto.split("\n"), 1):
        linea = linea.rstrip("\r")
        if not linea.strip() or linea.lstrip().startswith("#"):
            continue
        k, igual, v = linea.partition("=")
        if not igual or not CLAVE_COMO_ENV.fullmatch(k) or len(k) > 128:
            raise Parada(RECHAZO, f"la línea {n} no tiene la forma CLAVE=valor que admite un Secret")
        if k in datos:
            raise Parada(RECHAZO, f"la línea {n} repite una clave")
        datos[k] = _de_env(v)
    return datos


def lo_impide(o: dict) -> str:
    """Por qué la bóveda no escribe en ese Secret, o ""."""
    meta = o.get("metadata") or {}
    if o.get("type") in TIPOS_AJENOS:
        return "es un Secret del propio clúster"
    if o.get("immutable") is True:
        return "es inmutable: hay que borrarlo y crearlo otra vez"
    for d in meta.get("ownerReferences") or []:
        quien = f"{d.get('kind')}/{d.get('name')}" if isinstance(d, dict) else ""
        return f"lo crea {quien if QUIEN_GESTIONA.fullmatch(quien) else 'otro recurso'}, que repondría su valor: cámbialo ahí"
    return ""


def quien_lo_repone(o: dict) -> str:
    """Otra herramienta que puede volver a poner el valor de antes la próxima vez que despliegue, o ""."""
    meta = o.get("metadata") or {}
    e, a = meta.get("labels") or {}, meta.get("annotations") or {}
    for nombre, valor in (("Helm", a.get("meta.helm.sh/release-name")),
                          ("Argo CD", a.get("argocd.argoproj.io/tracking-id") or e.get("argocd.argoproj.io/instance")),
                          ("Flux", e.get("kustomize.toolkit.fluxcd.io/name") or e.get("helm.toolkit.fluxcd.io/name"))):
        if valor:
            return f"{nombre} ({valor})" if QUIEN_GESTIONA.fullmatch(str(valor)) else nombre
    return "kubectl apply" if "kubectl.kubernetes.io/last-applied-configuration" in a else ""


def _epoch(texto):
    try:
        return calendar.timegm(time.strptime(texto, "%Y-%m-%dT%H:%M:%SZ"))
    except (TypeError, ValueError):
        return None


def cambiado_en(o: dict):
    """Cuándo cambió por última vez lo que guarda el Secret (epoch), según lo que apunta la API."""
    meta = o.get("metadata") or {}
    veces = [_epoch(meta.get("creationTimestamp"))]
    veces += [_epoch(m.get("time")) for m in meta.get("managedFields") or []
              if isinstance(m, dict) and "f:data" in (m.get("fieldsV1") or {})]
    return max((v for v in veces if v is not None), default=None)


def usa_secret(spec: dict, nombre: str) -> bool:
    """¿Esos pods leen el Secret (una variable, todas con envFrom, o montado como fichero)?"""
    for c in [*(spec.get("containers") or []), *(spec.get("initContainers") or [])]:
        for e in c.get("env") or []:
            if (((e.get("valueFrom") or {}).get("secretKeyRef")) or {}).get("name") == nombre:
                return True
        if any((e.get("secretRef") or {}).get("name") == nombre for e in c.get("envFrom") or []):
            return True
    for v in spec.get("volumes") or []:
        fuentes = [v.get("secret") or {}, *((x.get("secret") or {}) for x in (v.get("projected") or {}).get("sources") or [])]
        if any(f.get("secretName") == nombre or f.get("name") == nombre for f in fuentes):
            return True
    return False


def claves_que_exige(spec: dict, nombre: str) -> set:
    """Las claves sin las que esos pods no arrancan (`secretKeyRef` que no es opcional)."""
    refs = [((e.get("valueFrom") or {}).get("secretKeyRef")) or {} for c in
            [*(spec.get("containers") or []), *(spec.get("initContainers") or [])] for e in c.get("env") or []]
    return {r["key"] for r in refs if r.get("name") == nombre and r.get("key") and not r.get("optional")}


def _al_dia(tipo: str, o: dict) -> tuple:
    """-> (pods listos con la última versión, los que quiere, ¿ha terminado?)."""
    s, st, m = o.get("spec") or {}, o.get("status") or {}, o.get("metadata") or {}
    visto = (st.get("observedGeneration") or 0) >= (m.get("generation") or 0)
    if tipo == "daemonset":
        quiere, nuevos, listos = (st.get(k) or 0 for k in ("desiredNumberScheduled", "updatedNumberScheduled", "numberAvailable"))
        return listos, quiere, visto and nuevos >= quiere and listos >= quiere
    quiere = 1 if s.get("replicas") is None else s["replicas"]
    if tipo == "statefulset":
        listos = st.get("readyReplicas") or 0
        return listos, quiere, visto and listos >= quiere and (
            quiere == 0 or st.get("currentRevision") == st.get("updateRevision"))
    nuevos, todos, listos = (st.get(k) or 0 for k in ("updatedReplicas", "replicas", "availableReplicas"))
    return listos, quiere, visto and nuevos >= quiere and todos <= nuevos and listos >= quiere


def _carga_del_pod(p: dict) -> str:
    """«deployment/api» del que es un pod; «pod/x» si va suelto; "" si es de un trabajo (arranca otro la próxima vez)."""
    m = p.get("metadata") or {}
    d = next((x for x in m.get("ownerReferences") or [] if x.get("controller")), None)
    if d is None:
        return f"pod/{m.get('name')}"
    tipo, nombre = str(d.get("kind")).lower(), str(d.get("name"))
    marca = (m.get("labels") or {}).get("pod-template-hash")
    if tipo == "replicaset" and marca and nombre.endswith("-" + marca):
        return f"deployment/{nombre[:-len(marca) - 1]}"
    return "" if tipo == "job" else f"{tipo}/{nombre}"


def cargas_de(k: Kubectl, espacio: str, nombre: str) -> list:
    """Lo que usa el Secret en su espacio: [{carga, reinicia, listos, quiere, lista, motivo, desde, exige}]. `desde` es cuándo
    arrancó el contenedor más antiguo de sus pods (el entorno se lee al arrancar)."""
    r = k.json("-n", espacio, "get", "deployments.apps,statefulsets.apps,daemonsets.apps,pods")
    cargas, pods = {}, {}
    for o in r.get("items") or []:
        tipo, spec, meta = str(o.get("kind")).lower(), o.get("spec") or {}, o.get("metadata") or {}
        if tipo == "pod":
            if usa_secret(spec, nombre) and (o.get("status") or {}).get("phase") not in ("Succeeded", "Failed") \
                    and not meta.get("deletionTimestamp"):
                pods.setdefault(_carga_del_pod(o), []).append(o)
        elif tipo in CARGAS:
            plantilla = (spec.get("template") or {}).get("spec") or {}
            if usa_secret(plantilla, nombre):
                listos, quiere, lista = _al_dia(tipo, o)
                cargas[f"{tipo}/{meta.get('name')}"] = {
                    "reinicia": not spec.get("paused"), "listos": listos, "quiere": quiere, "lista": lista,
                    "exige": sorted(claves_que_exige(plantilla, nombre))}
    for c, ps in pods.items():
        if c and c not in cargas:
            cargas[c] = {"reinicia": False, "listos": len(ps), "quiere": len(ps), "lista": True, "exige": []}
    salida = []
    for c in sorted(cargas):
        desde, motivos = [], set()
        for p in pods.get(c, []):
            st = p.get("status") or {}
            for x in [*(st.get("containerStatuses") or []), *(st.get("initContainerStatuses") or [])]:
                if x.get("ready"):
                    continue
                # Entre dos caídas no está «esperando»: ha acabado, o acaba de arrancar otra vez. El motivo es el de la última.
                ahora_ = x.get("state") or {}
                espera = (ahora_.get("waiting") or {}).get("reason") or (ahora_.get("terminated") or {}).get("reason") \
                    or ((x.get("lastState") or {}).get("terminated") or {}).get("reason") or ""
                if RAZON.fullmatch(espera) and espera not in ("ContainerCreating", "PodInitializing", "Completed"):
                    motivos.add(espera)
            for x in st.get("containerStatuses") or []:
                e = _epoch(((x.get("state") or {}).get("running") or {}).get("startedAt"))
                if e is not None:
                    desde.append(e)
            motivos |= {x["reason"] for x in st.get("conditions") or []
                        if x.get("type") == "PodScheduled" and x.get("status") == "False" and RAZON.fullmatch(x.get("reason") or "")}
        salida.append({"carga": c, **cargas[c], "motivo": ", ".join(sorted(motivos)), "desde": min(desde, default=None)})
    return salida


def kubernetes_estado(k: Kubectl, ruta: str) -> dict:
    """Nombres y estado, nunca un valor."""
    espacio, nombre = _donde(ruta)
    o = k.json("-n", espacio, "get", "secret", nombre, "--ignore-not-found", "--show-managed-fields")
    datos = datos_de_secret(o)
    _, fuera = env_de_datos(datos)
    return {"existe": bool(o), "impide": lo_impide(o), "repone": quien_lo_repone(o), "cambiado": cambiado_en(o),
            "claves": sorted(set(datos) - set(fuera)), "fuera": fuera, "usan": cargas_de(k, espacio, nombre)}


def kubernetes_escribir(k: Kubectl, ruta: str, previo: str, sello: str, contenido: bytes) -> None:
    espacio, nombre = _donde(ruta)
    try:
        nuevos = datos_de_env(contenido.decode("utf-8"))
    except UnicodeDecodeError:
        raise Parada(RECHAZO, "el contenido tiene que ser texto UTF-8")
    o = k.json("-n", espacio, "get", "secret", nombre, "--ignore-not-found", "--show-managed-fields")
    texto, fuera = env_de_datos(datos_de_secret(o))
    if (previo == "nuevo") is bool(o) or (o and hashlib.sha256(texto.encode()).hexdigest() != previo):
        raise Parada(CAMBIO, "el Secret cambió desde la lectura")
    motivo = lo_impide(o)
    if motivo:
        raise Parada(RECHAZO, f"en ese Secret no se escribe: {motivo}")
    if set(fuera) & set(nuevos):
        raise Parada(RECHAZO, "una de esas claves ya está en el Secret con un valor que no cabe en un .env")
    antes = {c: v for c, v in datos_de_secret(o).items() if c not in fuera}
    faltan = sorted({c for x in cargas_de(k, espacio, nombre) for c in x["exige"]} & (set(antes) - set(nuevos))) if o else []
    if faltan:
        raise Parada(RECHAZO, f"hay pods que no arrancan sin {', '.join(faltan)}: quítalo antes de su despliegue")
    cambios = {c: base64.b64encode(v).decode() for c, v in nuevos.items() if antes.get(c) != v}
    cambios.update({c: None for c in antes if c not in nuevos})
    if not o:
        pieza = {"apiVersion": "v1", "kind": "Secret", "type": "Opaque", "data": cambios,
                 "metadata": {"name": nombre, "namespace": espacio, "labels": {"app.kubernetes.io/managed-by": "boveda"}}}
        k.correr("-n", espacio, "create", "-o", "name", "-f", "-", entrada=json.dumps(pieza).encode())
    elif cambios:
        _guardar_copia(k.base, espacio, nombre, sello, texto)
        parche = {"metadata": {"resourceVersion": o["metadata"]["resourceVersion"]}, "data": cambios}
        k.correr("-n", espacio, "patch", "secret", nombre, "--type=merge", "-o", "name", "--patch-file", "/dev/stdin",
                 entrada=json.dumps(parche).encode())
    quedo = datos_de_secret(k.json("-n", espacio, "get", "secret", nombre, "--ignore-not-found", "--show-managed-fields"))
    if {c: v for c, v in quedo.items() if c not in fuera} != nuevos:
        raise Parada(COMPROBACION, "el Secret no ha quedado como se pidió")


def _carpeta_de_copias(base: str, espacio: str) -> str:
    return os.path.join(base, COPIAS_KUBERNETES, espacio)


def _guardar_copia(base: str, espacio: str, nombre: str, sello: str, texto: str) -> None:
    """Lo que había antes, para volver atrás. En el disco del servidor y no en otro Secret: allí lo leería cualquiera que
    pueda leer los Secret del espacio. Se quedan las dos últimas, como en un .env."""
    d = _carpeta_de_copias(base, espacio)
    try:
        for x in (os.path.dirname(d), d):
            os.makedirs(x, mode=0o700, exist_ok=True)
            os.chmod(x, 0o700)
        try:
            fd = os.open(os.path.join(d, f"{nombre}.bak-{sello}"), os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        except FileExistsError:
            return                           # la misma operación, otra clave: vale la de antes de empezar
        with os.fdopen(fd, "wb") as f:
            f.write(texto.encode())
            f.flush()
            os.fsync(f.fileno())
        patron = re.compile(re.escape(nombre) + SUFIJO_COPIA.pattern)
        for x in sorted(x for x in os.listdir(d) if patron.fullmatch(x))[:-2]:
            os.unlink(os.path.join(d, x))
    except OSError:
        raise Parada(FALLO, "no se pudo guardar la copia de antes: no se ha escrito nada")


def _leer_copia(base: str, espacio: str, copia: str) -> bytes:
    try:
        fd = os.open(os.path.join(_carpeta_de_copias(base, espacio), copia), os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        raise Parada(NO_EXISTE, "no existe esa copia")
    with os.fdopen(fd, "rb") as f:
        return f.read(TOPE_SALIDA)


def hacer_kubernetes(k: Kubectl, op: str, args, entrada) -> bytes:
    """Las operaciones sobre un Secret, ya autorizadas por la configuración. El espacio se mira otra vez contra los límites."""
    ruta = args[1]
    if not espacio_permitido(k.limites, ruta):
        raise Parada(RECHAZO, "los límites no dan ese espacio de nombres")
    m = SUFIJO_COPIA.search(ruta)
    if op == "leer" and m and m.end() == len(ruta):
        espacio, copia = ruta[len(KUBERNETES):].split("/")
        return _leer_copia(k.base, espacio, copia)
    espacio, nombre = _donde(ruta)
    if op == "leer":
        o = k.json("-n", espacio, "get", "secret", nombre, "--ignore-not-found", "--show-managed-fields")
        if not o:
            raise Parada(NO_EXISTE, "no existe ese Secret")
        return env_de_datos(datos_de_secret(o))[0].encode()
    if op == "escribir":
        if not entrada or hashlib.sha256(entrada).hexdigest() != args[6]:
            raise Parada(RECHAZO, "el contenido no es el anunciado (cortado o alterado)")
        kubernetes_escribir(k, ruta, args[3], args[5], entrada)
        return f"sha256 {args[6]} {args[2].lstrip('-') or '0600'} root:root\n".encode()
    if op == "kubernetes_estado":
        return (json.dumps(kubernetes_estado(k, ruta), sort_keys=True) + "\n").encode()
    cargas = [c["carga"] for c in cargas_de(k, espacio, nombre) if c["reinicia"]]
    if cargas:
        k.correr("-n", espacio, "rollout", "restart", *cargas)
    return (json.dumps({"reiniciadas": cargas}) + "\n").encode()


def vivo_kubernetes(k: Kubectl, programas: dict) -> bytes:
    """Para `vivo`, en su formato: cuándo cambió cada Secret (F) y desde cuándo corre lo más antiguo que lo usa (U)."""
    lineas = []
    for ruta, programa in programas.items():
        e = kubernetes_estado(k, ruta)
        desde = [c["desde"] for c in e["usan"] if c["desde"] is not None]
        lineas += [f"F\t{ruta}\t{e['cambiado'] or ''}", f"U\t{programa}\t{min(desde, default='')}"]
    return ("".join(l + "\n" for l in lineas)).encode()


def _secrets_de_la_maquina(k: Kubectl) -> list:
    """[(ruta, objeto)] de los Secret de los espacios permitidos, sin los del propio clúster."""
    filtro = "--field-selector=" + ",".join(f"type!={t}" for t in TIPOS_AJENOS)
    espacios = k.limites["kubernetes"]["espacios"]
    objetos = []
    for donde in (["--all-namespaces"],) if espacios == "todos" else (["-n", e] for e in espacios):
        objetos += k.json("get", "secrets", *donde, filtro, "--show-managed-fields").get("items") or []
    salida = []
    for o in objetos:
        m = o.get("metadata") or {}
        ruta = f"{KUBERNETES}{m.get('namespace')}/{m.get('name')}"
        if RUTA_KUBERNETES.fullmatch(ruta) and ruta_ok(ruta) and espacio_permitido(k.limites, ruta):
            salida.append((ruta, o))
    return sorted(salida, key=lambda x: x[0])[:MAX_SECRETS]


def buscar_en_kubernetes(k: Kubectl) -> bytes:
    """Los Secret, en el formato de `buscar`: «TAMAÑO FECHA RUTA». Los que no se pueden escribir no salen."""
    return "".join(f"{len(env_de_datos(datos_de_secret(o))[0])} {cambiado_en(o) or 0} {ruta}\n"
                   for ruta, o in _secrets_de_la_maquina(k) if not lo_impide(o)).encode()


def cosecha_kubernetes(k: Kubectl) -> bytes:
    """Los Secret, en el formato de GUION_COSECHA, para buscar copias sin declarar. No sale de esta máquina."""
    salida = []
    for ruta, o in _secrets_de_la_maquina(k):
        salida += [f"#F:{ruta}", base64.b64encode(env_de_datos(datos_de_secret(o))[0].encode()).decode()]
    return ("".join(l + "\n" for l in salida)).encode()


def _no_utf8(entrada: bytes) -> bool:
    try:
        entrada.decode("utf-8")
        return False
    except UnicodeDecodeError:
        return True


def _registrar(ruta, op, objetivo, args, resultado):
    # Las huellas (sha256 del contenido) no van completas al registro: sin pimienta, un valor corto se
    # adivina por fuerza bruta a partir de su hash. Solo los ocho primeros caracteres.
    args = [a[:8] + "…" if HUELLA_HEX.fullmatch(a or "") else a for a in args]
    marca = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    linea = f"{marca} op={op} objetivo={objetivo} args={' '.join(args) or '-'} resultado={resultado}"
    if ruta:
        fd = os.open(ruta, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        with os.fdopen(fd, "a") as f:
            f.write(linea + "\n")
    else:
        syslog.openlog("boveda-orden-forzada", 0, syslog.LOG_AUTH)
        syslog.syslog(syslog.LOG_INFO, linea)


def _nombre_seguro(op) -> str:
    return op if isinstance(op, str) and NOMBRE_OPERACION.fullmatch(op) else "?"


def main(entorno=None, stdin=None, stdout=None, stderr=None, argv=None) -> int:
    entorno = os.environ if entorno is None else entorno
    stdin = sys.stdin.buffer if stdin is None else stdin
    stdout = sys.stdout.buffer if stdout is None else stdout
    stderr = sys.stderr if stderr is None else stderr
    # La ruta de la configuración la fija `command=` en authorized_keys (argumento), nunca el entorno: un
    # entorno que llegue por otra vía no puede cambiar qué se permite.
    ruta_config = (argv or [CONFIG_DEFECTO])[0]
    try:
        cfg = cargar_configuracion(ruta_config)
    except ConfiguracionNoValida as e:
        _registrar(None, "configuracion", "-", [], f"codigo {CONFIG_MALA}: {e}")
        print(f"orden forzada: {e}", file=stderr)
        return CONFIG_MALA
    registro = cfg.get("registro")
    raw = entorno.get("SSH_ORIGINAL_COMMAND")
    try:
        op, args = interpretar(raw)
    except Parada as e:
        primera = (raw or "").split()[:1]
        _registrar(registro, _nombre_seguro(primera[0] if primera else None), "-", [], f"codigo {e.codigo}")
        print(f"orden forzada: rechazada: {e}", file=stderr)
        return e.codigo
    entrada = None
    if OPERACIONES[op][1]:
        tope = TOPE_ENVOLTORIO if op == OPERACION_CONFIGURAR else TOPE_SOBRE if op == "firmada" else TOPE_ENTRADA
        entrada = stdin.read(tope + 1)
        if len(entrada) > tope:
            _registrar(registro, op, args[0], args[1:], f"codigo {RECHAZO}: contenido demasiado grande")
            print("orden forzada: rechazada: contenido demasiado grande", file=stderr)
            return RECHAZO
    pk = None
    try:
        if op == "firmada":
            # 0.9.2: se abre el sobre y, si la firma vale, se hace la operación de dentro, como si llegara sola.
            op, args, entrada, pk = verificar_firmada(_limites(ruta_config), args[0], int(args[1]), entrada,
                                                       ruta_config)
        resultado = ejecutar(op, args, cfg, entrada, ruta_config, firmada=pk)
    except Parada as e:
        quien = f" (firmada por {pk['nombre']})" if pk else ""
        _registrar(registro, op, args[0], args[1:], f"codigo {e.codigo}: {e}"[:300] + quien
                   if op == "firmada" or e.codigo == FIRMA else f"codigo {e.codigo}{quien}")
        print(f"orden forzada: {e}", file=stderr)
        return e.codigo
    except Exception:
        _registrar(registro, op, args[0], args[1:], f"codigo {FALLO}")
        print("orden forzada: fallo interno", file=stderr)
        return FALLO
    try:
        # `configurar` deja en el registro la serie y la huella que aceptó (nunca el contenido).
        detalle = resultado.decode("utf-8", "replace").strip() if op == OPERACION_CONFIGURAR else ""
        # 0.9.0: un cambio de la clave de entrada deja en el registro la huella de la clave (nunca la clave).
        if op == "entrada" and args[1] != "leer":
            detalle = f"clave {huella_de_entrada(entrada)}"
        if pk is not None:
            detalle = f"{detalle} firmada por la passkey «{pk['nombre']}»".strip()
        _registrar(registro, op, args[0], args[1:], f"ok {detalle}".rstrip())
    except OSError:
        print("orden forzada: no se pudo registrar la operación", file=stderr)
        return FALLO
    stdout.write(resultado)
    stdout.flush()
    return OK


if __name__ == "__main__":
    sys.exit(main(argv=sys.argv[1:]))
