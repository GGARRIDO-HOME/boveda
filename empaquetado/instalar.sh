#!/usr/bin/env bash
# Instalador de la bóveda. Idempotente: se puede repetir sin romper nada.
#
#   sudo ./empaquetado/instalar.sh --version v0.2.0 --firmantes clave.pub   # producción, la primera vez
#   sudo ./empaquetado/instalar.sh --version v0.4.1 --firmantes clave.pub --tailscale   # y además Tailscale
#   sudo ./empaquetado/instalar.sh --version v0.2.0 --arrancar             # producción, después
#   ./empaquetado/instalar.sh --modo taller --usuario --motor ~/repo-de-datos --permitir-sin-firma
#   ./empaquetado/instalar.sh --comprobar ...                  # dice qué haría, sin tocar nada
#   ./empaquetado/instalar.sh --desinstalar ...                # quita versiones y unidad; NO los datos
#
# Opciones:
#   --modo produccion|taller   producción: usuario de sistema `boveda`, /opt, /etc, /var/lib, unidad de sistema.
#                              taller: sin root, ~/.local/share/boveda y unidad `systemd --user` con la demo.
#   --usuario                  obligatorio con --modo taller (deja claro que no se usa root)
#   --version vX.Y.Z           instala esa etiqueta; en producción exige una firma válida (ver abajo)
#   --firmantes FICHERO        producción, la primera vez: fija el firmante en /etc/boveda/allowed_signers
#   --paquetes DIR             producción, con --version: instala las dependencias SIN red desde DIR (ruedas). Los
#                              hashes salen del requirements.lock de la etiqueta verificada, nunca de DIR.
#   --origen DIR               producción, con --version: la etiqueta se verifica y se instala desde ese repo (un
#                              repo desnudo que prepara el ayudante, boveda-ayudante). El firmante sigue siendo el fijado.
#   --permitir-sin-firma       solo en taller: acepta una etiqueta sin firma válida
#   --motor DIR                taller: checkout de las herramientas de antes del que la demo copia ops/ y services/
#   --tailscale                producción: instala Tailscale (repositorio oficial), lo aprueba (enlace, 10 min), pone
#                              `tailscale serve` hacia la web, comprueba que no hay funnel y escribe BOVEDA_URL
#   --hostname NOMBRE          con --tailscale: el nombre del equipo en Tailscale (boveda)
#   --frente tailscale|proxy|local
#                              producción (0.7.0): qué hay delante de la web. tailscale = --tailscale. proxy = un proxy
#                              HTTPS tuyo (Caddy, nginx…) hacia http://127.0.0.1:8470, con --url https://NOMBRE.
#                              local = solo esta máquina o un túnel ssh (http://localhost:8470). Con proxy y local, la
#                              puerta es usuario y contraseña (BOVEDA_ACCESO=clave) y Tailscale no hace falta
#   --url URL                  con --frente proxy: la dirección https://NOMBRE con la que abrirás la web
#   --usuario-web NOMBRE       producción, primera vez: crea tu usuario de la web y da su enlace (sin esto, lo pregunta
#                              al final si hay terminal)
#   --detalle                  enseña también el detalle técnico (qué no cambia, rutas). Por defecto, en producción
#                              desde la consola solo salen los pasos y el resumen final
#   --arrancar                 además de habilitar la unidad, arrancarla (nunca por defecto en producción)
#   --prefijo DIR              raíz alternativa para pruebas: sin systemctl, sin useradd, sin root
#   --sin-red                  no usa pip con red: venv con los paquetes del sistema y el código copiado
#   --comprobar                solo enseña lo que haría
#   --desinstalar              quita versiones, enlace y unidad (deja configuración y estado)
#
# POR QUÉ ASÍ, en producción (paso 8 del plan de la bóveda completa):
#   - El firmante se FIJA en /etc/boveda/allowed_signers y la etiqueta se verifica contra ESE fichero, con
#     la configuración de git desarmada. Lo que tenga el usuario que ejecuta, o el checkout, no cuenta. Un
#     firmante distinto del fijado no se cambia desde aquí.
#   - Las dependencias salen de requirements.lock con sus hashes: --require-hashes, --no-deps y
#     --only-binary=:all:, con PIP_CONFIG_FILE=/dev/null (ningún índice ni pip.conf ajenos). Un sdist se
#     construiría con un setuptools sin verificar.
#   - El código va en fuente/ (git archive del commit de la etiqueta). Un .pth del venv lo apunta: corre
#     exactamente lo que se verificó.
#   - Al acabar, fuente/, venv/ y VERIFICADO son de root y de solo lectura. La web corre como `boveda` y no
#     puede plantar un .pth ni cambiar un módulo. El motor lo vuelve a comprobar en cada arranque
#     (boveda/motor/paquete.py, _verificar_motor).
set -euo pipefail

MODO=produccion
USUARIO=0
VERSION=""
FIRMANTES=""
PERMITIR_SIN_FIRMA=0
MOTOR=""
ARRANCAR=0
PREFIJO=""
SIN_RED=0
COMPROBAR=0
DESINSTALAR=0
REPO_ENTRADA=""
PAQUETES=""
TAILSCALE=0
FRENTE=""
URL_FRENTE=""
TS_HOST=boveda
DETALLE=0
USUARIO_WEB=""

fallo() { echo "instalar.sh: $*" >&2; exit 1; }

while [ $# -gt 0 ]; do
  case "$1" in
    --modo) MODO="${2:-}"; shift 2 ;;
    --modo=*) MODO="${1#--modo=}"; shift ;;
    --usuario) USUARIO=1; shift ;;
    --version) VERSION="${2:-}"; shift 2 ;;
    --version=*) VERSION="${1#--version=}"; shift ;;
    --firmantes) FIRMANTES="${2:-}"; shift 2 ;;
    --firmantes=*) FIRMANTES="${1#--firmantes=}"; shift ;;
    --origen) REPO_ENTRADA="${2:-}"; shift 2 ;;
    --paquetes) PAQUETES="${2:-}"; shift 2 ;;
    --paquetes=*) PAQUETES="${1#--paquetes=}"; shift ;;
    --origen=*) REPO_ENTRADA="${1#--origen=}"; shift ;;
    --permitir-sin-firma) PERMITIR_SIN_FIRMA=1; shift ;;
    --motor) MOTOR="${2:-}"; shift 2 ;;
    --arrancar) ARRANCAR=1; shift ;;
    --tailscale) TAILSCALE=1; shift ;;
    --frente) FRENTE="${2:-}"; shift 2 ;;
    --url) URL_FRENTE="${2:-}"; shift 2 ;;
    --detalle) DETALLE=1; shift ;;
    --usuario-web) USUARIO_WEB="${2:-}"; shift 2 ;;
    --usuario-web=*) USUARIO_WEB="${1#--usuario-web=}"; shift ;;
    --hostname) TS_HOST="${2:-}"; shift 2 ;;
    --hostname=*) TS_HOST="${1#--hostname=}"; shift ;;
    --prefijo) PREFIJO="${2:-}"; shift 2 ;;
    --sin-red) SIN_RED=1; shift ;;
    --comprobar) COMPROBAR=1; shift ;;
    --desinstalar) DESINSTALAR=1; shift ;;
    -h|--help) sed -n '2,41p' "$0"; exit 0 ;;
    *) fallo "opción desconocida: $1" ;;
  esac
done

case "$MODO" in produccion|taller) ;; *) fallo "--modo tiene que ser produccion o taller" ;; esac
if [ -n "$VERSION" ] && ! [[ "$VERSION" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  fallo "--version tiene que ser vX.Y.Z"
fi
if [ "$MODO" = taller ] && [ "$USUARIO" != 1 ]; then fallo "--modo taller va con --usuario (sin root)"; fi
if [ "$MODO" = produccion ] && [ "$PERMITIR_SIN_FIRMA" = 1 ]; then fallo "--permitir-sin-firma solo vale en taller"; fi
if [ "$TAILSCALE" = 1 ]; then
  [ "$MODO" = produccion ] || fallo "--tailscale solo vale en producción"
  [ -z "$REPO_ENTRADA" ] || fallo "--tailscale no va con --origen: es para la consola, no para el ayudante"
fi
# 0.7.0: --frente. La forma de --url es la de boveda/frente.py (url_valida): https con nombre, sin ruta ni IP.
case "$FRENTE" in
  "") if [ "$TAILSCALE" = 1 ]; then FRENTE=tailscale; fi ;;
  tailscale) TAILSCALE=1 ;;
  proxy|local) [ "$TAILSCALE" = 0 ] || fallo "--tailscale es --frente tailscale: no va con --frente $FRENTE" ;;
  *) fallo "--frente tiene que ser tailscale, proxy o local" ;;
esac
if [ -n "$FRENTE" ] && [ "$MODO" != produccion ]; then fallo "--frente solo vale en producción"; fi
if [ -n "$FRENTE" ] && [ -n "$REPO_ENTRADA" ]; then fallo "--frente no va con --origen: es para la consola"; fi
if [ "$FRENTE" = proxy ]; then
  if ! [[ "$URL_FRENTE" =~ ^https://[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?(:[0-9]{1,5})?$ ]] \
     || [[ "$URL_FRENTE" =~ ^https://[0-9.]+(:[0-9]+)?$ ]]; then
    fallo "--frente proxy pide --url https://NOMBRE (sin ruta ni IP): la dirección con la que abrirás la web"
  fi
elif [ "$FRENTE" = local ]; then
  URL_FRENTE="${URL_FRENTE:-http://localhost:8470}"
  [[ "$URL_FRENTE" =~ ^http://localhost(:[0-9]{1,5})?$ ]] || fallo "--frente local: --url tiene que ser http://localhost:PUERTO"
elif [ -n "$URL_FRENTE" ]; then
  fallo "--url solo va con --frente proxy o local (con Tailscale la pone el propio Tailscale)"
fi
[[ "$TS_HOST" =~ ^[a-z]([a-z0-9-]{0,61}[a-z0-9])?$ ]] || fallo "--hostname: solo minúsculas, cifras y guiones"
# Salida (0.4.2): quien instala a mano en producción ve solo los pasos y un resumen. El detalle técnico (qué no
# cambia, rutas) sale con --detalle, y siempre en taller, con --prefijo (pruebas) o desde el ayudante (--origen).
if [ "$MODO" != produccion ] || [ -n "$PREFIJO" ] || [ -n "$REPO_ENTRADA" ]; then DETALLE=1; fi
USUARIO_WEB=$(printf '%s' "$USUARIO_WEB" | tr '[:upper:]' '[:lower:]')
NOMBRE_RE='^[a-z0-9][a-z0-9._@-]{0,63}$'   # el de boveda/acceso.py (NOMBRE)
if [ -n "$USUARIO_WEB" ] && ! [[ "$USUARIO_WEB" =~ $NOMBRE_RE ]]; then
  fallo "--usuario-web: minúsculas, números y . _ @ - (hasta 64), empezando por letra o número"
fi
detalle() { if [ "$DETALLE" = 1 ]; then echo "$*"; fi; }
etapa() { if [ "$DETALLE" = 0 ] && [ "$COMPROBAR" = 0 ]; then echo "→ $*"; fi; }
if [ -n "$PREFIJO" ]; then
  PREFIJO="$(mkdir -p "$PREFIJO" && cd "$PREFIJO" && pwd)"
  SIN_RED=1
fi
if [ "$MODO" = produccion ] && [ "$SIN_RED" = 1 ] && [ -z "$PREFIJO" ]; then
  fallo "--sin-red en producción solo vale con --prefijo (pruebas): en producción las dependencias van con hashes"
fi

REPO_APP="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
EMPAQUETADO="$REPO_APP/empaquetado"
# --origen: el repo del que se verifica y se instala. Por defecto, el propio checkout. Absoluto, porque
# producción hace `cd /` más abajo.
REPO_ORIGEN="$REPO_APP"
if [ -n "$REPO_ENTRADA" ]; then
  if [ "$MODO" != produccion ] || [ -z "$VERSION" ]; then fallo "--origen va con --modo produccion y --version"; fi
  if [ ! -d "$REPO_ENTRADA" ]; then fallo "no existe el repositorio de --origen $REPO_ENTRADA"; fi
  REPO_ORIGEN="$(cd "$REPO_ENTRADA" && pwd)"
fi
if [ -n "$PAQUETES" ]; then
  if [ "$MODO" != produccion ] || [ -z "$VERSION" ]; then fallo "--paquetes va con --modo produccion y --version"; fi
  if [ ! -d "$PAQUETES" ]; then fallo "no existe el directorio de --paquetes $PAQUETES"; fi
  PAQUETES="$(cd "$PAQUETES" && pwd)"
fi
# Producción corre como root: sin el cwd del operador, ningún fichero relativo del checkout ni de su
# directorio actual puede colarse en la instalación.
if [ "$MODO" = produccion ]; then cd /; fi

if [ "$MODO" = produccion ]; then
  BASE="$PREFIJO/opt/boveda"
  ETC="$PREFIJO/etc/boveda"
  ENVF="$ETC/boveda.env"
  ESTADO="$PREFIJO/var/lib/boveda"
  UNIDADES="$PREFIJO/etc/systemd/system"
  UNIDAD="boveda.service"
  FIRMANTES_FIJADOS="$ETC/allowed_signers"
else
  CASA="${PREFIJO:-$HOME}"
  BASE="$CASA/.local/share/boveda"
  ETC="$CASA/.config/boveda"
  ENVF="$ETC/boveda-taller.env"
  ESTADO="$BASE/demo"
  UNIDADES="$CASA/.config/systemd/user"
  UNIDAD="boveda-taller.service"
  FIRMANTES_FIJADOS="$ETC/allowed_signers"
fi

hacer() {
  if [ "$COMPROBAR" = 1 ]; then
    printf 'haría:'; printf ' %q' "$@"; printf '\n'
  else
    "$@"
  fi
}

systemctl_() {
  if [ -n "$PREFIJO" ]; then
    echo "sin systemctl (--prefijo): systemctl $*"
    return 0
  fi
  if [ "$1" = enable ] && [ "$DETALLE" = 0 ]; then set -- enable --quiet "${@:2}"; fi
  if [ "$MODO" = taller ]; then hacer systemctl --user "$@"; else hacer systemctl "$@"; fi
}

# git con la configuración del usuario y del sistema apagada: solo cuenta lo que se pasa aquí.
git_limpio() { GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 GIT_NO_LAZY_FETCH=1 GIT_ALLOW_PROTOCOL=none git "$@"; }
# El único que habla con un transporte: el clon LOCAL del checkout ya comprobado (ver comprobar_repo_origen).
git_clon() { GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 GIT_NO_LAZY_FETCH=1 GIT_ALLOW_PROTOCOL=file git -c init.defaultBranch=main "$@"; }

# El checkout del operador NO es de confianza: su .git/config lo puede escribir quien escribió el checkout. Git
# ejecuta programas por configuración (verificadores de firma, fsmonitor, filtros, hooks…). Se desarma en cada
# llamada: `-c` gana a la configuración del repo. Y se rechaza un repo que defina filtros o includes, que
# git ejecuta sin que haga falta un comando nuestro. Hace falta incluso para leer (status ejecuta el fsmonitor).
GIT_DESARMADO=(-c core.fsmonitor=false -c core.hooksPath=/dev/null -c core.pager=cat -c core.sshCommand=ssh
  -c core.askPass= -c credential.helper= -c uploadpack.packObjectsHook=/bin/false -c diff.external=
  -c gpg.program=/bin/false -c gpg.openpgp.program=/bin/false -c gpg.x509.program=/bin/false)
git_repo() { git_limpio "${GIT_DESARMADO[@]}" -C "$REPO_ORIGEN" "$@"; }

# Lanzadores: #!<python> -IB. Un solo argumento para el kernel («-I -B» no arranca: Python sale con «Unknown
# option»). -I: sin PYTHONPATH ni site de usuario. Los cinco: web, identidad, demo, CLI del importador y la
# consola del ayudante (boveda-ayudante nuevo-codigo, reabrir).
LANZADORES="boveda-web:boveda.servidor:main boveda-crear-identidad:boveda.crear_identidad:main boveda-demo:boveda.demo:main boveda:boveda.cli:entrada boveda-ayudante:boveda.ayudante:consola"
lanzador() {  # python, carpeta, nombre, modulo, funcion
  printf '#!%s -IB\nimport sys\nfrom %s import %s\nsys.exit(%s())\n' "$1" "$4" "$5" "$5" > "$2/$3"
  chmod 0755 "$2/$3"
}
crear_lanzadores() {  # python, carpeta
  local par nombre modulo funcion
  for par in $LANZADORES; do
    IFS=: read -r nombre modulo funcion <<< "$par"
    lanzador "$1" "$2" "$nombre" "$modulo" "$funcion"
  done
}

# ── Comprobaciones ────────────────────────────────────────────────────────────
for b in sops age git python3; do
  command -v "$b" >/dev/null 2>&1 || fallo "falta '$b' en el PATH (la bóveda lo necesita)"
done
if [ "$MODO" = produccion ] && [ -n "$VERSION" ]; then
  command -v ssh-keygen >/dev/null 2>&1 || fallo "falta 'ssh-keygen' (git verify-tag de firmas SSH lo necesita)"
fi
# 0.6.0: la copia remota de los datos va por SSH (boveda/remoto.py). Sin esto, la bóveda funciona, pero «Repositorio»
# solo admite carpetas de esta máquina: se avisa, no se para.
for b in ssh ssh-keygen ssh-keyscan; do
  command -v "$b" >/dev/null 2>&1 || echo "aviso: falta '$b' (paquete openssh-client): la copia remota por SSH no funcionará" >&2
done
if [ "$MODO" = produccion ] && [ -z "$PREFIJO" ] && [ "$(id -u)" != 0 ] && [ "$COMPROBAR" = 0 ]; then
  fallo "producción se instala como root (o usa --prefijo para pruebas)"
fi
if [ "$MODO" = taller ] && [ "$(id -u)" = 0 ] && [ -z "$PREFIJO" ]; then
  fallo "el modo taller no se instala como root"
fi

# ── Desinstalar ───────────────────────────────────────────────────────────────
if [ "$DESINSTALAR" = 1 ]; then
  if [ -f "$UNIDADES/$UNIDAD" ]; then
    systemctl_ disable --now "$UNIDAD" || true
    hacer rm -f "$UNIDADES/$UNIDAD"
    systemctl_ daemon-reload
  fi
  if [ "$MODO" = produccion ]; then
    hacer rm -f "$PREFIJO/usr/local/bin/boveda-ayudante" "$PREFIJO/etc/tmpfiles.d/boveda.conf"
    for AYU in boveda-ayudante.socket boveda-ayudante.service; do
      if [ -f "$UNIDADES/$AYU" ]; then
        systemctl_ disable --now "$AYU" || true
        hacer rm -f "$UNIDADES/$AYU"
        systemctl_ daemon-reload
      fi
    done
  fi
  if [ -e "$BASE/versiones" ] && [ "$COMPROBAR" = 0 ]; then chmod -R u+w "$BASE/versiones" 2>/dev/null || true; fi
  hacer rm -rf "$BASE/versiones" "$BASE/actual"
  echo "Desinstalada. Se conservan la configuración ($ETC) y el estado ($ESTADO)."
  exit 0
fi

# ── El firmante fijado (producción) ───────────────────────────────────────────
if [ -n "$VERSION" ]; then
  if [ -n "$FIRMANTES" ]; then
    [ -f "$FIRMANTES" ] || fallo "no existe el fichero de firmantes $FIRMANTES"
    if [ -e "$FIRMANTES_FIJADOS" ]; then
      cmp -s "$FIRMANTES" "$FIRMANTES_FIJADOS" \
        || fallo "ya hay un firmante fijado en $FIRMANTES_FIJADOS y no es el de --firmantes: no se cambia desde el instalador"
    else
      hacer mkdir -p "$ETC"
      hacer install -m 0644 "$FIRMANTES" "$FIRMANTES_FIJADOS"
    fi
  fi
  if [ "$COMPROBAR" = 0 ] && [ "$MODO" = produccion ]; then
    [ -s "$FIRMANTES_FIJADOS" ] || fallo "no hay firmante fijado en $FIRMANTES_FIJADOS: pásalo la primera vez con --firmantes"
    grep -qvE '^[[:space:]]*(#|$)' "$FIRMANTES_FIJADOS" || fallo "$FIRMANTES_FIJADOS no tiene ninguna clave"
    if [ -z "$PREFIJO" ] && [ "$(stat -c %u "$FIRMANTES_FIJADOS")" != 0 ]; then
      fallo "$FIRMANTES_FIJADOS no es de root"
    fi
  fi
fi

# ── El checkout del operador, antes de ninguna orden git sobre él ───────────────
# Lee .git/config (y el común de los worktrees) como TEXTO. Un filtro, un include, un remoto promisor o
# una extensión partialclone hacen que git ejecute o descargue cosas en cualquier orden: se rechaza el
# checkout sin llamar a git. Lo primero que se mira es esto; después vienen las órdenes.
comprobar_repo_origen() {
  local dir="$REPO_ORIGEN/.git" cfg common
  # Un repo desnudo (el que prepara el ayudante con --origen) no tiene .git: su configuración está en la raíz.
  if [ -n "$REPO_ENTRADA" ] && [ ! -e "$dir" ]; then dir="$REPO_ORIGEN"; fi
  if [ -f "$dir" ]; then
    dir="$(sed -n 's/^gitdir: //p' "$dir" | head -1)"
    case "$dir" in /*) ;; *) dir="$REPO_ORIGEN/$dir" ;; esac
  fi
  if [ ! -d "$dir" ]; then
    # Con --origen no hay «no hay nada que mirar»: si no es un repo, no se sigue.
    if [ -n "$REPO_ENTRADA" ]; then fallo "--origen no es un repositorio git"; fi
    return 0
  fi
  # config.worktree lo lee git y puede traer cualquier clave: no se instala desde un worktree así.
  [ -e "$dir/config.worktree" ] && fallo "el checkout tiene config.worktree: no se instala desde él"
  local cfgs=("$dir/config")
  if [ -f "$dir/commondir" ]; then
    common="$(sed -n '1p' "$dir/commondir")"
    case "$common" in /*) ;; *) common="$dir/$common" ;; esac
    cfgs+=("$common/config")
  fi
  for cfg in "${cfgs[@]}"; do
    [ -f "$cfg" ] || continue
    # Primero, como texto y sin mirar el formato: una cabecera en la misma línea que otra, o una clave sin «=».
    if grep -qiE '\[[[:space:]]*(filter|include|includeif)([[:space:]."]|\])' "$cfg" \
       || grep -qiwE 'promisor|partialclone|partialclonefilter|worktreeconfig' "$cfg"; then
      fallo "la configuración del checkout ($cfg) define filter./include./promisor/partialclone: no se instala desde él"
    fi
  done
  # Después, lo que git ENTIENDE de esos ficheros. `config --list` no ejecuta nada (el entorno ya está desarmado).
  local claves
  claves="$(git_repo config --local --name-only --list 2>/dev/null; git_repo config --worktree --name-only --list 2>/dev/null || true)"
  if printf '%s\n' "$claves" | grep -qiE '^(filter|include|includeif)\.|\.promisor$|\.partialclonefilter$|^extensions\.(partialclone|worktreeconfig)$'; then
    fallo "el checkout define una clave de filtro, include, promisor o partialclone: no se instala desde él"
  fi
}
comprobar_repo_origen

# ── Origen: una etiqueta comprobada o el árbol actual ─────────────────────────
TMP=""
limpiar() {
  if [ -n "$TMP" ]; then chmod -R u+w "$TMP" 2>/dev/null || true; rm -rf "$TMP"; fi
  return 0
}
trap limpiar EXIT
COMMIT=""
if [ -n "$VERSION" ]; then
  git_repo rev-parse -q --verify "refs/tags/$VERSION" >/dev/null || fallo "no existe la etiqueta $VERSION"
  # Primero el OBJETO de la etiqueta, y solo después el commit. La ref puede apuntar a cualquier objeto
  # firmado (p. ej. la etiqueta v0.1.0 movida a refs/tags/v0.3.0): por eso se exige que el campo `tag` del
  # objeto sea el nombre pedido, y la firma se comprueba sobre ese mismo objeto.
  OBJ="$(git_repo rev-parse "refs/tags/$VERSION")"
  [ "$(git_repo cat-file -t "$OBJ")" = tag ] \
    || fallo "refs/tags/$VERSION no es una etiqueta anotada: no se instala"
  git_repo cat-file tag "$OBJ" | sed '/^$/q' | grep -qx "tag $VERSION" \
    || fallo "refs/tags/$VERSION apunta a una etiqueta con otro nombre: no se instala"
  # La firma se comprueba contra el firmante FIJADO, con git desarmado, en los dos modos. Git elige el verificador
  # por el formato de la firma: con un bloque PGP falso, el gpg.program desarmado arriba no entra. Y «Good "git"
  # signature» es la salida del verificador SSH: sin ella no se acepta aunque el rc sea 0.
  if [ "$COMPROBAR" = 0 ]; then
    etapa "Comprobando la firma de $VERSION"
    if SALIDA_FIRMA="$(git_repo -c gpg.format=ssh -c gpg.ssh.program=ssh-keygen \
                         -c "gpg.ssh.allowedSignersFile=$FIRMANTES_FIJADOS" verify-tag -v "$OBJ" 2>&1)" \
       && printf '%s\n' "$SALIDA_FIRMA" | grep -q '^Good "git" signature'; then
      :
    elif [ "$MODO" = taller ] && [ "$PERMITIR_SIN_FIRMA" = 1 ]; then
      echo "AVISO: $VERSION sin firma válida; se acepta por --permitir-sin-firma (taller)."
      SALIDA_FIRMA="sin firma (taller, --permitir-sin-firma)"
    else
      fallo "la etiqueta $VERSION no está firmada por ningún firmante de $FIRMANTES_FIJADOS (git verify-tag, Good \"git\" signature)"
    fi
  else
    echo "haría: verificar la firma de $VERSION contra $FIRMANTES_FIJADOS"
  fi
  COMMIT="$(git_repo rev-parse "$OBJ^{commit}")"
  if [ "$MODO" = produccion ] && [ -z "$REPO_ENTRADA" ]; then
    # El checkout del que se instala tiene que ser exactamente la versión, y limpio. Con --origen no hay árbol de
    # trabajo: se instala el objeto verificado, por commit.
    [ "$(git_repo rev-parse HEAD)" = "$COMMIT" ] \
      || fallo "el checkout no está en $VERSION ($COMMIT): haz git checkout $VERSION antes"
    [ -z "$(git_repo status --porcelain --ignore-submodules=all)" ] || fallo "el checkout tiene cambios sin commit: no se instala"
  fi
  V="$VERSION"
else
  if [ "$MODO" = produccion ]; then fallo "en producción indica --version vX.Y.Z (etiqueta firmada)"; fi
  V="dev-$(git_repo rev-parse --short HEAD 2>/dev/null || echo local)"
fi

# La unidad y el env de producción salen del COMMIT verificado, no del árbol de trabajo.
leer_empaquetado() {
  if [ "$MODO" = produccion ]; then git_repo show "$COMMIT:empaquetado/$1"
  else cat "$EMPAQUETADO/$1"; fi
}

# La versión mínima que DECLARA esta versión (empaquetado/version-minima, dentro del árbol firmado). Se lee y se
# valida ANTES de cambiar nada: una versión que no la declara no se instala desde producción.
MINIMA_DECLARADA=""
if [ "$MODO" = produccion ] && [ -n "$VERSION" ]; then
  MINIMA_DECLARADA="$(leer_empaquetado version-minima 2>/dev/null)" \
    || fallo "$VERSION no declara su versión mínima (empaquetado/version-minima)"
  [[ "$MINIMA_DECLARADA" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] \
    || fallo "la versión mínima que declara $VERSION no es vX.Y.Z"
fi

# ── Usuario de sistema y carpetas ─────────────────────────────────────────────
if [ "$MODO" = produccion ]; then
  if [ -n "$PREFIJO" ]; then
    echo "sin useradd (--prefijo): usuario de sistema boveda"
  elif ! id boveda >/dev/null 2>&1; then
    hacer useradd --system --home-dir /var/lib/boveda --no-create-home --shell /usr/sbin/nologin boveda
  fi
fi
hacer mkdir -p "$BASE/versiones" "$ETC" "$UNIDADES"
hacer mkdir -p -m 0700 "$ESTADO"
hacer chmod 0700 "$ESTADO"
if [ "$MODO" = produccion ] && [ -z "$PREFIJO" ]; then hacer chown boveda:boveda "$ESTADO"; fi

# ── La versión ────────────────────────────────────────────────────────────────
VENV="$BASE/versiones/$V"
if [ "$MODO" = taller ] && [ -n "$VERSION" ]; then
  TMP="$(mktemp -d)"
  git_repo archive "$COMMIT" | tar -x -C "$TMP"
  ORIGEN="$TMP"
else
  ORIGEN="$REPO_APP"
fi
if [ -f "$VENV/.instalada" ]; then
  detalle "La versión $V ya está instalada en $VENV."
elif [ "$MODO" = produccion ]; then
  if [ "$COMPROBAR" = 1 ]; then
    echo "haría: extraer $VERSION ($COMMIT) en $VENV/fuente, crear $VENV/venv con $VENV/fuente/requirements.lock (hashes)"
    echo "haría: .pth hacia $VENV/fuente, VERIFICADO y solo lectura de root para fuente/ y venv/"
  else
    etapa "Instalando $V (sus dependencias, con hashes comprobados; uno o dos minutos)"
    # Se construye en la carpeta final (un venv no se puede mover después) y se marca como incompleto hasta el final.
    [ -e "$VENV" ] && { chmod -R u+w "$VENV" 2>/dev/null || true; rm -rf "$VENV"; }
    # La versión la lee el usuario de la web: se construye con umask 022 aunque quien instala tenga otra. El ayudante
    # corre con UMask=0077, y desde «Versiones» la 0.5.3 quedó en 0500/0400 y la web no arrancaba (203/EXEC).
    UMASK_ANTES="$(umask)"
    umask 022
    mkdir -p "$VENV/fuente"
    touch "$VENV/.instalando"
    # Un clon local CON .git (la web comprueba el commit con git), sin plantillas ni hooks, en el commit verificado.
    git_clon clone --quiet --no-hardlinks --template= --no-checkout "$REPO_ORIGEN" "$VENV/fuente"
    git_limpio -C "$VENV/fuente" -c advice.detachedHead=false checkout --quiet --detach "$COMMIT"
    [ -z "$(git_limpio -C "$VENV/fuente" status --porcelain)" ] || fallo "el árbol extraído de $VERSION no está limpio"
    if [ "$SIN_RED" = 1 ] && [ -z "$PAQUETES" ]; then
      python3 -I -B -m venv --system-site-packages "$VENV/venv"
    else
      # Con --paquetes, sin índice: solo las ruedas de DIR, y solo las que casen con los hashes del lock de la
      # etiqueta verificada ($VENV/fuente, el checkout del commit firmado). Una rueda cambiada no entra.
      PIP_ORIGEN=(--only-binary=:all:)
      if [ -n "$PAQUETES" ]; then PIP_ORIGEN+=(--no-index --find-links "$PAQUETES"); fi
      PIP_CONFIG_FILE=/dev/null python3 -I -B -m venv "$VENV/venv"
      # La última línea que llega al ayudante es la de aquí: se incluye el primer ERROR de pip (p. ej. «do not match
      # the hashes»), para que se vea la causa y no solo «pip no pudo».
      if ! PIP_SALIDA="$(PIP_CONFIG_FILE=/dev/null "$VENV/venv/bin/python" -I -B -m pip install --quiet \
            --require-hashes --no-deps "${PIP_ORIGEN[@]}" -r "$VENV/fuente/requirements.lock" 2>&1)"; then
        PIP_MOTIVO="$(printf '%s\n' "$PIP_SALIDA" | grep -m1 '^ERROR' || true)"
        fallo "pip no pudo instalar requirements.lock con sus hashes$([ -n "$PAQUETES" ] && echo " desde $PAQUETES")${PIP_MOTIVO:+: ${PIP_MOTIVO#ERROR: }}"
      fi
    fi
    SITIO="$("$VENV/venv/bin/python" -I -B -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')"
    printf '%s\n' "$VENV/fuente" > "$SITIO/boveda-fuente.pth"
    # -I en el shebang: sin el user-site ni PYTHON* del entorno (un .pth en el home de la cuenta no entra).
    crear_lanzadores "$VENV/venv/bin/python" "$VENV/venv/bin"
    "$VENV/venv/bin/python" -I -B -c 'import flask, yaml, pyrage, waitress, bcrypt, boveda.app' \
      || fallo "las dependencias de $V no importan (flask, pyyaml, pyrage, waitress, bcrypt)"
    {
      echo "etiqueta=$VERSION"
      echo "commit=$COMMIT"
      echo "firmante=$FIRMANTES_FIJADOS"
      echo "verificacion:"
      printf '%s\n' "$SALIDA_FIRMA" | sed 's/^/  /'
    } > "$VENV/VERIFICADO"
    touch "$VENV/.instalada"
    rm -f "$VENV/.instalando"
    # Solo lectura para la web, de root cuando lo es el instalador. Un fichero plantado por el usuario de
    # la web tendría que cambiar los permisos de un directorio que ya no es suyo.
    if [ -z "$PREFIJO" ]; then chown -R root:root "$VENV"; fi
    chmod -R a+rX "$VENV"
    chmod -R a-w "$VENV/fuente" "$VENV/venv" "$VENV/VERIFICADO"
    chmod a-w "$VENV"
    umask "$UMASK_ANTES"
  fi
else
  if [ "$SIN_RED" = 1 ]; then
    hacer python3 -I -B -m venv --system-site-packages "$VENV"
    if [ "$COMPROBAR" = 0 ]; then
      SITIO="$("$VENV/bin/python" -I -B -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')"
      rm -rf "$SITIO/boveda"
      cp -r "$ORIGEN/boveda" "$SITIO/boveda"
      find "$SITIO/boveda" -name __pycache__ -prune -exec rm -rf {} +
      crear_lanzadores "$VENV/bin/python" "$VENV/bin"
      "$VENV/bin/python" -I -B -c 'import flask, yaml, pyrage, waitress, bcrypt, boveda.app' \
        || fallo "faltan dependencias en el sistema para --sin-red (flask, pyyaml, pyrage, waitress, bcrypt)"
    else
      echo "haría: copiar $ORIGEN/boveda al venv y crear los lanzadores (-IB)"
    fi
  else
    hacer python3 -I -B -m venv "$VENV"
    hacer env PIP_CONFIG_FILE=/dev/null "$VENV/bin/python" -I -B -m pip install --quiet "$ORIGEN"
    if [ "$COMPROBAR" = 0 ]; then crear_lanzadores "$VENV/bin/python" "$VENV/bin"; fi
  fi
  hacer touch "$VENV/.instalada"
fi
# ── Orden de lo que cambia (0.3.0, revisión de seguridad, ronda 2) ────────────────────────────────────────────
# Todo lo que puede FALLAR va antes de cambiar `actual` y antes de reescribir las unidades: configuración, migración
# (que puede parar el guion), tmpfiles, unidades, consola y systemctl enable. Después va el cambio de `actual`,
# el reinicio de la web y, al final, el suelo de versión. Un fallo a medio camino deja la versión anterior activa.
# Las órdenes de una sola línea van con `|| fallo`: dentro de una cadena `&&` el `set -e` no corta.

# ── Configuración: solo si no existe, y solo con rutas ────────────────────────
if [ -e "$ENVF" ]; then
  detalle "Se conserva $ENVF (no se pisa la configuración)."
elif [ "$MODO" = produccion ]; then
  if [ "$COMPROBAR" = 1 ]; then echo "haría: escribir $ENVF desde boveda.env.ejemplo"; else
    leer_empaquetado boveda.env.ejemplo > "$ENVF.tmp" || fallo "no pude leer boveda.env.ejemplo del commit verificado"
    chmod 0640 "$ENVF.tmp" || fallo "no pude poner el modo de $ENVF"
    mv -f "$ENVF.tmp" "$ENVF" || fallo "no pude escribir $ENVF"
  fi
else
  if [ "$COMPROBAR" = 1 ]; then echo "haría: escribir $ENVF (motor: ${MOTOR:-sin indicar})"; else
    umask 077
    {
      echo "# Bóveda de TALLER: repo de juguete de boveda-demo. Solo rutas, ningún valor."
      echo "BOVEDA_MOTOR_REAL=${MOTOR}"
      echo "BOVEDA_ESCUCHA=127.0.0.1"
    } > "$ENVF" || fallo "no pude escribir $ENVF"
    [ -n "$MOTOR" ] || echo "AVISO: sin --motor; pon BOVEDA_MOTOR_REAL en $ENVF antes de arrancar la demo."
  fi
fi

# ── Delante de la web (0.7.0, --frente proxy|local): BOVEDA_FRENTE, BOVEDA_URL y la puerta de usuario y contraseña ──
# Se escribe aunque boveda.env ya exista: lo ha pedido quien instala. Cada variable se quita y se pone una vez.
poner_env() {
  sed -i "/^$1=/d" "$ENVF" || fallo "no pude escribir $1 en $ENVF"
  printf '%s=%s\n' "$1" "$2" >> "$ENVF" || fallo "no pude escribir $1 en $ENVF"
}
if [ "$FRENTE" = proxy ] || [ "$FRENTE" = local ]; then
  if [ "$COMPROBAR" = 1 ]; then
    echo "haría: BOVEDA_FRENTE=$FRENTE, BOVEDA_URL=$URL_FRENTE y BOVEDA_ACCESO=clave en $ENVF"
  else
    poner_env BOVEDA_FRENTE "$FRENTE"
    poner_env BOVEDA_URL "$URL_FRENTE"
    poner_env BOVEDA_ACCESO clave
    detalle "Delante de la web: $FRENTE ($URL_FRENTE), con usuario y contraseña."
  fi
fi

# ── El repo de datos (0.4): la carpeta de BOVEDA_DATOS y el permiso de escribirla ─────────────────────────────
# La web corre con ProtectSystem=strict: sin esto, «Datos» del asistente acaba en «Read-only file system» (ensayo del
# 24-11). La carpeta se crea vacía y de `boveda` solo si no existe (un clon que ya esté ahí no se toca), y entra en
# ReadWritePaths de la unidad. Solo bajo /srv o /var/lib: nunca /opt (ahí está el código verificado) ni /etc.
DATOS=""
if [ "$MODO" = produccion ] && [ -f "$ENVF" ]; then
  DATOS="$(sed -n 's/^BOVEDA_DATOS=//p' "$ENVF" | tail -n 1)"
  if [ -n "$DATOS" ]; then
    { [[ $DATOS =~ ^/(srv|var/lib)/[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*$ ]] && [[ $DATOS != *..* ]]; } \
      || fallo "BOVEDA_DATOS ($DATOS) tiene que ser una carpeta bajo /srv o /var/lib, sin espacios ni '..'"
    if [ ! -e "$PREFIJO$DATOS" ]; then
      hacer mkdir -p "$PREFIJO$DATOS"
      hacer chmod 0700 "$PREFIJO$DATOS"
      if [ -z "$PREFIJO" ]; then hacer chown boveda:boveda "$PREFIJO$DATOS"; fi
    fi
  fi
fi

# ── Migración desde 0.2.x: identidad y BOVEDA_LOGINS ya existentes → marca «instalada» ─────────────────────
# Sin la marca, la web arrancaría en modo instalación al actualizar. La marca la pone el ayudante con sus mismas
# comprobaciones (identidad, BOVEDA_LOGINS, tailscale serve sin funnel). Si NO hay identidad o BOVEDA_LOGINS, no es
# una migración: se queda el asistente (/instalar), que es lo seguro. Si SÍ las hay y la marca no se puede poner, el
# guion PARA con error: arrancar la web sin marca abriría la pantalla de código con una bóveda ya configurada.
IDENTIDAD_PREVIA=""
[ -f "$ENVF" ] && IDENTIDAD_PREVIA="$(sed -n 's/^BOVEDA_IDENTIDAD=//p' "$ENVF" | tail -1)"
if [ "$MODO" = produccion ] && [ "$COMPROBAR" = 0 ] && [ ! -e "$ETC/instalada" ] && [ -n "$IDENTIDAD_PREVIA" ] \
   && [ -f "$IDENTIDAD_PREVIA" ] && grep -qE '^BOVEDA_LOGINS=[^[:space:]]' "$ENVF"; then
  if [ -n "$PREFIJO" ]; then
    # Pruebas sin root: el mismo verbo con sus rutas de prueba (--prueba, variables BOVEDA_AYUDANTE_*).
    MARCAR=(env BOVEDA_AYUDANTE_ETC="$ETC" BOVEDA_AYUDANTE_OPT="$BASE" BOVEDA_AYUDANTE_LIB="$ESTADO"
            BOVEDA_AYUDANTE_LOG="$PREFIJO/var/log/boveda-ayudante.jsonl" BOVEDA_AYUDANTE_MARCA="$ETC/instalada"
            "$VENV/venv/bin/python" -I -B -m boveda.ayudante --prueba marcar)
  else
    MARCAR=("$VENV/venv/bin/python" -I -B -m boveda.ayudante marcar)
  fi
  if "${MARCAR[@]}"; then
    echo "Migración: la bóveda queda marcada como instalada (identidad y BOVEDA_LOGINS existentes)."
  else
    fallo "hay identidad y BOVEDA_LOGINS, pero no pude marcar la bóveda como instalada (motivo arriba). No cambio nada más" \
      "y no reinicio la web: sigue como estaba. Para seguir: deja tailscale como debe (tailscale serve --bg --https=443" \
      "http://127.0.0.1:8470, y sin funnel: tailscale funnel off). Luego vuelve a ejecutar esta misma orden: --version $V;" \
      "la migración se reintenta sola. Cuando termine, reinicia la web: systemctl restart boveda.service."
  fi
fi

# ── Directorio del socket del ayudante (producción): root:boveda 0750 ─────────────────────────────────────────
# La web (boveda) entra y llama al socket, pero no puede crear, borrar ni sustituir nada en /run/boveda. Lo crea
# systemd-tmpfiles (también en cada arranque), no la web: por eso `boveda.service` no tiene RuntimeDirectory.
# Si el fichero no ha cambiado, se salta el bloque entero (N8).
if [ "$MODO" = produccion ]; then
  TMPF="$PREFIJO/etc/tmpfiles.d/boveda.conf"
  NUEVO_TMPF="$(leer_empaquetado boveda.tmpfiles.conf)" || fallo "no pude leer boveda.tmpfiles.conf del commit verificado"
  if [ -f "$TMPF" ] && [ "$(cat "$TMPF")" = "$NUEVO_TMPF" ]; then
    detalle "El fichero de tmpfiles no cambia ($TMPF): no se vuelve a crear /run/boveda."
  elif [ "$COMPROBAR" = 1 ]; then
    echo "haría: escribir $TMPF y crear /run/boveda (root:boveda 0750)"
  else
    mkdir -p "$(dirname "$TMPF")"
    printf '%s\n' "$NUEVO_TMPF" > "$TMPF.tmp" || fallo "no pude escribir $TMPF.tmp"
    chmod 0644 "$TMPF.tmp" || fallo "no pude poner el modo de $TMPF.tmp"
    mv -f "$TMPF.tmp" "$TMPF" || fallo "no pude escribir $TMPF"
    if [ -z "$PREFIJO" ]; then
      systemd-tmpfiles --create "$TMPF" || fallo "systemd-tmpfiles no pudo crear /run/boveda con $TMPF"
    fi
  fi
fi

# ── Unidad systemd de la web ──────────────────────────────────────────────────
RW_DATOS=""
if [ -n "$DATOS" ]; then RW_DATOS="-$DATOS"; fi
NUEVA="$(leer_empaquetado "$UNIDAD" | sed -e "s|@BASE@|$BASE|g" -e "s|@ENV@|$ENVF|g" -e "s|@ESTADO@|$ESTADO|g" \
  -e "s|@DATOS@|$RW_DATOS|g")" \
  || fallo "no pude leer $UNIDAD del commit verificado"
if [ -f "$UNIDADES/$UNIDAD" ] && [ "$(cat "$UNIDADES/$UNIDAD")" = "$NUEVA" ]; then
  detalle "La unidad $UNIDAD no cambia."
else
  if [ "$COMPROBAR" = 1 ]; then echo "haría: escribir $UNIDADES/$UNIDAD"; else
    printf '%s\n' "$NUEVA" > "$UNIDADES/$UNIDAD" || fallo "no pude escribir $UNIDADES/$UNIDAD"
  fi
  systemctl_ daemon-reload
fi
systemctl_ enable "$UNIDAD"

# ── Ayudante con root (producción): solo los verbos de boveda/ayudante_protocolo.py ──────────────────────────
# El socket es de root y lo llama la web (uid boveda) por SO_PEERCRED. El registro de auditoría se crea aquí,
# 0600, porque el ayudante solo puede escribir en sus ReadWritePaths (y no crea ficheros fuera de ellos).
if [ "$MODO" = produccion ]; then
  LOG_AYUDANTE="$PREFIJO/var/log/boveda-ayudante.jsonl"
  if [ "$COMPROBAR" = 1 ]; then
    echo "haría: crear $LOG_AYUDANTE (0600) y las unidades del ayudante"
  else
    mkdir -p "$(dirname "$LOG_AYUDANTE")"
    if [ ! -e "$LOG_AYUDANTE" ]; then (umask 077 && : > "$LOG_AYUDANTE") || fallo "no pude crear $LOG_AYUDANTE"; fi
    chmod 0600 "$LOG_AYUDANTE" || fallo "no pude poner 0600 en $LOG_AYUDANTE"
  fi
  for AYU in boveda-ayudante.socket boveda-ayudante.service; do
    NUEVA_AYU="$(leer_empaquetado "$AYU")" || fallo "no pude leer $AYU del commit verificado"
    if [ -f "$UNIDADES/$AYU" ] && [ "$(cat "$UNIDADES/$AYU")" = "$NUEVA_AYU" ]; then
      detalle "La unidad $AYU no cambia."
    else
      if [ "$COMPROBAR" = 1 ]; then echo "haría: escribir $UNIDADES/$AYU"; else
        printf '%s\n' "$NUEVA_AYU" > "$UNIDADES/$AYU" || fallo "no pude escribir $UNIDADES/$AYU"
      fi
      systemctl_ daemon-reload
    fi
  done
  systemctl_ enable --now boveda-ayudante.socket
fi

# ── La consola (boveda-ayudante nuevo-codigo, reabrir, marcar, volver) en el PATH del CT. Apunta a `actual/…`, que
# no cambia al cambiar de versión: se crea una vez. Va ANTES de cambiar `actual` y sin tocarlo si ya apunta bien:
# el ayudante corre con ProtectSystem=strict y /usr/local/bin no es escribible para él. Así, si no puede escribir,
# falla con `actual` intacto, y no hay una versión cambiada con un instalador que dice «fallo».
if [ "$MODO" = produccion ]; then
  RUTA_CONSOLA="$PREFIJO/usr/local/bin/boveda-ayudante"
  DESTINO_CONSOLA="$BASE/actual/venv/bin/boveda-ayudante"
  if [ "$(readlink "$RUTA_CONSOLA" 2>/dev/null || true)" = "$DESTINO_CONSOLA" ]; then
    detalle "La consola ya apunta a $DESTINO_CONSOLA."
  elif [ "$COMPROBAR" = 1 ]; then
    echo "haría: enlazar $RUTA_CONSOLA -> $DESTINO_CONSOLA"
  else
    mkdir -p "$(dirname "$RUTA_CONSOLA")"
    ln -sfn "$DESTINO_CONSOLA" "$RUTA_CONSOLA" || fallo "no pude enlazar $RUTA_CONSOLA"
  fi
fi

# ── Cambio de versión: lo último que cambia algo. El enlace nuevo sustituye al viejo de una vez. ────────────
hacer ln -sfn "$VENV" "$BASE/.actual-nuevo"
hacer mv -Tf "$BASE/.actual-nuevo" "$BASE/actual"

# ── Arranque de la web: con su unidad ya escrita y la versión ya cambiada ─────────────────────────────────
# En producción sin marca de «instalada», la web arranca sola en modo instalación (el asistente de A2). Con la
# marca, se queda como antes: solo arranca con --arrancar.
if [ "$ARRANCAR" = 1 ] || { [ "$MODO" = produccion ] && [ ! -e "$ETC/instalada" ]; }; then
  systemctl_ restart "$UNIDAD" || fallo "la versión $V ya está activa en $BASE/actual, pero systemctl no reinició $UNIDAD: mira journalctl -u $UNIDAD"
else
  echo "Unidad habilitada pero NO arrancada (usa --arrancar)."
fi

# ── Clave SSH de los nodos (producción, desde la consola): la genera el usuario boveda si falta ────────────────────
# Con ella la bóveda entra en los nodos por su orden forzada (docs/ORDEN-FORZADA.md). Antes era una orden a mano en la
# ruta B (docs/INSTALAR.md) o la generaba arranque-proxmox.sh; si ya existe, no se toca.
if [ "$MODO" = produccion ] && [ -z "$REPO_ENTRADA" ]; then
  CLAVE_NODOS="$ESTADO/.ssh/id_ed25519_nodos"
  if [ -f "$CLAVE_NODOS" ]; then
    :
  elif [ "$COMPROBAR" = 1 ]; then
    echo "haría: generar la clave SSH de nodos $CLAVE_NODOS (usuario boveda)"
  elif [ -n "$PREFIJO" ]; then
    (umask 077 && mkdir -p "$ESTADO/.ssh") || fallo "no pude crear $ESTADO/.ssh"
    ssh-keygen -q -t ed25519 -N '' -C boveda-nodos -f "$CLAVE_NODOS" || fallo "no pude generar la clave de nodos"
    echo "Clave SSH de nodos creada: $CLAVE_NODOS.pub"
  else
    # Como boveda, no como root: $ESTADO es suyo, y si la web dejara ahí un enlace, `install -d -o boveda` le daría la
    # carpeta de root a la que apunte (auditoría 2026-12).
    # shellcheck disable=SC2016
    runuser -u boveda -- sh -c 'umask 077 && mkdir -p "$1"' _ "$ESTADO/.ssh" || fallo "no pude crear $ESTADO/.ssh"
    runuser -u boveda -- ssh-keygen -q -t ed25519 -N '' -C boveda-nodos -f "$CLAVE_NODOS" \
      || fallo "no pude generar la clave de nodos"
    detalle "Clave SSH de nodos creada: $CLAVE_NODOS.pub"
  fi
fi

# ── Tailscale (--tailscale): la web solo dentro de la red de Tailscale, nunca funnel ────────────────────────────
# Lo mismo que hace arranque-proxmox.sh desde el nodo, pero dentro de esta máquina (ruta B de docs/INSTALAR.md). El
# criterio de serve y funnel es el del ayudante (boveda/ayudante.py `_serve_activo`, boveda/funnel.py), leído del
# código verificado de esta versión. Falla cerrado: un estado que no se entiende no se da por bueno.
PY_TS_SERVE='import subprocess, sys
from boveda import funnel as F
from boveda.ayudante import _serve_activo
def leer(*a):
    r = subprocess.run(["tailscale", *a, "--json"], capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        sys.exit(3)
    return r.stdout
try:
    serve = F.leer_estado(leer("serve", "status"))
    t = leer("funnel", "status").strip()
    fun = {} if t in ("", "null") else F.leer_estado(t)
except (ValueError, RecursionError):
    sys.exit(3)
if F.hay_funnel(serve) or F.hay_funnel(fun):
    sys.exit(2)
sys.exit(0 if _serve_activo(serve) else 1)'
PY_TS_CAMPO='import json, subprocess, sys
r = subprocess.run(["tailscale", "status", "--json"], capture_output=True, text=True, timeout=30)
try:
    d = json.loads(r.stdout) if r.returncode == 0 else {}
except ValueError:
    d = {}
d = d if isinstance(d, dict) else {}
if sys.argv[1] == "tun":                 # 0.5.7: «no» = tailscaled en espacio de usuario (sin interfaz tailscale0)
    print({True: "si", False: "no"}.get(d.get("TUN"), ""))
    sys.exit(0)
v = d.get("BackendState") if sys.argv[1] == "estado" else (d.get("Self") or {}).get("DNSName")
print(str(v or "").rstrip("."))'
ts_py() { "$VENV/venv/bin/python" -I -B -c "$@"; }
ts_instalar() {
  if command -v tailscale >/dev/null 2>&1; then return 0; fi
  [ -z "$PREFIJO" ] || fallo "falta tailscale en el PATH (--prefijo: no se instala)"
  local id codename
  # shellcheck source=/dev/null
  id=$(. /etc/os-release && printf '%s' "${ID:-}")
  # shellcheck source=/dev/null
  codename=$(. /etc/os-release && printf '%s' "${VERSION_CODENAME:-}")
  case "$id" in
    debian|ubuntu) ;;
    *) fallo "no sé instalar Tailscale en «$id»: instálalo a mano (https://tailscale.com/download) y repite esta orden" ;;
  esac
  [[ "$codename" =~ ^[a-z]+$ ]] || fallo "no sé la versión de $id (VERSION_CODENAME): instala Tailscale a mano y repite"
  etapa "Instalando Tailscale (repositorio oficial, $id $codename)"
  curl -fsSL -o /usr/share/keyrings/tailscale-archive-keyring.gpg \
    "https://pkgs.tailscale.com/stable/$id/$codename.noarmor.gpg" || fallo "no pude descargar la clave de Tailscale"
  printf 'deb [signed-by=/usr/share/keyrings/tailscale-archive-keyring.gpg] https://pkgs.tailscale.com/stable/%s %s main\n' \
    "$id" "$codename" > /etc/apt/sources.list.d/tailscale.list
  DEBIAN_FRONTEND=noninteractive apt-get update -qq || fallo "apt-get update falló"
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq tailscale || fallo "no pude instalar tailscale"
  # Sin /dev/net/tun (un CT no privilegiado sin dev0), tailscaled en espacio de usuario, como arranque-proxmox.sh. La
  # web va igual, pero el canal de agentes no puede abrir: lo avisa ts_canal.
  if [ ! -c /dev/net/tun ]; then
    sed -i '/^FLAGS=/d' /etc/default/tailscaled 2>/dev/null || true
    echo 'FLAGS="--tun=userspace-networking"' >> /etc/default/tailscaled
  fi
  systemctl enable tailscaled >/dev/null 2>&1 || true
  systemctl restart tailscaled || fallo "tailscaled no arranca: mira journalctl -u tailscaled"
}
ts_aprobar() {
  local i estado=""
  for i in 1 2 3 4 5 6 7 8 9 10; do   # tailscaled recién arrancado tarda un poco en responder
    estado=$(ts_py "$PY_TS_CAMPO" estado)
    [ -z "$estado" ] || break
    sleep "$i"
  done
  if [ "$estado" = Running ]; then detalle "Tailscale ya estaba aprobado."; return 0; fi
  echo
  echo "→ Tailscale: abre en tu navegador el enlace que sale ahora y aprueba el equipo «$TS_HOST» (tienes 10 minutos)."
  # Solo el enlace: fuera «Success.» y los avisos de rutas de otros equipos, que no tienen que ver con la bóveda.
  # --accept-dns=false (0.5.7): con TUN, Tailscale se quedaría el /etc/resolv.conf del equipo, y la bóveda no usa MagicDNS.
  if ! tailscale up --hostname="$TS_HOST" --accept-dns=false --timeout=10m 2>&1 \
      | { grep --line-buffered -v -e '^Success\.$' -e 'advertising routes' -e '^[[:space:]]*$' || true; }; then
    fallo "Tailscale no quedó aprobado. Repite esta misma orden: sale un enlace nuevo"
  fi
  [ "$(ts_py "$PY_TS_CAMPO" estado)" = Running ] || fallo "Tailscale no está en marcha tras aprobarlo"
  detalle "Tailscale aprobado."
}
ts_canal() {  # 0.5.7: en espacio de usuario no hay interfaz con la IP de la tailnet y el canal de agentes no abre
  [ "$(ts_py "$PY_TS_CAMPO" tun)" = no ] || return 0
  echo "Aviso: Tailscale va en modo userspace (sin /dev/net/tun). La web funciona, pero el canal de agentes"
  echo "  (BOVEDA_AGENTES_ESCUCHA) no podrá abrir: ninguna interfaz tiene la IP de la tailnet. Cómo pasarlo a TUN:"
  echo "  docs/API-AGENTES.md («Tailscale con TUN»)."
  if grep -q '^BOVEDA_AGENTES_ESCUCHA=.' "$ENVF" 2>/dev/null; then
    echo "  Tienes BOVEDA_AGENTES_ESCUCHA en $ENVF: ese canal NO abrirá hasta pasar Tailscale a TUN."
  fi
}
ts_serve() {
  local rc=0
  ts_py "$PY_TS_SERVE" || rc=$?
  if [ "$rc" = 1 ]; then
    tailscale serve --bg --https=443 http://127.0.0.1:8470 >/dev/null || fallo "tailscale serve falló"
    rc=0; ts_py "$PY_TS_SERVE" || rc=$?
  fi
  case "$rc" in
    0) detalle "tailscale serve: https → http://127.0.0.1:8470, sin funnel." ;;
    2) fallo "Tailscale tiene funnel activo (la web quedaría en Internet): quítalo con «tailscale funnel reset» y repite" ;;
    *) fallo "tailscale serve no queda como debe (código $rc): mira «tailscale serve status»" ;;
  esac
}
ts_url() {
  local dns
  dns=$(ts_py "$PY_TS_CAMPO" dns)
  [[ "$dns" =~ ^[A-Za-z0-9.-]+$ ]] || fallo "no sé el nombre de este equipo en Tailscale"
  TS_DNS=$dns
  if sed -n 's/^BOVEDA_URL=//p' "$ENVF" | grep -q .; then return 0; fi
  sed -i '/^BOVEDA_URL=/d' "$ENVF"
  printf 'BOVEDA_URL=https://%s\n' "$dns" >> "$ENVF"
  detalle "BOVEDA_URL=https://$dns (para los enlaces de acceso y las passkeys)."
  systemctl_ try-restart "$UNIDAD"
}
TS_DNS=""
if [ "$TAILSCALE" = 1 ]; then
  if [ "$COMPROBAR" = 1 ]; then
    echo "haría: instalar Tailscale si falta, aprobar el equipo «$TS_HOST», tailscale serve sin funnel y BOVEDA_URL"
  else
    ts_instalar
    ts_aprobar
    ts_canal
    ts_serve
    ts_url
  fi
fi

# ── Primera instalación: el código para entrar al asistente (fase A2) ─────────────────────────────────────────
# Sale una vez, por consola. Solo se guarda su sha256 (boveda-ayudante nuevo-codigo). Con la marca no se pide.
if [ "$MODO" = produccion ]; then
  if [ "$COMPROBAR" = 1 ]; then
    echo "haría: boveda-ayudante nuevo-codigo, si no hay marca de instalada"
  elif [ -e "$ETC/instalada" ]; then
    echo "La bóveda ya está marcada como instalada ($ETC/instalada): no se pide código."
  elif [ -n "$PREFIJO" ]; then
    echo "sin código (--prefijo): en producción se imprimiría con boveda-ayudante nuevo-codigo"
  elif [ "$DETALLE" = 1 ]; then
    "$VENV/venv/bin/python" -I -B -m boveda.ayudante nuevo-codigo
  else
    # Sin --detalle, el código va en el resumen final, junto a lo que hay que hacer con él.
    CODIGO="$("$VENV/venv/bin/python" -I -B -m boveda.ayudante nuevo-codigo | tail -n 1)" \
      || fallo "no pude pedir el código del asistente: repite con boveda-ayudante nuevo-codigo"
  fi
fi

# Versión mínima (suelo) que la web puede pedir: pasa a max(suelo actual, mínima declarada por la versión instalada).
# Nunca baja desde aquí. «Volver» desde la web llega a cualquier versión instalada y verificada igual o superior.
if [ "$MODO" = produccion ] && [ -n "$VERSION" ] && [ "$COMPROBAR" = 0 ]; then
  SUELO="$ETC/version-minima"
  suelo_actual="$(cat "$SUELO" 2>/dev/null || true)"
  nuevo="$MINIMA_DECLARADA"
  if [[ "$suelo_actual" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    nuevo="$(printf '%s\n%s\n' "$suelo_actual" "$MINIMA_DECLARADA" | sort -V | tail -1)"
  fi
  mkdir -p "$ETC" || fallo "no pude crear $ETC para la versión mínima"
  printf '%s\n' "$nuevo" > "$SUELO.tmp" || fallo "no pude escribir la versión mínima en $SUELO"
  chmod 0644 "$SUELO.tmp" || fallo "no pude poner el modo de la versión mínima"
  mv -f "$SUELO.tmp" "$SUELO" || fallo "no pude escribir la versión mínima en $SUELO"
fi

# Desde la consola (sin --origen, que solo pone el ayudante), el ayudante que sigue en memoria es el de la versión
# anterior: se relanza para que use el código de `actual`. El ayudante no se reinicia a sí mismo desde aquí: al
# cambiar de versión sale tras responder (ayudante.py, `_salir_tras_responder`) y el socket lo relanza.
if [ "$MODO" = produccion ] && [ -n "$VERSION" ] && [ -z "$REPO_ENTRADA" ] && [ -z "$PREFIJO" ] && [ "$COMPROBAR" = 0 ]; then
  systemctl_ try-restart boveda-ayudante.service
fi

if [ "$DETALLE" = 1 ] || [ "$COMPROBAR" = 1 ]; then
  echo "Bóveda $V instalada en modo $MODO: $BASE/actual"
else
  # El resumen de quien instala a mano: lo hecho y, si es la primera vez, su usuario de la web (0.4.3: el instalador
  # lo crea y da su enlace; al poner la contraseña, la web lleva sola al asistente, que pide el código).
  echo
  echo "✔ Bóveda $V instalada (firma comprobada)."
  if [ -n "$TS_DNS" ]; then echo "✔ Tailscale: https://$TS_DNS, solo dentro de tu red (sin funnel)."; fi
  if [ "$FRENTE" = proxy ]; then
    echo "✔ Detrás de tu proxy: $URL_FRENTE. El proxy tiene que mandar ese nombre, con HTTPS, a http://127.0.0.1:8470"
    echo "  (ejemplos de Caddy y nginx en docs/ACCESO.md)."
  elif [ "$FRENTE" = local ]; then
    echo "✔ Solo local: $URL_FRENTE (desde otro equipo: ssh -L 8470:127.0.0.1:8470 esta-maquina)."
  fi
  if [ ! -e "$ETC/instalada" ]; then
    WEB="${URL_FRENTE:-https://${TS_DNS:-<este equipo>.<tu red>.ts.net}}"
    CONSOLA="$PREFIJO/usr/local/bin/boveda-ayudante"
    ENLACE=""
    # Sin ningún usuario con contraseña (ninguno, o solo pendientes de una vez anterior), se crea o se renueva el enlace.
    if ! "$CONSOLA" acceso lista 2>/dev/null | grep -q 'con contraseña'; then
      echo
      echo "Tu usuario de la web"
      intentos=0
      while [ -z "$ENLACE" ] && [ "$intentos" -lt 3 ]; do
        intentos=$((intentos + 1))
        if [ -z "$USUARIO_WEB" ]; then
          [ -t 0 ] || break
          read -r -p "  Nombre (minúsculas, sin espacios; por ejemplo ana): " USUARIO_WEB || break
          USUARIO_WEB=$(printf '%s' "$USUARIO_WEB" | tr '[:upper:]' '[:lower:]')
        fi
        if [[ "$USUARIO_WEB" =~ $NOMBRE_RE ]]; then
          ENLACE=$("$CONSOLA" acceso enlace "$USUARIO_WEB" 2>/dev/null \
                   | grep -o 'https\?://[^ ]*/acceso/enlace?t=[A-Za-z0-9_-]*' | head -n 1 || true)
        else
          echo "  Ese nombre no vale: minúsculas, números y . _ @ -, empezando por letra o número."
        fi
        [ -n "$ENLACE" ] || USUARIO_WEB=""
      done
      echo
      if [ -n "$ENLACE" ]; then
        echo "Abre este enlace en tu navegador (un solo uso, 15 minutos) y pon una contraseña de 12 caracteres"
        echo "o más. No es la frase de tus secretos: esa la crearás después, en el asistente."
        echo "  $ENLACE"
      else
        echo "Crea tu usuario de la web (te da un enlace para poner la contraseña):"
        echo "  boveda-ayudante acceso enlace TU_NOMBRE"
      fi
      echo
      echo "Al guardar la contraseña, la web te lleva al asistente. Te pedirá este código (un solo uso, caduca en"
      echo "30 minutos; si caduca: boveda-ayudante nuevo-codigo):"
      echo "  ${CODIGO:-pídelo con: boveda-ayudante nuevo-codigo}"
    else
      echo
      echo "Sigue en el asistente, $WEB/instalar/, con este código (un solo uso, caduca en 30 minutos):"
      echo "  ${CODIGO:-pídelo con: boveda-ayudante nuevo-codigo}"
    fi
  fi
fi
