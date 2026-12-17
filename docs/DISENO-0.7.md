# Diseño 0.7: destinos por SSH, nodos Proxmox que descubren y claves SSH como secreto

Estado: **aprobado**. Hechas la 0.7.0 (acceso sin Tailscale) y la 0.7.1 (destinos por SSH: `docs/DESTINOS.md`).
Lo que se decidió al hacerlas está al final, en «Decisiones tomadas».

## Objetivo

La bóveda es un gestor de secretos que **se instala en cualquier sitio** (un servidor Debian o Ubuntu, un VPS, WSL, un
contenedor Docker, un CT de Proxmox) y **entrega los valores a cualquier máquina Linux a la que llegue por SSH**. No
depende de la infraestructura de quien la escribió ni de ningún servicio externo: ni Tailscale, ni GitHub, ni Proxmox
son obligatorios.

Quien la instala asume un riesgo: quien entra en la bóveda llega a todos los destinos. El diseño acepta ese riesgo,
pero intenta que llegar a un destino **no sea lo mismo que tener una consola en él** (modo restringido, más abajo).

## De dónde partimos

| Pieza | Desde | Qué hace hoy | Qué le falta |
|---|---|---|---|
| Transporte por operaciones (`conectores/operaciones.py`, `Operaciones`, `Guiones`) | 0.4 | Las operaciones (leer, escribir con huella previa, recrear, reiniciar…) son fijas; cada transporte solo dice cómo llegar | Nada: es la base de todo lo demás |
| Nodos conectados (`nodos_conexion.py`, `elegir.OrdenFirmada`) | 0.5 | Clave propia de la bóveda, huella confirmada, orden forzada en el nodo, límites y configuración firmada, `inventario`, `buscar`, `huellas_copias` | Solo nodos Proxmox |
| Máquinas con nombre (`topologia.maquinas`, `docs/MAQUINAS.md`) | 0.4 | Destino por SSH o local | Usa el SSH **del sistema** (agente, `~/.ssh/config`, `known_hosts`); se declaran a mano en `boveda.yaml`; consola completa en el destino; no se pueden adoptar |
| Repo de datos con copia remota (`remoto.py`, página Repositorio) | 0.6.0 | Clave propia, huella confirmada, Traer y Subir desde la web | — |

La 0.7 **une las dos primeras ideas**: todas las máquinas se dan de alta como las de un nodo (clave propia, huella
confirmada y receptor con límites), y el nodo Proxmox pasa a ser *un tipo* de destino más.

## El modelo: tres tipos de destino

Un **destino** es una máquina a la que la bóveda entra con su clave. Dentro de él se escribe en un fichero, o en un
fichero dentro de un contenedor Docker de esa máquina (`docker exec`, como ya hace `Local`).

| Tipo | Cómo entra | Qué alcanza | Descubre máquinas |
|---|---|---|---|
| **Máquina SSH** | `ssh` directo con la clave de la bóveda | Esa máquina y sus contenedores Docker | No: la dirección la das tú |
| **Nodo Proxmox** | `ssh` al nodo; el nodo hace `pct exec` / `qm guest exec` | El nodo, sus CT y sus VM con agente de QEMU, y los Docker de dentro | Sí: `inventario` |
| **Esta máquina** | Sin SSH (`Local`) | La propia máquina de la bóveda, con los límites de `docs/MAQUINAS.md` | — |

Un guest de Proxmox **no necesita SSH propio**: se llega a él por el nodo, sin `sshd`, sin puertos abiertos y aunque
esté en una red aislada. Eso es lo normal.

**«Darle acceso directo»** (botón en la ficha de un guest): para un guest que vas a sacar del nodo o que quieres que
sea independiente. La bóveda, **por el nodo**, instala en el guest el receptor y una clave propia para ese guest, y
desde entonces el guest pasa a ser una *máquina SSH*. Exige que el guest tenga `sshd` y `python3` y que la bóveda
llegue a él por red; si no, el botón explica qué falta y no hace nada.

### En el mapa

`ct:` sigue valiendo para los guests de Proxmox (número) y para las máquinas con nombre, como hoy. Se añade
`destino:` como nombre largo y equivalente. Nada de lo que ya hay en un `vault-mapa.yaml` cambia de significado.

```yaml
destinos:
  - {destino: vps-web, fichero: /srv/web/.env, variable: API_KEY}           # máquina SSH
  - {ct: 142, fichero: /opt/panel/.env, variable: PANEL_CLAVE}               # guest de un nodo
  - {destino: vps-web, contenedor: app, fichero: /run/app/clave, formato: fichero}
```

## El receptor: la orden forzada fuera de Proxmox

El receptor es **el mismo programa** que la orden forzada (`conectores/orden_forzada.py`, solo biblioteca estándar),
con un modo más: **`maquina`**. En ese modo:

- el objetivo de cada operación es siempre `local` (la propia máquina): no hay `pct exec` ni `qm`;
- `inventario` devuelve los contenedores Docker en vez de los CT;
- los límites (`/etc/boveda/orden-forzada-limites.json`) tienen raíces de la máquina, la misma lista negra que el
  nodo (`LISTA_NEGRA_NODO`) y el mismo ancla de firmante;
- `cerrojo_*` usa un cerrojo local.

Se instala en `authorized_keys` del usuario que elijas (root por defecto, porque los ficheros de los servicios
suelen ser de root) con la misma línea cerrada que hoy (`LINEA_AK`): `command="…orden_forzada.py …",restrict,from="IP"`.

**Requisitos en el destino:** `sshd` y `python3` (3.9 o más). Debian, Ubuntu, Fedora, Rocky y Alpine con `python3`
valen. Si no hay `python3`, el destino solo puede ir en *modo libre* o por un nodo.

### Modo restringido y modo libre

| | Restringido (por defecto) | Libre (opcional) |
|---|---|---|
| Qué hay en `authorized_keys` | La clave con `command=` y `restrict` | La clave sin `command=` |
| Qué puede hacer quien robe la clave | Las operaciones de la lista, dentro de las raíces | Todo, como ese usuario |
| Qué hay que instalar en el destino | El receptor y sus límites | Nada (solo `sh`) |
| Descubrir y adoptar | Dentro de las raíces | Donde diga la persona |

El modo libre es el transporte de las máquinas con nombre de la 0.4, pero con la clave y el `known_hosts` de la
bóveda. La interfaz lo marca en rojo en cada destino que lo use y lo explica al darlo de alta.

## Alta de un destino: una línea que pega la persona

La bóveda **nunca recibe una contraseña de root ni una clave de la persona**. El alta es así, igual para una
máquina SSH que para un nodo Proxmox:

1. **Destinos → Añadir.** Nombre, dirección, puerto, tipo (máquina o nodo Proxmox), modo, raíces.
2. La bóveda prepara el alta y enseña **una línea para pegar en la consola del destino**:

   ```sh
   curl -fsS https://BOVEDA/alta/CODIGO -o /tmp/boveda-alta && \
   echo "SHA256  /tmp/boveda-alta" | sha256sum -c - && python3 -I /tmp/boveda-alta
   ```

   - El fichero es un solo programa con el receptor, el instalador (`instalar_nodo.py` generalizado), la clave
     pública de la bóveda, sus raíces y su IP (`from=`). La **huella del fichero va en la propia línea**, así que
     un intermediario no puede cambiar lo que se ejecuta.
   - El `CODIGO` es de un solo uso y caduca en 15 minutos. La URL solo sirve ese fichero, que no contiene secretos.
   - **Si el destino no llega a la web de la bóveda** (red aislada, la web solo está en Tailscale): botón
     «Descargar el fichero» y una segunda línea que solo comprueba la huella y lo ejecuta.
3. Al terminar, el programa imprime **la huella de la clave de servidor** del destino. La persona la compara con la
   que enseña la web tras su `ssh-keyscan` y la confirma (como en Nodos y en Repositorio).
4. La bóveda prueba la conexión (`inventario`) y el destino queda listo. En un nodo, aparecen sus CT y VM.

Quitar un destino: la bóveda deja de usarlo y enseña la línea de `--retirar-clave-ssh HUELLA` para pegar en él.

## Descubrir servicios y secretos

Dos cosas distintas:

- **Descubrir máquinas** solo lo hace un nodo Proxmox (`inventario`). Una máquina SSH se da de alta a mano.
- **Descubrir lo que hay dentro** es igual en cualquier destino, porque usa las mismas operaciones: **Explorar**
  (`buscar` y `huellas_copias`, que ya existen) más una operación nueva de solo lectura, `servicios`, que lista los
  proyectos de `docker compose` (etiqueta `com.docker.compose.project.config_files`) y las unidades de systemd
  activas. Con eso, la bóveda **propone** («en `vps-web`, `/srv/web/.env` tiene `SMTP_PASSWORD`: ¿lo gestiono?»), y
  la persona confirma. Lo confirmado se escribe en el mapa y se adopta (`leer_adoptar`, que en la 0.7 vale para
  cualquier destino).

La exploración nunca devuelve valores: rutas, nombres de variable y huellas. Siempre la lanza la persona.

## Claves SSH como secreto

Un tipo de secreto nuevo, **clave SSH**:

- **Crear**: `ssh-keygen -t ed25519` en la bóveda; la privada se cifra en el repo como cualquier valor y la pública
  se guarda junto a ella.
- **Entregar**: la privada como fichero (`formato: fichero`, modo 0600) a uno o varios destinos, y la pública como
  una línea gestionada de `authorized_keys` en otros (formato nuevo `authorized_keys`: añade o sustituye solo la
  línea con el comentario de esa clave; no toca las demás).
- **Rotar**: crear una nueva, añadirla a los `authorized_keys`, entregar la privada nueva, verificar y quitar la
  vieja. Usa los pasos de rotación que ya existen (`motor/rotacion`).
- **Ver**: huellas y dónde está instalada cada una.

Lo mismo para otros tipos con generador propio: claves de WireGuard (`wg genkey`), contraseñas Wi-Fi y tokens
aleatorios con longitud y alfabeto elegidos.

La **clave con la que la bóveda entra en los destinos** no es un secreto del repo: vive en el estado de la bóveda
(como hoy `id_ed25519_nodos`) y se rota desde Destinos (nueva clave por la conexión que ya hay, y después
`--retirar-clave-ssh` con la vieja).

## Instalación de la bóveda

| Dónde | Cómo |
|---|---|
| Debian o Ubuntu (servidor, VPS, VM) | `empaquetado/instalar.sh`, como hoy |
| Proxmox | `empaquetado/arranque-proxmox.sh`: crea el CT y deja hecha el alta del propio nodo |
| Docker | Imagen nueva (hecha en la 0.8.1, `docs/DOCKER.md`): la web y el motor en un contenedor, sin ayudante (modo personal), con un volumen para el estado y los datos |
| WSL o un ordenador | Modo personal (`docs/PERSONAL.md`), como hoy |

El asistente web pasa a tener estos pasos: contraseña maestra, repo de datos (local nuevo o traído de una copia
remota, 0.6.0), **cómo se llega a la web** y el primer destino (opcional).

**Cómo se llega a la web (arregla el bloqueo A1).** Hoy la instalación de producción exige `tailscale serve`. En la
0.7 hay tres opciones:

1. **Tailscale** (`serve`, nunca `funnel`), como hoy.
2. **Un proxy HTTPS propio** (Caddy, nginx, Traefik) delante de `127.0.0.1:8470`. La bóveda comprueba que le llega
   por HTTPS (cabecera del proxy de confianza y origen configurado) y exige acceso con contraseña y passkey
   (`docs/ACCESO.md`).
3. **Solo local** (`127.0.0.1`, para un túnel SSH o para WSL).

## Lo que deja de depender del autor

- **El firmante de las versiones** (`FIRMANTE_VERSIONES` en `nodos_conexion.py`) deja de estar fijo en el código: se
  fija al instalar, desde el `allowed_signers` que la persona comprobó, y se guarda en el estado. Quien publique su
  propia versión firma con su clave.
- **Los mensajes** que mandan a `ops/instalar-motor.sh` o hablan de Bitwarden y de CT donde vale cualquier destino.
- **Rutas fijas** de los ficheros gestionados y del mapa: respetan la disposición de `boveda.yaml`.
- **El nombre del cerrojo** (`homelab-secrets.lock`) pasa a `boveda.lock`, aceptando el viejo durante una versión.
- **Rotar una contraseña de base de datos** (`rotar_clave_bd.py`) y **adoptar** (`adopcion.py`) usan las operaciones
  y no `pct exec`, así que valen para cualquier destino (bloqueos A2 y A3).

## Qué se pierde y qué no

- **No se pierde nada de Proxmox:** nodos, inventario, guests sin SSH, límites firmados y orden forzada siguen igual.
- **Se retira** el transporte de la 0.4 que usa el SSH del sistema (`proxmox.ProxmoxSsh` para máquinas con nombre y
  el `ssh` sin clave propia). Las máquinas ya declaradas en `topologia.maquinas` se ofrecen para **migrar** en
  Destinos (alta con línea, mismo nombre); hasta migrarlas siguen funcionando una versión más, con aviso.
- **Coste:** un receptor que mantener en cada máquina SSH. La bóveda sabe qué versión tiene cada una
  (`inventario` la devuelve) y avisa cuando hay que reinstalar con una nueva línea.

## Fases

| Versión | Contenido |
|---|---|
| 0.7.0 | Acceso por proxy HTTPS o solo local (A1). Firmante configurable. Mensajes neutros |
| 0.7.1 | Receptor en modo `maquina`, página Destinos, alta con línea, transporte SSH directo, migración de las máquinas de la 0.4 |
| 0.7.2 | Explorar (`servicios`), adoptar en cualquier destino, rotar contraseña de base de datos por operaciones (A2, A3) |
| 0.7.3 | Claves SSH como secreto (crear, entregar, `authorized_keys`, rotar), WireGuard y generadores |
| 0.7.4 | «Darle acceso directo» a un guest por el nodo (la imagen Docker, tras la 0.8) |
| 0.7.5 | La sesión sigue mientras se usa: aviso de inactividad y tope de horas |

Cada fase con sus pruebas y mutantes, como hasta ahora. Las pruebas del receptor en modo `maquina` corren contra un
`sshd` de verdad en un contenedor de la CI.

## Decisiones tomadas

Las cuatro abiertas del diseño: **root** por defecto en el destino; el **modo libre** se permite, por destino y en
rojo; la **imagen Docker** cuando todo funcione al 100 % (0.7.4); las fases **en este orden**.

Al hacer la 0.7.1:

- **Lista negra de una máquina** (`LISTA_NEGRA_MAQUINA` en `conectores/orden_forzada.py`): la de un CT más
  `/etc/boveda`, `/usr/local/lib/boveda`, `/boot`, `/home/*/.ssh`, `/etc/pve` y `/var/lib/pve-cluster`. No veta todo
  `/root`: hay servicios con su `.env` debajo. Lo que sí se veta en cualquier sitio es un componente `.ssh` o
  `.gnupg` en la ruta (`COMPONENTES_VETADOS_MAQUINA`), con la ruta dada y con la resuelta.
- **El modo restringido solo con root.** Un usuario sin privilegios no puede proteger el receptor de sí mismo (puede
  borrar la línea o cambiar el programa): para él está el modo libre, que no promete nada más.
- **En una máquina el fichero final puede ser de cualquiera** (el `.env` de un servicio suele ser de su usuario),
  pero los directorios hasta él tienen que ser de root, para que nadie cambie la ruta por debajo.
- **Cerrojo**: `/run/lock/boveda.lock` en una máquina. El del nodo no cambia de nombre (eso queda para cuando haya
  que tocar los nodos por otra razón).
- **`destino:` en el mapa queda para la 0.7.2.** En la 0.7.1 una máquina se nombra con `ct: nombre`, como en la 0.4.
  (En la 0.7.2 se descartó: ver abajo.)
- **Retirar en modo libre es un `sed`** sobre el `authorized_keys` del usuario (la línea lleva el comentario
  `boveda-libre`); en restringido, `instalar_nodo.py --retirar-clave-ssh HUELLA`, que en una máquina puede dejar el
  fichero vacío.
- **Migración**: un destino con el mismo nombre que una máquina de `boveda.yaml` la sustituye
  (`motor/datos.con_destinos`); hasta migrarlas, las de la 0.4 siguen con su transporte de siempre.

Al hacer la 0.7.2:

- **`destino:` no se añade como sinónimo de `ct:`.** Una veintena de lectores del mapa miran `ct`; un sinónimo que
  alguno olvide dejaría una entrada sin entregar y sin aviso. El registro rechaza `destino:` con un mensaje que dice
  que se escriba `ct:` (`motor/registro.py`). `ct`, `ct_bd` y `postgres_ct` aceptan un número o el nombre de un
  destino (`DONDE_BD` en `motor/datos.py`).
- **`servicios` es una operación de lectura libre** (`conectores/orden_forzada.py`): no necesita configuración
  firmada, porque explorar es justo lo que se hace antes de tenerla. Devuelve los proyectos de compose (nombre,
  carpeta, ficheros, contenedores; tope de 200) y las unidades de systemd activas, nunca valores. Una ruta fuera de
  las raíces sale, pero marcada (`dentro: false`) y sin enlace para importar.
- **En modo libre se explora con raíces fijas** (`RAICES_EXPLORAR_LIBRE`: `/opt`, `/srv`, `/home`, `/root`,
  `/var/www`) y la lista negra de una máquina, filtrando en la bóveda lo que llega (`operaciones.SshLibre`): no hay
  límites firmados que decir dónde mirar.
- **Importar en vez de adoptar para un `.env` entero** (`motor/adopcion.importar_env`, `/maquinas/<m>/importar`).
  Adoptar parte de un mapa ya escrito; importar crea el programa: la plantilla es el propio fichero con las
  variables marcadas cambiadas por `${SECRET:x}` (comillas incluidas), y los valores se capturan con la huella
  calculada al leerlo. Si algo falla a medias, se deshace el mapa y la plantilla y el diario queda
  `fallida-deshecha`. No escribe nada en la máquina: lo siguiente es el ensayo. Una variable con `export`, en
  minúsculas, vacía o repetida no se ofrece.
- **La contraseña de una base de datos se rota por operaciones** (`postgres_rol`, `postgres_probar`,
  `mysql_usuario`, `mysql_probar`), con la clave por stdin y su sha256 anunciado: ya no hay `pct exec` en
  `motor/rotacion/rotar_clave_bd.py`, y vale en cualquier transporte. El rol tiene que estar en la configuración
  firmada (`roles`, que `operaciones.construir` saca de `bases_de_datos` de `boveda.yaml`); `postgres_rol` solo da éxito si la
  huella de `rolpassword` cambió. La contraseña se limita a `[A-Za-z0-9._~+-]{12,128}`, lo que generan los
  generadores de la bóveda, para que no haga falta escaparla en SQL.
- **Las pruebas contra un `sshd` de verdad** (`tests/test_072_sshd_real.py`, con `BOVEDA_SSHD_REAL=1`) corren en la
  CI: el programa de alta real con `sudo`, la configuración firmada con `ssh-keygen -Y sign`, explorar, importar,
  entregar y los rechazos (sin firma, sin shell, fuera de las raíces).
- **El verificador del proceso vivo va por las operaciones** (ensayo real): operación `vivo` del receptor, que solo
  da lo que declara la configuración firmada y solo las variables que se piden (el cliente las saca del mapa). Lleva
  valores, no huellas, porque «Comprobar los destinos» compara por huella con pimienta y la pimienta no sale de la
  bóveda; es lo mismo que ya hacía `leer` con un fichero gestionado. En libre se mira todo: la clave ya da una shell.
- **Un usuario, un modo**: dos destinos con la misma máquina y el mismo usuario tienen que tener el mismo modo
  (`destinos.choque_de_modo`).

Al hacer la 0.7.3:

- **Una clave es un secreto de `services` con `tipo`** (`ssh` | `wireguard`, `motor/registro.py`) y su `publica` en el
  mapa. La privada SSH se guarda en una línea, con los saltos como «\n» (el vault de `services` es un dotenv de una
  línea por valor); `clave_ssh` la escribe con sus saltos. Se genera con `cryptography` (ya venía con `webauthn`;
  ahora es dependencia propia) y se comprobó contra `ssh-keygen` y el vector de la RFC 7748.
- **`authorized_keys` no es un fichero que se escribe**: el receptor veta `.ssh`, y así sigue. Es una operación propia
  (`autorizar`), limitada a los usuarios que la persona pone en los LÍMITES (`ssh_usuarios`), a los comentarios
  `boveda:<secreto>` que dice la configuración firmada y a líneas sin opciones. Corre como ese usuario (`runuser` o
  `setpriv`) para que un enlace puesto por él no lleve a root a escribir en otro sitio. Descartado: escribir el
  fichero entero (pisaría las claves de la persona) y abrir `.ssh` a `escribir` (cualquier fichero de ahí).
- **Rotar una clave SSH**: vault → `publica` en el mapa → `authorized_keys_anadir` (formato interno) → privadas y
  demás formatos → reinicios → `authorized_keys` (quita la vieja) → verificar. En ningún momento falta una que funcione.
- **La clave de entrada se rota por la conexión que hay** (`motor/clave_entrada.py`, operación `entrada`): la línea
  nueva copia las opciones de la que está (no puede ampliar nada) y nunca hay más de dos, así que quien tuviera la
  clave vieja no puede dejar una suya escondida: `dejar` quita todo lo de la bóveda que no sea la nueva. La fase la
  dicen los ficheros `.nueva` y `.vieja` del estado, y mientras dura ssh ofrece las dos. En un nodo de Proxmox no se
  abre esa vía: sigue siendo la consola (orden de «Nodos» y `--retirar-clave-ssh`).
- **WireGuard**: `PrivateKey` del único `[Interface]` y `PublicKey` del `[Peer]` marcado con `# boveda: X`; sin marca o
  con dos bloques, no se adivina. **Wi-Fi**: alfabeto `wifi` (sin 0, O, 1, l, I), hasta 63.

Al hacer la 0.7.4:

- **«Darle acceso directo» no amplía nada**: la operación `dar_acceso` del nodo instala en el CT las raíces de los CT
  de sus límites, su firmante y el `from=` de su propia línea de la bóveda. La bóveda ya podía tocar eso por el nodo;
  ahora llega también por SSH. La clave de servidor del CT llega por el nodo (sin primera conexión a ciegas).
- **La misma clave de entrada**, no una por guest como decía el diseño: una sola que rotar (0.7.3) y el mismo
  `from=`. Una por guest no restringe más (el `from=` es el mismo) y multiplica lo que hay que rotar.
- **Solo CT.** En una VM habría que llevar los ficheros por `qm guest exec`; para eso está la línea del alta.
- **El mapa no se reescribe solo**: `ct: 151` sigue yendo por el nodo, que es lo que hay que hacer mientras el CT
  esté en él. Lo dice la página al terminar.
- **La imagen Docker queda para el final**, tras la 0.8, como se acordó.

Al hacer la 0.7.5 (pedida tras probar la web: «si estoy dentro no quiero que se bloquee»):

- **Desbloquear sigue siendo distinto de entrar.** Entrar (contraseña o passkey, `boveda/acceso.py`) dice quién
  eres. Desbloquear descifra la identidad age, que vive en memoria mientras la sesión está abierta. Juntarlos haría
  falta guardar la identidad cifrada con algo de la entrada, y eso sería otra copia de la llave. Lo descartado es
  eso. Lo que se arregla es que la sesión desbloqueada no caduque con el dueño usándola.
- **Cuenta el uso de verdad**, no solo las peticiones. `static/sesion.js` manda como mucho un `POST /sesion/seguir`
  por minuto de uso, con CSRF y sin datos. El servidor sigue mandando: caduca a los `BOVEDA_SESION_MIN` sin uso y el
  hilo de purga borra la identidad aunque el navegador esté cerrado.
- **Un aviso como el de los bancos**, 2 min antes (como mucho la mitad de la sesión). Con el aviso abierto, mover el
  ratón no cuenta; solo su botón o Escape. Antes de avisar, y antes de mandar a «Desbloquear», pregunta a
  `GET /sesion/estado`, que no la alarga, por si otra pestaña la usó.
- **Un tope absoluto** de `BOVEDA_SESION_MAX_HORAS` (12) desde el desbloqueo. Cubre a quien deja la pestaña abierta
  con algo que la toque sin parar. Se descartó la caducidad fija sin uso, porque era lo que molestaba, y también la
  sesión sin límite.

Al hacer la imagen Docker (0.8.1, `docs/DOCKER.md`):

- **Modo personal, sin ayudante.** El ayudante existe para que la web, sin root, pueda instalar versiones. En un
  contenedor la versión es la imagen y se cambia construyendo otra, así que el ayudante sobra. Meter un proceso de
  root en el contenedor para eso ampliaba lo que hay que defender. `BOVEDA_EMPAQUETADO=docker` solo cambia lo que
  dice la página Versiones, y exige el modo personal.
- **El motor, protegido como en producción.** Es el código de la imagen, de root y de solo lectura, con el sistema
  de ficheros entero de solo lectura. La diferencia con producción es que nadie lo vuelve a comprobar al arrancar:
  la comprobación es la firma de la etiqueta con la que se construyó.
- **La web sigue solo en loopback.** Se descartó abrir `0.0.0.0` dentro del contenedor «porque Docker aísla»: un
  `-p 8470:8470` la publicaría en la LAN. Se llega por un contenedor que comparte su red (Tailscale o Caddy) o con
  la red del anfitrión.
- **Sin imagen publicada.** Publicarla en un registro pediría otra firma (de la imagen) y otra cadena de confianza.
  Se construye desde la etiqueta firmada, como se instala todo lo demás.
- **La versión sale del `pyproject.toml` junto al código.** Producción y la imagen ejecutan `fuente/` por un `.pth`,
  sin metadatos de paquete, y el menú de la 0.8 enseñaba la versión vacía o la de un venv viejo.
