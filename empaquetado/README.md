# Bóveda: instalar, operar y límites

Web para gestionar los secretos de tu instalación (sops + age) **sin consola**: dar de
alta, asignar a un programa, entregar, rotar, retirar, revelar y adoptar. Corre en modo
personal (una persona, sin root) o en producción (un CT de Proxmox con ayudante de root).

## Cómo está hecha

| Fichero | Qué hace |
|---|---|
| `boveda/app.py` | Rutas Flask, sesión, CSRF, cabeceras y auditoría |
| `boveda/seguridad.py` | Identidad age con frase, sesiones, límite de intentos, validación y tapado |
| `boveda/registros.py` | Auditoría, diario (mismo formato que `ops/lib/diario.py`) y caché de ensayos |
| `boveda/mapa_texto.py` | Ediciones de TEXTO del mapa y las plantillas (conservan los comentarios) |
| `boveda/motor/contrato.py` | La interfaz `Motor` y `CONTRATO = 2` |
| `boveda/motor/paquete.py` | El driver: procesos hijos `python -I -B -m`, entorno en lista blanca, motor verificado y anclado |
| `boveda/motor/interpretes.py` | Lectura del texto de las herramientas; cada intérprete tiene su prueba de contrato |
| `boveda/motor/doble.py` | Doble en memoria para las pruebas, con fallos inyectables |
| `boveda/demo.py` | Repo de juguete y la orden `boveda-demo` |
| `boveda/servidor.py` | `boveda-web`: waitress, un proceso con hilos |
| `boveda/crear_identidad.py` | `boveda-crear-identidad` |

- **La web nunca importa código del motor.** Lo ejecuta como proceso hijo desde
  la instalación verificada, con `cwd = BOVEDA_DATOS` y un entorno en lista blanca. `SOPS_AGE_KEY` solo va en
  las operaciones que la necesitan. Los valores van solo por stdin.
- **Motor anclado.** La instalación tiene que ser la de `VERIFICADO` (solo
  lectura) y el commit aceptado en Salud. Los datos vigilados (`ops/` salvo el
  mapa, `.sops.yaml` y los hooks) no pueden cambiar desde su ancla. Si no se cumple, la web pasa a solo lectura: las escrituras dan
  409 y Salud enseña el `git diff --stat` con el botón «Aceptar este motor».
  Un commit que solo toca datos no desancla. Si desanclara, el propio
  «Guardar» lo haría, porque en la v1 datos y motor comparten checkout.

## Demo

```bash
pip install -e '.[pruebas]'
boveda-demo --motor ~/repo-de-datos        # web en http://127.0.0.1:8471/ e imprime la frase DE JUGUETE
```

## Instalar

```bash
./empaquetado/instalar.sh --modo taller --usuario --motor ~/repo-de-datos   # unidad --user, demo en :8471
sudo ./empaquetado/instalar.sh --version v0.1.0 [--arrancar]               # producción, etiqueta firmada
age-keygen | boveda-crear-identidad /var/lib/boveda/humano.age            # identidad nueva, pide la frase dos veces (no es la de otra cuenta)
age -d /var/lib/boveda/humano.age > /dev/null && echo "se abre"          # comprobar sin imprimir la clave
```

El taller verifica la etiqueta igual que producción (mismo git desarmado, mismos lanzadores `-IB`), contra su propio firmante en `~/.config/boveda/allowed_signers`; `--permitir-sin-firma` sigue siendo solo del taller.

Producción: `--firmantes FICHERO` la primera vez fija el firmante en
`/etc/boveda/allowed_signers`; después la etiqueta se verifica contra ese fichero, con la configuración
de git apagada. Las dependencias salen de `requirements.lock` con sus hashes. `fuente/`, `venv/` y
`VERIFICADO` quedan de root y de solo lectura: la web (usuario `boveda`) no puede cambiarlos. El
enlace `/opt/boveda/actual` apunta a la versión; la unidad ejecuta `actual/venv/bin/boveda-web`.

`--comprobar` dice qué haría sin tocar nada. `--desinstalar` deja la
configuración y el estado. `--prefijo DIR` (para pruebas) no ejecuta `systemctl`
ni `useradd`, ni usa la red. La unidad de producción lee
`/etc/boveda/boveda.env`, que lleva **solo rutas** (ver `boveda.env.ejemplo`).
Añade el checkout de datos a `ReadWritePaths` con `systemctl edit boveda`.

## Instalar desde Proxmox

`empaquetado/arranque-proxmox.sh` es lo que se ejecuta en la shell web de un nodo Proxmox, como root. Crea el
CT de la bóveda (Debian 13, no privilegiado, `nesting=1`), instala la etiqueta firmada, deja Tailscale aprobado
y la web detrás de `tailscale serve`, excluye la pimienta de las copias de todas las tareas del nodo, instala la
orden forzada y al final imprime la URL y un código de un solo uso. Nunca usa `tailscale funnel`.

Desde el repo clonado y en la etiqueta verificada ([`docs/instalar/proxmox.md`](../docs/instalar/proxmox.md)), en el
nodo:

```bash
git bundle create /root/boveda.bundle "refs/tags/$VERSION"
bash empaquetado/arranque-proxmox.sh --firmante ~/allowed_signers --bundle /root/boveda.bundle --etiqueta "$VERSION"
```

**`--solo-nodo` (0.4.1).** Con la bóveda ya instalada dentro de un CT (la ruta B de la guía, que es lo que esta
recomienda), `--solo-nodo --ct-existente N` no toca el CT: lee de él la clave pública de nodos, mide su IP desde el
nodo, comprueba la etiqueta en el nodo e instala las exclusiones de copia y la orden forzada. Se niega si el CT no
tiene la clave de nodos. `--fuente "$PWD"` o `--bundle FICHERO` valen como origen (la guía usa un bundle copiado
del CT a una carpeta temporal, verificado en el nodo y borrado al acabar). Desde la 0.4.7, sin `--firmante-nodos`
lee también del CT la clave pública de firma, si el asistente ya la creó, y enseña su huella.

**Confianza en el primer uso.** Antes de nada, el guion enseña la huella SSH del firmante con el que va a
verificar la etiqueta y pide escribir `si`. Esa huella se publica en la release: si no coincide con la de la
release, no sigas. Quien pudiera cambiar el `allowed_signers` antes que tú cambiaría lo que se instala, por eso
la comprobación con la release es el paso que importa. Después, el instalador no cambia el firmante fijado.

**Opciones.** `bash arranque-proxmox.sh --ayuda` las lista con sus valores por defecto. Cada valor se comprueba
con una expresión cerrada antes de tocar nada: un valor con `;`, `$( )`, comillas o saltos de línea se rechaza.
`--si` no pregunta la huella; úsalo solo con un guion ya revisado. `--bundle` sirve la etiqueta desde un fichero
(en lugar de `--fuente`), para un nodo sin salida a GitHub.

**El repo es público: `--fuente` basta.** `--fuente https://github.com/GGARRIDO-HOME/boveda.git` funciona sin
credenciales. `--bundle` sirve para un nodo sin salida a GitHub: la etiqueta llega como `git bundle` (`git bundle
create F refs/tags/vX.Y.Z` basta: un bundle sin `HEAD` es válido), y el guion lo empuja al CT. La guía del nodo usa
`--bundle` (copia el código desde el CT). Repetir la ejecución con `--bundle` también vale: el CT trae solo las
etiquetas con un refspec explícito, y después vuelve a verificar la firma.

**El nodo necesita `git`.** Lo comprueba antes de tocar nada (`apt-get install git`). El guion fija la configuración de
git que usa (sin `init.defaultBranch`, sin configuración global ni de sistema), así que no depende de la del nodo.

**Ver el estado de `tailscale serve`.** El guion comprueba que la web esté detrás de `serve` y que no haya funnel,
mirando todo el JSON. Para verlo a mano, desde el nodo:
`pct exec N -- tailscale serve status --json` (en `"Web"`, la entrada del nombre DNS apunta a `http://127.0.0.1:8470`;
en `"AllowFunnel"` no puede haber ninguna entrada).

**Si algo falla**, el guion dice en qué paso se detuvo. Se vuelve a ejecutar con los mismos argumentos: lo ya
hecho no se repite. Si el CT ya existe, se añade `--ct-existente N`, que retoma el CT sin crearlo (y se niega si
no es un CT no privilegiado).

**Qué toca en el nodo.** Añade `/var/lib/boveda/pimienta-huellas` y `/var/lib/boveda/.ssh` a la lista de
exclusiones de **todas** las tareas de copia, conservando las que ya tenían. Como `pvesh set --exclude-path`
sustituye la lista entera, el guion manda la lista completa y comprueba después que no se perdió ninguna; si se
perdió, se detiene.

**El código del nodo se verifica en el propio nodo.** El nodo obtiene la fuente por su cuenta (clon de
`--fuente` o `--bundle`), verifica la etiqueta con `git verify-tag` desarmado contra el firmante que confirmaste
(exige `tag <etiqueta>`) y ejecuta `instalar_nodo.py` y `orden_forzada.py` de ese objeto. Nada leído del CT se
ejecuta en el nodo. Requiere `git` en el nodo: si falta, el guion se niega antes de tocar nada.

**Orden forzada.** `instalar_nodo.py` instala la orden con las claves públicas que el CT genera como `boveda`.
`--nodo` (por defecto, `hostname -s`) es el nombre con el que la bóveda configura este nodo. `--cts-nodo` (por
defecto, los CT del nodo menos la bóveda) y `--raices` (por defecto `/opt,/srv`, desde la 0.4.1) fijan qué
CT y rutas de CT puede tocar esa orden. Nunca `/etc` entero: un subdirectorio concreto de `/etc` (por ejemplo
`/etc/postfix` o `/etc/ssl/private`) se añade con `--raices`, explícito. `--raices-nodo`
(vacío por defecto) fija las rutas del propio nodo. Ninguna raíz puede ser un directorio del sistema (`/etc`, `/usr`,
`/var`, `/lib`, `/bin`, `/sbin`, `/boot`, `/root`) ni padre de uno, ni caer en la lista negra (`/etc/boveda`,
`/etc/pve`, `/root`, cron, systemd, ssh, apt, `/usr/local/bin`…). La IP de `from=` la mide el nodo, no el CT: con
IP fija, la de `pct config`; con DHCP, la del espacio de red del CT leído desde el nodo (`lxc-info` y `nsenter`). Si
el CT dice otra cosa, o no se puede saber, no se continúa. `--firmante-nodos FICHERO` añade la clave
pública de firma de la bóveda; sin ella, el nodo acepta SSH y límites, pero ninguna configuración firmada hasta
que se añade, repitiendo el guion (que la lee sola del CT desde la 0.4.7) o con `instalar_nodo.py --firmante-pub`.

**Restaurar una copia.** La clave SSH de los nodos (`/var/lib/boveda/.ssh`) está excluida de las copias. Tras
restaurar, vuelve a instalarla en los nodos.

**Lo que no está probado todavía.** Las pruebas (`tests/test_arranque_proxmox.py`) usan dobles de `pct`,
`pvesh`, `pveam`, `tailscale` y `ping`: comprueban qué se pide, en qué orden y qué se niega, pero no ejecutan el
código que corre dentro del CT. Ese código lo vigilan shellcheck y la lectura. La parte del nodo sí se ejecuta de
verdad (`tests/test_arranque_nodo.py`: git, `ssh-keygen -Y`, `instalar_nodo.py` y `orden_forzada.py` sobre una raíz
temporal). Antes de usarlo en un nodo real, pruébalo en uno de pruebas. Las funciones de `instalar.sh` y
`boveda-ayudante nuevo-codigo` se llaman según su contrato.

## Lo que enseñó el ensayo de la 0.3.2 (18-11, nodo2)

Se ensayó el guion con un CT desechable y Tailscale real. El nodo, Tailscale, `serve` y la cabecera funcionaron; el guion
se paró tres veces por fallos que los dobles de `pct` no veían, porque no ejecutan lo que corre dentro del CT. La 0.3.2
los arregla y los prueba ejecutando las funciones `ct_*` fuera de `pct` (`tests/test_032_guion.py`):

- `ct_sops` escribía en una carpeta que `ct_preparar` creaba después. Ahora usa un temporal propio.
- Dentro del CT el `PATH` no incluía `/usr/local/bin`, donde están `sops` y `boveda-ayudante`. `en_ct` fija el `PATH`
  completo y el locale `C.UTF-8` (el del nodo, `en_US.UTF-8`, no está generado en el CT).
- Repetir con un bundle sin `HEAD` paraba con `couldn't find remote ref HEAD`. Ahora `ct_actualizar` trae solo las etiquetas.
- La etiqueta por defecto es la de la versión del paquete; una prueba obliga a que coincidan.

**Aprobación de Tailscale (B4, pendiente).** El enlace de aprobación lo da el CT. El guion solo lo imprime si tiene la forma
exacta de un enlace de `login.tailscale.com/a/…`, pero un CT hostil podría dar el enlace de un equipo del atacante. Al
aprobar, compara en la página de Tailscale el nombre del equipo con el que espera (`--hostname`, por defecto `boveda`).

## El ayudante con root (0.3.0)

La web no tiene root. Lo que lo necesita lo hace `boveda-ayudante.service`, activado por
`boveda-ayudante.socket` en `/run/boveda/ayudante.sock` (solo llaman root y el uid `boveda`).
Solo acepta los verbos de `boveda/ayudante_protocolo.py`; ninguno ejecuta una orden libre.

En la consola de root (nunca por el socket):

```bash
sudo /opt/boveda/actual/venv/bin/boveda-ayudante nuevo-codigo   # código de instalación: uno solo, 30 min
sudo /opt/boveda/actual/venv/bin/boveda-ayudante reabrir        # quita la marca: la web vuelve al asistente
sudo /opt/boveda/actual/venv/bin/boveda-ayudante marcar         # marca «instalada» si hay identidad y BOVEDA_LOGINS
sudo /opt/boveda/actual/venv/bin/boveda-ayudante volver vX.Y.Z # vuelve a una versión instalada, aunque esté bajo el suelo
```

Detalles en `docs/INSTALADOR-WEB.md` §2. Las dependencias de una versión se instalan sin red, desde las
ruedas de `instalar.sh --paquetes`, con los hashes del `requirements.lock` firmado.

## Migración desde 0.2.x

La 0.3.0 cambia el arranque: la web sin marca de «instalada» entra en el asistente `/instalar`. Para no caer
ahí al actualizar, `instalar.sh` pone la marca cuando ya hay lo que el asistente pediría:

| Estado del CT antes de actualizar | Qué pasa |
|---|---|
| Identidad (`BOVEDA_IDENTIDAD`) **y** `BOVEDA_LOGINS` en `boveda.env` | `instalar.sh` ejecuta `boveda-ayudante marcar`, con las mismas comprobaciones que el verbo de la web (identidad, logins, `tailscale serve` activo y sin funnel). Si pasan, la web arranca en modo normal. Si no, **`instalar.sh` para con error** (`fallo`), antes de tocar `actual`, las unidades o la web: la web sigue como estaba, sin reiniciarse. Se sigue arreglando `tailscale` y se vuelve a ejecutar la misma orden (`--version vX.Y.Z`); la migración se reintenta sola, y después se reinicia la web. |
| Sin identidad (la 0.2.x nunca la creó) | La web entra en el asistente. Con el clon de datos y su clave preparados, el asistente crea la identidad, conecta el repo y termina. |
| Identidad sin clave pública registrada | El asistente pide la frase de la identidad (con límite de intentos), lee la clave pública y la registra. No inventa un rescate: esa instalación no lo tenía, así que «bóveda nueva» no está disponible, pero «conectar» sí. |

Antes de actualizar, `tailscale serve` tiene que estar activo (`tailscale serve status`) y sin funnel. Después,
`boveda-ayudante marcar` repite las comprobaciones si hace falta, sin cambiar nada más.

## El límite de Python con la identidad en memoria

La identidad se descifra (age con scrypt, `pyrage.passphrase`) **en memoria**,
en un `bytearray` que se sobrescribe con ceros al bloquear, tras
`BOVEDA_SESION_MIN` minutos sin uso o a las `BOVEDA_SESION_MAX_HORAS` de
desbloquearla. Un hilo la purga aunque no lleguen peticiones. El navegador
cuenta el uso que el servidor no ve y avisa antes del bloqueo; sin JS, la
sesión caduca igual a los minutos sin peticiones.

**Pero Python deja copias inmutables.** Hay varias:

- `pyrage` devuelve el texto descifrado como `bytes`;
- para pasar la identidad al hijo por `SOPS_AGE_KEY` hay que convertirla en `str`;
- un valor pegado llega a Flask como `str`;
- un valor revelado se convierte en `str` al renderizar la página.

Esas copias quedan en el montón hasta que el recolector reutiliza la memoria, y
no se pueden borrar desde Python puro. El `bytearray` es «lo mejor que permite
Python», no una garantía. Por eso la unidad lleva `LimitCORE=0` y
`MemorySwapMax=0`, y por eso el aislamiento de verdad es el CT propio: quien sea
root en la máquina de la bóveda puede leer su memoria.

## Riesgo aceptado: cabeceras de Tailscale desde procesos locales

La web confía en `Tailscale-User-Login` que llega por `tailscale serve`, que escucha en la web en
`127.0.0.1:8470`. Cualquier proceso local del CT puede enviar esa cabecera directamente a ese puerto y
saltarse el login. **Riesgo aceptado** por ahora, por esto:

- Este CT es de la bóveda y solo corre la web (usuario `boveda`) y `tailscaled`. Un proceso local con
  capacidad de conectar a loopback ya está dentro de la máquina donde está la identidad en memoria, y eso
  el diseño ya lo asume (ver el límite de Python en el README raíz).
- Un destino `unix:` en `tailscale serve` (un socket 0600 que solo abre tailscaled) cerraría el hueco.
  **No está comprobado**: en el entorno de desarrollo no hay `tailscale`, así que no se ha podido ver si la
  versión de producción lo admite. Pendiente: comprobarlo con `tailscale serve --help` en el CT antes de
  cambiar nada. Si lo admite, la web escucharía en el socket y el puerto TCP quedaría solo para el taller.

Consecuencias que el riesgo también trae (y que el primer texto no decía):

- **Agotar el límite del dueño.** Un proceso local puede mandar `Tailscale-User-Login: <dueño>` a
  `127.0.0.1:8470` y gastar sus intentos fallidos: el límite cuenta por login cuando la lista de logins lo
  admite. El dueño queda bloqueado 15 minutos, pero no pierde nada más. Sin lista de logins (taller), el
  límite cuenta por IP, así que no se puede saltar cambiando la cabecera.
- **Usar el asistente de arranque.** Si la bóveda aún no existe, el asistente está detrás del mismo filtro de
  login: un proceso local con la cabecera del dueño llega a `/arranque`. El asistente sigue exigiendo una
  frase nueva de 12 caracteres, la clave de rescate se enseña una sola vez y nunca pisa una bóveda existente;
  pero quien lo use crea la identidad. Por eso el riesgo se acepta solo mientras el CT esté en manos de la bóveda.
