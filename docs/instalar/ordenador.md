# Instalar la bóveda

**▸ Tu ordenador** · [Un servidor Linux](servidor.md) · [Proxmox](proxmox.md) · [Si algo falla](problemas.md)

En tu propio ordenador (Linux, WSL o macOS), solo para ti y sin root. En Windows, todo dentro de WSL. Copia cada
orden tal cual; cambia solo lo que está en MAYÚSCULAS.

1. **Instala lo que necesita**: Python 3.11 o más nuevo, `git`, `pipx` y `sops` (el programa que cifra).

   Debian, Ubuntu o WSL:

   ```bash
   sudo apt install -y git pipx curl
   curl -fsSLo /tmp/sops https://github.com/getsops/sops/releases/download/v3.13.3/sops-v3.13.3.linux.amd64
   echo "e5bec3346a873ae91d871550f3e698c1aad962aff462a080e40f25fde17fef6b  /tmp/sops" | sha256sum -c
   mkdir -p ~/.local/bin && install -m 0755 /tmp/sops ~/.local/bin/sops && rm /tmp/sops
   ```

   macOS:

   ```bash
   brew install git pipx sops
   ```

2. **Descarga el repo.** El repo es público: no hace falta cuenta ni token.

   ```bash
   git clone https://github.com/GGARRIDO-HOME/boveda.git && cd boveda
   ```

3. **Elige la última versión y comprueba su firma.** Así sabes que el código es exactamente el que publicó su autor.

   ```bash
   VERSION=$(git tag --list 'v*' --sort=-v:refname | head -1)
   git -c gpg.ssh.allowedSignersFile=empaquetado/allowed_signers verify-tag "$VERSION" \
     && git -c advice.detachedHead=false checkout "$VERSION"
   ```

   Tiene que decir `Good "git" signature for firma-boveda with ED25519 key SHA256:K2tCYGVWsdL5MktxxU4WgmRW3hi8vTldZ5v/QTf1+bM`, la huella del
   [README](../../README.md#la-firma-de-las-versiones). **Si no, no sigas.**

4. **Instala la bóveda y su servicio.**

   ```bash
   pipx install .
   pipx ensurepath
   ```

   Si `pipx ensurepath` dice que ha cambiado el PATH, cierra la terminal, abre otra y vuelve a la carpeta `boveda`.

   ```bash
   boveda servicio instalar --url http://localhost:8470
   ```

   Si dice que no hay systemd (WSL sin systemd), te explica cómo arrancarla a mano.

5. **Crea tu usuario de la web.**

   ```bash
   boveda acceso enlace TU_NOMBRE
   ```

   Abre el enlace que imprime (dura 15 minutos) y pon una contraseña de 12 caracteres o más.

6. **Arranca la bóveda en la web.** La página «Arranque» te pide una frase de 16 caracteres o más: es la llave de tus
   secretos. Después te enseña **una sola vez** la clave de rescate: apúntala en papel o en tu gestor de contraseñas.
   Sin la frase y sin la clave de rescate, los secretos no se recuperan.

Ya está: la bóveda funciona en `http://localhost:8470`.

**Para actualizar** a una versión nueva, en la carpeta `boveda`: `git fetch --tags`, repite el paso 3 y
`pipx install --force .`. Qué protege la bóveda en tu ordenador y qué no: [`PERSONAL.md`](../PERSONAL.md).
