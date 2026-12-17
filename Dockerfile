# La bóveda en un contenedor (docs/DOCKER.md). Se construye desde una etiqueta firmada:
#   git verify-tag vX.Y.Z && git checkout vX.Y.Z && docker build -t boveda:X.Y.Z .
#
# Corre en modo personal: sin root, sin ayudante y sin systemd. Todo lo que guarda (identidad cifrada, repo de datos,
# pimienta, usuarios, auditoría, clave de los destinos) vive en el volumen /var/lib/boveda. La web escucha SOLO en
# 127.0.0.1 dentro de su red: se llega a ella con un contenedor que comparte esa red (Tailscale o un proxy HTTPS) o
# con la red del anfitrión (empaquetado/docker/).

# Debian 13, como el CT de producción. Fijada por digest: una etiqueta se puede mover, un digest no.
FROM python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

ARG SOPS_VERSION=3.13.3
# sha256 de sops-v3.13.3.linux.{amd64,arm64}, los mismos del checksums.txt de la release. amd64 es el del CI.
ARG SOPS_SHA256_AMD64=e5bec3346a873ae91d871550f3e698c1aad962aff462a080e40f25fde17fef6b
ARG SOPS_SHA256_ARM64=53b0abacd38ef1b12a66d6c100956691b9cefce018d91f81e73ddf7438b94d77
ARG TARGETARCH
ARG VERSION=desconocida
ARG REVISION=desconocida

LABEL org.opencontainers.image.title="boveda" \
      org.opencontainers.image.description="Gestor de secretos que entrega los valores por SSH" \
      org.opencontainers.image.source="https://github.com/GGARRIDO-HOME/boveda" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.revision="${REVISION}"

# git (repo de datos), ssh y ssh-keygen (destinos), age (rescate), wg (claves de WireGuard), tini (señales y zombis).
RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends ca-certificates curl git openssh-client age wireguard-tools tini; \
    case "${TARGETARCH:-amd64}" in \
      amd64) suma="$SOPS_SHA256_AMD64" ;; \
      arm64) suma="$SOPS_SHA256_ARM64" ;; \
      *) echo "arquitectura sin sops fijado: ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    bin="sops-v${SOPS_VERSION}.linux.${TARGETARCH:-amd64}"; \
    curl -fsSLo /usr/local/bin/sops "https://github.com/getsops/sops/releases/download/v${SOPS_VERSION}/${bin}"; \
    echo "${suma}  /usr/local/bin/sops" | sha256sum -c -; \
    chmod 0755 /usr/local/bin/sops; \
    apt-get purge -y curl; apt-get autoremove -y; \
    rm -rf /var/lib/apt/lists/*; \
    sops --version

# Como empaquetado/instalar.sh en producción: las dependencias salen de requirements.lock con sus hashes y solo en
# ruedas (un sdist se construiría con un setuptools sin verificar); el código va en fuente/ y un .pth del venv lo
# apunta; los lanzadores llevan -IB. Todo queda de root y de solo lectura: el usuario de la web no puede cambiar el
# motor que va a ejecutar.
COPY requirements.lock pyproject.toml /opt/boveda/fuente/
RUN set -eux; \
    python -I -B -m venv /opt/boveda/venv; \
    PIP_CONFIG_FILE=/dev/null /opt/boveda/venv/bin/python -I -B -m pip install --quiet --no-cache-dir \
      --require-hashes --no-deps --only-binary=:all: -r /opt/boveda/fuente/requirements.lock
COPY boveda /opt/boveda/fuente/boveda
RUN set -eux; \
    find /opt/boveda/fuente -name __pycache__ -prune -exec rm -rf {} +; \
    sitio="$(/opt/boveda/venv/bin/python -I -B -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')"; \
    echo /opt/boveda/fuente > "$sitio/boveda-fuente.pth"; \
    for par in boveda-web:boveda.servidor:main boveda:boveda.cli:entrada boveda-crear-identidad:boveda.crear_identidad:main; do \
      nombre="${par%%:*}"; resto="${par#*:}"; modulo="${resto%%:*}"; funcion="${resto#*:}"; \
      printf '#!/opt/boveda/venv/bin/python -IB\nimport sys\nfrom %s import %s\nsys.exit(%s())\n' \
        "$modulo" "$funcion" "$funcion" > "/usr/local/bin/$nombre"; \
      chmod 0755 "/usr/local/bin/$nombre"; \
    done; \
    chmod -R a+rX,a-w /opt/boveda; \
    /opt/boveda/venv/bin/python -I -B -c 'import flask, yaml, pyrage, waitress, bcrypt, webauthn, boveda.app; print("boveda", boveda.app.VERSION)'

# Un usuario sin login, con su estado en el volumen.
RUN set -eux; \
    groupadd --system --gid 10001 boveda; \
    useradd --system --uid 10001 --gid boveda --home-dir /var/lib/boveda --shell /usr/sbin/nologin boveda; \
    install -d -o boveda -g boveda -m 0700 /var/lib/boveda

ENV BOVEDA_MODO=personal \
    BOVEDA_ESTADO=/var/lib/boveda \
    BOVEDA_ESCUCHA=127.0.0.1 \
    BOVEDA_PUERTO=8470 \
    BOVEDA_EMPAQUETADO=docker \
    HOME=/var/lib/boveda \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

USER boveda:boveda
WORKDIR /var/lib/boveda
VOLUME ["/var/lib/boveda"]

# Desde dentro de su red: 127.0.0.1 es la propia web.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-I", "-c", "import os,urllib.request as u; u.urlopen('http://127.0.0.1:%s/' % os.environ.get('BOVEDA_PUERTO','8470'), timeout=4)"]

ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["boveda-web"]
