# Modo personal (0.4): la bóveda en tu máquina, sin root

`BOVEDA_MODO=personal` es la bóveda de una persona en su propio equipo (Linux, WSL o macOS), con su usuario de
siempre. No hace falta root, ni el ayudante (`boveda-ayudante`), ni Tailscale, ni el asistente `/instalar`.

| | `produccion` | `personal` | `taller` |
|---|---|---|---|
| Motor | Instalación verificada, de otro usuario y de solo lectura (`BOVEDA_MOTOR`) | El paquete instalado (el Python de la web) | Este checkout |
| Datos | Los tuyos | Los tuyos | De juguete |
| Root y ayudante | Sí (instalación, versiones) | No | No |
| Asistente | `/instalar` (con código) y `/arranque` | Solo `/arranque` | Solo `/arranque` |
| Acceso | `clave` o `tailscale` | `clave` (o `tailscale` con `BOVEDA_LOGINS`) | Sin puerta (`BOVEDA_SIN_TAILSCALE`) o `clave` |
| Canal de agentes | Sí, si se configura | No | No |

## Empezar

Cómo instalarla, paso a paso: [«Tu ordenador»](instalar/ordenador.md). En resumen, desde el repo clonado y en la
última versión firmada:

```bash
pipx install .
boveda servicio instalar --url http://localhost:8470
boveda acceso enlace ana       # imprime un enlace de un solo uso
```

1. Abre el enlace, pon la contraseña (12 caracteres o más) y entra.
2. La web te lleva a **Arranque**: escribe la frase de la identidad (16 caracteres o más). Se crean la identidad
   cifrada y el repo de datos, y se enseña **una vez** la clave de rescate. Imprímela o guárdala fuera de la máquina.
3. La bóveda queda anclada y lista.

### El servicio

`boveda servicio instalar` escribe `~/.config/boveda/boveda.env` (0600; si ya existe, no lo toca) y:

| Sistema | Qué instala | Notas |
|---|---|---|
| Linux, WSL con systemd | `~/.config/systemd/user/boveda.service` | `loginctl enable-linger` para que arranque sin entrar |
| macOS | `~/Library/LaunchAgents/org.boveda.web.plist` | registro en `~/Library/Logs/boveda.log` |
| WSL sin systemd | nada | dice cómo activarlo (`/etc/wsl.conf`) o cómo arrancarla a mano en tmux |

Al acabar comprueba que la web responde en `http://127.0.0.1:PUERTO/`. Si no, no dice «Hecho»: lo más común es que
otro programa use el puerto (en WSL, también uno de Windows: `netstat -ano | findstr 8470`). Para usar otro,
`--puerto 8471 --url http://localhost:8471` en la primera instalación; si `boveda.env` ya existe y dice otro puerto
u otra URL, la orden se niega y dice qué cambiar.

`--comprobar` enseña lo que haría sin cambiar nada. `boveda servicio estado` y `boveda servicio quitar` (deja la
configuración y los datos). La consola (`boveda acceso …`) lee el mismo `boveda.env` si no hay `BOVEDA_MODO` en el
entorno, así que habla con la misma bóveda que el servicio.

Sin servicio, a mano: `BOVEDA_MODO=personal boveda-web`.

Sin configurar nada más, todo vive en `BOVEDA_ESTADO` (por defecto `~/.local/share/boveda`):

| Ruta | Qué es | Se cambia con |
|---|---|---|
| `identidad.age` | La identidad age, cifrada con tu frase | `BOVEDA_IDENTIDAD` |
| `datos/` | El repo git de datos, cifrado con sops | `BOVEDA_DATOS` |
| `pimienta-huellas` | La pimienta de las huellas (0600). La crea el arranque; no abre ningún secreto | `BOVEDA_PIMIENTA` |
| `acceso.json` | Usuarios, passkeys y sesiones de la web | — |
| `auditoria.jsonl`, `motor-anclado`, diario | Lo de siempre | — |

Para las passkeys, añade `BOVEDA_URL=http://localhost:8470` (o la URL `https://` con la que abras la web).

## Qué protege y qué no

- **Protege los valores en reposo.** Sin la frase, `identidad.age` y el repo no dicen nada: sirve para copias,
  para un portátil robado apagado y para quien abra la web sin la frase.
- **Protege la web.** Contraseña o passkey para ver nada; la frase para revelar o cambiar valores. Escucha solo en
  loopback; para usarla desde otro equipo, pon delante un túnel SSH, `tailscale serve` o un proxy con HTTPS.
- **No te protege de tu propio usuario.** El motor es código del mismo usuario que la web: quien controle tu
  cuenta puede cambiarlo y esperar a que escribas la frase. En producción, el motor es de otro usuario y de solo
  lectura, y la web se niega a ejecutarlo si deja de serlo. Esa separación es lo que el modo personal no tiene.
- **Los cambios de los datos se siguen vigilando.** Si cambian `.sops.yaml`, `ops/` o los hooks del repo de datos,
  la web pasa a solo lectura hasta que lo aceptes en Salud, como en producción.

## Lo que no hay en personal

- **La página Versiones** no instala nada: la bóveda se actualiza con la versión firmada siguiente y `pipx install --force .` ([«Tu ordenador»](instalar/ordenador.md)), y se reinicia.
- **`/instalar` y la marca de instalada**: no existen. `BOVEDA_MARCA_INSTALADA` no se usa.
- **El canal de agentes**: es de producción y no arranca en personal.
- **`BOVEDA_MOTOR` y `BOVEDA_SIN_TAILSCALE`**: la web no arranca si están.

