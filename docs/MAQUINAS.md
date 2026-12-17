# Máquinas (0.4): secretos en cualquier máquina, por ssh o en local

Hasta la 0.3, un destino era un CT o una VM de Proxmox (`ct: 123`), o un nodo. Desde la 0.4 también puede ser
cualquier máquina a la que llegues por ssh, o la propia máquina de la bóveda. Se declaran en `boveda.yaml`, en la
raíz del repo de datos:

> **Desde la 0.7.1, las máquinas por ssh se dan de alta en «Destinos»** (`docs/DESTINOS.md`), con la clave de la
> bóveda y el receptor. Las de `boveda.yaml` siguen funcionando, salen allí como «por migrar» y un destino con el
> mismo nombre las sustituye. `local` sigue igual.

```yaml
topologia:
  maquinas:
    web1: {ssh: despliegue@web1.ejemplo.org, puerto: 2222}
    vps: {ssh: vps.ejemplo.org}          # usuario y puerto, los de tu ~/.ssh/config
    este: local                          # esta máquina, sin ssh
```

Un programa o un destino con `ct: web1` escribe su `.env` (o su fichero) en `web1`. En la web, «Programa nuevo»
y «Mover» aceptan un CT o el nombre de una máquina declarada; una máquina que no esté en `boveda.yaml` se rechaza.

## Reglas

- **Nombre**: minúsculas, cifras, punto y guion, empezando por letra. Un número no vale (sería un CT).
- **`ssh`**: `[usuario@]máquina`, sin espacios ni guion delante. La bóveda ejecuta
  `ssh -o BatchMode=yes … [-p PUERTO] -- usuario@máquina ORDEN`. No hay contraseñas: la clave tiene que estar en
  el agente o en `~/.ssh/config` del usuario de la bóveda, y la máquina en `~/.ssh/known_hosts`. Una máquina nueva
  falla hasta que la aceptes tú (`ssh usuario@máquina true` una vez a mano).
- **`local`**: las órdenes corren en la máquina de la bóveda, como su usuario, sin ssh. Sirve para el modo personal
  (`docs/PERSONAL.md`): ficheros de tus propios programas. Dos límites: un destino local **no puede** leer ni
  escribir dentro de los datos o el estado de la bóveda, ni en `~/.ssh`, `~/.gnupg`, `~/.config/sops` o
  `~/.config/age` (aunque la ruta llegue por un enlace); y la orden no hereda el entorno del motor (ni la identidad
  abierta), solo `PATH`, `HOME`, `USER` y lo que piden `docker` y `systemctl --user`.
- **Nombres reservados**: una máquina no puede llamarse como un nodo o un host de la topología.
- **Lo que llega al destino** es el mismo guion de siempre (`boveda/conectores/orden_forzada.py`): leer, escribir
  con huella previa, reiniciar con `docker compose` o `systemctl`. El valor va siempre por stdin, nunca en argv.

## Qué no cambia

- Los CTs y VMs de Proxmox, `hosts` y los nodos siguen igual (`docs/ESQUEMA.md`).
- La API de agentes **no** acepta máquinas con nombre como destino: solo CTs, con sus listas de prohibidos.
- La adopción («Adoptar») es de CT y VM, no de máquinas con nombre.
- **Con nodos conectados** (0.5): una máquina con nombre sigue yendo por ssh o en local; los CT y VM, por la orden
  forzada de su nodo. Antes de la 0.5, con un nodo conectado, una máquina con nombre no se podía entregar.
- `boveda.yaml` lo escribes tú en el repo de datos y está **vigilado**: un cambio, con commit o sin él, pone la web
  en solo lectura hasta que lo aceptes en Salud. Revisa qué máquinas añade antes de aceptarlo: decide a dónde van
  los valores.
