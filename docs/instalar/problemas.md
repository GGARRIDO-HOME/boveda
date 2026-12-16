# Instalar la bóveda

[Tu ordenador](ordenador.md) · [Un servidor Linux](servidor.md) · [Proxmox](proxmox.md) · **▸ Si algo falla**

| Lo que ves | Qué pasa y qué hacer |
|---|---|
| `verify-tag`: `No principal matched` o sin `Good` | No estás en la carpeta `boveda` recién descargada, o esa versión no está firmada por el autor. **No sigas** |
| `boveda: command not found` (tu ordenador) | `pipx ensurepath`, cierra la terminal y abre otra |
| `boveda-ayudante: command not found` (servidor) | El instalador no terminó: repite su orden y mira dónde se para |
| `instalar.sh: opción desconocida: --tailscale` | Esa versión es anterior a la 0.4.1: `git fetch --tags` y repite el paso de la firma |
| `no sé instalar Tailscale en …` | El sistema no es Debian ni Ubuntu: instala Tailscale a mano (tailscale.com/download) y repite la orden |
| `Tailscale no quedó aprobado` | No se aprobó a tiempo: repite la misma orden, sale un enlace nuevo |
| `Tailscale tiene funnel activo` | La web quedaría en Internet. `tailscale funnel reset` y repite |
| La web dice «Prohibido» en `/instalar/` | No entras por Tailscale: abre la dirección `https://….ts.net` desde un equipo de tu Tailscale |
| El código del asistente no vale | Caducó o ya se usó: `boveda-ayudante nuevo-codigo` |
| El enlace del usuario empieza por `http://127.0.0.1` | Falta la dirección de la web: repite el instalador con `--tailscale` |
| «Traer el repo»: `el servidor no acepta la clave de la bóveda` | Registra la clave que enseña la página en ESE repo como clave de despliegue **con escritura** y repite |
| «Traer el repo»: `el servidor ya no enseña la clave que confirmaste` | La clave del servidor cambió entre que la viste y confirmaste. Vuelve a empezar; si se repite, no sigas: alguien podría estar en medio |
| La dirección `https://…` no se acepta | Usa la SSH (`git@servidor:cuenta/repo.git`): con https la bóveda tendría que guardar una contraseña o un token de tu cuenta |
| «Terminar»: `nadie podría entrar` | Falta tu usuario de la web: `boveda-ayudante acceso enlace TU_NOMBRE` |
| El guion del nodo: `no tiene la clave de nodos` | La bóveda no está instalada dentro de ese CT: primero los pasos del CT |
| El guion del nodo: `la etiqueta vX no está firmada por el firmante` | Repite en el nodo el paso «Trae el código al nodo» |
| `vzdump`: `backup owner check failed` | Ese número de CT lo copió antes otro nodo en el mismo Proxmox Backup Server. Usa otro número o, en el PBS, cambia el dueño del grupo `ct/<número>` (o bórralo si esas copias ya no sirven) |
| No veo «Versiones» en el menú | Sale solo con la bóveda desbloqueada: pulsa «Desbloquear» y escribe tu frase |
| «Versiones» no encuentra versiones nuevas | Puede que no haya versión nueva o que esta máquina no llegue a GitHub. Comprueba que tenga salida a Internet; si no la tiene, actualiza desde la consola (abajo) |
| Repositorio: `La bóveda no puede escribir en /ruta…` (una carpeta de esta máquina como copia remota) | El servicio solo escribe en sus propias carpetas. Como root: `/etc/systemd/system/boveda.service.d/copia.conf` con `[Service]` y `ReadWritePaths=/ruta`, luego `systemctl daemon-reload` y `systemctl restart boveda`. Si dice `chown`, la carpeta tiene que ser del usuario de la bóveda |
| La web no arranca: `con BOVEDA_FRENTE=proxy la puerta es usuario y contraseña` | Detrás de un proxy no vale la cabecera de Tailscale: pon `BOVEDA_ACCESO=clave` en `/etc/boveda/boveda.env` (y quita `BOVEDA_LOGINS` o déjalo junto a `BOVEDA_ACCESO=clave`) |
| Cualquier otra cosa | `journalctl -u boveda -n 50` y pégalo cuando pidas ayuda. Para ver todo lo que hace el instalador, repítelo con `--detalle` |

## Actualizar a una versión nueva desde la consola

Lo normal es la página «Versiones» de la web. Esta es la alternativa: como `root`, en la máquina de la bóveda (en
Proxmox, la consola del CT).

```bash
cd ~/boveda && git fetch --tags
VERSION=$(git tag --list 'v*' --sort=-v:refname | head -1)
git -c gpg.ssh.allowedSignersFile=empaquetado/allowed_signers verify-tag "$VERSION" \
  && git -c advice.detachedHead=false checkout "$VERSION" \
  && bash empaquetado/instalar.sh --version "$VERSION" --firmantes "$PWD/empaquetado/allowed_signers" --arrancar
```

La firma tiene que ser la del README. Tus datos, tu identidad y tus usuarios no se tocan. Si después «Salud» te
pide revisar algo, revísalo y acéptalo allí.
