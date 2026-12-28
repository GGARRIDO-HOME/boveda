# Acceso a la web (0.4): usuario, contraseña y passkeys

Hasta la 0.3, la única puerta era la cabecera `Tailscale-User-Login`. Si no había Tailscale delante, no se podía usar
la bóveda. Desde la 0.4 hay dos modos:

| `BOVEDA_ACCESO` | Quién entra | Cuándo se elige solo |
|---|---|---|
| `clave` | Usuario y contraseña, o una passkey. Si además hay `BOVEDA_LOGINS`, también hace falta la cabecera de Tailscale de un login de la lista | Sin `BOVEDA_LOGINS` |
| `tailscale` | Solo la cabecera, como antes | Con `BOVEDA_LOGINS` o `BOVEDA_SIN_TAILSCALE` (taller y demo) |

**Son dos candados distintos.** El acceso decide quién **ve** la web. La frase de la identidad age («Desbloquear»)
es la única que **descifra**. Con una sesión de acceso robada se leen nombres y destinos, pero ningún valor. La sesión
de la frase se ata a la de acceso: cuando sales, nadie la hereda.

## Qué puede hacer cada persona (0.13.0)

| Papel | Qué puede |
|---|---|
| **Proponer** | Ver los nombres de los secretos y los servicios y mandar propuestas, también con el valor de una clave que ya tiene. No puede desbloquear: la identidad nunca llega a su sesión |
| **Aprobar** | Abrir la bóveda con **su propia frase**: guardar, ver, cambiar y entregar secretos, y revisar las propuestas |
| **Administrar** | Lo anterior y las personas, los agentes, las máquinas, el repositorio, las versiones, los avisos y la firma |

- El papel se mira en cada petición, antes de llegar a la página ([`boveda/roles.py`](../boveda/roles.py)). Un cambio vale en el acto. Una página que no
  esté en la lista es de quien administra.
- **Los usuarios de antes de la 0.13.0 administran**, que es lo que ya podían hacer. El primero que se crea, también; los siguientes solo proponen si no
  se dice otra cosa.
- Siempre queda alguien que administra y puede entrar, y nadie se cambia ni se quita a sí mismo.
- Solo con `BOVEDA_ACCESO=clave`. Con `tailscale` no hay usuarios propios: quien está en la lista, administra.

### Invitar

En **Miembros**, con la bóveda abierta y poniendo otra vez tu frase. Sale un enlace de un solo uso (24 horas para quien propone; 4 para los demás). Al
abrirlo, la persona pone su contraseña y, si puede abrir la bóveda, su frase.

### Una frase para cada persona

La bóveda tiene una sola identidad age, y cada persona la tiene cifrada con su frase (`BOVEDA_ESTADO/llaves/<persona>.age`). Nadie tiene que decir la suya
a nadie. Cuando invitas, la identidad viaja cifrada con una clave que solo está en el enlace; en la bóveda queda el sha256 del enlace, que no la da.

- **Quien se lleve el enlace antes que la persona invitada se lleva la llave.** Dalo por un sitio de confianza. Si dudas de quién lo ha usado, quita a esa
  persona.
- **Quitar a alguien** borra su contraseña, sus passkeys, sus sesiones y su frase. No hay que cambiar la de los demás, porque la identidad no salió del
  servidor. Lo que sí pudo apuntar son los valores que miró o que mandó en una propuesta: la página de quitar los enseña, según la actividad, para que los
  rotes. No salen los que escribió al guardar un secreto a mano.
- **La frase de siempre**, la que se puso al crear la bóveda, sigue abriéndola para quien administra y no tiene otra, y es la de rescate. En «Mi acceso»
  puedes poner una solo tuya.
- **Si alguien olvida su frase**, quien administra le da otro enlace. Si la olvida la única persona que administra: `boveda acceso olvidar-frase NOMBRE` en
  la consola, y vuelve a valer la de siempre.

### Mandar el valor en una propuesta (0.14.0)

Quien propone y ya tiene la clave (se la acaba de dar un proveedor) la escribe en su campo, y no hay que pasarla por un chat. Vale para un secreto nuevo y para
cambiar uno de modo «externa».

- **Se cifra al llegar**, antes de guardar nada, con las mismas claves públicas que el vault de servicios. La abre la identidad de la bóveda, que solo tiene la
  sesión de quien aprueba. Quien lo mandó tampoco puede volver a verlo.
- **Quien aprueba** ve cuántos caracteres tiene, si parece mal pegado y si ya está guardado. Puede verlo entero con su frase (queda en la actividad), quedarse con él o
  poner otro.
- **Se borra al cerrar la propuesta**: aplicada, rechazada o retirada.
- Si el valor ya está en la bóveda no se le dice a quien lo manda: serviría para adivinar valores.
- **Quien lo mandó lo conoce.** Al quitar a esa persona, la página lo enseña para que lo rotes.
- Una clave de varias líneas no cabe: di en qué máquina está y la bóveda la lee.

**Lo que los papeles no protegen:** quien tiene root en la máquina de la bóveda no pasa por la web. Y quien aprueba puede ver los valores: no des ese papel
a quien solo tiene que pedir cosas.

## Primer acceso

En la máquina de la bóveda, como el usuario que la ejecuta (el dueño de `BOVEDA_ESTADO`):

```bash
boveda acceso enlace ana                   # modo personal: imprime https://…/acceso/enlace?t=… (un solo uso, 15 min)
boveda-ayudante acceso enlace ana          # producción, como root en el CT (o `pct exec 140 -- …` desde el nodo)
```

Abres el enlace, pones la contraseña (12 caracteres o más) y entras. Si prefieres no usar el navegador:
`boveda acceso usuario ana` la pide en la consola, sin eco.

## Passkeys

Las passkeys necesitan `BOVEDA_URL`, la dirección exacta con la que abres la web. Puede ser `https://nombre` (sin
ruta y sin IP) o `http://localhost:puerto`. De ella salen el RP ID y el origen: nunca se toman de la cabecera `Host`,
que la manda el cliente.

En «Mi acceso» → «Añadir passkey» se vuelve a pedir la contraseña, para que una sesión robada no pueda dejar una
entrada permanente. Cada passkey se puede borrar por separado, y al borrarla se cierran las sesiones que abrió.
El contador de firmas se comprueba: si retrocede, la passkey se trata como un clon y se rechaza.

## Recuperación

Lo que recupera el acceso es la consola. Si olvidas la contraseña o pierdes todas las passkeys,
`boveda acceso enlace ana` te da otro enlace. Al usarlo se cierran todas las sesiones anteriores de ese usuario.

| Orden | Qué hace |
|---|---|
| `boveda acceso lista` | Usuarios, su papel, passkeys y sesiones abiertas |
| `boveda acceso papel ana aprobar` | Cambia su papel: `proponer`, `aprobar` o `administrar` |
| `boveda acceso olvidar-frase ana` | Quita su frase propia; quien administra vuelve a la de siempre |
| `boveda acceso cerrar-sesiones [ana]` | Cierra las sesiones de todos o de un usuario |
| `boveda acceso borrar ana` | Borra el usuario, sus passkeys y sus sesiones |

## Qué se guarda

En `BOVEDA_ESTADO/acceso.json` (0600, escrito de forma atómica y con un cerrojo `fcntl` compartido entre la web y la
consola) se guardan:

- el papel de cada usuario;
- el hash bcrypt de cada contraseña. Antes se pasa por sha256, porque bcrypt ignora lo que va después de 72 bytes;
- de cada passkey, la clave pública COSE, el contador, el nombre y las fechas;
- de cada sesión y de cada enlace, solo el **sha256** de su testigo. Nunca el testigo en claro.

La cookie `boveda_acceso` lleva `HttpOnly`, `SameSite=Strict`, `Secure` (salvo con `BOVEDA_COOKIE_SEGURA=0`) y
`Max-Age` de `BOVEDA_ACCESO_DIAS` (30 días). Los intentos fallidos se limitan por usuario y por origen, con
`BOVEDA_INTENTOS` y `BOVEDA_VENTANA_MIN`.

## Qué hay delante de la web (0.7.0)

La web solo escucha en `127.0.0.1:8470`. `BOVEDA_FRENTE`, en `boveda.env`, dice qué la publica:

| `BOVEDA_FRENTE` | Qué hay delante | `BOVEDA_URL` | Puerta |
|---|---|---|---|
| `tailscale` (o nada) | `tailscale serve`, nunca funnel | `https://equipo.tu-red.ts.net` (la pone el instalador) | `clave` o `tailscale` |
| `proxy` | Tu proxy HTTPS (Caddy, nginx, Traefik…) en **esta misma máquina** | `https://nombre` | Solo `clave` |
| `local` | Nada: el navegador de esta máquina o un túnel SSH | `http://localhost:8470` | Solo `clave` |

Con `proxy` y `local` la web **no arranca** con `BOVEDA_ACCESO=tailscale`, ni con `BOVEDA_LOGINS` sin
`BOVEDA_ACCESO=clave`: detrás de un proxy que da a Internet, la cabecera `Tailscale-User-Login` la puede mandar
cualquiera. Tampoco arranca si `BOVEDA_URL` no tiene la forma de la tabla. El criterio está en `boveda/frente.py`, y lo
usan la web al arrancar y el ayudante al terminar la instalación.

El instalador lo deja escrito:

```bash
sudo ./empaquetado/instalar.sh --version vX.Y.Z --firmantes allowed_signers --frente proxy --url https://boveda.ejemplo.org
sudo ./empaquetado/instalar.sh --version vX.Y.Z --firmantes allowed_signers --frente local
```

**Caddy** (pide y renueva el certificado solo):

```
boveda.ejemplo.org {
    reverse_proxy 127.0.0.1:8470
}
```

**nginx** (con un certificado que ya tengas, por ejemplo de certbot):

```nginx
server {
    listen 443 ssl;
    server_name boveda.ejemplo.org;
    ssl_certificate     /etc/letsencrypt/live/boveda.ejemplo.org/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/boveda.ejemplo.org/privkey.pem;
    client_max_body_size 2m;
    location / {
        proxy_pass http://127.0.0.1:8470;
        proxy_set_header Host $host;
    }
}
```

Si la bóveda queda en Internet, la contraseña es lo único que separa la web del mundo: usa una larga, añade una
passkey y considera limitar el acceso por IP en el proxy. Recuerda que la frase de la identidad sigue siendo la única
que descifra.

**Solo local, desde otro equipo:** `ssh -L 8470:127.0.0.1:8470 usuario@servidor` y abre `http://localhost:8470`.

## Límites

- **La web sigue escuchando solo en loopback.** Delante tiene que ir algo que ponga HTTPS: `tailscale serve`, un proxy
  inverso o un túnel SSH (`ssh -L 8470:127.0.0.1:8470`, con `BOVEDA_URL=http://localhost:8470`).
- **Detrás de un proxy, todas las peticiones llegan desde 127.0.0.1**, así que el límite por origen es uno solo para
  todos. El límite por usuario sigue siendo el que protege cada cuenta.
- **El asistente `/instalar` de producción** comprueba lo que hay delante según `BOVEDA_FRENTE` (abajo). Sin root,
  usa el modo personal ([`PERSONAL.md`](PERSONAL.md)).
- **En producción**, el usuario de la web (`boveda`) no puede leer `/etc/boveda/boveda.env`, y `boveda` no está en
  el PATH de root. Las órdenes de esta página se lanzan como root con `boveda-ayudante acceso …` (por ejemplo
  `boveda-ayudante acceso enlace ana`), que las ejecuta como `boveda` con las variables de ese fichero.
