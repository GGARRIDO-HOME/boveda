# Destinos (0.7.1, 0.7.2): cualquier máquina Linux por SSH, con la clave de la bóveda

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

## Explorar e importar (0.7.2)

En la página de la máquina, **Explorar** pregunta qué hay sin leer ningún valor:

- los proyectos de `docker compose` (carpeta, ficheros, contenedores) y las unidades de systemd activas;
- los ficheros con aspecto de secreto dentro de las carpetas del alta (en libre, `/opt`, `/srv`, `/home`, `/root` y
  `/var/www`), con los **nombres** de las variables de cada `.env` y las que parecen secretas resaltadas.

Junto a cada `.env`, **Importar** lo convierte en un programa de la bóveda: eliges el nombre del servicio, qué
variables son secreto (con su forma de rotar: externa, interna o no rotar) y qué reiniciar. La bóveda guarda los
valores cifrados, hace del resto del fichero la plantilla y termina en el ensayo, que tiene que dar el mismo fichero
salvo comentarios y líneas vacías. No escribe nada en la máquina hasta que entregas.

Antes de rotar, **buscar copias no declaradas** mira también los destinos, y la comprobación del proceso vivo (la de
«Comprobar los destinos» y la de cada rotación) va por el receptor (`vivo`), o por ssh en libre.

**Adoptar** (para un mapa ya escrito) vale también en un destino. Las máquinas de la 0.4 sin migrar se avisan en
todas las páginas.

Con un receptor anterior a la 0.7.2, Explorar enseña los ficheros pero no los servicios, y avisa de que hay que
actualizarlo (volver a pegar la línea del alta).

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
