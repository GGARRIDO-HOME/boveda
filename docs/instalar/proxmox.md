# Instalar la bóveda

[Tu ordenador](ordenador.md) · [Un servidor Linux](servidor.md) · **▸ Proxmox** · [Si algo falla](problemas.md)

En Proxmox, la bóveda va en un CT propio. Primero se crea el CT, después se instala dentro (como en un servidor
Linux) y al final una orden en el nodo deja que la bóveda escriba los `.env` de tus otros CT. Necesitas una cuenta de
Tailscale en la que puedas aprobar equipos. Copia cada orden tal cual; cambia solo lo que está en MAYÚSCULAS.

## En la web de Proxmox: el CT

1. **Descarga la plantilla** si no la tienes: el almacén `local` → «CT Templates» → «Templates» →
   `debian-13-standard` → «Download».

2. **Crea el CT** con «Create CT»:

   | Pestaña | Valor |
   |---|---|
   | General | CT ID libre (por ejemplo `140`), nombre `boveda`, «Unprivileged container» y «Nesting» marcados (vienen así), una contraseña de root |
   | Template | `debian-13-standard` |
   | Disks | 16 GB |
   | CPU | 2 núcleos |
   | Memory | 2048 MB, swap 512 MB |
   | Network | Bridge `vmbr0`, la IP que quieras (fija o DHCP) |
   | Confirm | Marca «Start after created» |

   Después, en el CT → «Options», pon «Start at boot» en «Yes».

## Dentro del CT: la bóveda

3. **Abre la consola del CT** (el CT → «Console») y entra como `root` con la contraseña del paso anterior.

4. **Descarga el repo.** El repo es público: no hace falta cuenta de GitHub.

   ```bash
   apt-get update && apt-get install -y git curl
   cd ~ && git clone https://github.com/GGARRIDO-HOME/boveda.git && cd boveda
   ```

   Ejemplo de salida:

   ```bash
   Cloning into 'boveda'...
   remote: Enumerating objects: 1987, done.
   remote: Counting objects: 100% (419/419), done.
   remote: Compressing objects: 100% (220/220), done.
   remote: Total 1987 (delta 260), reused 270 (delta 195), pack-reused 1568 (from 1)
   Receiving objects: 100% (1987/1987), 2.94 MiB | 8.48 MiB/s, done.
   Resolving deltas: 100% (1357/1357), done.
   ```

5. **Elige la última versión y comprueba su firma.** Así sabes que el código es exactamente el que publicó su autor
   y que nadie lo ha cambiado por el camino.

   ```bash
   VERSION=$(git tag --list 'v*' --sort=-v:refname | head -1)
   git -c gpg.ssh.allowedSignersFile=empaquetado/allowed_signers verify-tag "$VERSION" \
     && git -c advice.detachedHead=false checkout "$VERSION"
   ```

   Tiene que decir `Good "git" signature for firma-boveda with ED25519 key SHA256:K2tCYGVWsdL5MktxxU4WgmRW3hi8vTldZ5v/QTf1+bM`, la huella del
   [README](../../README.md#la-firma-de-las-versiones). **Si no, no sigas.**

   Ejemplo de salida:

   ```bash
   Good "git" signature for firma-boveda with ED25519 key SHA256:K2tCYGVWsdL5MktxxU4WgmRW3hi8vTldZ5v/QTf1+bM
   HEAD is now at 8d5e5c2 feat: X.Y.Z, el instalador crea tu usuario de la web y la web lleva sola al asistente
   ```

6. **Instala lo que necesita la bóveda**: paquetes del sistema y `sops` (el programa que cifra), con su sha256.

   ```bash
   apt-get install -y --no-install-recommends ca-certificates openssh-client age python3 python3-venv iproute2
   curl -fsSLo /tmp/sops https://github.com/getsops/sops/releases/download/v3.13.3/sops-v3.13.3.linux.amd64
   echo "e5bec3346a873ae91d871550f3e698c1aad962aff462a080e40f25fde17fef6b  /tmp/sops" | sha256sum -c
   install -m 0755 /tmp/sops /usr/local/bin/sops && rm /tmp/sops
   ```

7. **Instala la bóveda, con Tailscale.** Tarda unos minutos. Comprueba otra vez la firma, instala, y después
   Tailscale: la web solo se verá desde tus equipos de Tailscale, nunca desde Internet.

   ```bash
   bash empaquetado/instalar.sh --version "$VERSION" --firmantes "$PWD/empaquetado/allowed_signers" --tailscale
   ```

   Cuando diga **«abre en tu navegador el enlace que sale ahora»**, ábrelo y aprueba el equipo `boveda` en tu cuenta
   de Tailscale (tienes 10 minutos).

   Ejemplo de salida:

   ```bash
   → Tailscale: abre en tu navegador el enlace que sale ahora y aprueba el equipo «boveda» (tienes 10 minutos).
   To authenticate, visit:
           https://login.tailscale.com/a/g6deb0362c6dae8b2
   ```

   Al final te pide **el nombre de tu usuario de la web** (minúsculas, sin
   espacios) y acaba así; **déjalo a la vista**:

   ```text
   ✔ Bóveda vX.Y.Z instalada (firma comprobada).
   ✔ Tailscale: https://boveda.TU-RED.ts.net, solo dentro de tu red (sin funnel).

   Tu usuario de la web
     Nombre (minúsculas, sin espacios; por ejemplo ana): ana

   Abre este enlace en tu navegador (un solo uso, 15 minutos) y pon una contraseña de 12 caracteres
   o más. No es la frase de tus secretos: esa la crearás después, en el asistente.
     https://boveda.TU-RED.ts.net/acceso/enlace?t=…

   Al guardar la contraseña, la web te lleva al asistente. Te pedirá este código (un solo uso, caduca en
   30 minutos; si caduca: boveda-ayudante nuevo-codigo):
     ABCD-EFGH-JKLM-NPQR
   ```

   Si se corta (por ejemplo, no aprobaste a tiempo), repite la misma orden: lo ya hecho no se repite.

8. **Pon tu contraseña y entra en el asistente.** Todo seguido, en el navegador de un equipo de tu Tailscale:

   1. Abre el **enlace** del paso 7. Escribe dos veces una contraseña de 12 caracteres o más y pulsa
      **«Guardar y entrar»**. Es solo para entrar en la web: la frase que descifra tus secretos es otra y se crea
      en el asistente.

      ![Poner contraseña](img/01-usuario-contrasena.png)

      Si el enlace caducó (15 minutos), en la consola: `boveda-ayudante acceso enlace TU_NOMBRE`.

   2. La web te lleva sola a **«Instalar la bóveda»**. Escribe el **código** del paso 7 y pulsa **«Entrar»**.

      ![El código del asistente](img/02-codigo.png)

      Si el código caducó (30 minutos), en la consola: `boveda-ayudante nuevo-codigo`.

9. **Haz las cuatro partes del asistente.** Arriba se ven las cuatro; cada una explica qué hace y por qué, y al
   terminarla pulsa **«Siguiente»**. Si algo falla, lo dice en rojo; arréglalo y vuelve a pulsar: sigue desde ahí.

   1. **Tu identidad.** Inventa una frase de **16 caracteres o más** (la llave de tus secretos: no la olvides),
      escríbela dos veces y pulsa **«Crear la identidad»**.

      ![Tu identidad](img/03-identidad.png)

      Sale tu **clave de rescate**, solo esta vez. Apúntala en papel o en tu gestor de contraseñas, fuera de esta
      máquina: si olvidas la frase, es lo único que abre tus secretos.

      ![La clave de rescate](img/04-identidad-rescate.png)

   2. **Tus datos.** Dónde se guardan tus secretos cifrados. Elige **una** opción:
      - «Empezar de cero»: pulsa **«Crear bóveda nueva»**.
      - «Ya tengo un repo de datos» (en GitHub). Tu repo de datos es privado, así que antes instala `gh`, el programa
        de GitHub (en la consola, una sola vez):

        ```bash
        curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg \
          -o /usr/share/keyrings/githubcli-archive-keyring.gpg
        echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/githubcli-archive-keyring.gpg] https://cli.github.com/packages stable main" \
          > /etc/apt/sources.list.d/github-cli.list
        apt-get update && apt-get install -y gh
        ```

        Después, en la consola, una orden conecta el repo: `cd ~/boveda && bash empaquetado/conectar-datos.sh TU_CUENTA/TU_REPO`.
        El guion te pide entrar en GitHub: elige «Login with a web browser», abre la dirección que sale en tu ordenador
        y pega el código. Al acabar, el guion cierra la sesión de GitHub sola. Después recarga la página y pulsa
        **«Comprobar acceso»**. Si tu identidad aún no abre ese repo, la página te dice cómo darle acceso.
      - «Vengo de un vault cifrado con sops»: la página te da la orden para importarlo con tus claves.

      ![Las tres opciones de Datos](img/05-datos.png)

   3. **Preparar la bóveda.** Escribe tu frase y pulsa **«Preparar»**. Deja marcada «Usaré la bóveda con nodos de
      Proxmox» si vas a usarla con Proxmox. La bóveda hace sola la pimienta, la clave de firma y las huellas.

      ![Preparar](img/06-preparar.png)

      ![Preparada](img/07-preparar-hecho.png)

   4. **Tu kit de recuperación.** Pulsa **«1. Descargar el kit»** y guarda el fichero fuera de esta máquina (un
      USB, tu gestor de contraseñas). **Después**, marca «He guardado el kit» y pulsa **«2. Lo he guardado: terminar
      la instalación»**. La bóveda termina sola y la web se reinicia.

      ![Tu kit](img/08-kit.png)

      ![Instalada](img/09-instalada.png)

      Entra con tu usuario y desbloquea la bóveda con tu frase. Si «Salud» te pide revisar el repo de datos (pasa
      cuando viene de fuera, por ejemplo importado), revísalo y acéptalo allí.

## En el nodo: que la bóveda pueda escribir en tus otros CT

Opcional: solo si quieres que la bóveda escriba los `.env` de los demás CT de este nodo. Hazlo con el asistente ya
terminado. Todo se hace desde la página **«Nodos»** de la web (en el menú, «Más» → «Nodos», o el botón «Conectar un
nodo» de la portada; sale al **desbloquear**): la bóveda nunca te pide la contraseña de root del nodo.

10. **Prepara el nodo.** En «Nodos», «Prepara un nodo», escribe el número del CT de la bóveda (por ejemplo `140`) y pulsa
    **«Ver la orden»**. Copia el bloque que sale y pégalo entero en la **Shell del nodo** (en la web de Proxmox: el
    nodo → «Shell»; el nodo, no el CT).

    ![Nodos: la orden para el nodo](img/10-nodos-orden.png)

    El bloque copia el código desde el CT a una carpeta temporal, comprueba **en el nodo** que la firma es buena (el
    nodo no se fía del CT: la clave del autor va escrita en el propio bloque, no se lee del código copiado), prepara
    el nodo y borra la carpeta: no queda ninguna copia del repo en el nodo. **Compara el bloque de la web con este de
    la guía antes de pegarlo**: si la bóveda estuviera comprometida, podría enseñarte otro. Es este:

    ```bash
    CT=140
    command -v git >/dev/null || apt-get install -y git
    T=$(mktemp -d) && cd "$T" \
      && echo 'firma-boveda namespaces="git" ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIEEQW8NiO7wSG/V2Cn7KMeAqsRVZvmATwHNK9Lfcx7xp firma boveda' > "$T/firmantes" \
      && pct exec "$CT" -- git -c core.fsmonitor=false -c core.hooksPath=/dev/null -C /opt/boveda/actual/fuente bundle create /root/boveda.bundle --all \
      && pct pull "$CT" /root/boveda.bundle "$T/boveda.bundle" && pct exec "$CT" -- rm -f /root/boveda.bundle \
      && git -c init.defaultBranch=main -c advice.detachedHead=false clone -q "$T/boveda.bundle" b && cd b \
      && V=$(git tag --list 'v*' --sort=-v:refname | head -1) \
      && git -c gpg.ssh.allowedSignersFile="$T/firmantes" verify-tag "$V" \
      && git -c advice.detachedHead=false checkout -q "$V" \
      && bash empaquetado/arranque-proxmox.sh --solo-nodo --ct-existente "$CT" --bundle "$T/boveda.bundle" \
           --etiqueta "$V" --firmante "$T/firmantes" --si
    cd ~ && rm -rf "$T"
    ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
    ```

    Tiene que salir `Good "git" signature … SHA256:K2tCYGVWsdL5MktxxU4WgmRW3hi8vTldZ5v/QTf1+bM`, la huella del
    [README](../../README.md#la-firma-de-las-versiones). Instala la *orden forzada*, lo único que la bóveda puede
    pedirle al nodo ([`ORDEN-FORZADA.md`](../ORDEN-FORZADA.md)), y acaba con `Listo: el nodo NOMBRE …`,
    `✔ Llega a todos los CT y VM de este nodo menos 140` (el de la bóveda; solo en `/opt`, `/srv`, `/etc/postfix` y
    `/etc/ssl/private`) y `Ahora, en la web de la bóveda: «Nodos» → «Conectar NOMBRE»`. Un CT o una VM que crees
    después ya entra: no hace falta volver a pegar el bloque. (Para dejar fuera alguno más, añade `--excluir N,M` a la
    línea de `arranque-proxmox.sh`.)

    **Cuándo volver a pegarlo:** solo cuando el CHANGELOG de una versión diga «Cambia la orden del nodo» (como la 0.5 y
    la 0.5.2). El bloque empaqueta el código de la versión que tiene instalada la bóveda (`/opt/boveda/actual/fuente`):
    actualiza primero la bóveda y pega el bloque después. No hace falta ningún clon en la consola.

11. **Conéctalo.** Recarga «Nodos»: el nodo sale en **«Listos para conectar»**, con su IP. Si son los de tu nodo,
    pulsa **«Conectar NOMBRE»**. La bóveda lo guarda, comprueba que contesta y le manda su configuración firmada:
    tiene que salir `✔ NOMBRE conectado y con su configuración`. (Si no sale en «Listos para conectar», usa
    «¿No sale tu nodo? Conéctalo a mano»: nombre, IP y la huella que imprime la última línea del bloque.)

    ![Nodos: listo para conectar](img/11-nodos-listo.png)

    ![Nodos: conectado](img/12-nodos-conectado.png)

    Cada vez que entregues a un CT de ese nodo, la bóveda le manda antes la configuración al día: no hay que volver
    aquí. Al conectarlo (y cada vez que pulses «Comprobar» en su página) el nodo dice qué CT y VM tiene: salen en la
    portada aunque aún no tengan programas.

    **Las VM** necesitan el agente de QEMU (en Proxmox: la VM → Options → QEMU Guest Agent, y el paquete
    `qemu-guest-agent` dentro). La página de cada VM dice si le falta y cómo ponerlo.

## Tu primer secreto en un CT

Para comprobar que todo funciona, entrega un secreto de prueba a un CT de prueba. Todo con la bóveda desbloqueada.

12. **Un CT de prueba.** Crea en el nodo un CT pequeño (Debian, 512 MB, 2 GB) y, en la Shell del nodo, la carpeta
    del `.env`: `pct exec NUMERO -- mkdir -p /opt/prueba`. En lo que sigue, `199` es el número de ese CT.

13. **El programa y su secreto, en un solo formulario.** En la portada («Infraestructura»), **«Añadir programa»**:
    - **Nombre** `prueba`, **CT** `199`, el fichero vacío (será `/opt/prueba/.env`).
    - **Qué reiniciar**: «Nada (yo lo reinicio, o es una prueba)»: el CT de prueba no tiene ningún servicio.
    - **Variables secretas**, primera fila: `PRUEBA_TOKEN` y «Generar uno nuevo».

    Pulsa **«Crear y ver qué se entregaría»**. Aún no se escribe nada en el CT.

    ![Nuevo programa](img/13-programa-nuevo.png)

14. **Entrégalo.** La página siguiente dice qué se escribiría, solo con nombres de variables: «El fichero aún no
    existe en el CT: se creará», con `PRUEBA_TOKEN`. Pulsa **«Entregar»** y confirma. Tiene que salir «CT 199 · bien».

    ![Qué se entregaría](img/14-programa-ensayo.png)

    ![Entregado](img/15-entregado.png)

15. **Compruébalo** en la Shell del nodo: `pct exec 199 -- cat /opt/prueba/.env` enseña `PRUEBA_TOKEN=…` con el
    valor generado. Es un valor de prueba: en un secreto de verdad no lo imprimas.

    Desde entonces, la portada («Infraestructura») enseña el nodo, el CT 199 y su programa `prueba`, con el estado
    del último ensayo. Pulsa el CT para ver todo lo suyo y «Ver qué se entregaría» de una vez.

    ![La portada: nodo, CT y programa](img/17-infraestructura.png)

    Y el programa tiene su página (pulsa `prueba`): arriba, dónde está y **«Ensayar entrega»** para volver a entregar
    (por ejemplo, tras rotar un secreto); debajo, sus variables. Lo demás está plegado: «Cómo se entrega» (fichero y
    reinicio) y «Más opciones» (cambiar esos datos, valores que no son secretos, otros formatos, mover y retirar).

    ![La página del programa](img/16-programa.png)

## Llevar lo que ya tienes (0.5)

Para que la bóveda lleve un `.env` que ya existe en un CT o una VM, sin cambiar su valor:

16. En la portada, pulsa la máquina y **«Buscar ficheros con secretos»**. Sale la lista de ficheros con aspecto de
    secretos (`.env`, compose, claves) de `/opt`, `/srv`, `/etc/postfix` y `/etc/ssl/private`: solo nombres, tamaño y
    fecha.
17. En el que es de tu programa, **«Crear un programa con este fichero»**. El formulario sale con la máquina y el
    fichero puestos: ponle nombre, elige qué reiniciar y **no añadas variables**.
18. En la página siguiente («qué se entregaría») salen las variables que ya hay en el fichero. **No entregues
    todavía**: en la página de la máquina, «Más acciones» → **«Adoptar lo que ya hay»**, marca cuáles son secretos y
    cuáles configuración, y adopta. La bóveda guarda los valores que hay, sin cambiarlos.

**Para terminar:** añade una passkey («Mi acceso» → «Añadir passkey»), pon en Tailscale una regla (ACL) para que a
`boveda` solo lleguen tus equipos, y haz una copia de la máquina y prueba a restaurarla. Las versiones nuevas se
instalan desde la página «Versiones» de la web, que sale al **desbloquear**: al desbloquear, un aviso dice si hay una
versión nueva; en «Versiones», «Actualizar» y «Instalar» (escribe la etiqueta para confirmar). La versión que eliges
ahí queda aceptada: no se pide la frase otra vez. Si alguna vez actualizas desde la consola, o alguien cambia la
configuración del repo de datos fuera de la web, la página de desbloqueo lo enseña y se acepta con la misma frase.
