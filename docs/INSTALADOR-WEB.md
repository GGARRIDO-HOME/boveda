# Instalador y operación desde la web (0.3.0)

Objetivo del dueño: que alguien que no use la consola pueda instalar, configurar, actualizar y operar
la bóveda entera desde una web.

Este documento es el **contrato** para construirlo por fases en paralelo. Cada fase tiene su rama y
su PR, y no toca lo que es de otra fase.

## 1. Reglas que no se rompen

1. **La web nunca tiene root.** `boveda.service` conserva su endurecimiento (`ProtectSystem=strict`,
   `NoNewPrivileges`, sin capacidades). Lo que necesita root lo hace el **ayudante** (§2), y solo con
   los verbos de `boveda/ayudante_protocolo.py`.
2. **No hay orden libre.** Ni `tailscale funnel`, ni cambiar el firmante fijado, ni una orden de shell
   que venga de la web. Una prueba lo vigila (`test_no_existe_ningun_verbo_peligroso`).
3. **Ningún secreto antes de TLS.** El asistente solo se sirve detrás de `tailscale serve`. Tailscale
   se levanta en el arranque por consola (fase B), antes de la web.
4. **Código de un solo uso para entrar al asistente.** Sale por consola y caduca a los 30 minutos, al
   primer uso o a los 5 fallos.
5. **Marca de «instalada»** en `/etc/boveda/instalada`, de root. Con ella el asistente no se abre, y
   solo se quita desde la consola (`boveda-ayudante reabrir`).
6. **Ninguna clave privada viaja por la web.** Para dar acceso al vault se usa la clave **pública**
   (el dueño o un agente hace `sops updatekeys`). La clave de rescate se enseña una vez.
7. **El firmante es el ancla.** Instalar o volver de versión siempre verifica la etiqueta contra
   `/etc/boveda/allowed_signers`, y ese fichero no se cambia desde la web.

## 2. El ayudante (fase A1)

- **Código:** `boveda/ayudante.py`, el servidor con root. `python -I -B -m boveda.ayudante` sale del
  `venv` verificado (`/opt/boveda/actual`). El protocolo está en `boveda/ayudante_protocolo.py`, que ya
  existe y es común a las dos partes.
- **Unidades:**
  - `boveda-ayudante.socket`: `ListenStream=/run/boveda/ayudante.sock`, `SocketUser=root`,
    `SocketGroup=boveda`, `SocketMode=0660`, `Accept=no`;
  - `boveda-ayudante.service`: root, `PrivateNetwork=yes` (el ayudante no necesita red: lo que se
    descarga lo baja la web a un directorio suyo), `ProtectHome=yes`, `NoNewPrivileges=yes`, y
    `ReadWritePaths` solo a `/etc/boveda`, `/opt/boveda` y `/var/lib/boveda`.
- **Quién llama:** con `SO_PEERCRED`, solo el uid de `boveda`, o root en pruebas. Cualquier otro se
  rechaza sin leer la petición.
- **Una petición por conexión**, con un tiempo límite de lectura. Tras validarla con
  `ayudante_protocolo.decodificar_peticion`, se ejecuta y se responde con `codificar_respuesta`.
- **Auditoría:** cada llamada va a `/var/log/boveda-ayudante.jsonl` (root 0600) con fecha, verbo,
  nombres de argumentos (**nunca** valores) y resultado.
- **Verbos:**

  | Verbo | Qué hace |
  |---|---|
  | `estado` | Devuelve `instalada`, `codigo_vigente`, el estado de `boveda.service`, Tailscale (`BackendState`, nombre DNS, lo que sirve `serve` y **si hay funnel**) y la versión actual |
  | `comprobar_codigo` | Compara el código (en tiempo constante) con el sha256 guardado en `/etc/boveda/instalacion.codigo` (root 0600, con caducidad e intentos). Si acierta, lo **quema**. Tras 5 fallos también se quema. Devuelve `{valido: bool}` |
  | `escribir_env` | Cambia solo esas variables en `/etc/boveda/boveda.env`, con escritura atómica, sin tocar el resto de líneas y sin enseñar el contenido |
  | `tailscale_serve` | `tailscale serve --bg --https=443 http://127.0.0.1:8470` fijo. Sin argumentos. Si ve funnel activo, se niega y lo dice |
  | `reiniciar_boveda` | `systemctl restart boveda.service` |
  | `marcar_instalada` | Escribe la marca solo si no existe y si hay identidad, `BOVEDA_LOGINS` y `serve` activo |
  | `instalar_version` | Fase D. Copia a un sitio de root el `git bundle` de la etiqueta que deja la web (no lee el clon), verifica la firma contra el firmante fijado, instala al lado (`/opt/boveda/versiones/<v>`), cambia `actual` y reinicia |
  | `volver_version` | Fase D. Cambia `actual` a una versión ya instalada y verificada, y reinicia |

- **Línea de órdenes de root** (consola, nunca por el socket):
  - `boveda-ayudante nuevo-codigo`: crea un código, guarda su sha256 y lo imprime una vez;
  - `boveda-ayudante reabrir`: quita la marca de «instalada»;
  - `boveda-ayudante marcar`: marca «instalada» con las comprobaciones del verbo `marcar_instalada` (la migración de
    `instalar.sh` la usa);
  - `boveda-ayudante volver vX.Y.Z`: vuelve a una versión instalada y verificada **aunque esté por debajo del
    suelo**. Es la única forma de bajar de versión.
- **`instalar.sh`** instala y habilita las dos unidades. La unidad `boveda.service` arranca en **modo
  instalación** mientras no haya marca, en lugar de fallar por la falta de `BOVEDA_LOGINS`. Al final
  imprime un código con `boveda-ayudante nuevo-codigo`.

**Lo que A1 concreta al implementarlo (0.3.0):**

- **Modo prueba.** Las rutas de root y el socket cambian solo con `--prueba` (`--socket RUTA`, `--uid N`), y
  `--prueba` no corre como root. Las variables son `BOVEDA_AYUDANTE_ETC`, `_OPT`, `_LIB`, `_LOG` y `_MARCA`.
  Sin `--prueba` se ignoran: `Rutas.de(False)` no lee el entorno.
- **Auditoría antes que la acción.** Si `/var/log/boveda-ayudante.jsonl` no se puede abrir para escribir, la
  petición se contesta con error y no se ejecuta nada. Los rechazos (uid ajeno, petición mal formada, tiempo
  agotado) también quedan registrados, con resultado y nombres de argumentos, nunca valores.
- **`instalar_version`.** Root **no lee el clon de descargas** (N-C3, ronda 3). La web deja, al verificar una etiqueta,
  un `git bundle` con solo esa etiqueta en `descargas/bundles/<etiqueta>.bundle` (`preparar_bundle`, en
  `boveda/versiones_web.py`). El ayudante copia ese fichero a una carpeta temporal suya, componente a componente con
  `O_NOFOLLOW` desde `/var/lib/boveda` (ningún nivel puede ser un enlace), regular y con tope de tamaño (`MAX_BUNDLE`), y
  trae `refs/tags/<etiqueta>` **de la copia** a un repo nuevo y vacío (`git init --bare --template=`), con git desarmado.
  Ninguna orden de root menciona el clon ni `upload-pack`. Después se lo pasa al instalador de la versión **actual**:
  `actual/fuente/empaquetado/instalar.sh --version <etiqueta> --origen <repo nuevo>`. Ese instalador verifica la firma
  contra el firmante fijado. Pruebas: `test_root_no_lanza_upload_pack_ni_abre_el_clon`,
  `test_una_configuracion_plantada_en_el_clon_no_se_ejecuta_como_root`, y las de la copia (`test_paquete_con_enlace_no_se_usa`,
  `test_paquete_que_es_una_tuberia_no_cuelga_la_copia`).
- **`instalar.sh --origen DIR`** (nuevo, solo `--modo produccion` con `--version`). Verifica e instala desde
  `DIR` en vez del checkout. Nada más cambia: firmante fijado, git desarmado, checkout de solo lectura. Sin
  árbol de trabajo no hay comprobación de HEAD ni de estado limpio, porque se instala el objeto verificado.
- **Unidades.** `ReadWritePaths` del ayudante: `/etc/boveda`, `/opt/boveda`, `/var/lib/boveda`,
  `/etc/systemd/system` (lo escribe `instalar.sh` cuando `instalar_version` cambia una unidad) y el registro.
  Añade `RestrictAddressFamilies=AF_UNIX`. En `boveda.service`: `RuntimeDirectoryPreserve=yes`, porque sin él
  parar la web borra `/run/boveda` y con él el socket del ayudante; y `After`/`Wants` del socket.
- **Orden de la respuesta.** `instalar_version`, `volver_version` y `reiniciar_boveda` programan el reinicio de
  `boveda.service`; el ayudante **contesta primero y reinicia después** (lo prueba
  `test_la_respuesta_sale_antes_de_reiniciar_la_web`). La web de la fase D depende de esa respuesta.
- **Rutas compartidas con D.** Clon `/var/lib/boveda/descargas/boveda.git`, ruedas en
  `/var/lib/boveda/descargas/paquetes/<etiqueta>` y firmante `/etc/boveda/allowed_signers`. Las vigila
  `test_las_rutas_del_ayudante_son_las_de_la_web_de_la_fase_D`.
- **Dependencias sin red (decidido).** `PrivateNetwork=yes` se queda. `instalar_version` llama a
  `instalar.sh --paquetes <copia de descargas/paquetes/<etiqueta>>`, y ese pip usa `--no-index --find-links`. Los
  hashes salen del `requirements.lock` del commit verificado (`$VENV/fuente`), nunca de la carpeta: una rueda
  cambiada no casa y pip falla (lo prueban `test_una_rueda_cambiada_en_el_directorio_hace_fallar_la_instalacion`
  y su mutante). Si no están las ruedas de la etiqueta, el verbo se niega. La web baja las ruedas en la fase D
  con `pip download --require-hashes`.
- **Socket en su directorio.** `/run/boveda` es `root:boveda 0750` y lo crea systemd-tmpfiles
  (`empaquetado/boveda.tmpfiles.conf`, que instala `instalar.sh`). `boveda.service` no tiene `RuntimeDirectory`:
  así la web no puede borrar ni sustituir el socket. Lo prueba `test_la_web_no_tiene_directorio_de_ejecucion_propio`.
- **Suelo de versión (cierre 0.3.0).** Cada versión firmada **declara su versión mínima segura** en
  `empaquetado/version-minima` (una línea `vX.Y.Z`, dentro del árbol firmado). Al instalar, `instalar.sh` lee esa
  declaración del commit verificado (sin ella, la versión no se instala desde producción, y se comprueba antes de
  cambiar nada) y deja en `/etc/boveda/version-minima` el **máximo** entre el suelo que había y la mínima declarada.
  Nunca baja desde la web. `instalar_version` se niega por debajo del suelo, y `volver_version` también: desde la web,
  «Volver» vale para cualquier versión **instalada y verificada** igual o superior al suelo. Por debajo, solo la
  consola: `boveda-ayudante volver vX.Y.Z` (sin suelo). La 0.3.0 declara `v0.3.0`.
- **Un intento fallido no deja nada a medias.** Si `instalar.sh` falla antes de marcar la versión instalada, el
  ayudante quita la carpeta `versiones/<etiqueta>` (nunca la activa ni una que tenga su marca `.instalada`), y la
  página de versiones trata con «no legible o incompleta» lo que quede por otro motivo (no da error 500).
- **Criterio de funnel único.** El ayudante y el guion del nodo usan el mismo `boveda/funnel.py` (`leer_estado` y
  `hay_funnel`), con fallo cerrado. `funnel status` admite una salida vacía o `null` (sin configuración); lo que no
  sea un objeto JSON, se rechaza.
- **Tiempos.** `instalar_version` puede tardar hasta 2400 s: preparar (`PLAZO_PREPARAR`, 120), traer la etiqueta
  (`PLAZO_FETCH`, 300) y `instalar.sh` (`PLAZO_INSTALAR`, 1800). La web espera `P.TIEMPO_VERBO` más un margen de 30 s
  (`ayudante_cliente.tiempo_de`). El ayudante atiende una petición cada vez: mientras instala, las demás esperan.
  La página Versiones espera lo mismo: la petición tarda hasta 40 min.
- **Consola y `actual`.** El enlace `/usr/local/bin/boveda-ayudante` se crea antes de cambiar `actual` y no se toca si
  ya apunta bien (`actual/…` no cambia al cambiar de versión). Si `instalar.sh` falla después de cambiar `actual`,
  el ayudante **vuelve a la versión anterior** y lo dice; si no puede volver, dice que hay que revisarlo a mano.
- **Copia de ruedas.** `_copiar_paquetes` recorre `paquetes/<etiqueta>` sin seguir enlaces (`O_NOFOLLOW`), solo
  `*.whl` regulares, con tope de número (`MAX_RUEDAS`), de tamaño por rueda y total. Cada rueda se abre con
  `O_NONBLOCK` y se comprueba con `fstat` **sobre el descriptor abierto**: una tubería puesta entre el `stat` y el
  `open` no cuelga el ayudante (prueba: `test_una_tuberia_puesta_entre_el_stat_y_el_open_no_cuelga_la_copia`). Lo que
  se copia lo verifica pip contra los hashes del lock verificado.
- **Funnel.** `_funnel_en` aplica el criterio común con `arranque-proxmox.sh`: hay funnel si **en cualquier nivel**
  del JSON de tailscale hay una clave que contiene `Funnel` con valor verdadero, sea `true`, un objeto no vacío o una
  lista no vacía. Así `AllowFunnel: true` cuenta.
- **Huellas.** El paso «huellas» lanza su hijo con `-I -c` y pone delante en `sys.path` la carpeta del paquete que
  corre la web (`pasos_recuperacion.orden_huellas`). Antes dependía de que el venv tuviera `boveda` instalado: un
  venv con solo las dependencias fallaba 11 pruebas de `test_pasos_recuperacion` y `test_instalacion_pasos`.
- **Unidad del ayudante, endurecida.** `CapabilityBoundingSet=CAP_CHOWN CAP_DAC_OVERRIDE CAP_FOWNER`,
  `SystemCallArchitectures=native`, `ProtectKernelLogs`, `RestrictNamespaces` y otros. **Qué NO contiene:**
  `SystemCallFilter` (instalar.sh usa git, pip, tailscale y systemctl; un filtro sin probar en un systemd real rompería
  los verbos), `MemoryDenyWriteExecute` (CPython y el cifrado pueden necesitar W+X) y, sobre todo, **no es una
  contención de la confianza**: `ReadWritePaths` incluye `/etc/systemd/system`, así que quien escape del ayudante puede
  instalar una unidad que corra como root. La lista cerrada de verbos es lo que limita la superficie.
- **Git del ayudante.** El fetch es de un FICHERO (el bundle copiado), no de un repo ajeno: no hay `upload-pack` ni
  configuración que leer. El entorno de `_git` es `GIT_CONFIG_GLOBAL=/dev/null` y `GIT_CONFIG_NOSYSTEM=1`, y el fetch lleva
  `fetch.fsckObjects=true`. Un bundle es transporte «file» para git: la orden lleva `GIT_ALLOW_PROTOCOL=file`, y no hay
  ninguna URL. Prueba: `test_el_fetch_del_ayudante_no_ejecuta_un_hook_de_configuracion_global`, con control positivo.
- **Primera instalación de 0.3.0.** La hace la consola (`instalar.sh` desde el clon), no el ayudante: el
  instalador de 0.2.x no conoce `--origen`.
- **Arranque de la web.** En producción sin marca de `instalada`, `instalar.sh` arranca `boveda.service` (modo
  instalación, A2). Con marca, solo arranca con `--arrancar`.
- **`estado`** devuelve `instalada`, `codigo_vigente`, `boveda` (`systemctl is-active`), `tailscale` (`backend`,
  `dns`, y los booleanos `serve` y `funnel`; si no se puede saber, `serve` es falso y `funnel` verdadero),
  `version`: `{etiqueta, verificada}`, donde `verificada` exige `.instalada`, ningún `.instalando` y un
  `VERIFICADO` de la misma etiqueta. Además van `backend_state`, `dns_name` y `version.actual`, con los nombres
  que usa la cabecera de `ayudante_cliente` (fase A2).
  - **Criterio de funnel:** el de `boveda/funnel.py`, el mismo que usa el guion del nodo. Hay funnel si, bajo
    cualquier clave que contiene «Funnel» y a cualquier profundidad, hay un valor booleano `true` (dentro de mapas y
    listas). Formato real: `"AllowFunnel": {"host:443": true}`. Un mapa con todos sus valores en `false` no es funnel.
    Un estado que no es un objeto JSON falla cerrado: el guion se corta con código 3.
- **La consola en el PATH.** `instalar.sh` enlaza `/usr/local/bin/boveda-ayudante` al venv de `actual`. La última
  línea de `boveda-ayudante nuevo-codigo` es el código; es lo que lee el guion de Proxmox (fase B).

## 3. La web en modo instalación (fase A2)

- **Cuándo:** en producción, cuando falta la marca (`BOVEDA_MARCA_INSTALADA`, por defecto
  `/etc/boveda/instalada`). En ese modo la web arranca **sin** `BOVEDA_LOGINS`, pero solo sirve
  `/instalar/*` y los estáticos. Todo lo demás redirige ahí, y el motor no corre (como hoy `MotorVacio`)
  **salvo** en los pasos del asistente que lo necesitan (ver «Corrección» al final de esta sección).
- **Entrada:** solo peticiones que traen la cabecera `Tailscale-User-Login`, es decir, que llegan por
  `tailscale serve`. Primero se pide el código, que se comprueba con el verbo `comprobar_codigo`.
  - Si vale, la web crea una **sesión de instalación** atada a ese login: cookie `Secure`, `HttpOnly`
    y `SameSite=Strict`, con CSRF como el resto de la web.
  - Si la sesión caduca, hace falta un código nuevo desde la consola.
- **Cliente:** `boveda/ayudante_cliente.py` habla con el socket usando `ayudante_protocolo`. En pruebas,
  el socket es un servidor falso en un directorio temporal.
- **Asistente por pasos, que se puede retomar:**
  - lleva un diario en `BOVEDA_ESTADO/instalacion.json` con el paso, la hora y el resultado, **sin
    valores**;
  - cada paso es idempotente: se comprueba y solo se hace lo que falta;
  - los pasos se registran con una pequeña tabla (nombre, título, `comprobar()` y `hacer()`), para que
    las fases C y D añadan los suyos sin tocar los de A.

  Los pasos de la fase A:
  1. **Comprobaciones:** `estado` del ayudante, que `serve` está activo y **sin funnel**, y que la
     versión está verificada.
  2. **Quién entra:** se propone como `BOVEDA_LOGINS` el login de la cabecera de quien hace la
     instalación. El dueño lo confirma o lo amplía, y se aplica con `escribir_env`.
  3. **Identidad:** usa lo que ya existe en `boveda/arranque.py`. Enseña la clave **pública** y la de
     rescate una vez (`no-store`). La frase pasa a un mínimo de 16 caracteres, y el asistente puede
     proponer una frase de palabras sorteadas.
  4. **Datos:** una bóveda nueva y vacía (`boveda/nuevo.py`), o conectar el repo de datos que ya hay en
     `BOVEDA_DATOS`. En el segundo caso, «Comprobar acceso» dice si la identidad ya abre el vault, y
     si no, qué clave pública hay que añadir y con qué orden.
  5. **Terminar:** `marcar_instalada` y `reiniciar_boveda`. La web vuelve en modo normal.

## 4. El guion de arranque en Proxmox (fase B)

`empaquetado/arranque-proxmox.sh`: es lo que se pega en la shell web de un nodo Proxmox, como root.
- **Corto y legible.** Antes de hacer nada, enseña la huella del firmante con la que va a verificar y
  pide confirmarla. La huella también se publica en la release.
- **Crea el CT,** salvo con `--ct-existente N`:
  - no privilegiado, `nesting=1`;
  - con `/dev/net/tun` (`--dev0 /dev/net/tun`) si el nodo es Proxmox VE 8.1 o posterior y lo tiene (0.5.7). En
    versiones anteriores Proxmox no pasa dispositivos a un CT, y sin el dispositivo en el nodo `pct start` fallaría:
    en los dos casos lo crea sin él y lo dice;
  - ID, IP, almacén y puente con valores por defecto que se pueden cambiar;
  - plantilla Debian 13, que descarga con `pveam` si no está.
  - Un CT de `--ct-existente` no cambia de configuración: si le falta `/dev/net/tun`, el guion lo avisa con la orden.
- **Dentro del CT:** paquetes base, sops con sha256 fijado y Tailscale desde su repositorio firmado.
  Con `/dev/net/tun`, Tailscale va con **TUN** (`FLAGS=""`): hay interfaz `tailscale0` con la IP de la tailnet, que es
  donde escucha el canal de agentes (`docs/API-AGENTES.md`). Sin él, en espacio de usuario
  (`--tun=userspace-networking`): la web va igual, pero el canal de agentes no puede abrir, y el guion lo avisa al
  aprobar Tailscale y otra vez al final. Tailscale ya instalado no se toca al repetir el guion.
- **Código:** clona la etiqueta (o usa un `--bundle`) dentro del CT, hace `git verify-tag` con el firmante y ejecuta
  `instalar.sh`.
- **Nodo (0.3.0, revisión de seguridad):** el nodo obtiene la fuente POR SU CUENTA (clon o bundle), verifica la
  etiqueta con git desarmado contra el firmante que confirmó el usuario, y extrae de ese objeto solo
  `instalar_nodo.py` y `orden_forzada.py`. Nada de lo que hay en el CT se ejecuta en el nodo. Requiere `git` en el
  nodo (el guion se niega antes de tocar nada si falta). Vale con `--ct-existente` y al repetir el guion.
- **Tailscale:** ejecuta `tailscale up --hostname=boveda --accept-dns=false`, enseña el enlace de aprobación,
  espera a que se apruebe y después ejecuta `tailscale serve` (sin funnel). `--accept-dns=false` (0.5.7): con TUN,
  Tailscale se quedaría el `/etc/resolv.conf` que pone Proxmox, y la bóveda no usa MagicDNS. Un Tailscale que ya estaba
  aprobado no se vuelve a levantar, así que esto solo vale para el primer `up`.
- **En el nodo donde corre:**
  - añade `/var/lib/boveda/pimienta-huellas` y `/var/lib/boveda/.ssh` a las exclusiones de **todas** las tareas de
    copia (`pvesh`), sin perder las que ya había;
  - instala la orden forzada (fase E) con la clave SSH del CT, con el firmante de `--firmante-nodos` o, sin esa opción, el que lee del CT si el asistente ya lo creó (0.4.7).
    Las raíces de los CT (`--raices`) son por defecto `/opt,/srv` (0.4.1): nunca `/etc` entero.
    Las raíces del nodo (`--raices-nodo`) van vacías por defecto; el nombre del nodo es `hostname -s` salvo `--nodo`.
  - **Restaurar una copia:** la clave SSH de los nodos (`/var/lib/boveda/.ssh`) está excluida de las copias. Tras
    restaurar la bóveda hay que volver a instalar esa clave en los nodos (`arranque-proxmox.sh --ct-existente`, o
    `instalar_nodo.py` con la clave pública nueva).
- **Al final** imprime la URL HTTPS y el código de un solo uso.
- **Es idempotente:** si se vuelve a ejecutar, no rompe lo que ya está hecho.
- **Pruebas:** con dobles de `pct`, `pvesh`, `pveam` y `tailscale` en el `PATH`.

## 5. Pimienta, kit de recuperación y huellas (fase C)

Son pasos nuevos del asistente:
- **Pimienta:** se genera si falta, con `O_EXCL` y 0600, y nunca se enseña.
- **Kit de recuperación:**
  - un fichero que se descarga una sola vez, con `humano.age` y la pimienta **cifrada con age** para
    la identidad y la de rescate, más un LÉEME;
  - el dueño confirma «lo he guardado»;
  - la descarga lleva `no-store`.
- **Huellas:** regenerar `vault/huellas.json` con la pimienta nueva cuando la bóveda puede escribir en
  sus datos.
- **Importar:** sigue siendo `boveda importar` por la línea de órdenes. Desde la web no se sube nunca
  una clave vieja.

## 6. Versiones (fase D)

Una página «Versiones», solo con la bóveda desbloqueada (`boveda/versiones_web.py`, plantilla
`versiones.html`; en modo instalación no existe):
- la web, como `boveda`, hace `git fetch` de las etiquetas `vX.Y.Z` a `/var/lib/boveda/descargas/boveda.git`,
  con git desarmado (sin config global ni de sistema, sin hooks ni fsmonitor, `GIT_ALLOW_PROTOCOL=https`,
  `GIT_NO_LAZY_FETCH=1`, `gpg.program=/bin/false`), con tiempo límite y con tope de escritura (`ulimit -f`);
- el origen sale de la configuración y **nunca de la petición**. Solo `https://` en producción; `file://`
  solo en modo taller (datos de juguete, pruebas);
- enseña las etiquetas, la instalada, las ya instaladas y si la firma es válida contra el firmante fijado.
  Esa firma es **informativa**: la que cuenta es la del ayudante, que vuelve a verificar con `instalar.sh`;
- «Instalar» llama a `instalar_version` y «Volver» a `volver_version`, solo con la etiqueta escrita para
  confirmar, y deja rastro en la auditoría sin valores (`versiones-instalar`, `versiones-volver`,
  `versiones-actualizar`: etiqueta, resultado y motivo);
- el firmante no aparece como editable en ningún sitio: se enseña su huella, de solo lectura.

Variables (solo para pruebas o para cambiar rutas; por defecto son las de arriba). **Viven en `config.py`**
(`Config.origen_repo`, `Config.descargas`, `Config.firmantes`) y se leen una vez al arrancar, nunca de la petición:
`BOVEDA_REPO_ORIGEN` (URL del origen, solo `https` en producción), `BOVEDA_DESCARGAS` (clon de descargas) y
`BOVEDA_FIRMANTES` (`/etc/boveda/allowed_signers`). Ninguna se puede cambiar desde la web: `escribir_env` no admite
más que `BOVEDA_LOGINS` y `BOVEDA_AGENTES_PROHIBIDOS`.

**Ruedas ya guardadas (cierre 0.3.0).** Si `paquetes/<etiqueta>` ya existe, **no basta con que esté**: se comprueba
que tiene exactamente una rueda por requisito del lock verificado (nombre, versión y sha256 admitido), y si no
cuadra (una rueda cambiada a mano, una de más o una que falta), se tira y se baja otra vez. Antes, «ya están» se
daba por bueno y el ayudante fallaba al instalar, sin que «Instalar» pudiera arreglarlo. Cuando pip rechaza un hash,
el motivo (la línea `ERROR: … DO NOT MATCH THE HASHES`) llega al mensaje del ayudante.

**Página de versiones (cierre 0.3.0).** Enseña la versión mínima y por qué no se puede volver por debajo de ella; marca
las etiquetas que quedan por debajo (sin botón «Volver», y «Volver» por la web da 409); y lista en «En disco, sin
usar» lo que hay en `versiones/` y no se puede usar. Una carpeta con permisos cerrados no da error 500: se enseña.

**Paquete de la etiqueta (0.3.1, N-C3).** Al pulsar «Actualizar» (la más nueva) y al pulsar «Instalar», después de
verificar la etiqueta, la web deja `descargas/bundles/<etiqueta>.bundle` (`preparar_bundle`): un `git bundle` con solo
`refs/tags/<etiqueta>`, hecho desde el clon, en una carpeta temporal que se renombra al acabar. Se rehace cada vez: nunca
queda uno viejo que no sea de la etiqueta verificada. Es lo único que el ayudante lee de la web para traer la etiqueta. Lo
que lo garantiza sigue siendo la firma, que vuelve a comprobar `instalar.sh` contra el firmante fijado.

**Ruedas (revisión 0.3.0, ronda 2).** Al pulsar «Actualizar» se bajan las ruedas de la etiqueta más nueva, y al
pulsar «Instalar», las de la etiqueta pedida, antes de llamar al ayudante. Lo hace `descargar_paquetes`, en este orden:

1. **Verificar la etiqueta** (`verificar_etiqueta`), antes de leer nada de ella: `refs/tags/<etiqueta>` es un objeto
   `tag`, su cabecera dice `tag <etiqueta>` y la firma es `Good "git" signature` contra el firmante fijado, con git
   desarmado como en `instalar.sh`. Si algo no cuadra: 422, y ni se lee el lock ni se llama a pip.
2. **Filtrar el lock** (`_lock_estricto`) del commit verificado. Solo se acepta `nombre==versión --hash=sha256:<64 hex>`
   (con `\` para continuar) y comentarios de línea entera. Cualquier opción (`--index-url`, `--extra-index-url`,
   `--find-links`, `--trusted-host`, `--no-binary`, `-e`, `-r`, `-c`), URL, ruta, marcador, comentario en línea o
   tabulador hace que se rechace el lock **entero**, sin decir su contenido. Lo que llega a pip es el lock
   reconstruido con lo aceptado.
3. **Bajar** con `pip download --isolated --index-url https://pypi.org/simple --only-binary=:all: --require-hashes
   --no-deps -r <lock>`, con `-I -B`, en un proceso nuevo (`exec`), con el entorno mínimo (`env -i` equivalente:
   `PATH`, `LC_ALL`, `HOME` vacío, sin `pip.conf`), en su propia sesión (`start_new_session`), con tiempo límite
   (900 s) y `ulimit -f`. El hijo no hereda la memoria de la web (la identidad no está en él) ni sus descriptores.
   Sigue siendo el mismo usuario de sistema: puede leer lo que `boveda` puede leer. Un unit transitorio con
   `systemd-run` cerraría eso, pero necesitaría privilegios que la web no tiene.

Se baja a una carpeta temporal y se renombra al final: nunca queda nada a medias bajo el nombre final. `descargas/` se
crea 0700. **La garantía no es esta descarga**: es el ayudante, que instala con los hashes del lock verificado; una
rueda cambiada no casa y pip falla. Una etiqueta sin `requirements.lock` no se descarga.

**Expresión de la etiqueta.** `RE_ETIQUETA` es `vX.Y.Z` sin `-rc`, como `instalar.sh --version`. Antes el protocolo
aceptaba `-rc` y el instalador la rechazaba después, con la lista ya enseñada. Una candidata no se instala desde la web.

**Corrección de la revisión 0.3.0 (§3).** Los pasos «huellas» y «anclar» de la fase C **sí ejecutan el motor** en modo
instalación, pero solo con la sesión autorizada (el código de un solo uso ya quemado). Lo necesitan: «huellas» descifra
el repo para regenerar `vault/huellas.json` con la pimienta nueva, y «anclar» ancla la bóveda recién creada. Lo que no
hacen es correr sin sesión. La frase de la identidad, que estos pasos piden en el formulario, va con **límite de
intentos** por login (`abrir_con_limite`, el mismo limitador de la entrada): cada intento cuenta antes de probarse.

**Identidad de una instalación anterior (0.2.x).** Si hay `humano.age` pero no `instalacion-claves.json`, el paso
«Identidad» pide la frase, descifra solo para leer la clave pública y la registra. No crea otra identidad. La clave de
rescate no se puede recuperar de ese fichero: queda sin registrar, y «bóveda nueva» no está disponible (sí «conectar»).

## 7. Configuración de los nodos firmada por la bóveda (fase E)

Hoy cada nodo tiene un JSON fijo (`/etc/boveda/orden-forzada.json`), y un destino nuevo obliga a volver
al nodo. La propuesta tiene tres piezas:
- **Límites duros:** `/etc/boveda/orden-forzada-limites.json` (root), fijado al instalar el nodo. Dice
  qué CT y qué raíces de ruta pueden aparecer.
- **Verbo nuevo de la orden forzada:** acepta una configuración nueva **firmada** con una clave de
  firma de la bóveda (`ssh-keygen -Y sign`, espacio de nombres propio), que el nodo tiene fijada. La
  aplica solo si cabe entera dentro de los límites duros, con escritura atómica y copia previa.
  Ampliar los límites solo se puede desde la shell del nodo.
- **Lado de la bóveda:** `boveda/nodos_config.py` genera la configuración, la firma (con la clave de
  firma descifrada en memoria solo con la bóveda desbloqueada) y la envía. En la 0.3.0 se usa desde
  la línea de órdenes. La página web va en otra entrega, para no tocar `app.py` en paralelo con A2.

Esta fase lleva su propia revisión de seguridad antes de usarse en producción.

## 8. Cómo se trabaja en cada fase

- **Dónde:** un worktree propio en `~/boveda-wt/<fase>` desde `origin/main`, con su propio
  venv (nunca compartido entre worktrees), su rama `claude/030-<fase>` y su PR **sin fusionar**.
- **Qué no se toca:** `CHANGELOG.md` ni la versión de `pyproject.toml` (lo hace quien integra), y los
  ficheros de otra fase.
- **Mutantes:** van en `tests/mutantes.d/030-<fase>.py`, no en `tests/mutantes.py`. Cada control de
  seguridad nuevo lleva su prueba y su mutante. La pasada completa se hace sobre una copia y no se
  interrumpe.
- **Antes del PR:** la suite completa, el contrato (`BOVEDA_MOTOR_REAL`) y los mutantes en verde.
- **Disco:** si `df -h /` baja de 8 GB libres, se para y se avisa, sin borrar nada.
- **Secretos:** ni un valor en argv, logs, informes o pruebas. Las pruebas usan valores inventados.
