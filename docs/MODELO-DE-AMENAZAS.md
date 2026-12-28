# Modelo de amenazas

Este documento dice qué protege la bóveda, qué no, y dónde están las claves en claro. Es la versión 0.3.1 (lo que hay en `main` tras la 0.3.0 y la ronda 3, más la 0.3.1 de este documento).
Lo que aquí se dice como «no protegido» no se arregla con más código: es el precio del diseño y hay que
aceptarlo o cambiar el diseño. Lo que aún no se ha probado en una máquina real está marcado al final.

Cuando un límite depende de una prueba, se cita: si la prueba no existe, el límite no está verificado.

## 1. Qué se protege

- **Los valores de los secretos**, cifrados en el repo de datos con sops y age. Un repo copiado sin la identidad no
  revela valores.
- **El acceso a los nodos.** La bóveda entra a cada nodo con una clave SSH que solo puede ejecutar la orden
  forzada, desde la IP que el nodo midió al instalarla, y solo sobre lo que la configuración del nodo declara. Con
  DHCP (el valor por defecto del guion) esa IP es la de ese día: conviene una IP fija o una reserva en el DHCP.
- **La configuración de los nodos.** Un nodo solo acepta una configuración firmada por la bóveda, dentro de sus
  límites duros, y más nueva que la anterior.
- **Las versiones.** Una versión se instala solo si su etiqueta está firmada por una clave del firmante fijado
  en la instalación.
- **La entrada a la web.** Solo llega por `tailscale serve` (sin funnel), con una lista de logins permitidos
  (`BOVEDA_LOGINS`); la instalación inicial usa un código de un solo uso.

## 2. Actores

| Actor | Qué puede | Cubierto por |
|---|---|---|
| Alguien fuera de la tailnet | Nada, si la web solo escucha en loopback y el funnel está apagado | `tailscale serve` sin funnel; `BOVEDA_ESCUCHA=127.0.0.1` |
| Un login de la tailnet que no está en `BOVEDA_LOGINS` | Nada de la web | Comprobación de login en cada petición |
| Una persona que solo propone (0.13.0) | Ver nombres, dónde se usa cada secreto y mandar propuestas; ningún valor. Desde la 0.14.0, mandar en una propuesta un valor que ella ya conoce | El papel, mirado en cada petición (`boveda/roles.py`); su sesión no puede tener la identidad. El valor que manda queda cifrado con las claves públicas del vault de servicios (`boveda/valor_enviado.py`) hasta que se cierra la propuesta, y nada le dice si ya estaba. No cubierto: que mande un valor malo a propósito; quien aprueba puede verlo antes. Quien controle el servidor lo ve al llegar, igual que uno que se pega al guardar |
| Una persona que aprueba (0.13.0) | Ver y cambiar valores y entregarlos a las máquinas ya conectadas; no dar permisos, ni versiones, ni máquinas nuevas | Lo mismo, con su propia frase (`boveda/llaves.py`). Lo que mira queda en la actividad |
| Quien intercepta el enlace de una invitación, antes de que se use | Quedarse con ese papel y, si no es el de proponer, con la llave de la bóveda | Un solo uso, 4 horas; queda un aviso. No cubierto: por dónde lo mandes |
| Quien copia el repo o las copias de seguridad | Ver el cifrado, las huellas (con pimienta) y la clave de firma cifrada | Cifrado con identidad y rescate; pimienta y `.ssh` fuera de los trabajos de copia que existían al ejecutar el guion (§6) |
| Quien tiene root en el CT de la bóveda | Casi todo (§3) | No cubierto |
| Quien tiene root en un nodo | Todo lo del nodo, también la configuración y `authorized_keys` | No cubierto: la orden es barrera para la clave, no para el operador |
| Quien roba la clave SSH de los nodos | Lo que la orden forzada permite, desde la IP de la bóveda | `from=`, `restrict`, orden forzada, límites duros, lista negra |
| Quien roba esa clave y llega a un servidor de Kubernetes (0.15.0) | Leer los `Secret` de los espacios dados en el alta, escribir los de la configuración firmada y reiniciar lo que los usa | Lo mismo, y `kube-*` vetado. No cubierto: con `todos`, son todos los demás espacios |
| Quien roba la clave de firma de las versiones | Firmar versiones maliciosas | Solo en instalaciones que aún confían en esa clave (ver `docs/ROTACION.md` §1) |
| Web comprometida (uid `boveda`) frente al ayudante | Pedir `instalar_version`, `volver_version` y `reiniciar_boveda` con cualquier etiqueta que la web vea; escribir en `descargas/` (clon, `bundles/`, `paquetes/`) | Socket con una lista cerrada de verbos y `SO_PEERCRED` (solo `boveda` o root). Root no lee el clon: copia `descargas/bundles/<etiqueta>.bundle` y trae la etiqueta de esa copia (N-C3). `instalar.sh` verifica la firma contra el firmante fijado. La política del suelo (abajo). Pruebas: `test_una_configuracion_plantada_en_el_clon_no_se_ejecuta_como_root`, `test_root_no_lanza_upload_pack_ni_abre_el_clon`. No cubierto: que pida una versión **firmada y vulnerable** que esté por encima del suelo (ver la política); que bloquee el servicio |

**Política de la versión mínima (0.3.1).** Cada versión declara en `empaquetado/version-minima` la más antigua a la que
la web puede volver. Lo que la web puede pedir, en la práctica:

- **Instalar** cualquier etiqueta firmada por el firmante fijado, igual o por encima del suelo.
- **Volver** a una versión ya instalada y verificada, igual o por encima del suelo.
- **Bajar por debajo del suelo** no lo hace la web: solo `boveda-ayudante volver vX.Y.Z` en la consola.

El suelo (`/etc/boveda/version-minima`) sube al máximo entre lo que había y la mínima declarada, y nunca baja desde la
web. Toda versión que arregle un fallo de seguridad sube su propia mínima antes de firmarse (`docs/FIRMA.md`); una prueba
de la CI (`tests/test_031_ayudante.py` y `tests/test_031_cierre.py`, con `tests/regla_version_minima.py`) comprueba que la regla se cumple. Lo que la
política **no** cubre: una versión firmada, por encima del suelo, con un fallo que no tenga arreglo en una mínima más
alta. Una web comprometida puede volver a ella. El suelo acota la vuelta atrás; no la impide.

## 3. Las claves en claro, y qué contienen

Cada clave que la bóveda usa, dónde está y qué abre. «En claro» quiere decir sin cifrar en disco.

| Clave | Dónde | Cifrada | Quién la puede leer | Qué abre |
|---|---|---|---|---|
| Identidad `humano` | `humano.age` | Sí, con frase (scrypt) | El usuario de la bóveda, con la frase | Todos los secretos del repo de datos |
| Identidad, mientras está desbloqueada | Memoria del proceso web | No | Root del CT; el mismo usuario del proceso | Todo lo anterior |
| Clave de rescate | Fuera de la máquina (se enseña una vez) | Es la clave | Quien la guarde | Todo lo anterior |
| Clave SSH de los nodos | `/var/lib/boveda/.ssh/id_ed25519_nodos` | **No**, 0600 | El usuario de la bóveda y root | La orden forzada de cada nodo, desde la IP del CT |
| Clave de firma de configuraciones | `firma-nodos.age` | Sí, para identidad y rescate | Quien tenga la identidad | Firmar configuraciones de nodo |
| Pimienta de las huellas | `/var/lib/boveda/pimienta-huellas` | **No**, 0600 | El usuario de la bóveda y root | Comprobar valores candidatos contra `vault/huellas.json` |
| Clave de firma de las versiones | Portátil del dueño | Sí, con frase o llave física | El dueño | Firmar versiones (no está en el CT) |

**Lo que contiene cada una, con franqueza:**

- **La clave SSH de los nodos** en claro es la más expuesta. Sirve para cualquier operación declarada en la
  configuración de los nodos que la bóveda gestiona: leer los ficheros listados, escribirlos, reiniciar las
  unidades listadas. Lo que la protege son los límites (§4), no el cifrado. Cifrarla para la identidad y cargarla
  en un agente al desbloquear mejoraría muy poco: el root del CT ve la identidad y el agente a la vez.
- **La identidad**, mientras la bóveda está desbloqueada, vive en un `bytearray` del proceso web y se pasa a los
  procesos hijos (`sops`, `ssh-keygen`) por el entorno. Python no puede borrar las copias inmutables que crea al
  convertirla. Quien pueda leer la memoria del proceso o su entorno tiene la identidad.
- **La pimienta** en claro no abre secretos. Sirve para que las huellas de `vault/huellas.json` no permitan probar
  valores candidatos sin la pimienta. Con la identidad se regenera.
- **La clave de firma de nodos** se abre en memoria solo al firmar. Para `ssh-keygen -Y sign` pasa por un fichero en
  `/dev/shm` (tmpfs) de 0600 que se sobrescribe y se borra. Si `/dev/shm` no es tmpfs, no firma. Las copias de
  `pyrage` tampoco se pueden borrar.

**El estado.** `BOVEDA_ESTADO`, con `firma-nodos.pub` y `firma-nodos.age`, lo escribe el uid `boveda`, no root. Las órdenes
  que lo tocan (`boveda nodos rotar-firma`, `huellas regenerar`, `kit --salida`) se niegan si las lanza otro usuario, y el
  mensaje dice cómo lanzarlas con `runuser -u boveda` (`docs/ROTACION.md`, §0.1).

**Quien tiene root en el CT ve los secretos al desbloquear.** Es la frase honesta del modelo. Mientras la bóveda está
desbloqueada, el root del CT puede leer la identidad de la memoria del proceso y, con ella, todo el repo. Ningún
cifrado de disco ni de clave SSH cambia eso. El control real es que el CT sea de la bóveda y nada más, y que nadie
tenga root sin necesidad.

## 4. Qué protege cada límite del nodo

Una petición llega al nodo por SSH con la clave de la bóveda. Cada capa cierra una parte de lo que la clave podría hacer:

- **`from="<IP>"`** (en `authorized_keys` de root). Solo acepta la conexión desde la IP de la bóveda. La IP la mide el
  nodo, no lo que dice el CT: con IP fija, la de `pct config`; con DHCP, la del espacio de red del CT, leída desde el
  nodo. Protege de quien robe la clave y la use desde otra máquina. **No** protege de quien esté en esa IP: un atacante
  con la clave y acceso a la red del CT usa las demás capas.
  `tests/test_instalar_nodo_ip.py` cubre que una IP con saltos de línea, comillas o zona no deja una línea ajena.
- **`restrict`**. Desactiva pty, reenvío de puertos y de agente, X11, `environment=` y los ficheros de usuario. Una
  sesión no puede abrir un túnel ni pedir terminal.
- **`command=` (la orden forzada)**. La clave no abre shell. Sshd ejecuta solo `orden_forzada.py` con la ruta de su
  configuración como argumento. Lo que el cliente envía (`SSH_ORIGINAL_COMMAND`) se valida antes de que se ejecute
  nada: caracteres permitidos, operación de la tabla, número y tipo de argumentos, objetivo dentro de la
  configuración. Las comillas, `$`, `;`, `|`, tuberías y saltos de línea se rechazan.
- **Escritura por renombrado**, con huella previa y comprobación del inodo. Un fichero que cambió desde la lectura no
  se sustituye (código 7). Un destino que es un enlace simbólico se rechaza.
- **Límites duros** (`/etc/boveda/orden-forzada-limites.json`, de root, fijado al instalar). Dicen qué CT y qué
  raíces de ruta puede tocar la configuración. Solo se amplían desde la consola del nodo; el instalador no quita nada.
  Una raíz no puede ser un directorio del sistema ni el padre de uno (`/etc`, `/`, `/usr/local`…). Al dar una ruta, ningún componente de la ruta **dada** es un enlace (tampoco uno intermedio
  dentro de una raíz; N-C2, cerrado en la 0.3.1), la ruta resuelta sigue dentro de una raíz, ni ella ni la ruta caen en la
  lista negra, y cada componente es de root. Dentro de los CT la comprobación es la de la configuración firmada.
- **Registro.** Una línea por operación, con la orden, el objetivo, los argumentos y el resultado. Nunca contenidos ni
  valores: no pasan por argumentos.

**Lo que esto significa en la práctica.** Con la clave robada desde fuera de la IP del CT, no se hace nada. Desde la IP
del CT, la clave solo ejecuta las operaciones de la configuración, sobre sus ficheros, y no puede abrir una shell ni
escribir en cron o en `/etc/systemd` ni en `/run/systemd`: esas rutas están en la lista negra, y `/run` no se admite
como raíz (N-C4, 0.3.1). **Eso depende de las raíces que la configuración pida.** Con raíces de la aplicación, la clave no
llega a la shell. Pero el nodo aún admite raíces del sistema como `/proc/sys/kernel`, `/usr/sbin` o `/etc/kernel/postinst.d`,
y no veta `/proc`, `/sys`, `/dev` ni `/usr` enteros (B3, 0.3.2): con una de esas raíces, la frase de arriba no vale. **Sí puede leer** los ficheros listados: la orden limita QUÉ se puede tocar, no impide
leer lo que se toca, porque la bóveda necesita leerlo para parchear.

## 5. Qué no se protege

- **El root del CT.** Ve la identidad al desbloquear y con ella todo el repo. Ver §3.
- **El root del nodo.** Puede editar la configuración, `authorized_keys` y el firmante. La orden es una barrera para la
  clave, no para el operador.
- **Un CT comprometido.** Quien controle el CT tiene la clave SSH y, si la bóveda está desbloqueada, la identidad. La
  orden protege al nodo y a los demás CT, no al propio CT.
- **El diario de HEAD (M1).** `huellas regenerar` confía en el diario del estado (`repo-propio`, `repo-head`). Quien pueda
  escribir en el estado puede falsificarlo, y la orden no añade protección frente a eso.
- **Los ficheros listados.** `leer` devuelve su contenido, con sus secretos, a quien tenga la clave. Esto es necesario
  para el diseño y no se puede quitar sin cambiarlo.
- **Un límite global.** Una raíz vale para cualquier CT del nodo. Un CT podría tocar una raíz que es de otro CT. Las
  rutas dentro de un CT no las ve el nodo: se comprueban por forma, no por contenido.
- **La clave de firma de las versiones en el portátil del dueño.** Si se roba, se firman versiones que las instalaciones
  que aún confían en ella instalarán. El procedimiento de revocación está en `docs/ROTACION.md` §1; no limpia lo ya
  instalado.
- **La disponibilidad.** La bóveda bloqueada tras un reinicio no firma ni despliega (§7). Un atacante con acceso a la
  web puede bloquear el servicio, no abrir los secretos.
- **Concurrencia.** `escribir` detecta cambios concurrentes con la huella previa, pero no los impide. El cerrojo del
  motor es el que serializa.
- **Metadatos.** Los nombres de los ficheros, los CT, los servicios y los nodos aparecen en la configuración y en el
  registro. El registro no lleva valores, pero sí esos nombres.
- **Copias en escritura y tmpfs.** `shred` y el borrado no garantizan nada en ZFS, en tmpfs ni en sistemas con copia
  en escritura. El borrado de claves sobrescribe y elimina, sin más garantía.
- **La cabecera de Tailscale.** La web identifica al usuario por `Tailscale-User-Login`. Solo es fiable si la petición
  llega por `tailscale serve`, que la pone. **Esto no está probado con Tailscale real** (§8).

- **El canal de agentes en la red local (0.11.0).** Es el único puerto de la bóveda que no está en `127.0.0.1` ni en la tailnet. Con
  TLS, solo la API y solo para las máquinas de la lista. Lo que queda al descubierto si alguien se lleva un testigo y llama desde su
  máquina son los nombres de los secretos, dónde se usan y la opción de proponer; ningún valor. Un fallo en el propio servidor TLS sí
  estaría en el proceso de la web, que es el que tiene la identidad cuando está desbloqueada: por eso se cierra si no se usa.

## 6. Dónde está la identidad mientras la bóveda corre

- Desbloqueada: en memoria del proceso web (`bytearray`), y en el entorno de los hijos mientras dura su orden.
- Bloqueada (tras un reinicio, o si caduca la sesión): fuera de memoria. Cualquier orden que la necesite falla.
- En el disco: solo cifrada (`humano.age`).

El guion de arranque excluye de las copias del servidor `copias` la pimienta y `.ssh`. No excluye `humano.age`, que va cifrado.
**Solo en los trabajos de copia que existen cuando se ejecuta el guion.** Un trabajo creado después, o un `vzdump`
lanzado a mano, sí se las lleva: hay que añadir esas dos exclusiones al trabajo nuevo, o volver a ejecutar el guion
(es idempotente y conserva las exclusiones que haya).

## 7. Qué cambiaría un agente de claves (ssh-agent) en la 0.4

Un agente cargaría la clave SSH de los nodos al desbloquear, cifrada en disco para la identidad. Lo que cambia:

- **Gana:** la clave SSH deja de estar en claro en el disco del CT. Una copia del disco o un robo del disco no basta.
- **No gana:** frente al root del CT, que ve el socket del agente y la memoria. Un agente no es una frontera contra quien
  ya tiene la identidad.
- **Pierde disponibilidad:** tras un reinicio, la bóveda está bloqueada hasta que alguien la desbloquee en el navegador.
  Los despliegues programados y las rotaciones fallan hasta entonces. Hay que decidir antes, y por escrito, qué hace la
  bóveda bloqueada: avisar, no fallar en silencio. Un fallo mudo en un despliegue programado es lo que se quiere evitar.
- **Añade superficie:** un socket nuevo (`SSH_AUTH_SOCK`), con su propio control de permisos, y la clave viva en memoria
  durante más tiempo.

Antes de la 0.4 hay que decidir: qué hace la bóveda bloqueada, cómo se avisa, y quién puede usar el socket. Sin esas
tres respuestas, la 0.4 no se publica.

## 8. Lo que no se ha probado todavía (0.3.1)

Estas partes están diseñadas y con pruebas en el repo, pero no se han comprobado en una máquina real. Cada una tiene
un plan de validación que se hace antes de decir que la 0.3.0 funciona en producción:

- **Tailscale real**: el formato de `tailscale serve status --json`, el flujo de aprobación del equipo, y que
  `tailscale serve` sustituye una cabecera `Tailscale-User-Login` falsa. La prueba con dos cuentas y un cliente que
  envía la cabecera ajena es la que importa; una prueba feliz no vale.
- **El guion de arranque en un nodo Proxmox real**: `pct create`, la IP medida con `lxc-info` y `nsenter`, las
  exclusiones de copia con `pvesh`, y la escritura de `authorized_keys` en `/etc/pve` (pmxcfs), al que apunta el enlace de root.
- **La orden forzada firmada contra un nodo real**, con una configuración real.
- **La migración 0.2.x → 0.3.0** en una instalación con datos.

Las pruebas de este repo usan `ssh-keygen`, `git` y `instalar.sh` de verdad, pero con dobles de `pct`, `pvesh`,
`pveam` y `tailscale`. Lo que pasa con ellos no se da por comprobado en un nodo.

## 9. Revisiones

La 0.3.0 tuvo tres rondas de revisión de seguridad independiente. Se
cerraron los hallazgos altos de las dos primeras, con sus pruebas. La tercera (2026-11-17) la dio por firmable: no deja
críticos ni altos.

La 0.3.1 trae lo que la tercera pidió para esa versión, con pruebas y mutantes (`tests/mutantes.d/031-ayudante.py`):

- **N-C1** (la regla de la versión mínima): comprobada por `tests/test_031_ayudante.py`, en el repo y en árboles de juguete.
- **N-C3** (root lee un repo que escribe la web): cerrado. Root trae la etiqueta de un `git bundle` copiado; no lee el clon.
- **N-C6** (pruebas sin hacer): el suelo mal formado y la comparación de versión de las ruedas tienen prueba.
- **Documentación** (puntos 4 a 6 de la sección 5 del informe): listas negras separadas, `/run` y el actor de la web.
- **Rotación** (`docs/ROTACION.md`): la clave de firma de los nodos, la pimienta de las huellas y el kit de recuperación
  tienen orden de consola. Con pruebas. Las órdenes que escriben el estado se niegan si no las lanza su dueño, el uid
  `boveda` (M2).

La cuarta ronda la dio por firmable con tres condiciones, cerradas aquí: la regla
sin erratas (M3), el usuario de las órdenes de consola (M2) y `huellas regenerar` con HEAD propio, cerrojo y git desarmado
(M1). También B2 (`instalar_nodo.py`). Lo que queda (B1 y B3 a B6) va a la 0.3.2, listado en el `CHANGELOG.md`.

Cerrados en la 0.3.1 (lado del nodo, con pruebas y mutantes en `tests/mutantes.d/031-nodo.py`):

- **N-C2** (enlace intermedio en la comprobación del nodo): cada componente de la ruta dada se mira con `lstat`; un enlace
  en cualquier punto se niega, aunque su destino quede dentro de la raíz (`tests/test_031_nodo_enlaces.py`).
- **N-C4** (`/run`, `/dev`, `/proc`, `/sys`, `/var/lib` como raíz; `/run/systemd`, `/etc/default`, `/etc/rc.local`,
  `/var/lib/dpkg`, `/var/lib/pve-cluster` en la lista negra): cerrado en la 0.3.1 (`tests/test_031_nodo_raices.py`).
- **N-C5** (la salida del guion y la URL de aprobación de Tailscale): la salida de los `en_ct` pasa por un filtro, y la URL
  se imprime solo con la forma exacta de un enlace de aprobación (`tests/test_031_nodo_guion.py`).
- **N7** (`OSError` al escribir `authorized_keys` en pmxcfs): error claro, sin traza, con código 2, y deshacer de lo escrito
  en esa ejecución (`tests/test_031_nodo_rotacion.py`, con dobles). Sin pmxcfs real: no está probado en un nodo.

Los puntos de la sección 8 siguen sin probarse en una máquina
real.
