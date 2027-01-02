# API de agentes (`/api/agente/v1/`)

La API que usa el servidor MCP de la bóveda ([`MCP.md`](MCP.md)) o cualquier otro cliente. El agente **lee** y **propone**; el dueño
**aprueba**, **ensaya** y **confirma**. Un agente nunca aplica nada. Desde la 0.13.0, una persona con el papel de proponer manda las mismas
propuestas desde la web ([`ACCESO.md`](ACCESO.md)); para ella no hay máquinas vetadas. Desde la 0.14.0 también puede mandar el valor, cifrado. **Un agente no**: dice dónde
está el valor y no lo toca.

## Autenticación

- Un **testigo** por agente, en la cabecera `Authorization: Bearer bvda_…`. Solo esa cabecera.
- La API **no lee cookies**, no usa CSRF ni sesiones. Una petición con la cookie de una persona
  desbloqueada y sin testigo recibe `401`. Un testigo en la query (`?testigo=`) o en otra cabecera
  tampoco vale.
- Un testigo **no desbloquea nada** y no llega nunca a la identidad age: la API no toca la frase, ni
  la identidad, ni el descifrado.
- Hay **tres caminos**, y en los tres hace falta el testigo:

  | Camino | Cuándo | Qué más se pide |
  |---|---|---|
  | [La red local](#por-la-red-local-0110) | Lo normal: el agente y la bóveda en la misma red | Que llame una de las máquinas con que se dio de alta |
  | La dirección de la web | Con un proxy, o en Docker | Nada más. Con `BOVEDA_LOGINS`, el login de Tailscale, como en la web: sin él, `403` |
  | [Tailscale](#por-tailscale) | El agente está en otra red | La etiqueta del nodo |

- Un testigo se da con un **código de conexión** (abajo) o se crea a mano en `/agentes`, siempre **desde la web**, con la sesión
  desbloqueada y CSRF. A mano, el valor se enseña **una vez**; con el código, no se enseña: lo recibe la máquina del agente. En
  disco solo queda su SHA-256 (`estado/agentes.json`, 0600).
- Límite: **60 peticiones por minuto y por testigo** (`429` al pasarse). Es en memoria, por proceso.

## Alcances

| Alcance | Puede |
|---|---|
| `leer` | todos los `GET` |
| `proponer` | lo anterior y `POST /propuestas` |

Un `POST` con un testigo `leer` recibe `403`. Un testigo revocado, `401`.

## Identificadores

Las respuestas usan **refs opacas**: `s_<16 hex>` para secretos y `p_<16 hex>` para programas. Son un
HMAC-SHA256 del nombre con una clave de la bóveda (`estado/agentes-clave`, fuera del repo de datos).
No se derivan del valor. Las respuestas traen también el **nombre** del secreto o del programa, que
la web ya enseña a cualquiera de la tailnet; el valor, la huella y la longitud **nunca**.

Ninguna respuesta lleva un valor, una huella (`sha256`, HMAC o pimienta), una longitud de valor ni
nada derivado del valor. La prueba `tests/test_api_agentes.py` recorre todas las rutas registradas
con valores trampa y lo comprueba.

## Lectura (`leer`)

| Método y ruta | Devuelve |
|---|---|
| `GET /salud` | contrato, modo, si el motor está anclado, contadores, última verificación (`cuando`, `ok`) |
| `GET /secretos` | lista: `ref`, `nombre`, `seccion`, `modo`, refs de sus programas |
| `GET /secretos/<ref>` | detalle: lo anterior, `creado`, `rotado`, `usos` |
| `GET /secretos/<ref>/donde` | dónde se usa: programa (ref), CT, variable o destino, formato, fichero |
| `GET /programas` | lista: `ref`, `servicio`, `ct`, `ruta` del .env, `mundo`, `reinicio` |
| `GET /programas/<ref>` | detalle, con `asignaciones` (variable → ref de secreto) y `configuracion` (solo nombres) |
| `GET /propuestas` | las propuestas **de este testigo**: id, tipo, estado, `hash` |
| `GET /propuestas/<id>` | una propuesta de este testigo: `{id, tipo, estado, creada, hash}`. Sin `datos` ni `motivo`: el agente sabe lo que envió, y así una retenida no se distingue de una normal |

## Propuesta (`proponer`)

`POST /propuestas` con `{"tipo": …, "datos": {…}, "motivo": "una línea, hasta 300"}`. Responde `201`
con `{id, tipo, estado: "pendiente", hash}`. El detalle y la lista no devuelven `datos` ni `motivo`; `estado` sale `pendiente` también para las retenidas. Cuerpo, `datos` y `motivo` solo admiten los campos
listados; cualquier otro campo, `400`.

| `tipo` | `datos` | Notas |
|---|---|---|
| `programa` | `servicio`, `ct`, `ruta`, `unidad`?, `mundo`?, `variables` (nombres) | un programa nuevo |
| `asignacion` | `programa` (ref), `variable`, y **`secreto` (ref) o `nuevo: {nombre, modo}`** | `nuevo` no lleva valor: el dueño lo pone o lo genera al aprobar |
| `destino` | `programa` (ref), `secreto` (ref), `formato`, `fichero`, `clave`?, `seccion`?, `dentro`?, `modo`?, `dueno`? | las mismas reglas que el formulario de destinos |
| `alta` | `nombre`, `modo`? (`externa`, `interna` o `no_rotar`), `nota`?, `panel`?, `origen`? | un secreto nuevo sin asignarlo a un programa. Nunca lleva el valor: ver abajo |
| `ajuste` (0.19.0) | `programa` (ref), `ajustes`: lista de 1 a 64 `{"variable", "valor"}` | valores de su `.env` que **no** son secretos. Van en claro: ver abajo |
| `rotacion` | `secreto` (ref) | solo para secretos con modo `interna` o `externa`; la rotación se hace en su pantalla |

**El alta (0.10.0)** guarda en la bóveda algo que ya existe en una máquina: una clave de cifrado, un almacén de claves, un
respaldo. El agente dice **dónde está** y la bóveda lo lee cuando el dueño lo confirma. `origen` es
`{"ct": 201, "tipo": …, "fichero": "/ruta", "clave"?: …}`:

| `origen.tipo` | Qué lee | `clave` |
|---|---|---|
| `env_key` | una variable de un `.env` | la variable |
| `entrecomillado` | `clave "valor"`, `clave = 'valor'`, `"clave": "valor"` (Gradle, TOML, JSON). Si sale con dos valores distintos, o no es un texto tal cual, no se elige: hay que darlo de alta a mano | la clave |
| `fichero` | el fichero entero, si es una línea de texto | — |
| `fichero_b64` | el fichero entero en base64, hasta 48 KiB | — |

- Sin `origen`, el valor lo pone o lo genera el dueño al aprobar.
- La API no lee la máquina al proponer: la respuesta es la misma exista o no el fichero. La lectura es del dueño, en el
  ensayo, y solo dentro de las carpetas que el nodo permite. Un fallo se lo dice a él, no al agente.
- La máquina del origen sigue las reglas de «Máquinas prohibidas»: un agente no propone guardar lo que él mismo escribe.
- Se guarda **el valor que había en el ensayo** (por su huella). Si cambia antes de confirmar, no se guarda nada.
- `nota` y `panel` acaban en el mapa, que se sube: una línea de hasta 500 caracteres, sin caracteres invisibles y sin valores.

**El ajuste (0.19.0)** cambia o añade valores que no son secretos en la plantilla de un servicio. Se guardan y se suben en claro, así que
la API rechaza con `400` lo que no puede serlo, sin repetirlo: una variable que ya rellena un secreto, un texto con la forma de una clave
conocida (`sk-…`, `ghp_…`, un PEM) y cualquier carácter fuera de letras, cifras y `._:/@+,=%?&|~-`. El dueño ve cada valor de ahora al lado
del propuesto; la API no da los de ahora, solo los nombres (`configuracion`). Aprobarla cambia la plantilla; llevarlo a la máquina es
otro paso («Ver y aplicar»). Sigue las reglas de «Máquinas prohibidas».

Una propuesta **no puede llevar un valor del vault**, pero el agente no lo sabe por la respuesta. Una propuesta
bien formada da **siempre el mismo `201`** (mismo código, cabeceras y forma del cuerpo), lleve o no un valor. Si lo
lleva, cada cadena que es un valor se sustituye por un marcador de **igual número de bytes** (un carácter de
control que la API no admite en la entrada, así que nunca es texto del agente), **antes de guardar nada**. La
propuesta queda con `retenida: 1` y el mismo estado `pendiente`: la API no la distingue. Quien la ve (el dueño)
la ve marcada como sospechosa, con los campos que llevan marcador, y no puede aprobarla.

El camino con valor y el sin valor hacen **lo mismo en disco**: una línea de auditoría (`propuesta-con-valor` o
`propuesta-sin-valor`, de la misma longitud) y una sola escritura del almacén, con los contadores del testigo. Eso
lo prueba `tests/test_ronda2_agentes.py` midiendo escrituras.

El hash de la propuesta es un HMAC con la clave de la bóveda **y el identificador de la propuesta**: no se puede
recalcular fuera, y dos propuestas iguales no tienen el mismo hash.

Cada intento cuenta. Al llegar a `BOVEDA_AGENTES_ACIERTOS` (3 por defecto) el testigo entra en **cuarentena
silenciosa**: **no se revoca** y **ninguna respuesta cambia**. A partir de ahí, todo lo que proponga queda
retenido sin que la API lo distinga; sus propuestas no se aprueban, y el dueño ve el testigo marcado en `/agentes`
(«en cuarentena: N propuestas con valores del vault») y decide si lo revoca. Así la secuencia de respuestas de un
agente que acierta tres veces es la de uno que no acierta (`tests/test_confirmacion_api.py`).

Techo diario: `BOVEDA_AGENTES_TECHO_DIA` (200 por defecto) propuestas por testigo y día (UTC), con o sin valor. Al
llegar, `429` con el mismo cuerpo para todos, sin mirar los datos. El día siguiente vuelve a contar desde cero.

El tope de pendientes (100) es **por testigo**; un intento cuenta aunque el tope lo rechace. Sin pimienta de
huellas no se puede comprobar, y entonces `503`. La respuesta de forma (`400`) no depende del valor.

## Máquinas prohibidas

La lista **no está en el código**: sale de la configuración de la bóveda, `BOVEDA_AGENTES_PROHIBIDOS`
(guests numéricos o nombres de nodo, separados por coma; ver `empaquetado/boveda.env.ejemplo`).
Cada instalación pone las suyas. Se suman, siempre, los CT de los programas con `mundo: desarrollo` del
registro.

| Situación | Efecto |
|---|---|
| Sin `BOVEDA_AGENTES_PROHIBIDOS` | **Falla cerrado**: propuestas de programa, asignación, destino y altas con `origen` dan `503` con el motivo. Las rotaciones y las altas sin `origen` no usan máquina y siguen |
| Definida y vacía | Ninguna máquina fija. Las de `mundo: desarrollo` siguen prohibidas |
| Con valores (p. ej. `210,250`) | Esas, más las de desarrollo |

Un token que no sea guest numérico (1 a 6 cifras) ni nombre de nodo (minúsculas, cifras y guion)
impide arrancar la bóveda.

Un nodo de la lista se resuelve con la `topologia` de `boveda.yaml` (qué guest vive en qué nodo), no con el
registro. Si la lista tiene nodos y no se sabe en qué nodo vive un guest, o no se puede leer `boveda.yaml`,
`503`: falla cerrado.

Una propuesta que apunte a una máquina prohibida da `403` al proponer. Lo prohibido se mira otra vez al
ensayar y al aplicar: si el registro cambia después de aprobar, la propuesta no pasa.

**Decisión:** lo prohibido aplica a lo que viene de una propuesta. Los destinos y programas que el dueño
crea directamente en la web siguen su flujo normal.

## Ciclo de una propuesta (el dueño, en la web)

```
pendiente --aprobar (el hash que ve)--> aprobada --ensayar--> ensayo mostrado --confirmar--> aplicada
    |                                      |
    +--rechazar--> rechazada               +-- si cambia el hash o la huella del estado: pendiente otra vez

retirada: la cierra la persona que la mandó (0.14.0); un agente no retira.
```

- Desde la 0.10.0 el botón es **«Aprobar y ver qué cambia»**: aprueba y ensaya de una vez. Confirmar sigue siendo otro paso.
- **Aprobar** exige el `hash` exacto de la pantalla. Fija el hash y la huella del estado de la bóveda
  (mapa, plantillas, vault, HEAD del motor).
- **Ensayar** vuelve a comprobar la aprobación y la máquina de destino. Un destino de formato se
  ensaya contra el fichero real, en solo lectura.
- **Aplicar** usa el pendiente de ese ensayo, con la sesión del dueño. Si el estado cambió desde el
  ensayo, `409`. Un pendiente de otra propuesta, `409`.
- Una **rotación** no tiene ensayo aquí: el dueño la hace en la pantalla del secreto y **la marca como hecha**
  (`/propuestas/<id>/cerrar`). Es un cierre a mano, no una aplicación de la bóveda: la rotación queda
  registrada en la auditoría, pero no en el diario de operaciones.

## Errores

| Código | Cuándo | Cuerpo |
|---|---|---|
| 400 | campos de más o malos, valor en la propuesta, motivo largo | `{"error": …}` sin eco de la entrada |
| 401 | sin testigo, testigo inventado o revocado, cookie sin testigo | con `WWW-Authenticate: Bearer` |
| 403 | alcance insuficiente, máquina prohibida | |
| 404 | ref o propuesta inexistente (o de otro testigo) | |
| 405 | método no permitido | JSON |
| 409 | bóveda en solo lectura | |
| 429 | más de 60 peticiones por minuto | |
| 503 | sin pimienta de huellas, o sin `BOVEDA_AGENTES_PROHIBIDOS` (propuestas de máquina) | motivo en el mensaje |

## Auditoría

Cada petición de la API queda en `auditoria.jsonl` con `accion: api-agente`, `quien: agente:<nombre>`
(o `sin-testigo`), método, **ruta de la plantilla** (no los valores de la URL), código y el id del
testigo. Las altas, revocaciones, aprobaciones, ensayos y aplicaciones quedan con su acción propia
(`testigo-crear`, `propuesta-aprobar`, `propuesta-aplicar`…). Por la red local, además, `maquina` con la IP que llamó, y
`canal-lan-abrir`, `canal-lan-cerrar`, `agente-codigo` y `agente-conectado`.

## Ejemplo

```bash
curl -s -H "Authorization: Bearer $BOVEDA_TESTIGO" https://<bóveda>/api/agente/v1/salud
curl -s -H "Authorization: Bearer $BOVEDA_TESTIGO" -H 'Content-Type: application/json' \
  -d '{"tipo":"rotacion","motivo":"caduca en mayo","datos":{"secreto":"s_0123456789abcdef"}}' \
  https://<bóveda>/api/agente/v1/propuestas
```

(`$BOVEDA_TESTIGO` lo pone el agente desde su entorno; el token nunca va en la URL ni en un log.)

## Lo que no hace

- No aplica, no rota, no lee valores, no revela huellas.
- No tiene `DELETE`, ni `PUT`, ni edición de propuestas: si cambia, se propone otra.
- No ve las propuestas de otros testigos.

## Conectar un agente (0.11.0)

En Miembros › **Conectar un agente** das un nombre, qué puede hacer y desde qué máquina llamará. Sale un código (`bvdc_…`) que
vale una vez y caduca a los 15 minutos. Se pega en la máquina del agente, y su cliente lo cambia por el testigo.

El código es `bvdc_` y un JSON en base64url sin relleno:

| Campo | Qué es |
|---|---|
| `v` | `1` |
| `url` | A dónde llamar (`https://dirección:puerto`, sin ruta) |
| `huella` | sha256 en hexadecimal del certificado (DER). Solo por la red local; sin ella, el certificado tiene que valer para el sistema |
| `secreto` | De un solo uso. En la bóveda solo queda su sha256 |

El cliente de este repositorio es `boveda-mcp.py` ([`MCP.md`](MCP.md)). Lo que tiene que hacer otro, en este orden:
1. Si hay `huella`, saludar por TLS y comparar el sha256 del certificado. **Si no es igual, parar sin mandar nada.**
2. `POST /api/agente/v1/conectar` con `{"secreto": "…"}`, sin `Authorization`. Responde `201` con `{testigo, nombre, alcance}`.
   Si el código caducó, ya se usó o no es para esa máquina, `401`, sin decir cuál de las tres.
3. Guardar el testigo y el certificado, solo para su usuario, y aceptar desde entonces **solo ese certificado**.

Un código pedido desde otra máquina no se gasta. Uno de la red local no vale por la dirección de la web, ni al revés.

## Por la red local (0.11.0)

Un puerto aparte (8472) en una IP **privada** de la máquina de la bóveda. No hace falta Tailscale, ni un dominio, ni abrir nada en
el router.

- **Se abre y se cierra en la web**, en Miembros › Conectar un agente, sin reiniciar. Cerrado por defecto. En un contenedor lo fija
  `BOVEDA_AGENTES_LAN` ([`DOCKER.md`](DOCKER.md#agentes-0110)).
- **Solo la API.** Cualquier otra ruta es `404` antes de llegar a la aplicación; la web de las personas sigue en `127.0.0.1`.
- **TLS 1.3 con un certificado propio**, que se crea la primera vez (`estado/canal-lan.pem`, 0600). No lo firma ninguna autoridad:
  el agente lo reconoce por la huella que iba en su código.
- **Solo contesta a las máquinas de la lista**, la de los testigos activos y los códigos vivos. A las demás les cuelga sin una
  palabra. Sin agentes dados de alta, a nadie. La página enseña qué máquinas llamaron y no estaban.
- **Un testigo de la red local solo vale ahí y desde sus máquinas.** Uno creado a mano no vale por aquí.
- Topes: 24 conexiones a la vez, 8 por máquina, y 30 segundos cada una.

**Qué protege y qué no.** La IP no es una llave: en una red local se puede imitar. La llave es el testigo, que va cifrado y del que la
bóveda solo guarda el sha256. Quien robe un testigo **y** llame desde su máquina puede leer nombres y mandar propuestas; no puede ver un
valor ni aplicar nada. Se corta revocándolo.

**Cambiar el certificado** (si alguien pudo leer `canal-lan.pem`): cierra el canal, borra ese fichero, ábrelo otra vez, revoca los
testigos de la red local y conecta de nuevo a sus agentes. Dura diez años.

**A mano, con `curl`** (`-k` porque el certificado es propio; la que manda es la huella de su clave):

```bash
openssl s_client -connect 192.168.1.10:8472 </dev/null 2>/dev/null | openssl x509 -noout -fingerprint -sha256   # la de la página
curl -k --pinnedpubkey "sha256//$HUELLA_DE_LA_CLAVE" -H "Authorization: Bearer $BOVEDA_TESTIGO" \
  https://192.168.1.10:8472/api/agente/v1/salud
```

## Por Tailscale

El orquestador es un **nodo etiquetado** de la tailnet (`tag:agentes`), no una persona. Por eso no entra por la web
de personas, que exige el login de Tailscale. Entra por un **segundo listener**, que solo sirve esta API.

**Decisión (paso 8, arreglo 4). Por qué así y no de otra forma:**

- `tailscale serve` le da a la web la IP del cliente igual a `127.0.0.1`, y de un nodo etiquetado solo
  quedan cabeceras, sin login. Identificarlo por cabecera sería confiar en algo que el cliente puede
  mandar. Por eso el canal escucha **directamente en una IP de la tailnet** (sin `serve`): la IP que
  llega es la del nodo, y `tailscale whois` la resuelve con las claves de la tailnet.
- Un listener aparte, con **su propio puerto**, que solo acepta `/api/agente/`: cualquier otra ruta
  responde `404` antes de llegar a la aplicación. Un nodo de agente no ve ninguna ruta de personas.
- Un nodo sin etiqueta de agente (incluido el portátil de una persona) recibe `403` aunque lleve testigo.
  Y sin testigo, `401`. Dos llaves: el nodo y el testigo.
- Una cabecera **no** puede abrir el canal: la marca de canal la pone el envoltorio WSGI en el entorno
  de la petición, y una cabecera HTTP no puede crear esa clave.

**Configuración** (apagada por defecto; falla cerrado):

| Variable | Qué | Ejemplo |
|---|---|---|
| `BOVEDA_AGENTES_NODOS` | etiquetas de Tailscale de los nodos de agente, separadas por coma (p. ej. `tag:agentes`) | — |
| `BOVEDA_AGENTES_ESCUCHA` | IP de la **tailnet** y puerto del canal | `100.64.1.2:8472` |

- Sin `BOVEDA_AGENTES_NODOS`, el canal no se abre. Una de las dos sin la otra es error de arranque.
- La IP tiene que ser de la tailnet (`100.64.0.0/10` o `fd7a:115c:a1e0::/48`). Loopback o de la LAN, no arranca: este canal va sin
  TLS, dentro del túnel. Para la LAN está el de arriba.
- Solo producción. El puerto no puede ser el de la web (`BOVEDA_PUERTO`).
- Sin `tailscale whois` que funcione para el usuario de la web, el canal rechaza **todo** (`403`):
  falla cerrado. Es un requisito del despliegue, no de la app.
- **Tailscale con TUN.** El canal escucha en la IP de la tailnet, y esa IP solo está en una interfaz (`tailscale0`) si
  Tailscale va con TUN. En espacio de usuario (`--tun=userspace-networking`, lo que se usa en un CT sin
  `/dev/net/tun`) no hay ninguna interfaz con esa IP y el canal **no puede abrir**. Ver «Tailscale con TUN» abajo.

**Si no puede escuchar (0.5.7).** El canal va en su propio hilo y nunca muere en silencio:

- Si al arrancar la IP aún no está en `tailscale0`, reintenta durante 2 minutos (pausas de 1, 2, 4, 8 y luego 10 s), con
  un aviso en el diario por cada intento: `canal de agentes: aún no puedo escuchar en IP:puerto (motivo); reintento…`.
- Si no lo consigue, deja **un** ERROR: `canal de agentes CERRADO: no puedo escuchar en IP:puerto (motivo) tras 120 s.
  La web sigue; los agentes no entran…`, con lo que hay que mirar. Después sigue probando cada minuto, sin más avisos.
  En cuanto la IP llega, abre solo: no hace falta reiniciar la web.
- Solo cuando escucha de verdad dice `canal de agentes abierto en IP:puerto (nodos …)`.
- Si el servidor del canal se cae ya abierto, lo dice con su traza y lo vuelve a abrir.
- La web de las personas no espera al canal ni cae con él: la identidad desbloqueada vive en la memoria de ese proceso,
  y tirarlo obligaría a desbloquear otra vez.

Para verlo: `journalctl -u boveda -b | grep 'canal de agentes'`. La unidad arranca después de `tailscaled.service`
(`After=`, sin exigirlo), así que en un arranque normal la IP ya suele estar.

**Tailscale con TUN** (en un CT de Proxmox). El guion de arranque crea el CT con `/dev/net/tun` en Proxmox VE 8.1 o
posterior y deja Tailscale con TUN (`docs/INSTALADOR-WEB.md` §4). Un CT hecho antes de la 0.5.7, o en un Proxmox más
viejo, va en espacio de usuario. Para pasarlo a TUN (Proxmox VE 8.1 o posterior), como root:

1. En el nodo: `pct set <CT> --dev0 /dev/net/tun` y `pct reboot <CT>`.
2. En el CT: en `/etc/default/tailscaled`, `FLAGS=""` (sin `--tun=userspace-networking`), y
   `systemctl restart tailscaled`.
3. En el CT: `tailscale set --accept-dns=false`, para que Tailscale no se quede el `/etc/resolv.conf` que pone Proxmox
   (la bóveda no usa MagicDNS).
4. Comprobar: `tailscale status --json | grep '"TUN"'` dice `true` y `ip -4 addr show tailscale0` tiene la IP de
   `BOVEDA_AGENTES_ESCUCHA`. No hace falta reiniciar la web (obligaría a desbloquear otra vez): desde la 0.5.7 el
   canal abre solo en menos de un minuto. Con una versión anterior, sí: `systemctl restart boveda`.

El cambio a TUN no toca la web de las personas: `tailscale serve` funciona igual en los dos modos.

**Cómo se reconoce un nodo:** `tailscale whois --json <IP del que llama>`, y su `Node.Tags` tiene que
contener una de las etiquetas de `BOVEDA_AGENTES_NODOS`. El acierto se guarda un minuto; un fallo, no.

**Lo que tiene que hacer la ACL de Tailscale** (la aplica el dueño, no la app): dar `tag:agentes` acceso
**solo** al puerto `8472` de la bóveda, y no dar a las personas ese puerto. La ACL de Tailscale no filtra
por ruta HTTP: por eso el filtrado por ruta lo hace la app, y la ACL solo limita el puerto.

**Transporte:** HTTP plano, pero dentro del túnel de Tailscale (WireGuard, cifrado y con las claves de
cada nodo). El listener de personas sigue en HTTPS, detrás de `tailscale serve`.

**Pruebas:** `tests/test_canal_agentes.py`. Un nodo de agente no llega a ninguna ruta de personas;
una persona sin testigo no llega a la API; una cabecera falsificada no abre el canal.

