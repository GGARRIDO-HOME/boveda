#!/usr/bin/env bash
# Prueba de humo de la imagen Docker (docs/DOCKER.md). Necesita Docker, así que va fuera de la batería:
#   bash tests/docker-humo.sh            # construye boveda:humo, la arranca, comprueba y lo quita todo
# No usa datos de verdad: un volumen nuevo que se borra al acabar.
set -euo pipefail

cd "$(dirname "$0")/.."
IMAGEN=boveda:humo
NOMBRE=boveda-humo-$$
VOLUMEN=boveda-humo-$$
fallos=0

limpiar() { docker rm -f "$NOMBRE" >/dev/null 2>&1 || true; docker volume rm "$VOLUMEN" >/dev/null 2>&1 || true; }
trap limpiar EXIT
bien() { echo "  ok    $1"; }
mal() { echo "  MAL   $1"; fallos=$((fallos + 1)); }
dentro() { docker exec "$NOMBRE" "$@"; }

echo "== construir"
docker build -q -t "$IMAGEN" --build-arg VERSION="$(sed -n 's/^version = "\(.*\)"/\1/p' pyproject.toml)" \
  --build-arg REVISION="$(git rev-parse HEAD 2>/dev/null || echo desconocida)" . >/dev/null

echo "== arrancar (como compose: solo lectura, sin capacidades, sin escalar)"
docker run -d --name "$NOMBRE" --read-only --tmpfs /tmp:mode=1777,size=64m --cap-drop ALL \
  --security-opt no-new-privileges:true --ulimit core=0 -v "$VOLUMEN":/var/lib/boveda \
  -e BOVEDA_FRENTE=local -e BOVEDA_URL=http://localhost:8470 "$IMAGEN" >/dev/null
for _ in $(seq 1 40); do
  estado="$(docker inspect -f '{{.State.Health.Status}}' "$NOMBRE" 2>/dev/null || echo fuera)"
  [ "$estado" = healthy ] && break
  [ "$estado" = fuera ] && break
  sleep 2
done
[ "$estado" = healthy ] && bien "healthcheck: healthy" || { mal "healthcheck: $estado"; docker logs "$NOMBRE" | tail -20; }

echo "== qué hay dentro"
[ "$(dentro id -u)" = 10001 ] && bien "la web corre como uid 10001" || mal "la web no corre como 10001"
for b in sops git ssh ssh-keygen ssh-keyscan age age-keygen wg; do
  dentro sh -c "command -v $b" >/dev/null 2>&1 && bien "$b" || mal "falta $b"
done
dentro sops --version >/dev/null 2>&1 && bien "sops arranca" || mal "sops no arranca"
dentro sh -c 'touch /opt/boveda/fuente/boveda/plantado.py' 2>/dev/null && mal "el código se puede escribir" \
  || bien "el código es de solo lectura"
dentro sh -c 'touch /usr/local/bin/plantado' 2>/dev/null && mal "/usr/local/bin se puede escribir" \
  || bien "el resto del sistema es de solo lectura"
dentro sh -c 'touch /var/lib/boveda/.escribe && rm /var/lib/boveda/.escribe' && bien "el volumen se escribe" \
  || mal "el volumen no se escribe"

echo "== la web"
pagina="$(dentro python -I -c 'import urllib.request as u; print(u.urlopen("http://127.0.0.1:8470/").read().decode())')"
grep -q 'class="lateral"\|Arranque\|Entrar' <<<"$pagina" && bien "responde en 127.0.0.1:8470" || mal "la web no responde bien"
docker logs "$NOMBRE" 2>&1 | grep -q "escuchando en 127.0.0.1:8470" && bien "escucha solo en loopback" \
  || mal "no dice que escucha en 127.0.0.1"
dentro python -I -c 'import socket; s=socket.socket(); s.settimeout(2); s.connect((socket.gethostbyname(socket.gethostname()), 8470))' \
  2>/dev/null && mal "la web responde en la IP del contenedor" || bien "la IP del contenedor no llega a la web"
version="$(dentro /opt/boveda/venv/bin/python -I -c 'from boveda.app import VERSION; print(VERSION)' || true)"
[ "$version" = "$(sed -n 's/^version = "\(.*\)"/\1/p' pyproject.toml)" ] && bien "versión $version" || mal "versión «$version»"
dentro boveda acceso enlace humo 2>&1 | grep -q "http://localhost:8470/" && bien "boveda acceso enlace da el enlace" \
  || mal "boveda acceso enlace no da el enlace"
dentro sh -c 'test -s /var/lib/boveda/acceso.json' && bien "los usuarios quedan en el volumen" \
  || mal "acceso.json no está en el volumen"

echo "== reiniciar: lo del volumen sigue"
docker restart "$NOMBRE" >/dev/null
sleep 3
dentro sh -c 'test -s /var/lib/boveda/acceso.json' && bien "acceso.json sigue tras reiniciar" || mal "se perdió acceso.json"

echo
if [ "$fallos" = 0 ]; then echo "FIN: todo bien"; else echo "FIN: $fallos fallos"; exit 1; fi
