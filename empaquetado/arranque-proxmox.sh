#!/usr/bin/env bash
# Arranque de la bóveda en un nodo Proxmox. Se ejecuta como root en el nodo (shell web o consola).
#
#   bash arranque-proxmox.sh --firmante allowed_signers                       CT nuevo, etiqueta v0.9.10
#   bash arranque-proxmox.sh --firmante allowed_signers --ct-existente 140   retoma un CT ya creado
#   bash arranque-proxmox.sh --firmante allowed_signers --fuente /root/boveda --solo-nodo --ct-existente 140
#                                                       solo el nodo, con la bóveda ya instalada dentro del CT (ruta B)
#
# Opciones (valor por defecto entre paréntesis):
#   --ctid N (140)                  --ip dhcp|A.B.C.D/NN (dhcp)     --gw A.B.C.D (solo con --ip fija)
#   --puente vmbrN (vmbr0)          --almacen NOMBRE (local)        --memoria MiB (2048)
#   --disco GiB (16)                --hostname NOMBRE (boveda)
#   --etiqueta vX.Y.Z (v0.9.10)      --fuente URL-GIT (el repo de la bóveda)  o  --bundle FICHERO
#   --firmante FICHERO              obligatorio: el allowed_signers que publica la release
#   --ct-existente N                no crea el CT: retoma uno ya creado
#   --solo-nodo                     con --ct-existente: no toca el CT; solo prepara este nodo (copias y orden forzada)
#   --raices A,B (/opt,/srv,/etc/postfix,/etc/ssl/private)
#   --cts-nodo N,M (todos: los CT y VM del nodo menos la bóveda)   --excluir N,M (además de la bóveda)
#   --nodo NOMBRE (hostname -s)     nombre con el que la bóveda configura este nodo (configurar NODO)
#   --raices-nodo A,B (vacío)       raíces de ruta DEL NODO para la orden forzada (vacío: ninguna)
#   --firmante-nodos FICHERO        clave pública de firma de la bóveda (opcional; se puede añadir después)
#   --si                            no pregunta la huella del firmante
#
# Crea el CT (no privilegiado), instala la etiqueta VERIFICADA contra el firmante, deja Tailscale aprobado
# y la web detrás de `tailscale serve` (nunca funnel). En el nodo: verifica la etiqueta EN EL NODO (el CT no
# aporta código al nodo), excluye de las copias la pimienta y la clave de nodos, e instala la orden forzada.
# Al final imprime la URL y un código de un solo uso.
# Idempotente: cada paso comprueba lo que ya está hecho y solo hace lo que falta.
set -euo pipefail

ayuda() { awk 'NR > 1 && !/^#/ { exit } NR > 1 { sub(/^# ?/, ""); print }' "$0"; }
fallo() { echo "arranque-proxmox: $*" >&2; exit 1; }

# ── Valores por defecto y constantes de la release ───────────────────────────
CTID=140
CTID_DADO=0
IP=dhcp
GW=""
PUENTE=vmbr0
ALMACEN=local
MEMORIA=2048
DISCO=16
HOST_CT=boveda
ETIQUETA=v0.9.10
FUENTE=https://github.com/GGARRIDO-HOME/boveda.git
FUENTE_DADA=0
BUNDLE=""
FIRMANTE=""
CT_EXISTENTE=""
# Raíces de los CT: NUNCA /etc entero (un root ahí es root en el CT para cualquier cron, sudo o unidad). 0.5 (D2): /opt,
# /srv y dos subdirectorios concretos de /etc donde viven secretos (postfix y las claves TLS).
RAICES=/opt,/srv,/etc/postfix,/etc/ssl/private
RAICES_DADAS=0
# 0.5 (D1): por defecto la bóveda llega a todos los CT y VM del nodo menos ella misma y los de --excluir.
CTS_NODO=todos
CTS_DADOS=0
EXCLUIR=""
NODO=""
RAICES_NODO=""
FIRMANTE_NODOS=""
RAIZ_NODO=${BOVEDA_RAIZ_NODO:-/}   # solo para pruebas: prefijo de las rutas del nodo (sin él, /)
SI=0
SOLO_NODO=0
SOPS_VERSION=3.13.3
SOPS_SHA256=e5bec3346a873ae91d871550f3e698c1aad962aff462a080e40f25fde17fef6b
PIMIENTA=/var/lib/boveda/pimienta-huellas
PROXY=http://127.0.0.1:8470
PASO=inicio
TRABAJO=""

# ── Opciones: cada valor se comprueba con una expresión cerrada (`check`) ─────
while [ $# -gt 0 ]; do
  opt=$1 val=""
  case "$opt" in
    --si|--solo-nodo|-h|--ayuda) ;;
    --*) [ $# -ge 2 ] || fallo "falta el valor de $opt"; val=$2; shift ;;
    *) fallo "argumento no válido: $opt" ;;
  esac
  shift
  case "$opt" in
    --si) SI=1 ;;
    --solo-nodo) SOLO_NODO=1 ;;
    -h|--ayuda) ayuda; exit 0 ;;
    --ctid) CTID=$val; CTID_DADO=1 ;;
    --ip) IP=$val ;;
    --gw) GW=$val ;;
    --puente) PUENTE=$val ;;
    --almacen) ALMACEN=$val ;;
    --memoria) MEMORIA=$val ;;
    --disco) DISCO=$val ;;
    --hostname) HOST_CT=$val ;;
    --etiqueta) ETIQUETA=$val ;;
    --fuente) FUENTE=$val; FUENTE_DADA=1 ;;
    --bundle) BUNDLE=$val ;;
    --firmante) FIRMANTE=$val ;;
    --ct-existente) CT_EXISTENTE=$val ;;
    --raices) RAICES=$val; RAICES_DADAS=1 ;;
    --cts-nodo) CTS_NODO=$val; CTS_DADOS=1 ;;
    --excluir) EXCLUIR=$val ;;
    --nodo) NODO=$val ;;
    --raices-nodo) RAICES_NODO=$val ;;
    --firmante-nodos) FIRMANTE_NODOS=$val ;;
    *) fallo "opción desconocida: $opt" ;;
  esac
done

OCT='(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])'
IPV4="$OCT(\.$OCT){3}"
RUTA_ABS='/[A-Za-z0-9._+-]+(/[A-Za-z0-9._+-]+)*'
check() { [[ $2 =~ ^($3)$ ]] || fallo "$1: valor no válido"; }
ruta_ok() { [[ $2 =~ ^(/|\./)?[A-Za-z0-9._+/-]+$ && $2 != *..* ]] || fallo "$1: ruta no válida"; }

check --ctid "$CTID" '[1-9][0-9]{2,8}'
check --ip "$IP" "dhcp|$IPV4/(3[0-2]|[12]?[0-9])"
if [ "$IP" = dhcp ]; then
  [ -z "$GW" ] || fallo "--gw solo vale con --ip fija"
else
  [ -n "$GW" ] || fallo "--ip fija exige --gw"
  check --gw "$GW" "$IPV4"
fi
check --puente "$PUENTE" 'vmbr[0-9]{1,3}'
check --almacen "$ALMACEN" '[A-Za-z][A-Za-z0-9_.-]{0,31}'
check --memoria "$MEMORIA" '[0-9]{3,6}'
check --disco "$DISCO" '[1-9][0-9]{0,2}'
check --hostname "$HOST_CT" '[a-z]([a-z0-9-]{0,61}[a-z0-9])?'
check --etiqueta "$ETIQUETA" 'v[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}'
check --raices "$RAICES" "$RUTA_ABS(,$RUTA_ABS)*"
[[ $RAICES != *..* ]] || fallo "--raices: no se admiten .."
[ "$CTS_NODO" = todos ] || check --cts-nodo "$CTS_NODO" '[1-9][0-9]{2,8}(,[1-9][0-9]{2,8})*'
if [ -n "$EXCLUIR" ]; then check --excluir "$EXCLUIR" '[1-9][0-9]{2,8}(,[1-9][0-9]{2,8})*'; fi
[ -n "$NODO" ] || NODO=$(hostname -s)
check --nodo "$NODO" '[a-z][a-z0-9-]{0,62}'
if [ -n "$RAICES_NODO" ]; then
  check --raices-nodo "$RAICES_NODO" "$RUTA_ABS(,$RUTA_ABS)*"
  [[ $RAICES_NODO != *..* ]] || fallo "--raices-nodo: no se admiten .."
fi
[ "$RAIZ_NODO" = / ] || [ -d "$RAIZ_NODO" ] || fallo "BOVEDA_RAIZ_NODO no es un directorio"
[ "$SOLO_NODO" = 0 ] || [ -n "$CT_EXISTENTE" ] || fallo "--solo-nodo va con --ct-existente N: el CT de la bóveda, ya instalada dentro"
if [ -n "$CT_EXISTENTE" ]; then
  check --ct-existente "$CT_EXISTENTE" '[1-9][0-9]{2,8}'
  [ "$CTID_DADO" = 0 ] || [ "$CTID" = "$CT_EXISTENTE" ] || fallo "--ctid y --ct-existente son distintos"
  CTID=$CT_EXISTENTE
fi
if [ -n "$BUNDLE" ]; then
  [ "$FUENTE_DADA" = 0 ] || fallo "--bundle y --fuente no van juntos"
  ruta_ok --bundle "$BUNDLE"
  BUNDLE=$(readlink -f -- "$BUNDLE")
  [ -f "$BUNDLE" ] || fallo "--bundle: no existe $BUNDLE"
else
  check --fuente "$FUENTE" '(https://|ssh://|git@|/)[A-Za-z0-9._~/:@+-]{1,300}'
fi
[ -n "$FIRMANTE" ] || fallo "falta --firmante: el allowed_signers que publica la release"
ruta_ok --firmante "$FIRMANTE"
FIRMANTE=$(readlink -f -- "$FIRMANTE")
[ -s "$FIRMANTE" ] || fallo "--firmante: no existe o está vacío: $FIRMANTE"
if [ -n "$FIRMANTE_NODOS" ]; then
  ruta_ok --firmante-nodos "$FIRMANTE_NODOS"
  FIRMANTE_NODOS=$(readlink -f -- "$FIRMANTE_NODOS")
  [ -s "$FIRMANTE_NODOS" ] || fallo "--firmante-nodos: no existe o está vacío: $FIRMANTE_NODOS"
fi
[ "$(id -u)" = 0 ] || fallo "hay que ejecutarlo como root en el nodo"
for orden in pct pvesh pveam python3 ssh-keygen lxc-info nsenter; do
  command -v "$orden" >/dev/null || fallo "falta $orden: esto tiene que ser un nodo Proxmox"
done
command -v git >/dev/null || fallo "falta git en el nodo (apt-get install git): no se ha tocado nada"

TRABAJO=$(mktemp -d)
al_salir() {
  local rc=$?
  rm -rf "$TRABAJO"
  if [ "$rc" != 0 ] && [ "$PASO" != inicio ]; then
    echo "arranque-proxmox: se detuvo en el paso «$PASO». Repite el mismo comando: lo ya hecho no se repite." >&2
    echo "  Si el CT $CTID ya existe, añade --ct-existente $CTID." >&2
  fi
}
trap al_salir EXIT
paso() { PASO=$1; echo; echo "== $1"; }

# ── Funciones que corren DENTRO del CT ───────────────────────────────────────
# en_ct envía estas funciones con `declare -f` y las ejecuta con bash dentro del CT (set -euo pipefail).
# BOVEDA_RAIZ_CT: prefijo de las rutas del CT. Vacío dentro del CT (en_ct lo deja sin definir); las pruebas lo fijan a
# un directorio temporal para ejecutar estas funciones de verdad, fuera de pct.
ct_preparar() { install -d -m 0700 "${BOVEDA_RAIZ_CT:-}/root/boveda-arranque"; }
ct_existe() { test -e "$1"; }
ct_paquetes() {
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq
  apt-get install -y -qq --no-install-recommends ca-certificates curl git openssh-client age python3 python3-venv iproute2
}
ct_postfix() {  # $1 = hostname. Solo entrega local; el correo de root se tira a /dev/null
  export DEBIAN_FRONTEND=noninteractive
  printf '%s\n' 'postfix postfix/main_mailer_type select Local only' "postfix postfix/mailname string $1.localdomain" \
    | debconf-set-selections
  apt-get install -y -qq postfix
  postconf -e 'inet_interfaces = loopback-only'
  sed -i '/^root:/d' /etc/aliases
  echo 'root: /dev/null' >> /etc/aliases
  newaliases
  systemctl restart postfix
}
ct_sops() {  # $1 = versión, $2 = sha256 fijado. El temporal es propio (mktemp): no depende de ninguna carpeta del CT
  local t
  t=$(mktemp)
  if ! curl -fsSL -o "$t" "https://github.com/getsops/sops/releases/download/v$1/sops-v$1.linux.amd64"; then
    rm -f "$t"; echo "sops: no se pudo descargar" >&2; return 1
  fi
  if ! echo "$2  $t" | sha256sum -c --status; then
    rm -f "$t"; echo "sops: el sha256 no coincide" >&2; return 1
  fi
  install -m 0755 "$t" "${BOVEDA_RAIZ_CT:-}/usr/local/bin/sops"
  rm -f "$t"
}
ct_tailscale() {  # repositorio apt firmado de Tailscale; el modo (TUN o espacio de usuario) lo pone ct_ts_modo
  export DEBIAN_FRONTEND=noninteractive
  curl -fsSL -o /usr/share/keyrings/tailscale-archive-keyring.gpg \
    https://pkgs.tailscale.com/stable/debian/trixie.noarmor.gpg
  printf '%s\n' 'deb [signed-by=/usr/share/keyrings/tailscale-archive-keyring.gpg] https://pkgs.tailscale.com/stable/debian trixie main' \
    > /etc/apt/sources.list.d/tailscale.list
  apt-get update -qq
  apt-get install -y -qq tailscale
  ct_ts_modo
  systemctl enable --now tailscaled
}
# 0.5.7: con /dev/net/tun (el CT se crea con dev0 desde Proxmox VE 8.1), Tailscale con TUN: hay interfaz tailscale0 con la
# IP de la tailnet y el canal de agentes puede escuchar en ella. Sin él, en espacio de usuario: la web va igual (tailscale
# serve), pero ninguna interfaz tiene esa IP y BOVEDA_AGENTES_ESCUCHA no puede abrir (docs/API-AGENTES.md).
ct_ts_modo() {
  local f="${BOVEDA_RAIZ_CT:-}/etc/default/tailscaled" flags='FLAGS="--tun=userspace-networking"'
  if [ -c "${BOVEDA_RAIZ_CT:-}/dev/net/tun" ]; then flags='FLAGS=""'; fi
  if [ "$(grep '^FLAGS=' "$f" 2>/dev/null || true)" != "$flags" ]; then
    sed -i '/^FLAGS=/d' "$f" 2>/dev/null || true
    echo "$flags" >> "$f"
    systemctl restart tailscaled
  fi
}
# $1 = URL o bundle. `init.defaultBranch` fijado: un bundle sin HEAD hace que git clone avise con «hint:» (ensayo 18-11).
ct_clonar() { git -c init.defaultBranch=main clone --quiet --no-checkout --template= "$1" "${BOVEDA_RAIZ_CT:-}/opt/boveda-src"; }
# Solo las etiquetas, con refspec explícito: el `fetch` sin refspec pide HEAD, y un bundle creado solo con la etiqueta no
# tiene HEAD («fatal: couldn't find remote ref HEAD», ensayo 18-11). La verificación de la etiqueta viene después.
ct_actualizar() { git -C "${BOVEDA_RAIZ_CT:-}/opt/boveda-src" fetch --quiet "$1" '+refs/tags/*:refs/tags/*'; }
ct_verificar() {  # $1 = etiqueta, $2 = firmantes en el CT. Git desarmado, como instalar.sh. Exige «tag <etiqueta>»
  local salida
  salida=$(GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 git -C "${BOVEDA_RAIZ_CT:-}/opt/boveda-src" \
    -c core.fsmonitor=false -c core.hooksPath=/dev/null -c gpg.program=/bin/false \
    -c gpg.openpgp.program=/bin/false -c gpg.x509.program=/bin/false \
    -c gpg.format=ssh -c gpg.ssh.program=ssh-keygen -c "gpg.ssh.allowedSignersFile=$2" \
    verify-tag -v "refs/tags/$1" 2>&1) || return 1
  grep -qx "tag $1" <<<"$salida" || return 1
  grep -q '^Good "git" signature' <<<"$salida" || return 1
}
ct_instalada() { grep -qx "etiqueta=$1" /opt/boveda/actual/VERIFICADO 2>/dev/null; }
ct_instalar() {  # $1 = etiqueta, $2 = firmantes: el instalador del código ya verificado
  git -C /opt/boveda-src checkout --quiet --detach "refs/tags/$1"
  bash /opt/boveda-src/empaquetado/instalar.sh --version "$1" --firmantes "$2"
}
ct_limpiar() { rm -f /root/boveda-arranque/boveda.bundle; }
ct_claves() {  # la clave SSH de los nodos la genera boveda, como su usuario. La de firma NO se genera
  # aquí: la crea el asistente (cifrada, en tmpfs), y su pública llega al nodo con --firmante-nodos
  # Todo lo de /var/lib/boveda se hace como boveda: es suyo, y un enlace plantado ahí llevaría a root a cambiar el dueño
  # de otra carpeta (auditoría 2026-12).
  # shellcheck disable=SC2016
  runuser -u boveda -- sh -c 'umask 077 && mkdir -p "$1"' _ /var/lib/boveda/.ssh
  [ -f /var/lib/boveda/.ssh/id_ed25519_nodos ] || runuser -u boveda -- \
    ssh-keygen -q -t ed25519 -N '' -C boveda-nodos -f /var/lib/boveda/.ssh/id_ed25519_nodos
}
ct_pub() { cat "$1"; }
ct_oferta() {  # 0.4.9: el nodo se ofrece a la bóveda. $1 nodo, $2 IP, $3 tipo, $4 clave de servidor (ya validados)
  # Como boveda y con un temporal de nombre al azar (ver ct_claves).
  # shellcheck disable=SC2016
  printf '{"version": 1, "nodo": "%s", "host": "%s", "puerto": 22, "tipo": "%s", "blob": "%s"}\n' "$1" "$2" "$3" "$4" \
    | runuser -u boveda -- sh -c 'umask 077 && mkdir -p "$1" && t=$(mktemp "$1/.oferta.XXXXXX") && cat > "$t" \
        && mv -fT "$t" "$1/$2.json"' _ "${BOVEDA_RAIZ_CT:-}/var/lib/boveda/nodos-ofrecidos" "$1"
}
ct_ip() { ip -4 -o addr show dev eth0 | awk '/scope global/ { print $4 }' | sed -n 1p; }
ct_ts_estado() { tailscale status --json 2>/dev/null | grep -o '"BackendState": *"[A-Za-z]*"' || true; }
ct_ts_arrancar() {  # $1 = hostname. Sale en segundo plano; la URL de aprobación queda en un fichero 0600
  # --accept-dns=false (0.5.7): con TUN, Tailscale se quedaría el /etc/resolv.conf que pone Proxmox. La bóveda no usa
  # MagicDNS (llega a los nodos por IP y su nombre lo lee de `tailscale status`).
  umask 077
  nohup tailscale up --hostname="$1" --accept-dns=false >/run/boveda-ts.salida 2>&1 </dev/null &
}
ct_ts_tun() { tailscale status --json 2>/dev/null | grep -o '"TUN": *[a-z]*' || true; }
ct_ts_url() { grep -o 'https://login\.tailscale\.com/[^[:space:]]*' /run/boveda-ts.salida 2>/dev/null | sed -n 1p || true; }
ct_ts_parar() { pkill -x tailscale || true; rm -f /run/boveda-ts.salida; }
ct_serve() { tailscale serve --bg --https=443 http://127.0.0.1:8470 >/dev/null; }
ct_serve_json() { tailscale serve status --json; }
ct_dns() {
  tailscale status --json | grep -o '"DNSName": *"[^"]*"' | sed -n 1p | sed 's/.*"\([^"]*\)"$/\1/; s/\.$//'
}
ct_url() {  # $1 = nombre DNS (ya validado). BOVEDA_URL, para los enlaces de acceso y las passkeys, si no la hay (0.4)
  local env="${BOVEDA_RAIZ_CT:-}/etc/boveda/boveda.env"
  if ! sed -n 's/^BOVEDA_URL=//p' "$env" | grep -q .; then
    sed -i '/^BOVEDA_URL=/d' "$env"
    printf 'BOVEDA_URL=https://%s\n' "$1" >> "$env"
    systemctl try-restart boveda.service
  fi
}
ct_arrancar() { systemctl is-active --quiet boveda.service || systemctl restart boveda.service; }
ct_marca() { test -e /etc/boveda/instalada; }
ct_codigo() { boveda-ayudante nuevo-codigo | tail -n 1; }

# Lo que sale del CT lo escribe un CT que puede no ser de fiar (un -ct-existente ajeno, o uno comprometido). Por la
# terminal del nodo solo pasan TAB, salto de línea y ASCII imprimible: ni secuencias de escape (ESC), ni retornos de
# carro, ni bytes sueltos. Así una salida que no se captura no puede mover ni borrar lo que ve el operador (N-C5).
sin_control() { LC_ALL=C tr -cd '\11\12\40-\176'; }

# Entorno de las órdenes dentro del CT. `pct exec` hereda el entorno del nodo (LANG=en_US.UTF-8, que el CT no tiene
# generado: perl y apt se quejan) y un PATH sin /usr/local/bin, donde instalar.sh deja sops y boveda-ayudante. Se fija
# aquí, y el locale es C.UTF-8, que existe en cualquier Debian. `unset BOVEDA_RAIZ_CT`: el prefijo de pruebas no
# puede llegar al CT desde el entorno del nodo.
ENTORNO_CT='export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin LANG=C.UTF-8 LC_ALL=C.UTF-8; unset BOVEDA_RAIZ_CT'

en_ct() {  # en_ct FUNCION ARGS…: ejecuta una función ct_* dentro del CT
  local fn=$1 defs
  shift
  mapfile -t fns < <(compgen -A function | grep '^ct_')
  defs=$(declare -f "${fns[@]}")
  pct exec "$CTID" -- bash -c "$ENTORNO_CT; set -euo pipefail; $defs; $fn \"\$@\"" _ "$@" \
    2> >(sin_control >&2) | sin_control
}

# ── Funciones de este nodo ────────────────────────────────────────────────────
tipo_id() {  # imprime lxc, qemu o nada según lo que ocupe el ID en el clúster
  pvesh get /cluster/resources --type vm --output-format json \
    | python3 -I -c 'import json, sys
print(next((x.get("type", "") for x in json.load(sys.stdin) if str(x.get("vmid")) == sys.argv[1]), ""))' "$1"
}

# La IP del CT tal como la ve el NODO. Lo que imprime el CT no sirve para `from=`: un root en el CT lo falsifica.
# Con IP fija: la de la configuración del CT (`pct config`), que tiene que ser la que se pidió. Con DHCP: la del
# espacio de red del CT, medida desde el nodo (`lxc-info -pH` da el proceso; `nsenter` corre el `ip` del NODO dentro
# de su red). Sale por stdout, vacío si no se puede saber: el llamador decide.
ip_del_nodo() {
  local pid cfg linea
  if [ "$IP" != dhcp ]; then
    cfg=$(pct config "$CTID") || return 0
    linea=$(sed -n 's/^net0: //p' <<<"$cfg" | tr ',' '\n' | sed -n 's/^ip=//p' | sed -n 1p)
    if [ "$linea" = "$IP" ]; then echo "${IP%/*}"; fi
    return 0
  fi
  pid=$(lxc-info -n "$CTID" -pH 2>/dev/null) || return 0
  [[ $pid =~ ^[1-9][0-9]*$ ]] || return 0
  nsenter -t "$pid" -n ip -4 -o addr show dev eth0 scope global 2>/dev/null \
    | awk '{ print $4 }' | sed 's#/.*##' | grep -xE "$IPV4" | sed -n 1p || true
}

plantilla_asegurar() {  # deja la plantilla Debian 13 en el almacén de plantillas `local`
  PLANTILLA=$(pveam list local | awk '{print $1}' | sed -n 's#^local:vztmpl/##p' \
    | grep -E '^debian-13-standard_.*_amd64\.tar\.zst$' | sort -V | tail -n 1 || true)
  if [ -z "$PLANTILLA" ]; then
    pveam update >/dev/null
    PLANTILLA=$(pveam available --section system | awk '{print $2}' \
      | grep -E '^debian-13-standard_.*_amd64\.tar\.zst$' | sort -V | tail -n 1 || true)
    [ -n "$PLANTILLA" ] || fallo "pveam no tiene la plantilla debian-13-standard"
    pveam download local "$PLANTILLA"
  fi
}

# Exclusiones de TODAS las copias del nodo: la pimienta de huellas y la clave SSH de los nodos (en .ssh).
# `pvesh set --exclude-path` sustituye la lista entera: se manda la lista previa más la que falte, y después se
# comprueba que no se perdió ninguna.
EXCLUSIONES=("$PIMIENTA" /var/lib/boveda/.ssh)
PY_CAMBIOS='import json, sys
falta = sys.argv[2:]
for t in json.load(open(sys.argv[1])):
    v = t.get("exclude-path") or []
    actual = [x for x in v.split(",") if x] if isinstance(v, str) else list(v)
    nuevas = [e for e in falta if e not in actual]
    if nuevas:
        print("\t".join([t["id"], *actual, *nuevas]))'
PY_CONSERVAN='import json, sys
def mapa(ruta):
    d = {}
    for t in json.load(open(ruta)):
        v = t.get("exclude-path") or []
        d[t["id"]] = [x for x in v.split(",") if x] if isinstance(v, str) else list(v)
    return d
antes, despues = mapa(sys.argv[1]), mapa(sys.argv[2])
falta = sys.argv[3:]
malos = [i for i in antes if any(e not in despues.get(i, []) for e in falta) or not set(antes[i]) <= set(despues[i])]
if malos:
    print("copias sin las exclusiones nuevas o con exclusiones perdidas: " + ", ".join(malos), file=sys.stderr)
    sys.exit(1)
print(f"{len(antes)} trabajos de copia: exclusiones previas conservadas y {len(falta)} añadidas")'

ajustar_exclusiones() {
  local fila id i
  pvesh get /cluster/backup --output-format json > "$TRABAJO/copias.json"
  python3 -I -c "$PY_CAMBIOS" "$TRABAJO/copias.json" "${EXCLUSIONES[@]}" > "$TRABAJO/cambios.tsv"
  while IFS=$'\t' read -r -a fila; do
    id=${fila[0]}
    local args=()
    for ((i = 1; i < ${#fila[@]}; i++)); do args+=(--exclude-path "${fila[i]}"); done
    pvesh set "/cluster/backup/$id" "${args[@]}"
  done < "$TRABAJO/cambios.tsv"
  pvesh get /cluster/backup --output-format json > "$TRABAJO/copias2.json"
  python3 -I -c "$PY_CONSERVAN" "$TRABAJO/copias.json" "$TRABAJO/copias2.json" "${EXCLUSIONES[@]}"
}


# 0.5.7: `devN` (pasar un dispositivo al CT) llegó con Proxmox VE 8.1. Con él, el CT nuevo lleva /dev/net/tun.
pve_da_dispositivos() {
  local v mayor menor
  v=$(pveversion 2>/dev/null | sed -n 's#^pve-manager/\([0-9]\{1,3\}\)\.\([0-9]\{1,3\}\).*#\1 \2#p' | sed -n 1p)
  [ -n "$v" ] || return 1
  read -r mayor menor <<<"$v"
  [ "$mayor" -gt 8 ] || { [ "$mayor" = 8 ] && [ "$menor" -ge 1 ]; }
}
ct_con_tun() { grep -Eq '^dev[0-9]+: (path=)?/dev/net/tun(,|$)' <<<"$(pct config "$CTID")"; }
AVISO_TS=""
aviso_userspace() {  # Tailscale en espacio de usuario: la web va, el canal de agentes no puede abrir
  AVISO_TS="Aviso: Tailscale va en modo userspace en el CT $CTID. La web funciona, pero el canal de agentes"
  AVISO_TS+=" (BOVEDA_AGENTES_ESCUCHA) no podrá abrir: ninguna interfaz tiene la IP de la tailnet."
  if ct_con_tun; then
    AVISO_TS+=$'\n  El CT ya tiene /dev/net/tun: pásalo a TUN como dice docs/API-AGENTES.md («Tailscale con TUN»).'
  elif pve_da_dispositivos; then
    AVISO_TS+=$'\n'"  Para el canal: pct set $CTID --dev0 /dev/net/tun, reinicia el CT y sigue docs/API-AGENTES.md («Tailscale con TUN»)."
  else
    AVISO_TS+=$'\n  Este Proxmox no pasa dispositivos a un CT (hace falta 8.1 o posterior): sin canal de agentes en este CT.'
  fi
  echo "$AVISO_TS"
}

ts_aprobar() {  # la aprobación tiene 10 minutos; el enlace se enseña una vez
  local i url="" estado="" re_url='^https://login\.tailscale\.com/a/[A-Za-z0-9]{1,64}$'
  en_ct ct_ts_arrancar "$HOST_CT"
  for ((i = 0; i < 120; i++)); do
    if [ -z "$url" ]; then
      url=$(en_ct ct_ts_url || true)
      # El enlace lo da el CT: solo se enseña si tiene la forma exacta de un enlace de aprobación de Tailscale. Lo que no
      # la tenga no se imprime y se vuelve a pedir (N-C5).
      if [ -n "$url" ] && [[ $url =~ $re_url ]]; then
        echo "Abre este enlace y aprueba el equipo: $url"
      else
        url=""
      fi
    fi
    estado=$(en_ct ct_ts_estado || true)
    case "$estado" in *'"Running"'*) break ;; esac
    sleep 5
  done
  en_ct ct_ts_parar
  case "$estado" in
    *'"Running"'*) echo "Tailscale aprobado." ;;
    *) fallo "Tailscale no se aprobó en 10 minutos" ;;
  esac
}

# Sin funnel nunca, en TODO el estado (no solo en el primer nivel). El criterio es el de boveda/funnel.py, el mismo que
# usa el ayudante del CT; el módulo sale de la copia verificada EN EL NODO (argv[2]), nunca del CT.
# Salida: 0 = serve correcto, 1 = falta el proxy, 2 = funnel activo, 3 = estado ilegible. Si el estado no se puede
# leer, se corta: nunca se asume «sin funnel».
PY_SERVE='import json, sys
sys.path.insert(0, sys.argv[2])
from funnel import hay_funnel, leer_estado
try:
    d = leer_estado(sys.stdin.read())
except (ValueError, RecursionError):
    sys.exit(3)
if hay_funnel(d):
    print("Tailscale tiene funnel activo: no se continúa", file=sys.stderr)
    sys.exit(2)
sys.exit(0 if sys.argv[1] in json.dumps(d.get("Web") or {}) else 1)'
serve_estado() {
  local salida
  salida=$(en_ct ct_serve_json) || fallo "no se pudo leer el estado de tailscale serve"
  printf '%s' "$salida" | python3 -I -c "$PY_SERVE" "$PROXY" "$TRABAJO/nodo/boveda"
}

# ── El firmante con el que se va a verificar, antes de nada ──────────────────
paso "firmante"
awk '{ for (i = 1; i < NF; i++) if ($i ~ /^(ssh|ecdsa|sk-)/) { print $i, $(i + 1); break } }' "$FIRMANTE" \
  > "$TRABAJO/firmantes.pub"
[ -s "$TRABAJO/firmantes.pub" ] || fallo "$FIRMANTE no tiene ninguna clave"
huellas=$(ssh-keygen -lf "$TRABAJO/firmantes.pub") || fallo "$FIRMANTE no es un allowed_signers válido"
echo "Verificaré la etiqueta $ETIQUETA contra este firmante (huella SSH):"
echo "$huellas" | awk '{ print "  " $0 }'
echo "Tiene que ser la del README del repo («La firma de las versiones»). Si no lo es, no sigas."
if [ "$SI" = 0 ]; then
  read -r -p "Escribe si para continuar: " RESP || RESP=""
  [ "$RESP" = si ] || fallo "huella no confirmada: no se ha tocado nada"
fi

# ── El CT ─────────────────────────────────────────────────────────────────────
paso "CT $CTID"
if [ -n "$CT_EXISTENTE" ]; then
  [ "$(tipo_id "$CTID")" = lxc ] || fallo "el ID $CTID no es un CT"
  pct config "$CTID" | grep -qx 'unprivileged: 1' || fallo "el CT $CTID no es no privilegiado"
  [ "$SOLO_NODO" = 1 ] || echo "CT $CTID existente: no se crea."
else
  [ -z "$(tipo_id "$CTID")" ] || fallo "el ID $CTID ya está ocupado. Si es la bóveda de una ejecución anterior, repite con --ct-existente $CTID"
  if [ "$IP" != dhcp ]; then
    dir=${IP%/*}
    if ping -c 1 -W 1 "$dir" >/dev/null 2>&1 || grep -rqsF "ip=$dir/" /etc/pve/lxc /etc/pve/qemu-server; then
      fallo "la IP $dir ya responde o está en uso"
    fi
  fi
  plantilla_asegurar
  if [ "$IP" = dhcp ]; then RED="ip=dhcp"; else RED="ip=$IP,gw=$GW"; fi
  # /dev/net/tun para Tailscale con TUN (y el canal de agentes en la IP de la tailnet). Sin Proxmox 8.1, o si el nodo
  # no lo tiene (pct start fallaría con un dispositivo que no existe), sin él.
  TUN=()
  if ! pve_da_dispositivos; then
    SIN_TUN="este Proxmox no pasa dispositivos a un CT: hace falta 8.1 o posterior"
  elif [ ! -c "${RAIZ_NODO%/}/dev/net/tun" ]; then
    SIN_TUN="este nodo no tiene /dev/net/tun: modprobe tun"
  else
    TUN=(--dev0 /dev/net/tun)
  fi
  pct create "$CTID" "local:vztmpl/$PLANTILLA" --hostname "$HOST_CT" --ostype debian \
    --unprivileged 1 --features nesting=1 --cores 2 --memory "$MEMORIA" --swap 512 \
    --rootfs "$ALMACEN:$DISCO" --net0 "name=eth0,bridge=$PUENTE,$RED" "${TUN[@]}" --onboot 1
  if [ "${#TUN[@]}" = 0 ]; then
    echo "CT $CTID creado, sin /dev/net/tun ($SIN_TUN)."
  else
    echo "CT $CTID creado (con /dev/net/tun para Tailscale)."
  fi
fi
pct status "$CTID" | grep -q 'status: running' || pct start "$CTID"
IP_CIDR=""
for _ in $(seq 1 60); do
  IP_CIDR=$(en_ct ct_ip 2>/dev/null || true)
  [ -z "$IP_CIDR" ] || break
  sleep 2
done
[ -n "$IP_CIDR" ] || fallo "el CT $CTID no tiene IP tras dos minutos"
# Lo que dice el CT sirve para esperar a que haya red, y nada más: sirve para comprobar que tiene forma de
# dirección, no para autorizar. La IP que va a `from=` la mide el nodo, y ha de coincidir con lo que dice el CT.
re_cidr="^$IPV4/(3[0-2]|[12]?[0-9])\$"
[[ $IP_CIDR =~ $re_cidr ]] || fallo "el CT $CTID devolvió una dirección que no es IPv4/NN"
if [ "$IP" != dhcp ] && [ "$IP_CIDR" != "$IP" ]; then fallo "el CT tiene $IP_CIDR, no $IP"; fi
IP_CT=$(ip_del_nodo)
re_ip="^$IPV4\$"
[[ $IP_CT =~ $re_ip ]] || fallo "no veo desde el nodo la IP del CT $CTID (configuración o red): no se continúa"
[ "$IP_CT" = "${IP_CIDR%/*}" ] || fallo "el CT dice ${IP_CIDR%/*} y el nodo ve $IP_CT: no se continúa"

if [ "$SOLO_NODO" = 1 ]; then
  # La bóveda ya está instalada dentro del CT (ruta B de docs/INSTALAR.md): aquí no se toca el CT, solo se lee de él
  # la clave pública de nodos (más abajo). La IP sigue midiéndola el nodo.
  paso "CT $CTID: bóveda instalada dentro (no se toca)"
  en_ct ct_existe /var/lib/boveda/.ssh/id_ed25519_nodos.pub \
    || fallo "el CT $CTID no tiene la clave de nodos: instala antes la bóveda dentro del CT (docs/INSTALAR.md, ruta B)"
  if ! en_ct ct_instalada "$ETIQUETA"; then
    echo "Aviso: el CT $CTID no tiene instalada $ETIQUETA; el nodo usará la orden forzada de $ETIQUETA."
  fi
else
# ── Dentro del CT: paquetes, sops, Tailscale y correo solo local ──────────────
paso "paquetes base, sops $SOPS_VERSION, Tailscale y correo local"
en_ct ct_paquetes
en_ct ct_postfix "$HOST_CT"
if ! en_ct ct_existe /usr/local/bin/sops; then en_ct ct_sops "$SOPS_VERSION" "$SOPS_SHA256"; fi
if ! en_ct ct_existe /etc/apt/sources.list.d/tailscale.list; then en_ct ct_tailscale; fi

# ── El código: la etiqueta, verificada dentro del CT, y su instalador ─────────
paso "código: etiqueta $ETIQUETA verificada contra el firmante"
en_ct ct_preparar
pct push "$CTID" "$FIRMANTE" /root/boveda-arranque/allowed_signers
if [ -n "$BUNDLE" ]; then
  pct push "$CTID" "$BUNDLE" /root/boveda-arranque/boveda.bundle
  ORIGEN=/root/boveda-arranque/boveda.bundle
else
  ORIGEN=$FUENTE
fi
if en_ct ct_existe /opt/boveda-src/.git; then en_ct ct_actualizar "$ORIGEN"; else en_ct ct_clonar "$ORIGEN"; fi
en_ct ct_verificar "$ETIQUETA" /root/boveda-arranque/allowed_signers \
  || fallo "la etiqueta $ETIQUETA no está firmada por el firmante: no se instala"
if ! en_ct ct_instalada "$ETIQUETA"; then
  en_ct ct_instalar "$ETIQUETA" /root/boveda-arranque/allowed_signers
fi
en_ct ct_limpiar

# ── Claves de los nodos: la SSH la genera el CT, como boveda. La de firma la crea el asistente
paso "clave SSH de los nodos (generada dentro del CT)"
if ! en_ct ct_existe /var/lib/boveda/.ssh/id_ed25519_nodos; then en_ct ct_claves; fi
fi

# ── Nodo: la fuente se obtiene y se verifica AQUÍ, antes de tocar nada del nodo ───────────────────────
# El CT no aporta código al nodo: ni instalar_nodo.py ni orden_forzada.py se leen de él. Git desarmado, como el
# CT: sin configuración global ni de sistema, sin hooks, y con el firmante que confirmó el usuario.
git_nodo() {
  GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 git \
    -c init.defaultBranch=main -c core.fsmonitor=false -c core.hooksPath=/dev/null -c transfer.fsckObjects=true \
    -c gpg.program=/bin/false -c gpg.openpgp.program=/bin/false -c gpg.x509.program=/bin/false \
    -c gpg.format=ssh -c gpg.ssh.program=ssh-keygen -c "gpg.ssh.allowedSignersFile=$FIRMANTE" "$@"
}
nodo_fuente() {  # clona el origen (o el bundle) en el trabajo, verifica la etiqueta y copia SOLO el instalador
  local salida
  git_nodo clone --quiet --no-checkout --template= "${BUNDLE:-$FUENTE}" "$TRABAJO/fuente" \
    || fallo "no se pudo obtener el código en el nodo"
  salida=$(git_nodo -C "$TRABAJO/fuente" verify-tag -v "refs/tags/$ETIQUETA" 2>&1) || salida=""
  if ! grep -qx "tag $ETIQUETA" <<<"$salida" || ! grep -q '^Good "git" signature' <<<"$salida"; then
    fallo "la etiqueta $ETIQUETA no está firmada por el firmante: no se instala nada en el nodo"
  fi
  install -d "$TRABAJO/nodo"
  git_nodo -C "$TRABAJO/fuente" archive --format=tar "refs/tags/$ETIQUETA" \
    boveda/conectores/instalar_nodo.py boveda/conectores/orden_forzada.py boveda/funnel.py | tar -x -C "$TRABAJO/nodo" \
    || fallo "no se pudo copiar el instalador de la etiqueta verificada"
}

paso "nodo: fuente $ETIQUETA obtenida y verificada en el propio nodo"
nodo_fuente

if [ "$SOLO_NODO" = 0 ]; then
# ── Tailscale: aprobación, serve y comprobación de que no hay funnel ──────────
paso "Tailscale"
case "$(en_ct ct_ts_estado || true)" in
  *'"Running"'*) echo "Tailscale ya estaba aprobado." ;;
  *) ts_aprobar ;;
esac
case "$(en_ct ct_ts_tun || true)" in
  *false*) aviso_userspace ;;
esac
paso "tailscale serve hacia la web (sin funnel)"
rc=0; serve_estado >/dev/null || rc=$?
if [ "$rc" = 1 ]; then
  en_ct ct_serve
  rc=0; serve_estado >/dev/null || rc=$?
fi
[ "$rc" = 0 ] || fallo "tailscale serve no queda como debe (código $rc; 2 = funnel activo)"
DNS=$(en_ct ct_dns)
[ -n "$DNS" ] || fallo "no sé el nombre DNS de este equipo en Tailscale"
# Lo que sale del CT no se imprime tal cual en la terminal de root: un nombre DNS son letras, cifras, puntos y guiones.
re_dns='^[A-Za-z0-9.-]+$'
[[ $DNS =~ $re_dns ]] || fallo "el nombre DNS del equipo no tiene forma de nombre: no se muestra"
en_ct ct_url "$DNS"
fi

paso "nodo: exclusiones de copia (pimienta y clave de nodos)"
ajustar_exclusiones

paso "nodo: orden forzada, instalada desde la copia verificada"
en_ct ct_pub /var/lib/boveda/.ssh/id_ed25519_nodos.pub > "$TRABAJO/clave.pub"
[ -s "$TRABAJO/clave.pub" ] || fallo "no se pudo leer la clave pública del CT"
# Un nodo que ya tiene límites se queda con los suyos, también al volver a pegar este guion para poner el receptor al día:
# instalar_nodo.py amplía, nunca estrecha, así que las de fábrica reponían las carpetas que el dueño quitó (/srv) y abrían a
# la bóveda todas las máquinas de un nodo donde solo llegaba a dos. Para ampliar, --cts-nodo y --raices.
LIMITES_NODO="$RAIZ_NODO/etc/boveda/orden-forzada-limites.json"
de_los_limites() {  # $1 = campo: una lista, separada por comas, o «todos»
  python3 -I -c 'import json, sys
v = json.load(open(sys.argv[1]))[sys.argv[2]]
print(v if isinstance(v, str) else ",".join(v))' "$LIMITES_NODO" "$1" \
    || fallo "no se pudieron leer los límites que ya tiene el nodo ($LIMITES_NODO)"
}
if [ -f "$LIMITES_NODO" ]; then
  [ "$RAICES_DADAS" = 1 ] || RAICES=$(de_los_limites raices)
  [ "$CTS_DADOS" = 1 ] || CTS_NODO=$(de_los_limites cts)
  echo "El nodo ya tiene límites y se quedan: máquinas $CTS_NODO, carpetas $RAICES"
fi
case ",$CTS_NODO," in *",$CTID,"*) fallo "la lista de CT del nodo no puede incluir la bóveda ($CTID)" ;; esac
# La bóveda nunca se llega a sí misma: su CT va siempre en los excluidos.
EXCLUIR=${EXCLUIR:+$EXCLUIR,}$CTID
# La clave pública de firma de la bóveda (0.4.7): sin --firmante-nodos, se lee del CT si el asistente ya la creó,
# como la clave SSH de arriba. Es la misma confianza que copiarla a mano con `pct exec … cat`, sin el paso a mano;
# instalar_nodo.py la fija la primera vez y no la cambia después.
if [ -z "$FIRMANTE_NODOS" ] && en_ct ct_existe /var/lib/boveda/firma-nodos.pub; then
  en_ct ct_pub /var/lib/boveda/firma-nodos.pub > "$TRABAJO/firma-nodos.pub"
  if [ -s "$TRABAJO/firma-nodos.pub" ]; then
    FIRMANTE_NODOS="$TRABAJO/firma-nodos.pub"
    echo "Clave de firma de la bóveda, leída del CT $CTID:"
    ssh-keygen -lf "$FIRMANTE_NODOS" | awk '{ print "  " $0 }' || fallo "la clave de firma del CT no es una clave pública"
  fi
fi
ARGS_NODO=(--nodo "$NODO" --clave-pub "$TRABAJO/clave.pub" --ip-boveda "$IP_CT" --ct "$CTS_NODO" --excluir "$EXCLUIR"
  --raices "$RAICES" --raices-nodo "$RAICES_NODO" --raiz "$RAIZ_NODO")
if [ -n "$FIRMANTE_NODOS" ]; then ARGS_NODO+=(--firmante-pub "$FIRMANTE_NODOS"); fi
python3 -I "$TRABAJO/nodo/boveda/conectores/instalar_nodo.py" "${ARGS_NODO[@]}" \
  || fallo "instalar_nodo.py falló: la orden forzada no quedó instalada"


# ── 0.4.9: el nodo se ofrece a la bóveda (nombre, IP con la que la ve y su clave de servidor), para conectarlo en la
# web con un botón. Lo escribe el nodo, que es root y lee su propia clave: no hay que copiar IP ni huella a mano.
OFRECIDO=""
oferta() {
  local ip_nodo clave tipo blob
  ip_nodo=$(ip -4 -o route get "$IP_CT" 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p' | head -n 1)
  [[ $ip_nodo =~ ^$IPV4$ ]] || return 1
  clave="$RAIZ_NODO/etc/ssh/ssh_host_ed25519_key.pub"
  [ -r "$clave" ] || return 1
  read -r tipo blob _ < "$clave" || return 1
  [ "$tipo" = ssh-ed25519 ] && [[ $blob =~ ^[A-Za-z0-9+/]{20,200}={0,3}$ ]] || return 1
  [[ $NODO =~ ^[A-Za-z0-9][A-Za-z0-9.-]{0,62}$ ]] || return 1
  en_ct ct_oferta "$NODO" "$ip_nodo" "$tipo" "$blob" || return 1
  OFRECIDO="$ip_nodo"
}
paso "nodo: se ofrece a la bóveda para conectarlo desde la web"
oferta || echo "No pude dejar la oferta en el CT: conecta el nodo a mano en la web («Nodos», «Conectar a mano»)."

if [ "$SOLO_NODO" = 1 ]; then
  echo
  echo "Listo: el nodo $NODO acepta a la bóveda del CT $CTID."
  if [ "$CTS_NODO" = todos ]; then
    echo "  ✔ Llega a todos los CT y VM de este nodo menos ${EXCLUIR//,/, } (solo en ${RAICES//,/, })"
  else
    echo "  ✔ CT y VM a los que puede escribir: ${CTS_NODO//,/, } (solo en ${RAICES//,/, })"
  fi
  echo "  ✔ Pimienta y clave de nodos fuera de las copias"
  if [ -n "$FIRMANTE_NODOS" ]; then
    echo "  ✔ Solo acepta configuraciones firmadas por la bóveda"
  else
    echo "  ✗ Aún no acepta configuraciones firmadas: termina «Preparar» en el asistente y repite esta orden"
  fi
  if [ -n "$OFRECIDO" ]; then
    echo
    echo "Ahora, en la web de la bóveda: «Nodos» → «Conectar $NODO» ($OFRECIDO)."
  fi
  exit 0
fi

# ── Arranque de la web y código de un solo uso ───────────────────────────────
paso "web y código de un solo uso"
en_ct ct_arrancar
if en_ct ct_marca; then
  echo "La bóveda ya está marcada como instalada: no se emite código."
else
  CODIGO=$(en_ct ct_codigo)
  # El alfabeto y el formato de boveda/ayudante_protocolo.py (ALFABETO_CODIGO, cuatro grupos de cuatro): sin I, O, 0 ni 1.
  re_codigo='^[A-HJ-NP-Z2-9]{4}(-[A-HJ-NP-Z2-9]{4}){3}$'
  [[ $CODIGO =~ $re_codigo ]] || fallo "boveda-ayudante nuevo-codigo no devolvió un código con el formato esperado"
  echo
  echo "Primero, tu usuario de la web (enlace de un solo uso, 15 minutos; pon tu nombre):"
  echo "  pct exec $CTID -- /usr/local/bin/boveda-ayudante acceso enlace TU_NOMBRE"
  echo "Después abre (con la cuenta de Tailscale aprobada): https://$DNS/instalar/"
  echo "Código de un solo uso (caduca en 30 minutos): $CODIGO"
fi
echo
if [ -z "$FIRMANTE_NODOS" ]; then
  echo "Los nodos aceptan SSH y límites, pero aún no configuraciones firmadas: falta el firmante."
  echo "Cuando el asistente tenga su clave de firma, repite este comando con --firmante-nodos FICHERO."
fi
if [ -n "$AVISO_TS" ]; then echo "$AVISO_TS"; fi
echo "Listo: la bóveda queda en modo instalación, detrás de Tailscale."
