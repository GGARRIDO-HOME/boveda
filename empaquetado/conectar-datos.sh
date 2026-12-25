#!/usr/bin/env bash
# Conecta la bóveda con su repo de datos en GitHub, con una sola orden (0.4.4). Como root, en la máquina de la bóveda:
#
#   bash empaquetado/conectar-datos.sh TU_CUENTA/TU_REPO
#
# Hace, en orden: entra en GitHub con `gh` si hace falta (un código en el navegador), crea la clave SSH del usuario
# `boveda` para ese repo, la registra en el repo como clave de despliegue CON ESCRITURA (solo ese repo), deja a `ssh`
# del usuario `boveda` usándola para github.com (con la clave de servidor de GitHub fijada), clona el repo en la
# carpeta de datos y cierra la sesión de `gh` (siempre: el repo de la bóveda es público y la sesión solo se abre
# aquí). Así la bóveda puede traer cambios y «Subir» después.
#
# Por qué una clave de despliegue y no la sesión de `gh`: una sesión de `gh` abierta da a esta máquina acceso a TODOS
# tus repos; la clave de despliegue, solo a este. Idempotente: lo hecho no se repite.
set -euo pipefail

fallo() { echo "conectar-datos: $*" >&2; exit 1; }

REPO="${1:-}"
[[ "$REPO" =~ ^[A-Za-z0-9][A-Za-z0-9_-]*/[A-Za-z0-9_.-]+$ && "$REPO" != *..* ]] \
  || fallo "uso: bash empaquetado/conectar-datos.sh TU_CUENTA/TU_REPO"
[ "$(id -u)" = 0 ] || fallo "hay que ejecutarlo como root"
RAIZ="${BOVEDA_RAIZ_PRUEBA:-}"   # solo pruebas: prefijo de las rutas (sin él, /)

ENVF="$RAIZ/etc/boveda/boveda.env"
[ -f "$ENVF" ] || fallo "no hay $ENVF: instala antes la bóveda"
DATOS="$(sed -n 's/^BOVEDA_DATOS=//p' "$ENVF" | tail -n 1)"
DATOS="$RAIZ${DATOS:-/srv/boveda/datos}"
SSHD="$RAIZ/var/lib/boveda/.ssh"
CLAVE="$SSHD/datos"
# La clave de servidor de GitHub (ed25519), fijada: SHA256:+DiY3wvvV6TuJJhbpZisF/zLDA0zPMSvHdkr4UvCOqU
# (docs.github.com, «GitHub's SSH key fingerprints»). Así la primera conexión no es un salto de fe.
GITHUB_HOST_KEY="github.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl"

# Como el usuario boveda, con su casa: ssh lee su ~/.ssh y git no intenta leer la configuración de root.
como_boveda() { if [ -n "$RAIZ" ]; then "$@"; else runuser -u boveda -- env HOME=/var/lib/boveda "$@"; fi; }

# Añade lo de la entrada estándar a un fichero de boveda, 0600.
# shellcheck disable=SC2016
guardar_como_boveda() { como_boveda sh -c 'umask 077 && cat >> "$1" && chmod 0600 "$1"' _ "$1"; }

# La sesión de gh se cierra SIEMPRE al acabar (bien, mal o sin nada que hacer): una sesión abierta da a esta máquina
# acceso a todos tus repos. Solo se abre aquí, para registrar la clave del repo de datos.
cerrar() {
  if command -v gh >/dev/null && gh auth status --hostname github.com >/dev/null 2>&1; then
    gh auth logout --hostname github.com >/dev/null 2>&1 || true
    echo "✔ Sesión de GitHub cerrada en esta máquina."
  fi
}
trap cerrar EXIT

if [ -d "$DATOS/.git" ]; then
  echo "✔ El repo de datos ya está en $DATOS: no hay nada que hacer."
  exit 0
fi
if [ -d "$DATOS" ] && [ -n "$(ls -A "$DATOS")" ]; then
  fallo "$DATOS no está vacía y no es un repo: apártala (mv $DATOS $DATOS-aparte) y repite"
fi
command -v gh >/dev/null || fallo "falta gh: instálalo como en la guía (en «Datos», «Ya tengo un repo de datos») y repite"

# 1. GitHub: la sesión de gh solo hace falta para registrar la clave.
if ! gh auth status --hostname github.com >/dev/null 2>&1; then
  echo "→ Entra en GitHub: elige «Login with a web browser», abre la dirección en tu ordenador y pega el código."
  gh auth login --hostname github.com --git-protocol https --web || fallo "no se pudo entrar en GitHub"
fi
gh repo view "$REPO" --json name >/dev/null 2>&1 \
  || fallo "no veo $REPO con esta cuenta de GitHub: ¿está bien escrito y tienes acceso?"

# 2. La clave del usuario boveda para ese repo
# Todo lo de $SSHD se hace como boveda: la carpeta es suya, y un enlace plantado ahí llevaría a root a escribir o a cambiar
# el dueño de otra cosa (auditoría 2026-12).
# shellcheck disable=SC2016
como_boveda sh -c 'umask 077 && mkdir -p "$1"' _ "$SSHD"
if [ ! -f "$CLAVE" ]; then
  como_boveda ssh-keygen -q -t ed25519 -N '' -C "boveda-datos $(hostname -s)" -f "$CLAVE"
fi
PUB="$(cut -d' ' -f1,2 "$CLAVE.pub")"

# 3. Registrarla en el repo, con escritura (si ya está, no se repite)
if gh api "repos/$REPO/keys" --jq '.[].key' 2>/dev/null | grep -qxF "$PUB"; then
  echo "✔ La clave ya estaba registrada en $REPO."
else
  gh repo deploy-key add "$CLAVE.pub" --repo "$REPO" --allow-write --title "boveda $(hostname -s)" >/dev/null \
    || fallo "GitHub no aceptó la clave (¿eres administrador de $REPO?)"
  echo "✔ Clave de la bóveda registrada en $REPO (solo ese repo, con escritura)."
fi

# 4. ssh del usuario boveda: esa clave para github.com, y la clave de servidor de GitHub fijada
CONF="$SSHD/config"
if ! grep -qx '# boveda: repo de datos' "$CONF" 2>/dev/null; then
  {
    echo '# boveda: repo de datos'
    echo 'Host github.com'
    echo "  IdentityFile ${CLAVE#"$RAIZ"}"
    echo '  IdentitiesOnly yes'
    echo "  UserKnownHostsFile ${SSHD#"$RAIZ"}/known_hosts_github"
    echo '  StrictHostKeyChecking yes'
  } | guardar_como_boveda "$CONF"
fi
como_boveda rm -f "$SSHD/known_hosts_github"
echo "$GITHUB_HOST_KEY" | guardar_como_boveda "$SSHD/known_hosts_github"

# 5. Clonar como boveda
install -d -m 0700 "$DATOS"
[ -n "$RAIZ" ] || chown boveda:boveda "$DATOS"
echo "→ Clonando $REPO en $DATOS…"
como_boveda git clone -q "git@github.com:$REPO.git" "$DATOS" || fallo "no se pudo clonar $REPO con la clave de la bóveda"
echo "✔ Repo de datos listo en $DATOS. Vuelve a la página «Datos» del asistente y pulsa «Comprobar acceso»."
