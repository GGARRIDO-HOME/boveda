# Destinos (0.7.1 a 0.7.4): cualquier máquina Linux por SSH, con la clave de la bóveda

Un destino es una máquina a la que la bóveda entra por SSH **con su propia clave** (`.ssh/id_ed25519_nodos` del
estado) para escribir los ficheros de los servicios: un VPS, un servidor, una VM con `sshd`. No hace falta Proxmox
ni Tailscale. Los CT y las VM de un nodo de Proxmox conectado no se dan de alta aquí: se llega a ellos por el nodo.

Diseño y decisiones: `docs/DISENO-0.7.md`. El programa que corre en el destino: `docs/ORDEN-FORZADA.md` («Modo
máquina»).

## Dar de alta un destino

En la web, **Destinos → Añadir un destino**: nombre, dirección (y puerto), usuario, modo y las carpetas donde viven
los ficheros de tus servicios (`/srv`, `/opt/app`…). La bóveda prepara un programa de alta y enseña una línea:

```sh
T=$(mktemp -d) && curl -fsS https://BOVEDA/alta/CÓDIGO -o "$T/alta" && echo "SHA256  $T/alta" | sha256sum -c - && python3 -I "$T/alta"; rm -rf "$T"
```

- El código sirve **una vez** y caduca en **15 minutos**. La bóveda solo guarda su sha256.
- El programa no lleva secretos: el receptor, el instalador, la clave pública de la bóveda, la de firma y los
  parámetros. `sha256sum -c` comprueba que es el que la web enseñó; si no coincide, no se ejecuta nada.
- Si la máquina no se fía del certificado de la web (una autoridad propia, como `tls internal` de Caddy), curl se
  niega: la página ofrece la misma línea con `curl -k`, igual de segura porque la huella se comprueba antes de
  ejecutar. Si la máquina no llega a la web, **«Descargar el programa»** y cópialo a mano (la línea para el fichero
  descargado comprueba la misma huella).
- Un destino restringido necesita la **clave de firma** de la bóveda. Si en la instalación desmarcaste «nodos o
  máquinas por SSH», Destinos enseña **«Crear la clave de firma»** (se crea cifrada para tu identidad y tu rescate).
  Un destino libre no la necesita.
- Al acabar, el programa escribe las huellas de las claves del servidor SSH de la máquina. En la web, **«Escanear»**
  las pide por red y **«Confirmar»** solo guarda el destino si una de ellas es la que viste en la máquina. Después la
  bóveda comprueba el destino y, en modo restringido, le manda la configuración firmada.

Pegar la línea otra vez (una nueva, de otra alta) actualiza el receptor sin perder la configuración firmada.

- **¿Un servidor de k3s?** Pon sus espacios de nombres en «Kubernetes»: la bóveda llevará sus `Secret`
  ([`KUBERNETES.md`](KUBERNETES.md)).

## Restringido o libre

| | Restringido (recomendado) | Libre |
|---|---|---|
| Usuario | solo root | el que pega la línea |
| Qué se instala | receptor en `/usr/local/lib/boveda`, límites en `/etc/boveda` | solo la línea de la clave |
| Línea en `authorized_keys` | `command="…orden_forzada.py",restrict,from="IP_BÓVEDA"` | `restrict,from="IP_BÓVEDA" … boveda-libre` |
| Qué puede hacer la clave | las operaciones de la bóveda, dentro de las carpetas dadas | **una shell con ese usuario** |
| Configuración firmada | sí | no aplica |
| Necesita | `python3` ≥ 3.9 en la máquina | nada |

El modo libre sale en rojo en la web: quien entra en la bóveda tiene una shell en esa máquina.

La clave de la bóveda es una sola y `sshd` aplica una línea por clave en el `authorized_keys` de un usuario: una
misma máquina puede tener varios destinos, pero no uno restringido y otro libre con el mismo usuario (el alta lo
rechaza). Para un libre en la máquina de un restringido, usa otro usuario.

## Usarlo en el mapa

Un destino se nombra como una máquina de la 0.4, con `ct: NOMBRE`:

```yaml
destinos:
  - {ct: vps-web, fichero: /srv/web/.env, variable: API_KEY}
  - {ct: vps-web, contenedor: app, fichero: /srv/clave, formato: fichero}
```

`destino:` no existe: se rechaza con un aviso (0.7.2, «Decisiones tomadas» de `docs/DISENO-0.7.md`). `ct_bd` y
`postgres_ct` de una base también aceptan el nombre de un destino. En restringido, la configuración que se firma para el destino
lleva solo sus ficheros y contenedores; un fichero fuera de las carpetas del alta se rechaza al enviarla.

## Buscar en la máquina e importar

En la página de la máquina, **Añadir servicio › Buscar en la máquina** pregunta qué hay sin leer ningún valor:

- los proyectos de `docker compose` (carpeta, ficheros, contenedores) y las unidades de systemd activas;
- los ficheros con aspecto de secreto dentro de las carpetas del alta (en libre, `/opt`, `/srv`, `/home`, `/root` y
  `/var/www`), con los **nombres** de las variables de cada `.env` y las que parecen secretas resaltadas.

Junto a cada `.env`, **Importar** lo convierte en un programa de la bóveda: eliges el nombre del servicio, qué
variables son secreto (con su forma de rotar: externa, interna o no rotar) y qué reiniciar. La bóveda guarda los
valores cifrados, hace del resto del fichero la plantilla y termina en el ensayo, que tiene que dar el mismo fichero
salvo comentarios y líneas vacías. No escribe nada en la máquina hasta que entregas.

Antes de rotar, **buscar copias no declaradas** mira también los destinos, y la comprobación del proceso vivo (la de
«Comparar» y la de cada rotación) va por el receptor (`vivo`), o por ssh en libre.

**Adoptar** (para un mapa ya escrito) vale también en un destino. Las máquinas de la 0.4 sin migrar se avisan en
todas las páginas.

Con un receptor anterior a la 0.7.2, enseña los ficheros pero no los servicios, y avisa de que hay que
actualizarlo (volver a pegar la línea del alta).

## Claves SSH y de WireGuard (0.7.3)

Un secreto de `services` puede ser una **clave**: al crearlo eliges «Clave SSH» o «Clave de WireGuard» y la bóveda la
genera (Ed25519 o X25519) o comprueba la que pegas (una SSH con frase se rechaza: quítasela con `ssh-keygen -p`). En
el mapa lleva `tipo` (`ssh` o `wireguard`) y `publica`; la ficha enseña la pública y su huella, nunca la privada.

| Formato | `fichero` | Qué escribe |
|---|---|---|
| `clave_ssh` | ruta | la privada entera, `0600` (se puede dar `dueno`). Mejor fuera de `.ssh`, con `IdentityFile` |
| `authorized_keys` | el USUARIO | la línea pública `tipo blob boveda:<secreto>` en su `authorized_keys` (operación `autorizar`) |
| `wireguard` | ruta del `.conf` | `PrivateKey` del único `[Interface]` |
| `wireguard_par` | ruta del `.conf` | `PublicKey` del `[Peer]` que lleva la marca `# boveda: CLAVE` (`clave` en el destino) |

```yaml
services:
  deploy_key:
    tipo: ssh
    publica: "ssh-ed25519 AAAA…"
    destinos:
      - {ct: ci, formato: clave_ssh, fichero: /opt/ci/deploy_key, dueno: ci}
      - {ct: vps-web, formato: authorized_keys, fichero: git}
```

`authorized_keys` necesita que la persona haya dejado ese usuario en los límites de la máquina: el campo «Usuarios en
cuyo authorized_keys…» del alta (o `--ssh-usuario` al instalar). Solo se tocan las líneas `boveda:*`; una clave que
ya esté sin esa marca no se convierte.

**Una clave por servicio (0.16.2).** En la ficha del servicio, «Nueva clave SSH para este servicio»: eliges el fichero y el usuario que la
lee, y la bóveda la crea, la guarda y la escribe en la máquina. El fichero no puede existir aún (así no pisa la que esté en uso), su
carpeta sí, y va fuera de `.ssh`, dentro de las carpetas que los límites dejan a la bóveda. No reinicia nada: ssh lee la clave en cada
conexión. Para pasar un servicio a ella:

1. Da de alta la pública que te enseña. En GitHub, repositorio → Settings → Deploy keys; sin «Allow write access» si solo descarga.
2. Haz que el servicio use el fichero: `git config core.sshCommand "ssh -i /opt/claves/mi_servicio -o IdentitiesOnly=yes"`, o `IdentityFile`.
3. Comprueba que funciona, y borra la clave que usaba: su pública donde estuviera dada de alta y su privada en la máquina.

Si ninguna máquina de la bóveda tiene su pública en `authorized_keys`, es que está dada de alta fuera. Entonces «Rotar» va en dos pasos:
enseña la pública nueva y, cuando confirmas que ya está puesta, escribe la privada.

**Buscar copias** no encuentra una clave privada SSH copiada a mano: compara valores de una línea, y la clave son
varias. **Rotar** una clave SSH no deja a nadie fuera: se añade la pública nueva a cada `authorized_keys`, se entregan las
privadas, se reinicia, se quita la vieja y se verifica. La pública nueva se apunta en el mapa.

## Darle acceso directo a un CT (0.7.4)

En la página de un CT de un nodo conectado, **Darle acceso directo** lo convierte en destino sin pegar nada en él: el
nodo le instala el receptor (por `pct exec`), con las carpetas, el firmante y la IP de origen que el nodo ya permite, y
devuelve su clave de servidor, que la bóveda guarda sin preguntar a la red. Pide el nombre del destino y la dirección
del CT vista desde la bóveda; después comprueba y manda la configuración.

Necesita que el CT tenga `sshd`, `python3` y `tar`, y que el nodo esté al día (la orden de «Nodos» de la 0.7.4 deja el
instalador junto al receptor). En una VM no se puede: dala de alta con la línea. El mapa sigue llegando al CT por su
nodo; cuando lo saques del nodo, cambia `ct: 151` por `ct: NOMBRE`.

## La clave de entrada de la bóveda (0.7.3)

La clave con la que la bóveda entra en nodos y destinos vive en el estado (`.ssh/id_ed25519_nodos`), no en el repo.
**Rotar la clave de entrada**, al pie de la página:

1. crea la nueva y la suma en cada destino por la conexión de ahora (operación `entrada anadir`; en libre, la línea
   `boveda-libre`), con las mismas restricciones;
2. cuando la tienen todos, la nueva pasa a ser la de entrar; mientras dure, ssh ofrece las dos;
3. en cada destino, entrando solo con la nueva, deja solo ella (`entrada dejar`).

Desde la 0.9.0 un nodo de Proxmox hace lo mismo, con `entrada nodo` (en Proxmox, `/etc/pve/priv/authorized_keys`), y
cada paso sale por los avisos. Un nodo con un receptor anterior no lo deja: vuelve a pegar en su Shell la orden de
«Nodos» (que instala la clave de ahora) y luego la de retirar la vieja que enseña la página. Si algo no contesta, la rotación queda
a medias y se retoma con **Seguir**; mientras se añade, **Cancelar** quita la nueva. Desde la consola:
`python -m boveda.motor.clave_entrada estado|empezar|seguir|cancelar`.

## Comprobar, enviar configuración y quitar

- **Comprobar**: pregunta a la máquina (versión del receptor, contenedores Docker) sin cambiar nada.
  `python -m boveda.motor.nodos comprobar|inventario|configurar NOMBRE` hace lo mismo desde la consola.
- **Enviar configuración** (restringido): tras cambiar el mapa, manda lo que la bóveda puede tocar.
- **Quitar**: borra el destino de la bóveda y enseña la línea que retira la clave de la máquina:
  - restringido: `python3 -I /usr/local/lib/boveda/instalar_nodo.py --retirar-clave-ssh HUELLA`
  - libre: `sed -i '/ boveda-libre$/d' ~/.ssh/authorized_keys`

## Migrar las máquinas de la 0.4

Las máquinas de `topologia.maquinas` en `boveda.yaml` con `ssh:` salen en Destinos como «por migrar». Dar de alta un
destino con **el mismo nombre** la pasa a la clave de la bóveda sin tocar el mapa: el destino gana a la máquina de
`boveda.yaml`. Después puedes borrarla de `boveda.yaml` y quitar la clave antigua del `authorized_keys`. Hasta
migrarlas, siguen funcionando con el ssh del sistema (`docs/MAQUINAS.md`).

## Dónde se guarda

- `estado/destinos.json`: nombre, dirección, puerto, usuario, modo y las altas pendientes (solo el sha256 del código).
- `estado/.ssh/known_hosts_destinos`: las claves de servidor confirmadas.
- Si `destinos.json` no se puede leer, la bóveda no entrega a ningún destino (falla cerrada).
