# Destinos (0.7.1): cualquier máquina Linux por SSH, con la clave de la bóveda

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

## Usarlo en el mapa

Un destino se nombra como una máquina de la 0.4, con `ct: NOMBRE`:

```yaml
destinos:
  - {ct: vps-web, fichero: /srv/web/.env, variable: API_KEY}
  - {ct: vps-web, contenedor: app, fichero: /srv/clave, formato: fichero}
```

`destino:` como sinónimo de `ct:` llega en la 0.7.2. En restringido, la configuración que se firma para el destino
lleva solo sus ficheros y contenedores; un fichero fuera de las carpetas del alta se rechaza al enviarla.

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
