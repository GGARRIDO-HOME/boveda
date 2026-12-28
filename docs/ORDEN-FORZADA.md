# Orden forzada: el único comando que la clave de la bóveda puede ejecutar en un nodo (o en un destino)

Código: `boveda/conectores/orden_forzada.py` (lo que corre en el nodo, solo biblioteca
estándar) y `boveda/conectores/operaciones.py` (el lado cliente y el generador de la configuración).

## Por qué

Hoy el motor manda guiones de shell enteros con `ssh NODO "pct exec CT -- sh -c '…'"`, con una clave
que es root en el nodo. En producción la bóveda tendrá su propia clave, y en `authorized_keys` del nodo
irá con `command=` apuntando a este programa. Esa clave **no abre nunca una shell ni un `pct exec`
libre**: solo puede pedir una de las operaciones de la lista de abajo, y solo sobre los CT, rutas,
contenedores, unidades y bases que dice la configuración del nodo.

## Operaciones

Todas llevan el objetivo primero: un número de guest (CT o VM, desde la 0.5), o `nodo` para lo que vive en el propio
nodo. El nodo decide si el guest es un CT (`pct exec`) o una VM (`qm guest exec`): ver «CT y VM» más abajo.

| Operación | Argumentos | Contenido por stdin | Para qué |
|---|---|---|---|
| `leer` | objetivo, ruta | no | Leer un fichero listado, o una copia `RUTA.bak-AAAAMMDD-HHMMSS` de uno. Tope de 1 MiB |
| `escribir` | objetivo, ruta, modo, huella previa, dueño, sello, huella del contenido | sí | Escribir un fichero listado **por renombrado**: temporal con `mktemp` en el mismo directorio, `cat`, modo y dueño, y `mv -T` sobre el destino. Copia previa `RUTA.bak-<sello>` por el mismo camino, retención 2 (solo copias con el patrón del sello; un enlace se quita sin seguirlo). Devuelve la huella, el modo y el dueño que confirma `stat` |
| `leer_dentro` | objetivo, contenedor, ruta | no | Leer un fichero dentro de un contenedor Docker del CT |
| `escribir_dentro` | objetivo, contenedor, ruta, modo, huella previa, dueño, sello, huella del contenido | sí | Igual que `escribir`, dentro del contenedor (`docker exec -i`) |
| `recrear` | objetivo, directorio | no | `docker compose up -d --force-recreate` con los ficheros de la etiqueta `com.docker.compose.project.config_files` (regla 4: `restart` no relee el `.env`). Sin etiqueta, el primero que haya de `compose.yaml`, `compose.yml`, `docker-compose.yaml` o `docker-compose.yml` (0.7.2) |
| `reiniciar` | objetivo, unidad | no | `systemctl restart` de una unidad listada |
| `estado` | objetivo, unidad | no | `systemctl is-active` de una unidad listada |
| `en_fallo` | objetivo | no | Unidades en fallo del CT (línea base antes de tocar nada) |
| `contenedores` | objetivo | no | Estado de Docker para el healthcheck: `docker ps -a` (nombre y estado) y el contador de reinicios de cada contenedor. Sin Docker, dice `SIN_DOCKER` |
| `prueba_http` | objetivo, URL, segundos | no | Prueba funcional: el código HTTP de una URL de **loopback** (`http://127.0.0.1` o `localhost`), pedida desde dentro del CT |
| `postgres_fila` | objetivo, base, relación, columna, condición, huella del valor | sí | `UPDATE` de una fila con el valor leído de un fichero en `/dev/shm` con `pg_read_file`. El valor nunca va en la sentencia ni en argv |
| `postgres_estado` | objetivo, base, relación, columna, condición | no | Solo lectura: «filas|longitud» de la fila que casa con la condición. El valor no sale del CT |
| `postfix_recargar` | `nodo`, mapa | no | `postmap` del mapa de postfix (el de la configuración) y recarga del servicio, en el nodo |
| `kubernetes_estado` | `local`, `/kubernetes/ESPACIO/SECRET` | no | 0.15.0, solo en modo máquina. De un `Secret` de la configuración: los nombres de sus claves, si se puede escribir, qué herramienta lo puso, cuándo cambió y qué lo usa (tipo, nombre, pods listos y desde cuándo). JSON, nunca un valor |
| `kubernetes_reiniciar` | `local`, `/kubernetes/ESPACIO/SECRET` | no | 0.15.0. `kubectl rollout restart` de los Deployment, StatefulSet y DaemonSet de ese espacio que usan ese `Secret`, y nada más |
| `cerrojo_tomar` | `nodo`, quién | no | Toma el cerrojo del desplegador (`/run/lock/homelab-secrets.lock`, o el de la clave `cerrojo`). Con noclobber: si lo tiene otro, código 9 |
| `cerrojo_leer` | `nodo` | no | Tamaño y contenido del cerrojo. Un cerrojo de 0 bytes no identifica a nadie |
| `cerrojo_soltar` | `nodo`, quién | no | Quita el cerrojo si es de quién lo pide (o si está vacío y huérfano). Si es de otro: código 9 |
| `inventario` | `nodo` | no | 0.5. Los CT y VM de este nodo (de `/etc/pve`, `pct list`, `qm list` y `qm agent ID ping`): id, tipo, nombre, estado, si la bóveda llega (límites) y, en una VM, el agente de QEMU (`no`, `activado`, `responde`). 0.9.10: `fallos`, lo que no pudo preguntar (`pct list` que falla, /etc/pve que no se lee). JSON, sin contenidos |
| `buscar` | guest | no | 0.5. Ficheros con aspecto de secretos (`.env`, compose, `*.conf`, claves…) dentro de las raíces de los límites: «TAMAÑO FECHA RUTA», hasta 500, profundidad 6. Sin contenidos |
| `leer_adoptar` | guest, ruta | no | 0.5 (decisión D6). Cualquier fichero regular dentro de las raíces de los límites y fuera de la lista negra, para adoptarlo. Tope de 1 MiB. Queda en el registro del nodo |
| `huellas_copias` | guest o `nodo` | sí: sha256, una por línea (hasta 2000) | 0.5. ¿Dónde aparece alguno de esos valores? El guest manda al NODO sus ficheros candidatos (raíces más `/var/www`, hasta 512 KiB cada uno) y el entorno de sus contenedores; el nodo los trocea en valores y devuelve solo «HUELLA DÓNDE» de lo que casa, y una línea final `COMPLETO` o `INCOMPLETO`. En el nodo mira solo tres ficheros fijos (`/etc/postfix/sasl_passwd`, `main.cf` y `/etc/aliases`). Lo que manda el guest se trata como hostil: rutas fuera de las raíces, nombres de contenedor raros o ficheros por encima del tope se descartan y la respuesta dice `INCOMPLETO` |
| `servicios` | guest o `local` | no | 0.7.2. Lectura libre (sin configuración firmada): proyectos de `docker compose` (etiquetas `project`, `working_dir`, `config_files`, contenedores) y unidades de systemd activas. JSON `{compose, systemd}`, hasta 200; una carpeta fuera de las raíces sale con `dentro: false`. Sin contenidos |
| `vivo` | guest o `local` | sí: nombres de variable, uno por línea (hasta 500) | 0.7.2. Para el verificador del proceso vivo: el entorno de los contenedores que corren en las carpetas de compose o en la lista de contenedores de la configuración, **solo con las variables pedidas** (base64); cuándo arrancó cada unidad activa de la configuración y cuándo cambió cada uno de sus ficheros. Necesita la configuración firmada. JSON `{contenedores, unidades, ficheros}` |
| `postgres_rol` | objetivo, contenedor o `-`, rol, huella de la clave | sí | 0.7.2. `ALTER ROLE … PASSWORD` con la clave leída de stdin (`psql` como `postgres`, o `docker exec -i`). Éxito (`CAMBIADO`) solo si cambió la huella de `rolpassword`. El rol ha de estar en `roles.postgres` de la configuración |
| `postgres_probar` | objetivo, contenedor o `-`, base, rol | sí | 0.7.2. ¿Conecta ese rol a esa base con la clave de stdin? (`PGPASSWORD`, `SELECT 1`) |
| `mysql_usuario` | objetivo, `rol`, host, huella de la clave | sí | 0.7.2. `ALTER USER` con la clave de stdin. El usuario ha de estar en `roles.mysql` (`rol@host`) |
| `mysql_probar` | objetivo, base, rol | sí | 0.7.2. ¿Conecta? (`MYSQL_PWD`) |
| `autorizar` | objetivo, usuario, `boveda:<secreto>`, `poner` o `anadir` | sí: «tipo blob» | 0.7.3. La línea de una clave pública en `~/.ssh/authorized_keys` de ese usuario, con el comentario `boveda:<secreto>`. `poner` la deja como la única con ese comentario (quita la vieja); `anadir` la suma (rotación). Las demás líneas no se tocan. El usuario ha de estar en `ssh_usuarios` de los LÍMITES y el comentario en `autorizadas` de la configuración. Corre COMO ESE USUARIO (`runuser` o `setpriv`; sin ellos, no se hace), por renombrado y con `chmod 600`. Una clave que ya esté en una línea sin esa marca se niega (7); un `.ssh` o un `authorized_keys` que es un enlace, también (9) |
| `autorizadas` | objetivo, usuario | no | 0.7.3. Las líneas `tipo blob boveda:x` de ese usuario (las demás no salen) |
| `dar_acceso` | CT, nombre del destino | sí: «tipo blob» | 0.7.4, solo en un nodo; desde la 0.9.10, **solo dentro de `firmada`** (en un nodo sin passkeys registradas no se puede) y nunca en un CT que ya tiene receptor. «Darle acceso directo»: instala en el CT, con `pct exec`, el receptor de una máquina (`instalar_nodo.py --maquina`, desde la copia que el nodo tiene junto a su receptor) con las raíces de los CT de estos límites, el primer firmante del nodo y el `from=` de la línea de la bóveda en el nodo: nada que el nodo no permita ya. Devuelve `{receptor, clave_servidor}` (la ed25519 del CT). Una VM, un CT fuera de los límites o un nodo sin el instalador al lado, se niegan; si al CT le falta `python3`, `sshd`, `tar` o la clave de servidor, lo dice (3) |
| `entrada` | `local`, `leer`, `anadir` o `dejar` | sí: «tipo blob» (vacío con `leer`) | 0.7.3, solo en modo máquina. Las claves con las que entra la bóveda: las líneas de `authorized_keys` de root con SU orden forzada. `anadir` suma otra clave con las MISMAS opciones (`command=`, `restrict`, `from=` de la que hay), nunca más de dos; `dejar` deja solo esa y quita las otras de la bóveda. No toca otras líneas ni sigue enlaces. Devuelve «tipo blob» de las que quedan. 0.9.0: en un nodo, `entrada nodo …`, con la misma regla; si `authorized_keys` de root es un enlace, solo se sigue a `/etc/pve/priv/authorized_keys` (literal). El registro guarda la huella SHA256 de la clave que entra o queda |
| `claves_listar` | `nodo`, un CT o VM, o `local` | no | 0.9.1, nivel `lectura`. Por cada usuario de `/etc/passwd` con `~/.ssh` (sin enlaces): sus claves privadas, solo por la pública de al lado (`tipo blob`) o la huella de `ssh-keygen -lf`, nunca el contenido; y las líneas de su `authorized_keys` (tipo, blob, `from=`, si lleva `command=`, comentario). En un nodo, el `authorized_keys` de root solo se sigue si es el enlace a `/etc/pve/priv/authorized_keys`. La salida se valida línea a línea (`claves_listadas`) y otra vez en el cliente, que solo guarda huellas |
| `root_clave_generar` | objetivo, usuario, nombre | no | 0.9.3, nivel `root` y solo dentro de `firmada`. Ed25519 en `~usuario/.ssh/NOMBRE`, generada como ese usuario; no pisa una que haya. Devuelve «tipo blob» de la pública |
| `root_clave_borrar` | objetivo, usuario, nombre | no | 0.9.3. Borra `~usuario/.ssh/NOMBRE` y su `.pub` |
| `root_autorizar` | objetivo, usuario, `anadir` o `quitar` | sí: JSON `{clave, from, command, restrict, comentario}` (anadir) o «tipo blob» (quitar) | 0.9.3. Una línea del `authorized_keys` de cualquier usuario, root incluido; la clave se compara campo a campo. Nunca la de la orden forzada de la bóveda (código 2) |
| `root_fichero_leer` | objetivo, ruta | no | 0.9.3. Cualquier fichero salvo lo protegido, mirado otra vez en la máquina con los enlaces resueltos. Hasta 64 KiB |
| `root_fichero_escribir` | objetivo, ruta, modo, previo, dueño, sello, huella | sí | 0.9.3. Como `escribir`, en cualquier ruta salvo lo protegido |
| `root_servicio` | objetivo, unidad, `reiniciar`, `parar` o `arrancar` | no | 0.9.3. No para `ssh`, `sshd`, `pveproxy`, `pvedaemon` ni `pve-cluster` |
| `root_usuario` | objetivo, usuario, `crear`, `bloquear` o `desbloquear` | no | 0.9.3. No borra; root no se crea ni se bloquea |
| `firmada` | objetivo, índice | sí: el sobre `{lote, firma, contenido}` | 0.9.2. Otra operación del lote firmado por una passkey registrada en los límites (`passkeys`). Ver «Órdenes firmadas». Código 10 si la firma no vale, caducó, ya se usó o es para otra máquina |

La clave de las cuatro operaciones de base de datos tiene que casar con `[A-Za-z0-9._~+-]{12,128}` y con la huella
anunciada; nunca va en argv. En la configuración firmada, un CT o la `maquina` pueden llevar
`"roles": {"postgres": {ROL: {"contenedor": C|"-", "base": B}}, "mysql": {"ROL@HOST": {"base": B}}}`.

Un formato parcial (yaml, env_linea, php…) no cambia el modo ni el dueño del fichero: el modo llega como `-`.
Un fichero entero (fichero, pem, postfix_sasl) fija su modo (`0600` por defecto) y, si el registro lo dice,
su dueño, y lo confirma con `stat`.

`escribir` pide además la **huella previa**: la sha256 del contenido que hay (o `nuevo` si el fichero no
debe existir). Si no coincide, no toca nada (código 7). Es el único control de concurrencia sobre el
fichero: no sustituye al cerrojo del desplegador (`cerrojo_*`). El **sello** pone el nombre de la copia
previa (`RUTA.bak-<sello>`), para que `--rollback` encuentre la que dice el mensaje del despliegue.

Lo que **no** es operación: los parches por formato (`env_ml`, `yaml`, `php`…). Los hace el cliente: lee el
fichero, parchea en memoria solo lo que toca y escribe el resultado completo con la huella previa. El nodo
solo mueve ficheros enteros. (`postgres_fila` y `postfix_recargar` son operaciones porque lo que hacen no
es escribir un fichero.)

## Niveles (0.9.1)

Cada objetivo (`nodo`, un CT o VM, o `local` en una máquina) tiene un nivel en los límites, `"niveles": {OBJ: NIVEL}`.
Lo pone la persona desde la consola (`instalar_nodo.py --nivel OBJ=NIVEL`); sin decir nada, `secretos`.

| Nivel | Operaciones |
|---|---|
| `lectura` | `inventario`, `buscar`, `leer_adoptar`, `huellas_copias`, `servicios`, `claves_listar`, `vivo`, `leer`, `leer_dentro`, `estado`, `en_fallo`, `contenedores`, `prueba_http`, `postgres_estado`, `autorizadas`, `kubernetes_estado` |
| `secretos` | Además, todas las que escriben o reinician (lo de siempre) |
| `root` | Además, el catálogo de root (0.9.3), cada operación firmada por la passkey (0.9.2) |

`cerrojo_*`, `configurar` y `entrada` no dependen del nivel. Una operación que necesita más nivel del que tiene su
objetivo se rechaza (código 2) con la orden de consola que lo sube. La configuración firmada puede llevar también
`"niveles"`, pero solo para **bajar** el de los límites: si pide más, `comprobar_limites` la rechaza. El inventario
dice el nivel de cada guest y del propio nodo (o de `local`), y la bóveda avisa cuando cambia.

## Órdenes firmadas (0.9.2)

La consola registra en los límites la parte pública de una o varias passkeys (`instalar_nodo.py --passkey DATOS`,
`--quitar-passkey ID`): `"passkeys": [{id, alg: -7, x, y | alg: -257, n, e, rp_id, origen, nombre}]`, como mucho 10.
Lo que `necesita_firma` (cambiar la clave de entrada si hay passkeys; el catálogo de root en la 0.9.3) solo se acepta
dentro de `firmada OBJETIVO ÍNDICE`; suelto, código 10.

El sobre (stdin) es `{"lote": base64, "firma": {"id", "authenticatorData", "clientDataJSON", "signature"},
"contenido": base64}`. El lote: `{"v": 1, "tipo": "boveda-lote", "emitido", "caduca", "nonce", "ordenes": [{"nodo",
"op", "args", "contenido": sha256}]}`; la passkey firmó como reto `sha256(lote)`. El receptor comprueba, por este
orden y sin librerías: que la passkey está registrada; `clientDataJSON` (`webauthn.get`, el reto, el origen, sin
`crossOrigin`); `authenticatorData` (rpIdHash y los bits UP y UV); la firma ES256 (P-256, DER estricto) o RS256
(PKCS#1 v1.5); las fechas (como mucho 600 s, sin caducar, sin venir del futuro); que la orden ÍNDICE es para este
`nodo` y este objetivo y no es `firmada` ni `configurar`; que el contenido es el firmado; y que (nonce, ÍNDICE) no se
usó (`/var/lib/boveda/firmas-usadas.json`, con cerrojo). Solo entonces hace la operación, con el nivel de siempre, y
el registro guarda el nombre de la passkey. El inventario dice las passkeys registradas (id y nombre).

## El catálogo de root (0.9.3)

Las operaciones `root_*` piden el nivel `root` en su objetivo y siempre llegan dentro de `firmada`: sueltas, código
10. No hay ninguna que ejecute un comando cualquiera. Lo que ni ellas tocan, para que el techo siga en la consola:

- `/etc/boveda`, `/usr/local/lib/boveda`, `/var/lib/boveda` y `/etc/pve/priv` (límites, firmante, passkeys, el
  receptor, sus firmas usadas y el `authorized_keys` de root de Proxmox);
- cualquier fichero llamado `authorized_keys` o `authorized_keys2`: se cambian línea a línea con `root_autorizar`;
- la línea con la que entra la bóveda (la que lleva `/usr/local/lib/boveda/orden_forzada.py`): `root_autorizar` no
  la quita ni añade su clave en otra línea, que sería entrar sin la orden forzada.

Las rutas se comprueban dos veces: aquí por su forma (`ruta_protegida`) y en la máquina, con `readlink -f` del
directorio y del propio enlace (`GUION_ROOT_GUARDA`), antes de leer o escribir. Las claves y los `authorized_keys`
de un usuario que no es root se tocan como ese usuario (`runuser` o `setpriv`), como `autorizar`. El registro guarda
cada orden con el nombre de la passkey que la firmó.

La configuración firmada puede llevar `niveles` para bajar el de un objetivo: es como la bóveda renuncia a un nivel
desde la web. Subirlo, solo `instalar_nodo.py --nivel`.

## Configuración del nodo

`/etc/boveda/orden-forzada.json`, con dueño root y sin escritura para grupo ni otros (si la tiene, el
programa se niega a cargarla). La genera la bóveda desde el registro de esquema 1 y la topología, con
`boveda.conectores.operaciones.configuracion_nodo(datos, nodo)`. Ejemplo (valores inventados):

```json
{
  "version": 1,
  "cts": {
    "220": {
      "ficheros": {"/opt/app/.env": "0600"},
      "directorios_compose": ["/opt/app"],
      "unidades": ["app"],
      "contenedores": {},
      "postgres": {}
    },
    "230": {
      "ficheros": {},
      "directorios_compose": [],
      "unidades": [],
      "contenedores": {},
      "postgres": {"dashboard_v2": {"public.paneles": {"columnas": ["valor"], "condiciones": ["id"]}}}
    }
  },
  "nodo_ficheros": {"/etc/postfix/sasl_passwd": "0600"},
  "postfix_mapa": "/etc/postfix/sasl_passwd"
}
```

- `cts`: solo los CT de ese nodo. Por CT, las rutas son **exactas** (no prefijos), con su modo.
- `ficheros` sirve para `leer` y para `escribir`. El valor es el modo (`"0600"`), o `"-"` si el formato no
  fija el modo, o `"0640 usuario:grupo"` si además fija el dueño. El modo y el dueño de `escribir` tienen que
  ser los de la lista (`-` cuenta como «ninguno»): si la lista dice dueño, la orden lo exige.
- `directorios_compose`: los directorios de los `.env` del CT (el de `recrear`).
- `unidades`: las de `reiniciar` y `estado`.
- `contenedores`: ficheros dentro de cada contenedor Docker del CT.
- `postgres`: base → relación → columnas y columnas de condición que puede tocar `postgres_fila`.
- `nodo_ficheros` y `postfix_mapa`: lo que vive en el propio nodo.
- Opcionales: `ruta_binarios` (PATH de los hijos; por defecto el del sistema), `registro` (fichero de
  registro; si no está, syslog) y `cerrojo` (ruta del cerrojo del desplegador; por defecto
  `/run/lock/homelab-secrets.lock`).

Las rutas no pueden llevar `..`, `//`, barra final ni caracteres fuera de `[A-Za-z0-9_./@+-]`. La
configuración se valida con la misma función al generarla en el cliente y al cargarla en el nodo.

**Lo que no cabe en la lista se niega, no se omite.** `construir()` devuelve, además de la configuración,
los destinos que la orden no cubre (con su motivo) y cuántos son manuales (`escritura: manual…`, que la
bóveda no escribe por diseño). `configuracion_nodo()` se niega si hay destinos no cubiertos, salvo con
`ignorar_no_cubiertos=True`.

## Protocolo

La orden viaja como una línea de texto en `SSH_ORIGINAL_COMMAND`. Se valida en este orden, y nada se
ejecuta antes de que pase todo:

1. Solo caracteres de `[A-Za-z0-9_./@+=:\- ]`. Comillas, `$`, `;`, `|`, `` ` ``, barras invertidas,
   tabuladores y saltos de línea se rechazan aunque `shlex` supiera leerlos.
2. Operación de la tabla, y número de argumentos exacto.
3. Tipo de cada argumento (por ejemplo, `ruta` es absoluta, sin `..`).
4. Objetivo y ruta, unidad, contenedor, base… dentro de la configuración, con el modo exacto.
5. Para `escribir` y `postgres_fila`: contenido no vacío y no mayor de 1 MiB, que llega por stdin.

Los guiones del nodo son constantes en el código. Los argumentos llegan a `sh -c 'guion' _ ARG…` como
parámetros posicionales. `postgres_fila` construye la sentencia SQL solo con identificadores ya validados.

## Escritura por renombrado, y lo que cambia

`escribir` no escribe nunca a través de un enlace, y no depende de que el directorio sea de root:
- el nombre del temporal se genera al azar (`mktemp -u`) y el temporal se crea **exclusivamente** (noclobber):
  si alguien ha puesto algo en ese nombre, la creación falla;
- a partir de ahí todo se hace **por descriptor** (`/proc/PID/fd/N`): el contenido, el modo y el dueño, y la
  huella. El nombre no se vuelve a usar hasta el renombrado (`mv -T`, rename(2)), que sustituye lo que haya en el
  destino, enlaces incluidos;
- tras el renombrado se comprueba que el destino es el inodo que se escribió; si no, falla cerrado;
- la huella del contenido que quedó en el descriptor se compara con la anunciada **antes** del renombrado: un
  contenido cortado no se instala;
- el temporal es 0600 mientras se escribe, y el modo y el dueño finales se aplican justo antes de la huella;
- un `trap` quita el temporal si el guion muere (EXIT, INT, TERM y HUP), y al empezar se borran los restos de
  temporales viejos, sin seguir enlaces;
- la copia previa `RUTA.bak-<sello>` sigue el mismo camino, y la retención solo mira copias con el patrón del
  sello (catorce dígitos), sin seguir enlaces. Las copias viejas se borran con `rm`, no con `shred`: `shred` sigue
  enlaces y no garantiza nada en tmpfs, ZFS ni sistemas con copia en escritura. La orden forzada no usa `shred`
  en ningún guion.
- `$ruta` se abre una sola vez (descriptor 5) tras comprobar que es fichero regular y no enlace. A partir de ahí,
  la huella previa, el contenido de la copia, el modo y el dueño salen de `/proc/PID/fd/5`, y el nombre solo se
  usa para el renombrado y para comprobar que sigue siendo ese inodo (sin seguir enlaces). El informe final sale
  del descriptor 3, antes del renombrado.

**Cambio de comportamiento:** un destino que es un **enlace simbólico** se rechaza con código 7 («el fichero
cambió desde la lectura»). Antes el renombrado lo sustituía. Es coherente con la rama `nuevo`, que ya rechazaba un
enlace en el destino al crear. Los 33 destinos reales del registro son ficheros normales; el único enlace que
aparece es un `config.php` del CT 240 que no existe fuera de su contenedor (problema previo del registro).
- Si la imagen no trae `/proc/PID/fd`, `mktemp` o `mv`, la escritura falla cerrada (código 6, sin tocar nada).
- Residual declarado: la huella viaja en el argv de ssh y del `sh -c` (no en el registro: ahí van ocho caracteres).
  Quitarla del argv exige cambiar el protocolo (la huella en stdin); no se ha hecho.

**Efecto declarado: el renombrado cambia el inodo.**
- Un fichero montado suelto en un contenedor (bind mount de un solo fichero) sigue viendo el inodo viejo hasta
  que se recrea el servicio. Según el núcleo, un `mv` sobre un bind mount de un solo fichero puede fallar (EBUSY):
  entonces la escritura falla cerrada. **No comprobado aquí** (no hay Docker real en el taller).
- Quién recrea después de escribir:
  - el desplegador (`.env`): recrea siempre tras escribir;
  - la rotación (`boveda_cli`): reinicia los servicios que el registro declara para cada destino de formato;
  - **la entrega (paso 5c) NO recrea**. Un destino de formato cuyo servicio no esté declarado, o un fichero montado
    suelto, queda con el inodo viejo hasta reiniciar a mano. Hoy la entrega NO avisa de ese hueco en su resultado. Pendiente: que la entrega recree el servicio que
    declare el registro, o que avise.

La configuración la fija el argumento de `command=` (`orden-forzada.py /etc/boveda/orden-forzada.json`), no el
entorno.

**Códigos de salida:** 0 ok · 2 rechazada antes de ejecutar nada · 3 no existe · 4 el comando del CT
falló · 5 salida demasiado grande · 6 comprobación posterior fallida (vacío, huella o dueño distintos,
enlace simbólico, ninguna fila) · 7 el fichero cambió desde la lectura · 8 configuración no válida ·
9 el cerrojo lo tiene otro.

**Registro:** una línea por operación (marca, operación, objetivo, argumentos y resultado). Nunca
contenidos ni valores; un valor no puede llegar al registro porque no pasa por argumentos.

## Lado cliente

Hay una sola definición de cada operación, `orden_forzada.ejecucion` (qué guion y con qué argumentos) y
`orden_forzada.traducir` (qué significa cada código de salida y qué comprueba la respuesta). Los transportes
solo llevan la orden y devuelven lo que dijo el destino:

- `operaciones.Orden`: la clave de la bóveda por `ssh`, a la orden forzada del nodo. Es el transporte de
  producción. Construye la orden con `shlex.join` y la manda con `BatchMode=yes`,
  `StrictHostKeyChecking=yes` con un `known_hosts` propio, `IdentitiesOnly=yes`, `IdentityAgent=none`, sin
  reenvíos, `-F /dev/null`, y `-l` con el usuario del nodo.
- `proxmox.ProxmoxSsh` (ssh al nodo y `pct exec`) y `local.Local` (el taller y la demo): ejecutan el MISMO
  guion con `sh -c`, con los argumentos como parámetros posicionales. Son el transporte actual y el de las
  pruebas.

La validación de los argumentos (`operaciones.Operaciones`) es la misma para los tres transportes. Lo que
vuelve del destino también se valida. Un CT comprometido puede devolver lo que quiera:

- la salida tiene tope (1 MiB para `leer` y `contenedores`, 64 KiB para el resto);
- la huella tiene que tener formato exacto, ser la del contenido enviado, y el modo y el dueño tienen que
  ser los pedidos;
- `estado`, los nombres de `en_fallo` y las líneas de `contenedores` se comprueban con su formato;
- un código de salida que no esté en la tabla es un error, no un éxito.

## Instalación (paso 10)

No se instala en este paso. En el nodo, `authorized_keys` de root llevará, por cada clave de la bóveda:

```
command="python3 -I /usr/local/lib/boveda/orden_forzada.py",restrict,from="<IP del CT de la bóveda>" ssh-ed25519 AAAA… boveda
```

- `restrict` desactiva pty, reenvíos y `environment=`; `from=` limita quién puede conectar.
- La IP de `from=` la mide el NODO, no lo que dice el CT (un root en el CT lo falsifica): con IP fija, la de
  `pct config`; con DHCP, la del espacio de red del CT, leída desde el nodo con `lxc-info -pH` y `nsenter`. El guion
  la valida antes de usarla, y `instalar_nodo.py` solo admite IPv4 o IPv6 sin identificador de zona (`%`), en forma
  canónica. La línea entera se valida con una expresión cerrada antes de escribirla: una IP con salto de línea,
  comillas o `%zona` no deja nunca una línea ajena (`tests/test_instalar_nodo_ip.py`).
- `python3 -I` ignora `PYTHON*` y el directorio del usuario.
- El programa y `/etc/boveda/orden-forzada.json` son de root y sin escritura para grupo ni otros.
- Un cambio en el registro se traduce en una configuración nueva: se regenera y se instala; no hay que
  tocar la clave.

## Configuración firmada (fase E, 0.3.0)

Sin esto, cada destino nuevo obliga a volver a la shell del nodo. Con esto, la bóveda genera la
configuración, la **firma** y la manda con el verbo `configurar`. Código: `boveda/nodos_config.py` (bóveda),
`boveda/conectores/orden_forzada.py` (verbo en el nodo) y `boveda/conectores/instalar_nodo.py` (instalación).

**Ficheros del nodo.** Todos están junto a la configuración, son de root y no tienen escritura para grupo ni
otros:

- `/etc/boveda/orden-forzada-limites.json`: `{"version": 1, "nodo": "nodo1", "cts": ["220", …], "raices": ["/opt/app", …], "raices_nodo": []}`.
  Lo fija `instalar_nodo.py`. Solo se AMPLÍA (unión), y desde la shell del nodo; el instalador no quita nada. `nodo` es el
  nombre con el que la bóveda configura el nodo (`boveda nodos configurar NODO`): se fija al instalar y no cambia.
  `raices` son las raíces de rutas DE LOS CT; `raices_nodo` las del propio nodo, y van VACÍAS por defecto.
- `/etc/boveda/orden-forzada-firmante`: una línea `allowed_signers`, `boveda-nodos ssh-ed25519 AAAA…`. Es el
  ancla: si ya hay otro firmante, el instalador se niega a cambiarlo. Puede faltar: un nodo sin firmante acepta SSH
  y límites, pero ninguna configuración firmada, y el verbo `configurar` se niega. El firmante se añade después con
  `instalar_nodo.py --firmante-pub`, o con `arranque-proxmox.sh` (desde la 0.4.7 la lee sola del CT; `--firmante-nodos` la da a mano).
- `/etc/boveda/orden-forzada.json.previo`: la configuración anterior (0600), antes de cada `configurar`.

**El verbo.** `configurar nodo` (sin más argumentos). El contenido va por stdin como un envoltorio JSON:

```json
{"contenido": "<la configuración, texto exacto que se firmó>", "firma": "-----BEGIN SSH SIGNATURE-----…"}
```

Topes: contenido 256 KiB, firma 8 KiB, envoltorio 280 KiB. Por encima se corta antes de leer nada más.

**Orden de las comprobaciones.** Nada se escribe hasta pasar todas:

1. Envoltorio con esas dos claves y solo esas, texto UTF-8 y tamaños dentro de los topes (código 2).
2. Límites y firmante presentes y bien formados. Si falta uno, el nodo no acepta nada (código 8).
3. Firma: `ssh-keygen -Y verify -f <firmante> -I boveda-nodos -n boveda-orden-forzada`, con el contenido por
   stdin, sin git. Otra clave, otro espacio de nombres o un contenido cambiado dan código 2.
4. Forma de la configuración: la misma `validar_configuracion` que al cargarla. La `serie` tiene que estar.
5. Límites duros (código 8). Ver abajo.
6. Contador: `serie` mayor que la instalada (código 2).
7. Escritura: copia previa a `.previo`; la nueva, de forma atómica (temporal, fsync y renombrado, modo 0644);
   se vuelve a cargar, y si no carga se restaura la anterior.

**Lista negra (fija, ningún límite la abre).** Se compara por componentes, con comodines (`cron*` cubre `cron.d`):
- en el NODO (`LISTA_NEGRA_NODO`): `/etc/boveda`, `/etc/pve`, `/root`, `/usr/local/lib/boveda`, cron (`/etc/cron*`, `/var/spool/cron`), systemd (`/etc/systemd`, `/lib/systemd`, `/usr/lib/systemd`), `/etc/ssh`, `/etc/sudoers*`, `/etc/profile*`, `/etc/ld.so*`, `/etc/pam.d`, `/etc/passwd`, `/etc/shadow`, `/etc/group`, `/boot`, y (revisión de la 0.3.0, ronda 2) `/etc/logrotate.d`, `/etc/apt`, `/etc/network`, `/etc/init.d`, `/etc/udev`, `/etc/modprobe.d`, `/etc/update-motd.d`, `/etc/sudo.conf`, `/etc/vzdump.conf`, `/usr/local/bin`, `/usr/local/sbin` y (revisión 0.3.0, ronda 3, N-C4) `/run/systemd`, `/etc/default` (lo cargan como shell los init.d, como root), `/etc/rc.local` (se ejecuta como root al arrancar), `/var/lib/dpkg` (sus guiones se ejecutan con apt o dpkg) y `/var/lib/pve-cluster` (la base de pmxcfs). Se mira la ruta tal cual y la RESUELTA (con todos sus enlaces); las entradas sin comodín también se resuelven (en Debian `/lib` es `/usr/lib`);
- dentro de un CT (`LISTA_NEGRA_CT`): el equivalente para cron, systemd, ssh (`/root/.ssh` incluido), sudoers, `profile.d`, `ld.so`, pam, passwd, shadow y group, más las mismas entradas de paquetes, red, arranque y `/usr/local` de arriba, y `/etc/default`, `/etc/rc.local`, `/var/lib/dpkg` y `/run/systemd`. El nodo no ve el sistema de ficheros del CT: aquí solo se compara por forma (sin resolver enlaces).

Una raíz de límites que cae en la lista negra se niega al instalar. Los directorios del sistema que no admiten raíz (`DIRECTORIOS_SISTEMA`) son `/etc`, `/usr`, `/var`, `/lib`, `/bin`, `/sbin`, `/boot`, `/root` y, desde la 0.3.1, `/run`, `/dev`, `/proc`, `/sys` y `/var/lib` (el estado de paquetes y servicios: su raíz abriría `/var/lib/dpkg` y `/var/lib/pve-cluster`). Sus subdirectorios concretos siguen admitidos si no están en la lista negra. Las pruebas cubren: la configuración que intenta escribir sus propios límites, el firmante, `/etc/pve/priv/authorized_keys` o `/etc/cron.d/x` (también con `..` y con enlaces), y un registro en zona bloqueada.

**Raíces (`raiz_valida`).** Una raíz no puede ser un directorio del sistema (`/etc`, `/usr`, `/var`, `/lib`, `/bin`, `/sbin`, `/boot`, `/root`), ni un padre de uno de ellos o de una entrada concreta de la lista negra (`/`, `/usr/local`, `/var/spool`…). Solo se admiten subdirectorios concretos (`/etc/postfix`, `/etc/ssl/private`). En el nodo, la raíz se mira también RESUELTA: un enlace que lleva a `/etc` no vale. Vale igual para las raíces de los CT y las del nodo: el root de un CT también es root. Las raíces por defecto del guion son `/opt,/srv` (desde la 0.4.1; antes también `/etc/postfix` y `/etc/ssl/private`). Un destino bajo `/etc` se añade con `--raices`, explícito.

**Comprobación en cada operación sobre el nodo.** `leer` y `escribir` con objetivo `nodo` no confían en lo que había al configurar. Antes de lanzar ningún guion, miran el disco de ese momento: cada componente de la ruta DADA (desde `/`) se mira con `lstat` y ninguno puede ser un enlace, ni siquiera uno intermedio que apunte dentro de la raíz (revisión 0.3.0, ronda 3, N-C2; `tests/test_031_nodo_enlaces.py`); la ruta RESUELTA sigue dentro de una raíz del nodo; ni ella ni la ruta caen en la lista negra; y cada componente es de root, no es un enlace y no es escribible por grupo u otros (un directorio con sticky, como `/tmp`, sí vale). Un enlace o un directorio puesto después de `configurar` se niega (`tests/test_escritura_nodo_enlace_tardio.py`). Queda una ventana de microsegundos entre esta comprobación y el guion; el guion vuelve a mirar el último componente por descriptor.

**Límites duros.** El CT tiene que estar en `cts`. Cada ruta (`ficheros`, `directorios_compose`, rutas de
contenedores, `nodo_ficheros`, `postfix_mapa`, `registro`, `cerrojo`) empieza por una de las `raices` seguida de
`/`, y no lleva `..`, `//` ni es relativa. Desde la 0.5.6, una carpeta de `directorios_compose` puede ser también
la raíz misma: `/root` no puede ser raíz, así que un compose en `/root/n8n-docker` necesita la raíz `/root/n8n-docker`.
Un fichero sigue teniendo que colgar de una raíz. En las rutas que el nodo ve, la ruta RESUELTA también tiene que quedar
dentro de una raíz: un enlace que sale de ella no pasa. `ruta_binarios` solo puede apuntar a directorios del
sistema. `registro` va dentro de los límites: si no, sería un «añadir a cualquier fichero» como root.

**El contador (`serie`).** Es un entero no negativo DENTRO del contenido firmado. El nodo acepta solo una `serie`
mayor que la instalada, así que una firma vieja reenviada no vuelve a valer. La bóveda la genera como
`max(última + 1, milisegundos desde 1970)`, y lo guarda en `BOVEDA_ESTADO/series-nodos.json`. Si se pierde ese
fichero, la serie vuelve a crecer desde el reloj; si solo retrocede el reloj, la serie sigue creciendo desde la última.
Pero si pasan las **dos cosas a la vez** (se pierde el estado y el reloj va atrasado), la serie nueva puede quedar por
debajo de la instalada en el nodo: el nodo la rechaza (código 2) hasta que el reloj pase de la última serie. Es un
bloqueo, no una brecha: lo fija `test_sin_estado_y_con_el_reloj_atrasado_la_serie_puede_bajar` en `tests/test_rotacion.py`,
y el procedimiento de recuperación está en `docs/ROTACION.md`. Un cerrojo `.orden-forzada.lock` (flock) impide que dos
envíos se pisen entre la comprobación y la escritura.

**Registro.** Una línea como `op=configurar objetivo=nodo args=- resultado=ok serie N huella H[:16]`. Nunca el
contenido ni la firma.

**Clave de firma (bóveda).** `firma-nodos.age` está cifrada para la identidad y para la de rescate
(`boveda nodos cifrar-pendiente --destinatario … --destinatario …`), y `firma-nodos.pub` es su pública. Para
firmar hace falta la identidad: la clave en claro va a un fichero de 0600 en `/dev/shm` (tmpfs), que se
sobrescribe y se borra al acabar, y si `/dev/shm` no es tmpfs no se firma. Desde la línea de órdenes:
`boveda nodos configurar NODO --host H --clave K --known-hosts F [--datos DIR] [--solo-mostrar]`. La identidad
llega por `SOPS_AGE_KEY_FILE` o `SOPS_AGE_KEY`. El transporte es el mismo `Orden` de siempre (`ssh` con la clave
de la bóveda y `BatchMode`), y la respuesta se valida: tiene que ser `serie N huella H`.

**Nombre del nodo.** La configuración lleva `nodo`, y el nodo acepta solo la que dice el suyo (`limites.nodo`). Así un envoltorio firmado para A no vale en B, aunque la firma sea buena y la serie mayor (código 2, «es para otro nodo»).

**Instalación en el nodo** (root, idempotente, `--raiz` solo para pruebas). Las operaciones de rotación van aparte, de una en una: `--reemplazar-firmante F`, `--anadir-firmante F` y `--retirar-clave-ssh HUELLA` (`docs/ROTACION.md` §2.2 y §3.4). Solo cambian el firmante o las líneas de esa clave: no tocan límites, configuración ni serie, y dejan rastro en syslog con huellas:

```
python3 -I <fuente>/boveda/conectores/instalar_nodo.py --clave-pub F --firmante-pub F --ip-boveda IP \
    --ct A[,B…] --raices R1[,R2…]
```

Instala `orden_forzada.py` en `/usr/local/lib/boveda/`, los límites (unión), el firmante, una configuración
inicial vacía con `serie` 0 (solo si no hay ninguna) y la línea de `authorized_keys` de root
(`command=…,restrict,from="IP"`). Solo toca esa línea: las demás, tal cual. Si la configuración instalada no cabe
en los límites nuevos, no escribe nada.

**Clave SSH en `authorized_keys`.** Cualquier línea de clave con el MISMO blob se sustituye por la línea restringida, esté como esté (sshd usa la primera coincidencia). Los comentarios no se tocan. Si `/root/.ssh/authorized_keys` es un enlace, solo se sigue si apunta literalmente a `/etc/pve/priv/authorized_keys` (el destino de Proxmox), y se escribe en ese destino por renombrado; otro enlace se niega. Si pmxcfs no admite la escritura (sin quórum, por ejemplo), el fallo sale con un mensaje claro, sin traza, con código 2, y se deshace lo que esa misma ejecución había escrito: los límites, el firmante y la orden no quedan a medias (N7; `tests/test_031_nodo_rotacion.py`, con dobles). Sin probar contra pmxcfs real: el renombrado sobre `/etc/pve` no está comprobado en un nodo.

**Un nodo sin esto** (la configuración fija de hoy, sin límites ni firmante) sigue funcionando igual. El verbo
`configurar` se niega, con código 8.

## CT y VM, «todos menos los excluidos» (0.5)

**Límites.** `cts` puede ser la lista de antes o `"todos"`: cualquier CT o VM de ESTE nodo menos los de `excluidos`
(el CT de la propia bóveda siempre; `arranque-proxmox.sh` lo añade). Los límites solo se amplían desde la consola
(`instalar_nodo.py --ct todos --excluir N,M`): una lista pasa a «todos», «todos» no vuelve a lista. Raíces por
defecto (decisión D2): `/opt`, `/srv`, `/etc/postfix` y `/etc/ssl/private`.

**Qué guest es.** En cada operación, no solo al configurar: si existe `/etc/pve/lxc/ID.conf` es un CT de este nodo;
si existe `/etc/pve/qemu-server/ID.conf`, una VM. En un clúster esos directorios son los del nodo local, así que un
guest de otro nodo se rechaza (2). `pve` en los límites cambia ese directorio: solo para las pruebas.

**VM por el agente de QEMU.** `qm guest exec ID --timeout T --pass-stdin 1 -- timeout -k 5 N [docker exec -i C] sh -c
ARRANQUE _ LARGO ARG…`, con el guion **por stdin**, delante de la entrada (0.5.2). El arranque lee con `dd` exactamente
`LARGO` bytes, comprueba que llegaron todos (si no, sale con 6 sin ejecutar nada) y los ejecuta con los argumentos;
lo que queda en stdin es la entrada del guion. Motivo: en nodo5, un argumento de 5.000 caracteres hace fallar `qm guest
exec` («QEMU guest agent is not running», y el agente queda colgado un rato), y el guion de escribir mide unos 5.000.
Ensayado en nodo5 (PVE 9.2, qga 10.0, 2026-11-26):

| | |
|---|---|
| Respuesta | JSON con `exitcode`, `exited`, `out-data`, `out-truncated` (y `err-data` solo si hubo error) |
| Entrada y salida | 1 MiB enteros en las dos direcciones; con 20 MiB de salida ya no devuelve JSON |
| Código de salida | El del guion |
| `--timeout` | Devuelve solo `{"pid": N}` y **el proceso sigue vivo dentro**: por eso va `timeout -k 5` dentro de la VM |
| argv | Literal, sin shell: los datos siguen yendo como parámetros posicionales |
| Largo de un argumento | 500 caracteres pasan; 5.000 fallan con «QEMU guest agent is not running» (rc 255) |

Un sobre sin `exited` o sin `exitcode`, o que no es JSON, es un fallo (4); `out-truncated` o más de 1 MiB, código 5.
Solo VM Linux con el agente instalado y activado (Options → QEMU Guest Agent). La web dice cómo activarlo.

## Modo máquina (0.7.1): el receptor de un destino

El mismo programa, instalado en una máquina que no es Proxmox (`docs/DESTINOS.md`). Lo marca el fichero de límites:
`{"version": 1, "modo": "maquina", "nodo": NOMBRE, "raices": [...]}` (solo esas claves). Lo instala
`instalar_nodo.py --maquina` desde el programa de alta, siempre como root.

- **Objetivos.** Las operaciones de servicio (`leer`, `escribir`, `recrear`, `reiniciar`, `probar`…) van a `local`,
  sin `pct` ni `qm`. Las del propio receptor (`inventario`, `cerrojo_*`, `configurar`, `postfix_recargar`) siguen
  con `nodo`. Un número, o `nodo` para una operación de servicio, se rechaza; en un nodo de Proxmox, `local` también.
- **Configuración.** La firmada lleva una entrada `maquina` con la forma de un CT (ficheros, contenedores, compose,
  unidades); no hay CT ni `nodo_ficheros`. Todo fichero y carpeta de compose ha de estar dentro de las raíces, con la
  ruta resuelta comprobada; las rutas dentro de un contenedor se comprueban por forma.
- **Lista negra** (`LISTA_NEGRA_MAQUINA`): la de un CT más `/etc/boveda`, `/usr/local/lib/boveda`, `/boot`,
  `/home/*/.ssh`, `/etc/pve` y `/var/lib/pve-cluster`; y un componente `.ssh` o `.gnupg` en cualquier parte de la
  ruta, la dada o la resuelta.
- **Dueños.** El fichero final puede ser de cualquiera (el `.env` de un servicio suele ser de su usuario); los
  directorios hasta él, de root.
- **`inventario`** devuelve `{nodo, modo, receptor, docker, contenedores}` (`docker ps -a`), sin valores.
- **Cerrojo**: `/run/lock/boveda.lock`.
- **Retirar**: `instalar_nodo.py --retirar-clave-ssh HUELLA` puede dejar `authorized_keys` vacío en una máquina (en un
  nodo se niega, para no dejarlo sin acceso).
- **`ssh_usuarios`** (0.7.3, opcional): `["git", …]` en los límites, que solo pone la persona en la máquina
  (`instalar_nodo.py --ssh-usuario`, o el campo del alta). Son los usuarios en cuyo `authorized_keys` la bóveda puede
  poner las líneas de sus secretos de tipo clave SSH (`autorizar`). Se suman, como las raíces. En la configuración
  firmada, `maquina` (o un CT) lleva `"autorizadas": {USUARIO: ["boveda:<secreto>", …]}`, y cada usuario tiene que
  estar en los límites.

Probado contra un `sshd` real (ensayo de la 0.7.1): la clave no da `id` ni `cat`, ni pty, ni reenvío (`-W`), ni lee
`/etc/shadow` o escribe `authorized_keys` aunque se pidan como `leer`/`escribir local`.

### Kubernetes (0.15.0)

Los límites de una máquina pueden llevar `"kubernetes": {"espacios": ["tienda"] o "todos", "kubeconfig": RUTA}`; los fija el alta. Entonces una
ruta `/kubernetes/ESPACIO/SECRET` no es un fichero: la atiende `kubectl`, en `leer`, `escribir`, `leer_adoptar`, `buscar`, `vivo` y
`huellas_copias`. Para escribir o reiniciar, la ruta tiene que estar además en `maquina.ficheros` y en `maquina.kubernetes` (ruta → servicio) de la
configuración firmada.

- El espacio se compara con los límites en **cada** operación. `kube-*` no vale nunca.
- El valor va a `kubectl` por stdin. En su orden solo hay nombres, y de su error solo se dice la clase: podría repetir un valor.
- Se manda un parche con las claves que cambian y el `resourceVersion` de lo leído: si alguien lo tocó entre medias, lo rechaza la API (código 7).
- La copia de antes va a `/etc/boveda/copias-kubernetes/` (0700; cada una, 0600; las dos últimas), no a otro `Secret`.
- `kubectl` corre con el kubeconfig de los límites, que en k3s administra el clúster entero: la barrera es esta orden, no Kubernetes. Si quieres
  otra, da un kubeconfig de una cuenta que solo pueda con esos espacios.

## Qué NO cubre

- **VM sin agente.** Sin el agente de QEMU el nodo no puede entrar en la VM. Se puede declarar como máquina con
  nombre, por ssh (`docs/MAQUINAS.md`).
- **`leer_adoptar` lee valores.** Decisión D6: cualquier fichero dentro de las raíces, para adoptarlo. Una bóveda
  comprometida puede leer así lo que haya en esas carpetas de cualquier guest no excluido.
- **`huellas_copias` es un oráculo.** Quien maneje la bóveda puede preguntar si un valor concreto está en algún sitio.
  Solo responde con huellas de valores enteros (no subcadenas), con un tope de 2000 por petición, y queda en el
  registro del nodo.
- **Lo que la clave puede leer.** Los ficheros listados (con sus secretos) se pueden leer con `leer`.
  La orden limita QUÉ se puede tocar, no impide leer lo que se toca. Por eso la configuración es la lista
  exacta y no un prefijo.
- **Un CT comprometido.** Dentro de un CT, el atacante ya tiene root en ese CT: la orden no lo protege.
  Protege al nodo y a los demás CT. El cliente solo valida lo que puede comprobar (formato, tope,
  coincidencia de huella).
- **Serialización de escrituras.** `escribir` detecta cambios concurrentes (huella previa) pero no los
  impide; el cerrojo es del motor (paso 2d).
- **Root del nodo.** Quien tenga root en el nodo puede editar la configuración o `authorized_keys`. La
  orden es una barrera para la clave, no para el operador.
- **Procesos que el CT deje tras una orden.** `correr_con_tope` mata el proceso directo; un hijo que se
  quede fuera del grupo puede seguir corriendo.
- **Reintentos y colas.** Una operación fallida no se reintenta: lo decide el llamante.
- **`recrear` siempre fuerza** (`--force-recreate`, regla 4). El desplegador de hoy solo fuerza en
  `--reiniciar`: el cambio se mide en el paso 10, sin paridad de rastro y con paridad de contenido.
- **Límites globales, no por CT.** Una raíz vale para cualquier CT del nodo. Un CT con la raíz de otro CT
  pasaría los límites. Las rutas que están DENTRO de un CT no las ve el nodo: se comprueban por forma (raíz,
  `..`), no por su contenido.
- **La clave de firma pasa por RAM en la bóveda.** Para firmar, `ssh-keygen` necesita un fichero: va a `/dev/shm`
  (tmpfs). Python no puede borrar la copia que `pyrage` devuelve como `bytes`. El guion de arranque ya NO genera
  la clave de firma (la crea el asistente, cifrada); una pendiente que exista por otra vía sí está en disco hasta cifrarla: se sobrescribe antes de borrar, sin garantía en copia en escritura.
- **La prueba funcional es HTTP de loopback.** La orden no hace peticiones fuera del CT; quien la define
  tiene que apuntar a un servicio que escuche en el propio CT.
