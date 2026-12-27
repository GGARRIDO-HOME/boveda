# La bóveda en Docker (0.8.1)

La imagen lleva la web y el motor en un contenedor. Todo lo que la bóveda guarda va en un volumen: la identidad
cifrada, el repo de datos, la pimienta, los usuarios, la auditoría y la clave con la que entra en los destinos.
Sirve en cualquier máquina con Docker: un servidor, un VPS o un NAS.

## Qué es y qué no es

| | Imagen Docker | Producción (`instalar.sh`) |
|---|---|---|
| Modo | `personal` (`BOVEDA_EMPAQUETADO=docker`) | `produccion` |
| Root y ayudante | No. La web corre como uid 10001, sin capacidades | Sí (instalación y versiones desde la web) |
| El motor | El código de la imagen, de root y de solo lectura | El de `/opt/boveda/actual`, de root y de solo lectura |
| Actualizar | Imagen nueva de la etiqueta firmada siguiente | Página Versiones |
| Agentes | Sí: por la dirección de la web o por la red local (abajo) | Sí: por la red local, Tailscale o la dirección de la web |

- **El código no lo puede cambiar la web.** Va en `/opt/boveda/fuente`, de root y sin permiso de escritura. El
  contenedor corre con el sistema de ficheros de solo lectura. Es lo mismo que hace `instalar.sh`: dependencias de
  `requirements.lock` con sus hashes y solo en ruedas, el código enlazado por un `.pth` y lanzadores con `-IB`.
- **La web escucha solo en `127.0.0.1`**, como en cualquier otro sitio. Desde fuera del contenedor no se llega a
  ella. La alcanza solo un contenedor que comparte su red, como Tailscale o Caddy, o el anfitrión con la red del
  anfitrión.
- **La identidad desbloqueada vive en la memoria del proceso.** Los compose quitan los volcados de memoria
  (`ulimits: core: 0`) y la swap (`memswap_limit` igual a `mem_limit`).
- **Hacen falta 2 GB de memoria para la bóveda.** El scrypt de age se calibra a la CPU, y en una rápida pide 1-2 GB
  al crear la identidad y al desbloquear. Con menos, el núcleo mata la web a media operación.
- **Quien controla Docker en esa máquina controla la bóveda.** Puede entrar en el contenedor, leer su memoria o
  cambiar la imagen y esperar a que escribas la frase. Es lo mismo que pasa con root en un servidor. Pon la bóveda
  en una máquina en la que solo tú tengas Docker.

## Construirla desde la etiqueta firmada

No hay imagen publicada en ningún registro: la construyes tú desde una versión cuya firma has comprobado
([`FIRMA.md`](FIRMA.md)).

```bash
git clone https://github.com/GGARRIDO-HOME/boveda.git && cd boveda
git -c gpg.ssh.allowedSignersFile=empaquetado/allowed_signers verify-tag v0.12.0   # «Good» y la huella del README
git checkout v0.12.0
cd empaquetado/docker
cp .env.ejemplo .env            # y rellénalo (abajo)
docker compose build
```

La imagen parte de `python:3.12-slim-trixie` (Debian 13, como el CT de producción), fijada por digest. Trae:
- `sops` con la misma versión y el mismo sha256 que el CI;
- `git`, `ssh`, `age`, `wg` y `tini`.

Funciona en `amd64` y `arm64`. Otra arquitectura no se construye, porque su sops no tiene suma fijada.

## Cómo se llega a la web

Hay tres compose en `empaquetado/docker/`. Elige uno según cómo vayas a abrir la web:

| Compose | Delante | `BOVEDA_FRENTE` | Puertos en el anfitrión |
|---|---|---|---|
| `compose.yaml` | Tailscale (`tailscale serve`, nunca funnel) | `tailscale` | Ninguno |
| `compose.proxy.yaml` | Caddy, con un nombre tuyo y certificado automático | `proxy` | 80 y 443 (de Caddy) |
| `compose.local.yaml` | Nada: la red del anfitrión, solo Linux | `local` | `127.0.0.1:8470` |

En los tres, la puerta es usuario y contraseña, con passkeys si quieres ([`ACCESO.md`](ACCESO.md)).

### Con Tailscale (`compose.yaml`)

1. En la consola de Tailscale, crea una clave de autenticación de un solo uso.
2. En `.env`:
   - `TS_AUTHKEY=` esa clave;
   - `TS_HOSTNAME=boveda`;
   - `BOVEDA_URL=https://boveda.TU-TAILNET.ts.net`.
3. Arranca y crea tu usuario:

```bash
docker compose up -d
docker compose exec boveda boveda acceso enlace TU_NOMBRE     # imprime un enlace de un solo uso
```

La bóveda comparte la red del contenedor de Tailscale. `serve.json` le pone HTTPS delante, solo para tu tailnet y
con funnel prohibido. Tailscale va en modo userspace: sin TUN y sin capacidades. Su estado queda en el volumen
`tailscale`, así que tras el primer arranque la clave ya no hace falta y la puedes borrar de `.env`.

### Con un proxy propio (`compose.proxy.yaml`)

El DNS del nombre tiene que apuntar a esta máquina, y los puertos 80 y 443 tienen que estar libres.

1. Pon el nombre en `.env`: `BOVEDA_DOMINIO=boveda.tu-dominio.es`.
2. Arranca y crea tu usuario:

```bash
docker compose -f compose.proxy.yaml up -d
docker compose -f compose.proxy.yaml exec boveda boveda acceso enlace TU_NOMBRE
```

Caddy comparte la red de la bóveda y le habla a su `127.0.0.1:8470`. El puerto 8470 no se publica nunca. Un
proxy puede dar a Internet, y por eso aquí la puerta solo puede ser usuario y contraseña.

### Solo esta máquina (`compose.local.yaml`)

Para un servidor de casa al que entras por SSH:

```bash
docker compose -f compose.local.yaml up -d
docker compose -f compose.local.yaml exec boveda boveda acceso enlace TU_NOMBRE
ssh -L 8470:127.0.0.1:8470 ESTA_MAQUINA        # desde tu ordenador; abre http://localhost:8470
```

Usa la red del anfitrión: la bóveda escucha en el `127.0.0.1` de la máquina. En Docker Desktop (macOS o Windows)
la red del anfitrión no es la de tu ordenador. Allí usa el modo personal sin Docker ([`PERSONAL.md`](PERSONAL.md)).

## Agentes (0.11.0)

Un agente propone cambios con su token; no usa tu usuario ni tu contraseña ([`API-AGENTES.md`](API-AGENTES.md)). Lo das de alta
en Miembros › **Conectar un agente**. Por dónde entra depende del compose:

| Compose | Por dónde entra |
|---|---|
| `compose.yaml` (Tailscale) | Por la dirección de la web, desde un equipo de tu tailnet |
| `compose.proxy.yaml` (Caddy) | Por la dirección de la web. O por la red local, sin pasar por el proxy, sumando `compose.agentes.yaml` |
| `compose.local.yaml` (red del anfitrión) | Por la red local: se abre desde la web, con la IP de la máquina |

`compose.agentes.yaml` publica el puerto 8472 **solo en la IP que pongas** en `BOVEDA_AGENTES_DIRECCION`:

```bash
docker compose -f compose.proxy.yaml -f compose.agentes.yaml up -d
```

La bóveda mira desde qué IP llama cada agente. Docker conserva la IP de los otros equipos con su red normal; en Docker Desktop, en
modo sin root o desde el propio anfitrión, lo que ve es la del puente de Docker. Si un agente no conecta, la página
«Conectar un agente» enseña qué IP llamó: es la que hay que poner.

**En un Kubernetes (K3s, por ejemplo)**, con la imagen de esta página: `BOVEDA_AGENTES_LAN=0.0.0.0:8472`,
`BOVEDA_AGENTES_LAN_DIRECCION` con el nombre del `Service` y su puerto (`boveda.boveda.svc:8472`) y, al dar de alta un agente, la
red de los pods (`10.42.0.0/16` en K3s). Cómo se conecta el agente, en [`MCP.md`](MCP.md). No hay manifiestos hechos, y la bóveda aún no entrega valores a un `Secret`.

## Primer arranque

1. Abre el enlace de `boveda acceso enlace`, pon la contraseña (12 caracteres o más) y entra.
2. La web te lleva a **Arranque**. Escribe la frase de la identidad (16 caracteres o más): se crean la identidad
   cifrada y el repo de datos, y se enseña **una vez** la clave de rescate. Guárdala fuera de esa máquina.
3. Para entregar valores, da de alta tus destinos en **Configuración → Destinos** ([`DESTINOS.md`](DESTINOS.md)).

## Copias del volumen

El volumen `boveda` es la bóveda entera. Sin la frase, lo que hay en él no dice nada. Aun así:
- **Copia del repo de datos** a otra máquina: Configuración → Repositorio ([`INSTALADOR-WEB.md`](INSTALADOR-WEB.md)).
  Es la copia que importa.
- **Copia del volumen entero**, con la bóveda parada:

```bash
docker compose stop boveda
docker run --rm -v boveda_boveda:/v:ro -v "$PWD":/copia debian:trixie-slim tar -C /v -czf /copia/boveda.tgz .
docker compose start boveda
```

## Actualizar

1. Comprueba la firma de la etiqueta siguiente y cámbiate a ella:

```bash
git fetch --tags && git -c gpg.ssh.allowedSignersFile=empaquetado/allowed_signers verify-tag vX.Y.Z
git checkout vX.Y.Z
```

2. Pon `BOVEDA_VERSION=X.Y.Z` en `.env` y reconstruye:

```bash
cd empaquetado/docker && docker compose build && docker compose up -d
```

El volumen no se toca. La página Versiones de la web dice cómo se actualiza; desde ella no se instala nada.

## Probar la imagen

`bash tests/docker-humo.sh` hace todo esto y luego borra lo que ha creado:
1. Construye la imagen y la arranca endurecida, con un volumen nuevo.
2. Comprueba:
   - el healthcheck;
   - que la web corre como uid 10001;
   - que están las herramientas;
   - que el código es de solo lectura;
   - que la web escucha solo en loopback y no llega por la IP del contenedor;
   - la versión;
   - que el enlace de acceso funciona;
   - que los usuarios siguen en el volumen tras reiniciar.

`tests/test_081_docker.py` comprueba, sin Docker, que el Dockerfile y los compose dicen lo que esta página promete.
