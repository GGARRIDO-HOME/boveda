# Instalar la bóveda

[Tu ordenador](ordenador.md) · **▸ Un servidor Linux** · [Proxmox](proxmox.md) · [Si algo falla](problemas.md)

En un servidor Linux tuyo (una VM, una máquina, un VPS o un CT), como `root`. Probado en Debian 13 con systemd. La
guía usa Tailscale para llegar a la web; si prefieres tu propio proxy HTTPS (Caddy, nginx) o solo acceso local, mira
el recuadro del paso 5. Copia cada orden tal cual; cambia solo lo que está en MAYÚSCULAS.

1. **Entra en el servidor como `root`** (`ssh root@TU_SERVIDOR`, o su consola).

2. **Descarga el repo.** El repo es público: no hace falta cuenta de GitHub.

   ```bash
   apt-get update && apt-get install -y git curl
   cd ~ && git clone https://github.com/GGARRIDO-HOME/boveda.git && cd boveda
   ```

3. **Elige la última versión y comprueba su firma.** Así sabes que el código es exactamente el que publicó su autor
   y que nadie lo ha cambiado por el camino.

   ```bash
   VERSION=$(git tag --list 'v*' --sort=-v:refname | head -1)
   git -c gpg.ssh.allowedSignersFile=empaquetado/allowed_signers verify-tag "$VERSION" \
     && git -c advice.detachedHead=false checkout "$VERSION"
   ```

   Tiene que decir `Good "git" signature for firma-boveda with ED25519 key SHA256:K2tCYGVWsdL5MktxxU4WgmRW3hi8vTldZ5v/QTf1+bM`, la huella del
   [README](../../README.md#la-firma-de-las-versiones). **Si no, no sigas.**

4. **Instala lo que necesita la bóveda**: paquetes del sistema y `sops` (el programa que cifra), con su sha256.

   ```bash
   apt-get install -y --no-install-recommends ca-certificates openssh-client age python3 python3-venv iproute2
   curl -fsSLo /tmp/sops https://github.com/getsops/sops/releases/download/v3.13.3/sops-v3.13.3.linux.amd64
   echo "e5bec3346a873ae91d871550f3e698c1aad962aff462a080e40f25fde17fef6b  /tmp/sops" | sha256sum -c
   install -m 0755 /tmp/sops /usr/local/bin/sops && rm /tmp/sops
   ```

5. **Instala la bóveda, con Tailscale.** Tarda unos minutos. Comprueba otra vez la firma, instala, y después
   Tailscale: la web solo se verá desde tus equipos de Tailscale, nunca desde Internet.

   ```bash
   bash empaquetado/instalar.sh --version "$VERSION" --firmantes "$PWD/empaquetado/allowed_signers" --tailscale
   ```

   Cuando diga **«abre en tu navegador el enlace que sale ahora»**, ábrelo y aprueba el equipo `boveda` en tu cuenta
   de Tailscale (tienes 10 minutos). Al final te pide **el nombre de tu usuario de la web** (minúsculas, sin
   espacios) y acaba así; **déjalo a la vista**:

   ```text
   ✔ Bóveda v0.4.3 instalada (firma comprobada).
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

   > **Sin Tailscale (0.7.0).** Con tu proxy HTTPS en este mismo servidor, cambia `--tailscale` por
   > `--frente proxy --url https://TU_NOMBRE`, y apunta el proxy a `http://127.0.0.1:8470`. Para usarla solo desde
   > aquí o por un túnel SSH, `--frente local`. En los dos casos se entra con usuario y contraseña. Ejemplos de Caddy y
   > nginx en [`ACCESO.md`](../ACCESO.md#qué-hay-delante-de-la-web-070).

6. **Pon tu contraseña y entra en el asistente.** Todo seguido, en el navegador de un equipo de tu Tailscale:

   1. Abre el **enlace** del paso 5. Escribe dos veces una contraseña de 12 caracteres o más y pulsa
      **«Guardar y entrar»**. Es solo para entrar en la web: la frase que descifra tus secretos es otra y se crea
      en el asistente.

      ![Poner contraseña](img/01-usuario-contrasena.png)

      Si el enlace caducó (15 minutos), en la consola: `boveda-ayudante acceso enlace TU_NOMBRE`.

   2. La web te lleva sola a **«Instalar la bóveda»**. Escribe el **código** del paso 5 y pulsa **«Entrar»**.

      ![El código del asistente](img/02-codigo.png)

      Si el código caducó (30 minutos), en la consola: `boveda-ayudante nuevo-codigo`.

7. **Haz las cuatro partes del asistente.** Arriba se ven las cuatro; cada una explica qué hace y por qué, y al
   terminarla pulsa **«Siguiente»**. Si algo falla, lo dice en rojo; arréglalo y vuelve a pulsar: sigue desde ahí.

   1. **Tu identidad.** Inventa una frase de **16 caracteres o más** (la llave de tus secretos: no la olvides),
      escríbela dos veces y pulsa **«Crear la identidad»**.

      ![Tu identidad](img/03-identidad.png)

      Sale tu **clave de rescate**, solo esta vez. Apúntala en papel o en tu gestor de contraseñas, fuera de esta
      máquina: si olvidas la frase, es lo único que abre tus secretos.

      ![La clave de rescate](img/04-identidad-rescate.png)

   2. **Tus datos.** Dónde se guardan tus secretos cifrados. Elige **una** opción:
      - «Empezar de cero»: pulsa **«Crear bóveda nueva»**.
      - «Ya tengo un repo de datos de la bóveda en otro sitio». Pega la dirección **SSH** del repo
        (`git@servidor:cuenta/repo.git`, de GitHub, GitLab, Codeberg, Gitea o un servidor tuyo) o la ruta de una carpeta.
        La página te enseña la clave de la bóveda: regístrala en ese repo como **clave de despliegue con escritura**
        (solo ese repo, nunca tu cuenta). También te enseña la huella del servidor: compárala con la que publica tu
        proveedor. Después, **«Traer el repo»**. Si tu identidad aún no abre ese repo, la página te dice cómo darle
        acceso. No hace falta `gh` ni entrar en ninguna cuenta desde el servidor.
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

**Para terminar:** añade una passkey («Mi acceso» → «Añadir passkey»), pon en Tailscale una regla (ACL) para que a
`boveda` solo lleguen tus equipos, y haz una copia de la máquina y prueba a restaurarla. Las versiones nuevas se
instalan desde la página «Versiones» de la web, que sale al **desbloquear**.