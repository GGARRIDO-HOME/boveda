# Bóveda

Web para gestionar los secretos de tu instalación **sin consola**: dar de alta,
asignar a un programa, entregar, rotar, retirar, revelar y adoptar. Trabaja
sobre un vault cifrado con sops y age. No sustituye ni el cifrado ni el
despliegue: los maneja.

Corre en dos modos. **Personal:** una persona, en su ordenador, sin root. **Producción:** un servidor Linux (CT,
VM o máquina) con un ayudante de root. Para instalarla, en cualquiera de los dos:
**[`docs/INSTALAR.md`](docs/INSTALAR.md)**.

| Documento | Qué cuenta |
|---|---|
| [`docs/INSTALAR.md`](docs/INSTALAR.md) | **Instalarla, paso a paso**: en tu ordenador, en un servidor Linux o en Proxmox |
| [`docs/ACCESO.md`](docs/ACCESO.md) | Acceso a la web: usuario, contraseña, passkeys y qué puede hacer cada persona (proponer, aprobar o administrar) |
| [`docs/PERSONAL.md`](docs/PERSONAL.md) | Modo personal: la bóveda en tu máquina, sin root |
| [`docs/MAQUINAS.md`](docs/MAQUINAS.md) | Secretos en cualquier máquina, por ssh o en local |
| [`docs/KUBERNETES.md`](docs/KUBERNETES.md) | Servicios en Kubernetes (k3s): un `Secret` es como el `.env` de un servicio |
| [`docs/ESQUEMA.md`](docs/ESQUEMA.md) | Formato del registro (esquema 1): qué secretos hay y dónde se escriben |
| [`docs/ROTACION.md`](docs/ROTACION.md) | Cómo se cambia cada clave y cómo se quita la anterior |
| [`docs/INSTALADOR-WEB.md`](docs/INSTALADOR-WEB.md) | Instalar, configurar, actualizar y operar desde la web (producción) |
| [`docs/ORDEN-FORZADA.md`](docs/ORDEN-FORZADA.md) | El único comando que la clave de la bóveda puede ejecutar en un nodo |
| [`docs/FIRMA.md`](docs/FIRMA.md) | Cómo se firma una versión del motor |
| [`docs/MCP.md`](docs/MCP.md) | Conectar un agente (Claude, Codex…): el servidor MCP que lee nombres y propone cambios |
| [`docs/API-AGENTES.md`](docs/API-AGENTES.md) | API de agentes: leen y proponen, nunca aplican |
| [`docs/INTERFAZ-0.8.md`](docs/INTERFAZ-0.8.md) | La web: qué pantalla enseña qué, y por qué |
| [`docs/DOCKER.md`](docs/DOCKER.md) | La bóveda en Docker: construirla desde la etiqueta firmada, detrás de Tailscale o de un proxy |
| [`docs/MODELO-DE-AMENAZAS.md`](docs/MODELO-DE-AMENAZAS.md) | Qué protege la bóveda, qué no y dónde están las claves en claro |

## Instalar

**Guía paso a paso: [`docs/INSTALAR.md`](docs/INSTALAR.md).** Se clona el repo, se elige la última versión, se
comprueba su firma y se instala en tu ordenador (Linux, WSL o macOS, sin root), en un servidor Linux, en Proxmox o en
Docker ([`docs/DOCKER.md`](docs/DOCKER.md)).

## La firma de las versiones

Solo se instalan versiones (etiquetas `vX.Y.Z`) firmadas por su autor. La clave pública está en
[`empaquetado/allowed_signers`](empaquetado/allowed_signers) y su huella es:

```text
SHA256:K2tCYGVWsdL5MktxxU4WgmRW3hi8vTldZ5v/QTf1+bM
```

`git verify-tag` tiene que enseñar esa huella. Cómo se firma: [`docs/FIRMA.md`](docs/FIRMA.md).

## Qué hace

La web (0.8, [`docs/INTERFAZ-0.8.md`](docs/INTERFAZ-0.8.md)) tiene un menú lateral: Resumen, Infraestructura,
Servicios, Secretos, Proveedores, Claves SSH, Dependencias, Operaciones, Actividad, Miembros y Configuración, con un buscador
(Ctrl+K) en la cabecera.

- **Sin desbloquear:**
  - **Resumen y Operaciones:** lo que hay que revisar, por fases. **Diagnóstico** (en Configuración): huellas,
    coherencia, verificar, diferencias detectadas, estado del motor y operaciones abiertas.
  - **Secretos y su ficha**, **Claves SSH** y el mapa de **Dependencias**.
  - **Proveedores:** quién da cada clave (LiteLLM, OpenRouter, GitHub…), qué servicios la usan y cuáles se comparten.
  - **Servicios y su ficha:** qué variables pide cada uno y a qué secreto
    apunta cada una. Los de `mundo: desarrollo` llevan la etiqueta «visible
    para los agentes».
  - **Actividad:** diario y auditoría.
- **Con la sesión desbloqueada:**
  - **Alta** (valor pegado o generado).
  - **Cambiar valor** de un secreto que ya existe (pegado o generado): vault, despliegue y verificación.
  - **Asignar** una variable a un secreto, **simular y aplicar los cambios**.
  - **Nuevo servicio:** de un `.env.example` solo se toman los nombres.
  - **Rotar** cualquier modo que el motor sabe rotar (`interna`, `externa`, `postgres`, `mysql`, `derivada` con herramienta) con un solo flujo: dónde se usa (con el formato de cada destino), búsqueda de copias no declaradas (sin copias fuera del mapa no se ensaya), ensayo, confirmación, aplicación y verificación contra el proceso vivo. `no_rotar`, `manual`, `derivada` sin herramienta e `infrastructure` se niegan, y dicen por qué.
  - **Copias en bases de datos:** tras rotar, la operación queda abierta hasta que una persona marca cada copia con la huella del valor nuevo.
  - **Retirar:** con destinos, primero los pasos; sin destinos, `sops unset`.
  - **Revelar:** vuelve a pedir la frase y queda en la auditoría.
  - **Adoptar** lo que solo está en un CT.
  - **Guardar** (commit sin valores) y **Subir**.

Todo lo que toca producción pasa por **ensayo → confirmación → aplicar**.

## Cómo está hecha

| Fichero | Qué hace |
|---|---|
| `boveda/app.py` | Rutas Flask, sesión, CSRF, cabeceras y auditoría |
| `boveda/seguridad.py` | Identidad age con frase, sesiones, límite de intentos, validación y tapado |
| `boveda/registros.py` | Auditoría, diario (mismo formato que `ops/lib/diario.py`) y caché de ensayos |
| `boveda/mapa_texto.py` | Ediciones de **texto** del mapa y las plantillas, que conservan los comentarios |
| `boveda/motor/contrato.py` | La interfaz `Motor` y `CONTRATO = 2` |
| `boveda/motor/paquete.py` | El driver: `python -I -B -m boveda.motor.X` como procesos hijos, entorno en lista blanca, motor verificado y anclado, git desarmado. Sustituye al driver de `ops/` (no conviven) |
| `boveda/motor/localizar.py` | Ensayo de un destino: dónde escribiría la bóveda, leyendo el fichero real del guest. Solo lectura; el valor no sale del guest |
| `boveda/motor/interpretes.py` | Lectura del texto de las herramientas; cada intérprete tiene su prueba de contrato |
| `boveda/motor/doble.py` | Doble en memoria para las pruebas |
| `boveda/motor/{datos,registro,huellas,cerrojo,diario,entorno,parche_env}.py` | **El motor**, trasladado del repo de datos `ops/lib/`. Corre como proceso hijo: la web no lo importa, y una prueba lo vigila. El registro sigue el [esquema 1](docs/ESQUEMA.md) |
| `boveda/motor/escritores/` | Un módulo por formato de destino que no es `.env` (`fichero`, `pem`, `yaml`, `yaml_lista`, `env_ml`, `env_linea`, `php`, `postfix_sasl`, `postgres_fila`), trasladado de `ops/escribir-destino.py`: el mismo guion byte a byte, con el valor dentro del guion y nunca en argv |
| `boveda/motor/entrega.py` | Entrega de UN destino con formato: el valor se lee del vault en el hijo y lo escribe su escritor; `modo` y `dueno` en un fichero entero, con relectura. `python -I -B -m boveda.motor.entrega NOMBRE INDICE --aplicar`. No toca el registro |
| `boveda/conectores/{base,proxmox,local}.py` | Cómo llega el motor a un destino: ssh al nodo y `pct exec` / `qm guest exec --pass-stdin 1`, o la máquina local. La topología sale de los datos |
| `boveda/conectores/orden_forzada.py` y `operaciones.py` | **La orden forzada**: lo único que la clave de la bóveda puede ejecutar en un nodo. Lista cerrada de operaciones, rutas exactas por CT y un lado cliente que valida lo que vuelve. Detalle en [`docs/ORDEN-FORZADA.md`](docs/ORDEN-FORZADA.md) |
| `boveda/motor/desplegador.py` y `render.py` | El desplegador, reescrito en Python desde `ops/desplegar-secretos.sh` con los mismos mensajes. Habla con el destino solo por operaciones (`boveda/conectores/operaciones.py`): leer, escribir con la huella previa, recrear, estado de contenedores. Las órdenes remotas de antes (`_remotas.py`) ya no existen; su texto está en la historia de git (`origin/main`). Y el render de `ops/vault-render.py`, ahora en memoria |
| `boveda/motor/adopcion.py` y `copias.py` | Adoptar en el vault lo que solo vive en un CT (`vault-capturar.py`; escribir solo con `--escribir`) y buscar copias no declaradas de un secreto (`buscar-copias.py`), trasladados del repo de datos. Los nodos y las VM salen de `boveda.yaml`. La lectura en seco la mide `ops/paridad/paridad.py` del repo de datos. `--huella` calcula la huella con pimienta de una variable (solo lectura): la web la enseña y la declara como `origen.huella` (16 hex), que la captura comprueba con la pimienta. |
| `boveda/motor/verificacion/{vivo,coherencia,ensayo}.py` | Las tres verificaciones del repo de datos, trasladadas tal cual: `vivo` (¿el proceso vivo usa lo que dice el vault?), `coherencia` (¿cuadran las listas del sistema de secretos?) y `ensayo` (el `.env` renderado frente al vivo). Solo leen, y se ejecutan con `python -m`. La paridad la mide el arnés del repo de datos, en seco y escribiendo en el taller; los fallos heredados están en `tests/test_motor_verificacion.py`, marcados `xfail` |
| `boveda/motor/rotacion/derivada_web.py` | La derivada en cuatro órdenes (`ensayo`, `entregar`, `aplicar`, `cancelar`) para la web, que no puede esperar a una persona dentro de un proceso. Solo `aplicar` acepta una ruta de entrega de la bóveda; destruye la entrega pase lo que pase. Nuevo y opcional: `rotar.py` no cambia |
| `boveda/motor/rotacion/derivada.py` | Secretos `derivada` con su herramienta: apr1 y bcrypt para basicAuth. La contraseña se entrega en un fichero 0600 de `/dev/shm` que se sobrescribe con ceros y se borra (por descriptor, sin seguir enlaces), y el servidor no cambia hasta que la persona confirma que la tiene. Detalle en [`docs/ESQUEMA.md`](docs/ESQUEMA.md) |
| `boveda/motor/rotacion/` y `boveda/motor/vault/` | La rotación, trasladada tal cual de `ops/rotar.py`, `rotar-clave-bd.py`, `boveda.py` (línea a línea, con cerrojo, diario y `reanudar`), `rotar-menu.py`, `pendientes-rotacion.py` y de `vault-poner.py`, `vault-sacar.py`, `vault-huellas.py` (`vault/`: lo que lee o escribe el fichero cifrado). Las herramientas se llaman como módulos (`python -m`), no por ruta. Paridad medida con `ops/paridad/paridad.py` del repo de datos, y el fallo heredado de cifrar en claro queda como `xfail` para el 3d |
| `boveda/demo.py` | Repo de juguete y la orden `boveda-demo` |
| `requirements.lock` y `docs/FIRMA.md` | Las dependencias con versión exacta y hashes, y cómo firma el dueño una versión del motor en su portátil y el `CHANGELOG.md` |
| `boveda/servidor.py` | `boveda-web`: waitress, **un solo proceso** con hilos, no volcable |
| `boveda/crear_identidad.py` | `boveda-crear-identidad` |

**Motor (opción C).**
- La web **no importa** código del motor. Cada herramienta corre como proceso
  hijo, `python -I -B -m boveda.motor.X` desde la instalación verificada (con
  `cwd = BOVEDA_DATOS`), con un entorno en lista blanca.
- La identidad solo va en `SOPS_AGE_KEY`, y solo en las operaciones que la
  necesitan. `boveda importar` la cede a un proceso hijo por un descriptor antes de tocar nada: ningún filtro del origen la ve. Los valores, solo por stdin. La salida se tapa antes de llegar a
  ninguna pantalla.

**Motor anclado.**
- El motor es la instalación VERIFICADA de `ops/instalar-motor.sh` (su commit
  es el de `VERIFICADO`, su árbol es de solo lectura) y el ancla es el commit
  que aceptaste (`BOVEDA_ESTADO/motor-anclado`: `motor=` y `datos=`).
- Los datos: lo vigilado es `ops/` salvo el mapa, `.sops.yaml`, `boveda.yaml`
  (máquinas y bases de datos, desde la 0.4), `.githooks/` y `.pre-commit-config.yaml`. Un cambio ahí, sin commit o ya commiteado, desancla
  hasta que lo aceptes.
- **Modo taller** (`BOVEDA_MODO=taller`): el motor es el código de este checkout,
  **sin firma**, con datos de juguete y solo loopback. La interfaz lo dice. Producción
  no arranca con `BOVEDA_SIN_TAILSCALE`, y el taller no admite `BOVEDA_MOTOR`.
- **Modo personal** (`BOVEDA_MODO=personal`): una persona en su máquina, sin root ni
  ayudante. El motor es el paquete instalado, del mismo usuario que la web, así que
  no protege del propio usuario ([`docs/PERSONAL.md`](docs/PERSONAL.md)). Los datos
  se vigilan igual.
- Si no se cumple, la web pasa a **solo lectura**: las escrituras dan 409 y
  Diagnóstico enseña el `git diff --stat` con el botón «Aceptar este motor», que pide
  la frase.
- Un commit que solo toca datos no desancla.
- Un fichero ignorado por git dentro de `ops/` (salvo `__pycache__`) o marcado
  con `skip-worktree` sí desancla. Los hijos no leen ni escriben `.pyc` en el
  checkout.
- Aceptar el motor enseña el parche completo y ancla **el HEAD que se
  enseñó**. Si cambió entre la revisión y el clic, da 409.

**Lo ensayado es lo que se aplica.** Cada ensayo guarda la huella del estado:
HEAD, mapa, vault y plantillas. Si algo cambia antes de confirmar, aplicar da
409 y pide volver a ensayar.

**Git desarmado.** Todo git que lanza la bóveda va con `core.fsmonitor=false`,
`core.hooksPath=<motor>/ops/hooks`, `commit.gpgsign=false`,
`core.sshCommand=ssh` y `credential.helper=` vacío. «Subir a la copia remota» necesita, por eso,
un remoto por SSH: la deploy key de la bóveda.
- El pre-commit del repo de datos (cifrado, huellas al día, colados) sigue
  ejecutándose, pero **el del commit anclado**. Nunca la copia sin ancla de
  `.git/hooks`, ni una orden metida en `.git/config`.
- El commit corre sin `SOPS_AGE_KEY`.
- Es el patrón de CVE-2026-55607 (git sobre lo que escribió otro).

## Demo en local

```bash
pip install -e '.[pruebas]'
boveda-demo --motor ~/repo-de-datos
```

`boveda-demo`:
- monta un repo **de juguete** en una carpeta temporal: un par age propio,
  vault cifrado con `sops`, mapa con cinco secretos, dos programas (uno de
  desarrollo), y `ssh`/`pct`/`docker` falsos;
- arranca la web en <http://127.0.0.1:8471/>;
- imprime la frase de **la identidad de juguete**, nueva en cada demo.

Del checkout del repo de datos solo copia lo **versionado** de `ops/` y las
plantillas: un `.env` real sin versionar no sale de allí.

Opciones: `--dir D` reutiliza una demo ya montada y `--solo-montar` solo monta
el repo.

## Taller (pruebas con datos de juguete)

Una instalación de taller prueba la bóveda con datos de juguete, sin SSH a producción. Se instala como tu
usuario y **sin root**:

```bash
git clone https://github.com/GGARRIDO-HOME/boveda.git ~/boveda
cd ~/boveda
./empaquetado/instalar.sh --modo taller --usuario --motor ~/repo-de-datos --arrancar
systemctl --user status boveda-taller        # web en http://127.0.0.1:8471/
```

- Crea un venv en `~/.local/share/boveda/` y una unidad `systemd --user`
  (`boveda-taller.service`) sobre el repo de juguete de `boveda-demo`.
- Se repite sin romper nada: `--comprobar` dice qué haría y `--desinstalar` lo
  quita, dejando configuración y estado.
- Para entrar desde tu navegador: `ssh -L 8471:127.0.0.1:8471 <máquina de taller>`.
- **Nunca** pongas en la instancia de taller una identidad real ni un checkout
  con datos de producción. Quien tenga root en esa máquina podría leerlos.

## Producción (servidor Linux o CT de Proxmox)

**La guía, paso a paso: [servidor Linux](docs/instalar/servidor.md) o [Proxmox](docs/instalar/proxmox.md).** En resumen:

1. **Clonar y comprobar** en la máquina donde se instala: la última etiqueta, verificada contra
   `empaquetado/allowed_signers` ([«La firma de las versiones»](#la-firma-de-las-versiones)).
2. **Instalar:** en un servidor o un CT, `empaquetado/instalar.sh --tailscale` (fija el firmante, vuelve a
   verificar, y deja Tailscale aprobado y `tailscale serve`, nunca funnel). En Proxmox, además, una orden en el nodo
   (`empaquetado/arranque-proxmox.sh --solo-nodo`) instala la orden forzada y las exclusiones de copia.
3. **Tu usuario**: `boveda-ayudante acceso enlace TU_NOMBRE` (en Proxmox, `pct exec 140 -- /usr/local/bin/boveda-ayudante …`) te da un enlace para poner la contraseña.
4. **El asistente `/instalar`**, en el navegador, con el código de un solo uso, en cuatro partes: **tu identidad**
   (la frase y la clave de rescate, que se ve una vez), **tus datos** (nueva, conectar o importar), **preparar** (la
   frase otra vez: pimienta, clave de firma de los nodos y huellas, seguidos) y **tu kit de recuperación** (se
   descarga una vez; al confirmarlo, ancla y termina sola). Al terminar, la web pasa a su modo normal.
5. **Versiones**, con la bóveda desbloqueada: las siguientes etiquetas se instalan desde la web, siempre verificadas
   contra el firmante fijado. La consola de root (`boveda-ayudante volver vX.Y.Z`) es la única forma de bajar de la
   versión mínima.

Consola de root del CT (nunca por el socket): `boveda-ayudante nuevo-codigo`, `acceso …`, `reabrir`, `marcar` y
`volver vX.Y.Z`.

**Qué deja el instalador** (`empaquetado/instalar.sh`, idempotente): el usuario de sistema `boveda`, un venv por versión
en `/opt/boveda/versiones/<v>/` (de root y de solo lectura) con el enlace `actual`, `/etc/boveda/boveda.env` (solo si no
existe, solo rutas y ajustes), `/var/lib/boveda` (0700) y la carpeta del repo de datos (`BOVEDA_DATOS`, por defecto
`/srv/boveda/datos`). La unidad `boveda.service` va endurecida: `NoNewPrivileges`, `ProtectSystem=strict` (solo
escribe en el estado y en el repo de datos), `ProtectHome`, `PrivateTmp`, `PrivateDevices`, sin capacidades,
`LimitCORE=0` y `MemorySwapMax=0`.

**Migración desde 0.2.x** (solo por consola, la 0.2.x no tiene ayudante): `instalar.sh --version vX.Y.Z` desde el
checkout de esa versión. Si ya hay identidad y `BOVEDA_LOGINS`, el instalador marca la bóveda como instalada y no se
vuelve al asistente. Detalles en [`empaquetado/README.md`](empaquetado/README.md#migración-desde-02x).

## Configuración

Va en `/etc/boveda/boveda.env`, que lleva **solo rutas y ajustes**, nunca un
valor. Ver [`empaquetado/boveda.env.ejemplo`](empaquetado/boveda.env.ejemplo).

| Variable | Qué es | Por defecto |
|---|---|---|
| `BOVEDA_MODO` | `produccion`, `personal` (tu máquina, sin root ni ayudante, [`docs/PERSONAL.md`](docs/PERSONAL.md)) o `taller` (código sin firmar, datos de juguete) | `produccion` |
| `BOVEDA_MOTOR` | Instalación verificada del motor (venv/, fuente/, VERIFICADO); en taller, no se admite | — |
| `BOVEDA_DATOS` | Repo de datos; en la v1, el mismo checkout que el motor | — (personal: `BOVEDA_ESTADO/datos`) |
| `BOVEDA_ESTADO` | Auditoría, caché de ensayos y ancla (0700) | `~/.local/share/boveda` |
| `BOVEDA_IDENTIDAD` | Identidad age cifrada con frase (scrypt) | — (personal: `BOVEDA_ESTADO/identidad.age`) |
| `BOVEDA_ESCUCHA` / `BOVEDA_PUERTO` | Solo loopback; la app no arranca en otra dirección | `127.0.0.1` / `8470` |
| `BOVEDA_ACCESO` | Quién entra: `clave` (usuario, contraseña y passkeys, [`docs/ACCESO.md`](docs/ACCESO.md)) o `tailscale` (solo la cabecera de Tailscale, lo de antes de la 0.4) | `clave`; `tailscale` si hay `BOVEDA_LOGINS` o `BOVEDA_SIN_TAILSCALE` |
| `BOVEDA_URL` | URL con la que abres la web (`https://…` o `http://localhost:puerto`). Fija el origen de las passkeys y los enlaces de `boveda acceso enlace`; sin ella, solo contraseña | — |
| `BOVEDA_ACCESO_DIAS` | Días sin uso que dura una sesión de acceso | `30` |
| `BOVEDA_LOGINS` | Logins de Tailscale permitidos, separados por comas. Con `BOVEDA_ACCESO=tailscale`, **obligatorio**. Con `clave`, opcional: si está, se exige la cabecera **además** de la contraseña | — |
| `BOVEDA_MARCA_INSTALADA` | Fichero que dice que la bóveda está instalada. Producción sin él: la web solo sirve el asistente `/instalar` (código por consola, `docs/INSTALADOR-WEB.md` §3) | `/etc/boveda/instalada` |
| `BOVEDA_REPO_ORIGEN` | Origen de las etiquetas de la página Versiones (solo `https` en producción; no se cambia desde la web) | `https://github.com/GGARRIDO-HOME/boveda.git` |
| `BOVEDA_DESCARGAS` | Clon de descargas de Versiones; las ruedas van a su hermano `paquetes/<etiqueta>` | `/var/lib/boveda/descargas/boveda.git` |
| `BOVEDA_FIRMANTES` | Firmante fijado de las etiquetas (solo lectura para la web) | `/etc/boveda/allowed_signers` |
| `BOVEDA_AYUDANTE_SOCKET` | Socket del ayudante de root (lo que la web usa para lo que necesita root) | `/run/boveda/ayudante.sock` |
| `BOVEDA_AGENTES_PROHIBIDOS` | Guests y nodos que los agentes no pueden usar como destino, separados por coma (por ejemplo `210,250`). **Sin definir**: la API de agentes no admite propuestas de programa, asignación ni destino (503 con el motivo). Definida y vacía: ninguna fija; siguen las de `mundo: desarrollo` del registro | — |
| `BOVEDA_AGENTES_LAN` | `IP:puerto` privados del canal de agentes en la red local, con TLS propio ([`docs/API-AGENTES.md`](docs/API-AGENTES.md)). Sin definir, se abre y se cierra desde la web (Miembros › Conectar un agente). En un contenedor, `0.0.0.0:8472` | — |
| `BOVEDA_AGENTES_LAN_DIRECCION` | La dirección y el puerto que se dan a los agentes, si no son los de escucha (un contenedor, un `Service`) | la de escucha |
| `BOVEDA_AGENTES_ACIERTOS` | Propuestas de agentes con un valor del vault que meten al testigo en cuarentena (sin revocarlo ni cambiar sus respuestas: el dueño decide). | `3` |
| `BOVEDA_AGENTES_TECHO_DIA` | Propuestas por testigo y día (UTC), con o sin valor; al llegar, 429 para todos. | `200` |
| `BOVEDA_SIN_TAILSCALE` | `1` = arrancar sin `BOVEDA_LOGINS`. Solo para el taller y la demo, que lo ponen solos | `0` |
| `BOVEDA_COOKIE_SEGURA` | Cookie `Secure` | `1` |
| `BOVEDA_SESION_MIN` | Minutos sin uso hasta bloquear. Cuenta el uso de verdad (teclado, ratón, rueda) y avisa dos minutos antes, con «Seguir trabajando» | `15` |
| `BOVEDA_SESION_MAX_HORAS` | Horas como mucho desde que se desbloquea, se use o no; luego hay que volver a poner la frase (`0` = sin tope) | `12` |
| `BOVEDA_INTENTOS` / `BOVEDA_VENTANA_MIN` | Fallos de frase por login (o IP) y su ventana | `5` / `15` |
| `BOVEDA_PIMIENTA` | Pimienta de las huellas. Antes se llamaba `HOMELAB_PIMIENTA`, y ese nombre sigue aceptándose | `/var/lib/boveda/pimienta-huellas` |
| `BOVEDA_CERROJO`, `BOVEDA_DIARIO` | Se pasan a las herramientas; el cerrojo y el diario son los mismos para la web y para la CLI de rescate dentro del CT, así se excluyen la una a la otra | — |

## Seguridad: qué se garantiza y qué no

**Lo que se garantiza**, cada punto con una prueba que falla si se rompe:
- **Ningún valor** en argv, HTML, log, diario, auditoría, URL ni errores,
  salvo en Revelar.
- **Peticiones:** CSRF en todo POST; cookies `HttpOnly`, `SameSite=Strict` y
  `Secure`; CSP sin terceros y `frame-ancestors 'none'`.
- **Acceso:**
  - límite de intentos por login;
  - login de Tailscale obligatorio y en lista;
  - la app solo escucha en loopback;
  - sin redirección abierta tras desbloquear.
- **Sesión:** caduca, y la identidad se borra.
- **Operaciones:**
  - ensayo antes de aplicar, atado al estado que se ensayó;
  - un solo escritor (cerrojo y comparar-e-intercambiar);
  - motor desanclado → 409, y aceptarlo ata el HEAD revisado;
  - git desarmado;
  - unidades de systemd sin guion inicial.
- **Proceso:** no volcable (`PR_SET_DUMPABLE=0`): los procesos del mismo
  usuario (hijos, hooks) no pueden leer su memoria.

**Límites conocidos:**
- **Python deja copias inmutables** de la identidad y de los valores:
  - el texto que devuelve `pyrage` es `bytes`;
  - `SOPS_AGE_KEY` necesita un `str`;
  - lo pegado llega a Flask como `str`;
  - lo revelado se convierte en `str` al renderizar.

  El `bytearray` que se pone a ceros es «lo mejor que permite Python», no una
  garantía. Por eso la unidad lleva `LimitCORE=0` y `MemorySwapMax=0`, y por eso
  el aislamiento de verdad es el CT propio: **root en la máquina de la bóveda
  lee su memoria**.
- **Los intérpretes de texto son frágiles** hasta que el motor tenga `--json`.
  Las pruebas de contrato lo detectan, pero solo si se pasan.
- **Revelar funciona también en solo lectura.** Es deliberado: usa `sops` y no
  código del motor.
- **Las dependencias de pip van con rango de versión**, sin hash.

## Desarrollo y pruebas

```bash
pip install -e '.[pruebas]'
python -m pytest -q tests                                        # 187 pruebas
BOVEDA_MOTOR_REAL=~/repo-de-datos python -m pytest -q tests -m contrato   # 23, herramientas reales
shellcheck empaquetado/instalar.sh
```

**Las tres capas de pruebas:**
- con el doble del motor;
- desbloqueo real (`age-keygen`, scrypt con `pyrage`, `sops` con `SOPS_AGE_KEY`);
- **contrato** contra las herramientas reales del motor, sobre el repo de
  juguete con `ssh`/`pct`/`docker` falsos.

**Mutantes.** `tests/mutantes.py` rompe a propósito 37 protecciones (26 del
agente y 11 de la revisión del 04-11) y comprueba que su prueba falla: mueren
todos.

**Dónde se pasan.** Los agentes las pasan en un contenedor sin red ni claves
(imagen `boveda-taller:2`). El CI
(`.github/workflows/pruebas.yml`) las pasa en cada push con `sops` fijado por
sha256. Las de contrato se saltan allí hasta que haya una deploy key de solo
lectura para el repo de datos.
