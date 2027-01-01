# El registro de la bóveda: esquema 1

El registro es un fichero YAML que dice qué secretos hay, dónde se escribe cada uno y cómo se
rota. La bóveda no guarda valores en él: los valores van cifrados con sops+age en otros
ficheros. Lo comprueba `python -m boveda.motor.registro --validar` (`boveda.motor.registro.validar`).

El esquema 1 es el formato que ya usaba el registro del repo de datos (`ops/vault-mapa.yaml`) el
2026-11-14, sin cambios: así el motor se pudo trasladar al paquete sin migrar 94 secretos a la
vez (decisión C del plan de construcción). Por eso arrastra alguna rareza, que está señalada
abajo y se corregirá en un esquema 2.

## Dónde están los datos

`BOVEDA_DATOS` apunta a la raíz del repo de datos. Las rutas, por defecto:

| Pieza | Ruta |
|---|---|
| Registro | `ops/vault-mapa.yaml` |
| Secretos de servicios (cifrados) | `vault/sops/services.sops.env` |
| Secretos de infraestructura (cifrados) | `vault/sops/infrastructure.sops.yaml` |
| Huellas HMAC | `vault/huellas.json` |
| Plantilla de un servicio | `services/{servicio}/.env.template` |

Un `boveda.yaml` en la raíz puede cambiarlas (`disposicion`) y declara la topología:

```yaml
disposicion:
  mapa: registro.yaml
topologia:
  nodo_por_defecto: nodo1      # dónde vive un guest que no aparece en `nodos`
  nodos: {210: nodo2}        # guest -> nodo
  vms: [200, 210, 240]      # guests que son VM (qm); los demás son contenedores (pct)
  maquinas:                 # 0.4: máquinas sin Proxmox (docs/MAQUINAS.md)
    web1: {ssh: despliegue@web1.ejemplo.org, puerto: 2222}
    este: local
bases_de_datos:             # 0.4: lo que rota «Rotar» en modo postgres y mysql
  postgres_ct: 129          # el CT del clúster de PostgreSQL compartido
  postgres:                 # rol -> clave del vault, CT del servicio y base
    app: {clave: PG_APP, ct: 118, base: app}
    fotos: {clave: PG_FOTOS, ct: 126, base: fotos, ct_bd: 126, contenedor: fotos_postgres, rol: postgres}
  mysql:
    aula: {clave: AULA_DB, ct: 902, base: aula, host: localhost}
origen: boveda             # lo pone la bóveda al crear el repo: su HEAD solo lo escribe ella (boveda/propio.py)
```

Ninguna ruta puede salir de la raíz. Sin `topologia`, nada que tenga que llegar a un guest
funciona, y se dice: la bóveda no supone un nodo. Sin `bases_de_datos`, «Rotar» no conoce ningún rol de base de
datos (hasta la 0.3 la tabla estaba en el código: un repo que venga de entonces tiene que declararla aquí).
`ct_bd` y `contenedor` son para un servicio con su propio PostgreSQL en un contenedor; `rol`, para cuando el
servicio se conecta con un rol que no se llama como la entrada.

## Secciones

| Sección | Tipo | Para qué |
|---|---|---|
| `esquema` | entero | La versión. Si falta, es 1. Cualquier otra cosa se rechaza |
| `services` | dict de secretos | Credenciales de servicios. En el fichero cifrado van en MAYÚSCULAS |
| `infrastructure` | dict de secretos | Claves de infraestructura (TLS, SSH, tokens de nodo), cifradas aparte |
| `en_base_de_datos` | dict | Secretos que viven dentro de una base de datos (credenciales de n8n, tokens en tablas). Se tratan como pasos manuales |
| `por_revocar` | lista | Credenciales retiradas que alguien tiene que revocar en un panel |
| `fuera_de_alcance` | lista | Lo que la bóveda sabe que existe y no gestiona, con el motivo |
| `falsos_positivos` | lista | Lo que las búsquedas de copias dan por secreto y no lo es |
| `despliegues` | dict | Qué servicio vive en qué guest y con qué `.env` |

Un mismo nombre no puede estar en `services` y en `infrastructure`.

## Un secreto

El nombre va en minúsculas, cifras y `_`.

| Campo | Tipo | Obligatorio | Qué es |
|---|---|---|---|
| `rotacion` | texto | sí | `interna` (la bóveda genera el valor), `externa` (lo emite un tercero: hay que ir a su panel), `postgres` y `mysql` (cambia la contraseña de un rol), `derivada` (se genera con su herramienta: hash, par de claves), `no_rotar` (rotarlo rompe algo por diseño), `manual` (hay un problema sin resolver) |
| `destinos` | lista | no | Dónde se escribe. Ver abajo |
| `origen` | dict | no | De dónde salió el valor |
| `herramienta` | texto | no | Solo en `derivada`: `apr1` o `bcrypt`. La bóveda genera la contraseña y su hash (ver abajo) |
| `usuario` | texto | con `herramienta` | El usuario de basicAuth: letras, cifras, `._-`, sin `:`. El vault guarda `usuario:hash` |
| `procedimiento` | texto | no | Cómo se rota un `no_rotar`, paso a paso. Lo enseña `rotar.py` en vez de solo negarse |
| `prueba_funcional` | texto o dict | no | Cómo comprobar que el valor funciona (petición HTTP sin el valor en `argv`) |
| `rol` | texto | no | El rol de base de datos, en `postgres` y `mysql` |
| `panel`, `revocar` | texto | no | Dónde se rota y dónde se revoca el viejo, en `externa` |
| `proveedor` | texto | no | Quién da la clave (`OpenRouter`, `GitHub`, un servicio de aquí). Sin él, la bóveda lo deduce de la dirección de la prueba o del panel, o del nombre. `ninguno`: no es de un proveedor |
| `aviso_rotacion`, `nota` | texto | no | Lo que hay que saber antes de rotar |
| `captura` | lista | no | De dónde se adopta el valor si solo existe en un guest |
| `rotado` | fecha | no | Última rotación |
| `es_secreto` | sí/no | no | `false` para un identificador que viaja con las credenciales (un ID de cuenta): se verifica pero no es aguja de las huellas |
| `critico`, `requiere_clave_infra` | sí/no | no | Marcas |

## Un destino

| Campo | Qué es |
|---|---|
| `ct` | Número de guest (contenedor o VM), o nombre de un nodo (`nodo1`) cuando el fichero está en el host |
| `servicio` | El servicio de `despliegues` cuyo `.env` lleva el secreto |
| `var` | La variable del `.env`. En `postgres_fila`, `tabla.columna:id=N` |
| `plantilla` | La línea con `{}` donde va el valor (`postgres://app:{}@db/app`) |
| `formato` | Si no es una variable de un `.env`: `fichero`, `pem`, `env_ml`, `yaml`, `yaml_lista`, `php`, `postfix_sasl`, `postgres_fila` |
| `fichero` | Ruta absoluta del fichero. **Rareza del esquema 1:** en `postgres_fila` es el nombre de la base, y con `escritura: manual…` es una descripción libre |
| `modo` | Permisos del fichero, en octal y entre comillas (`'0600'`). En un fichero entero (`fichero`, `pem`) la entrega de destinos (paso 5c) lo aplica con chmod y lo relee; el escritor de la rotación sigue dejando `0600` |
| `dueno` | Usuario de sistema del fichero entero (`fichero`, `pem`; en otro formato no se admite). La entrega lo fija con chown tras escribir y lo relee |
| `escritura` | `manual` o `manual_occ`: la bóveda no lo escribe, da los pasos. Rotar un secreto con un destino así se niega |
| `seccion`, `clave`, `multilinea`, `huella`, `bytes`, `estado`, `dentro`, `nota` | Detalles de cada formato |

Un destino `.env` (con `ct` y sin `formato` ni `fichero`) necesita `var`.

**Entrega de un destino con formato (paso 5c).** `python -m boveda.motor.entrega NOMBRE INDICE --aplicar`
lee el valor del vault en el propio proceso y lo escribe con el escritor de su formato, con la huella
releída. `INDICE` es la posición del destino en `destinos`. Un destino `escritura: manual…` no se entrega.
La web lo ensaya con `ensayar_destino` (sin escribir) y lo entrega desde «Entregar», antes del desplegador.

**Derivada con herramienta (paso 3d-ii).** Sin `herramienta`, una `derivada` sigue como
antes: la herramienta da los pasos y no se genera nada. Con `herramienta: apr1|bcrypt` y
`usuario`, `rotar.py --aplicar` genera una contraseña de 32 caracteres, la **entrega**
en un fichero 0600 de `/dev/shm` (la ruta se imprime; el valor, no), espera a que la
persona confirme que la tiene, y solo entonces escribe en el vault la línea `usuario:hash`
y en los destinos. Luego comprueba el proceso vivo y la prueba funcional con la
contraseña. Si algo falla, devuelve el hash anterior. El fichero se sobrescribe con ceros y se borra, por descriptor y sin seguir enlaces
al salir, confirmado o no. Los destinos solo pueden ser `yaml_lista` o `fichero`, que
reciben la línea entera. Una derivada de `infrastructure` no se genera aquí, tenga o no
`herramienta`: hace falta la clave `infra`, que la bóveda no tiene.

**Procedimiento de `no_rotar`.** `procedimiento` dice los pasos. Sin él, `rotar.py` avisa
de que no hay procedimiento declarado en vez de inventarlo.

**Copias en bases de datos (`en_base_de_datos`).** Cada entrada puede llevar `secreto:` (un
secreto de `services` o `infrastructure`) y `pasos:` (texto). Al rotar ese secreto con
`boveda_cli` se abre un paso manual por copia: la operación no se cierra hasta que una
persona lo marca (`boveda.py marcar-bd OP COPIA --huella H`), con la huella del valor
nuevo que quedó en el diario. Se ve en `estado`. Sin `secreto:`, la entrada es solo
informativa, como hasta ahora.

**Caracteres.** `fichero`, `var`, `clave`, `seccion` y `servicio` acaban dentro de órdenes que corren como root en el guest, así que solo admiten letras, cifras y `_ . / @ + - : =` (cada campo, su juego; `fichero` sin `..`). Ni comillas, ni `$`, ni espacios. La excepción es `fichero` con `escritura: manual…`, que es una descripción para una persona y no llega a ninguna orden.

## Un despliegue

```yaml
despliegues:
  app:        {ct: 201, env: /opt/app/.env, unidad: app-backend}
  app-worker: {ct: 201, env: /opt/app/worker.env, secundario: true}
```

- El nombre va en minúsculas, cifras y `-`.
- `ct` es un entero; `env`, una ruta absoluta sin comodines, comillas, `$`, espacios ni `\`.
- `unidad` (opcional) es la unidad de systemd o el servicio de compose si no se llama como el
  despliegue. No puede empezar por guion: el desplegador la usa sin comillas.
- Un guest tiene un despliegue principal y tantos `secundario` como ficheros haya que entregar en él
  (0.8.7; antes, uno). No hay secundario sin principal, ni dos despliegues que escriban el mismo
  fichero. El principal es el del healthcheck y el de `--rollback`; al desplegar el guest se
  comparan todos antes de escribir ninguno, y se escriben y reinician todos. Al importar o añadir un
  programa en un guest que ya tiene principal, la web lo marca `secundario`; si se retira o se mueve
  el principal, el primer secundario pasa a principal.
- `reinicio` (opcional, por defecto `compose`) dice cómo se reinicia el servicio tras escribir su
  `.env`:
  - `compose`: lo de siempre. `docker compose up -d` con los ficheros de compose del contenedor, o
    `systemctl restart` de `unidad` si no hay Docker. Sin el campo, es esto.
  - `systemd`: `systemctl restart <unidad>` (o el nombre del despliegue si no hay `unidad`), y el
    healthcheck mira esa unidad.
  - `kubernetes` (0.15.0): `env` es un `Secret`, `/kubernetes/ESPACIO/SECRET`, y `ct`, la máquina de «Destinos» que tiene `kubectl`.
    Reinicia lo que lo usa ([`KUBERNETES.md`](KUBERNETES.md)). No admite `unidad`.
  - `ninguno`: no reinicia ni comprueba nada. El `.env` se escribe y el servicio sigue con el
    anterior hasta que alguien lo reinicie. No admite `unidad`, ni `prueba_funcional`. Al rotar, la bóveda comprueba que el
    valor nuevo ha llegado al fichero y dice qué servicios faltan por reiniciar (0.16.1). Si el secreto lo usa también otro
    servicio, hace su prueba funcional con el valor nuevo; si no pasa, lo dice y no deshace nada.
- `prueba_funcional` (opcional, solo en un programa) es una petición HTTP que se hace **dentro del
  CT**, con `curl`, después de reiniciar y si el healthcheck pasa:

  ```yaml
  tienda: {ct: 201, env: /opt/tienda/.env, prueba_funcional: {tipo: http, url: "http://127.0.0.1:8080/salud", espera: 200, timeout: 15}}
  ```

  - `tipo` es `http`. Ninguna otra clave: no hay cabeceras, método ni cuerpo.
  - `url` solo puede ir a `127.0.0.1` o `localhost`, con puerto y ruta, sin comillas, `$`, espacios
    ni `?`. La web no hace la petición: la hace el desplegador desde el propio CT. Así no hay forma
    de usar el registro para llamar a otra máquina desde el host.
  - `espera` es el código HTTP esperado (100 a 599, por defecto 200). `timeout` son segundos (1 a 60,
    por defecto 15).
  - No puede ir con `reinicio: ninguno`: probaría el proceso viejo.

Los campos `reinicio` y `prueba_funcional` son opcionales: un registro sin ellos se despliega como
antes, con las mismas órdenes. Las reglas viven en `boveda/despliegues.py`, que comparten el
registro y la web.

## Lo que el esquema no dice

Que el registro sea **verdad**. Eso lo dicen el ensayo (lo que se desplegaría frente a lo que
hay) y la verificación contra el proceso vivo. El esquema solo garantiza que las herramientas lo
pueden leer sin adivinar.
