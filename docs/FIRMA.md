# Firmar una versión del motor

El motor se ancla a una **etiqueta firmada**. La firma la
hace el dueño **en su portátil o con una llave física**, nunca en la máquina de los agentes: el
código lo escriben agentes, y una firma que un agente pudiera hacer no demostraría que alguien lo ha
revisado.

La primera etiqueta fue `motor-v0.2.0-rc1`, firmada el 2026-11-15 sobre `bba35bd`. La de producción es
**`v0.2.0`**, después de la revisión de seguridad del paso 8. Va sobre el commit que fusiona el PR de la versión:
el que deja `version = "0.2.0"` en `pyproject.toml` y el `CHANGELOG.md`.

Una sola etiqueta sirve para los dos sitios que instalan el motor: el instalador de la bóveda
(`empaquetado/instalar.sh`, que acepta `v*`) y el del repo de datos (`ops/instalar-motor.sh`). Al pasar el repo de datos
a `v0.2.0` se adapta su expresión de etiqueta, que hoy solo admite `motor-v*`.

Desde Windows, los pasos se hacen en **Git Bash** (o en la shell MSYS2), no en el Símbolo del sistema: allí no
funcionan `~` ni `$(…)`. Una clave `ed25519-sk` sin llave física abre en Windows el diálogo de passkey en el
móvil: sin llave física, usa la clave `ed25519` normal con frase.

## Una vez: la clave de firma

Una clave SSH sirve para firmar con git (no hace falta GPG). Con llave física (FIDO2), mejor:

```bash
ssh-keygen -t ed25519-sk -C "firma boveda" -f ~/.ssh/firma_boveda
```

Sin llave física:

```bash
ssh-keygen -t ed25519 -C "firma boveda" -f ~/.ssh/firma_boveda
```

Git, en el portátil:

```bash
git config --global gpg.format ssh
git config --global user.signingkey ~/.ssh/firma_boveda.pub
```

El fichero de firmantes permitidos tiene una línea por clave: un nombre y la clave pública. El nombre es una
etiqueta, no hace falta que sea tu correo (el repo usa `firma-boveda`):

```
firma-boveda namespaces="git" ssh-ed25519 AAAA… firma boveda
```

Es público: una clave pública solo sirve para comprobar firmas. Está en
[`empaquetado/allowed_signers`](../empaquetado/allowed_signers), con su huella en el README («La firma de las
versiones»), para que quien instala compruebe la etiqueta ([`INSTALAR.md`](INSTALAR.md)). La instalación lo
copia a `/etc/boveda/allowed_signers` y desde entonces solo acepta esa clave. Si cambias de clave, cambian el
fichero y la huella del README en el mismo commit, y `tests/test_firmantes.py` lo comprueba.

En GitHub, un **ruleset** que proteja las etiquetas `v*` y `motor-v*` (paso 9.5): que solo tú puedas
crearlas y que nadie pueda moverlas ni borrarlas.

## Cada versión

1. En el portátil, con el repo al día, revisa lo que vas a firmar: `git log` y el diff desde la
   etiqueta anterior. La versión de `pyproject.toml` tiene que coincidir con la etiqueta.
2. Firma y sube:

   ```bash
   git tag -s v0.2.0 -m "boveda 0.2.0" <commit>
   git push origin v0.2.0
   ```

3. Comprueba la firma contra el fichero de firmantes, no contra tu configuración. Este repo no trae ninguno: usa
   el que fija la instalación (`/etc/boveda/allowed_signers`) o crea uno con tu línea pública, la misma que
   fijaste al instalar (`firma-boveda namespaces="git" ssh-ed25519 AAAA… firma boveda`):

   ```bash
   git -c gpg.ssh.allowedSignersFile=/ruta/a/allowed_signers verify-tag v0.2.0
   ```

   Tiene que decir `Good "git" signature for firma-boveda`. Si dice `Good "git" signature with … key` y
   `No principal matched`, la firma es buena pero el fichero no estaba: la comprobación no está completa.

## La versión mínima segura

Cada versión declara en `empaquetado/version-minima` la versión más antigua a la que se puede volver desde la web.
Desde la web solo se instala o se vuelve a versiones **iguales o superiores** a ese suelo; por debajo, solo desde la
consola del CT.

**Regla de publicación:** toda versión que arregle un fallo de seguridad sube `empaquetado/version-minima` a sí misma
antes de firmarse. Si no, una web comprometida podría volver a la versión vulnerable, que sigue instalada y firmada
(N-C1 de la tercera revisión).

**Cómo se marca «arregla seguridad».** En `CHANGELOG.md`, dentro de la sección de la versión (`## X.Y.Z ...`), una línea
**exacta** `Seguridad: sí` o `Seguridad: no`, sin viñeta, sin negrita y con la tilde. Es obligatoria en cada versión
posterior a la 0.3.0: una versión sin ella no cumple. El integrador la pone al cerrar cada versión.

- `Seguridad: sí` → `empaquetado/version-minima` tiene que ser `vX.Y.Z` de esa misma versión.
- `Seguridad: no` → la mínima puede ser una anterior, pero no por debajo de la última versión con `Seguridad: sí`
  (desde la 0.9.5; antes la mínima era siempre la propia versión).
- Dos líneas exactas en una sección no cumplen.
- Cualquier línea del CHANGELOG que empiece por «Seguridad» y no sea exactamente una de las dos (`- Seguridad: sí`,
  `**Seguridad: sí**`, `Seguridad: si`, `seguridad: sí`, `Seguridad: parcial`…) hace fallar la regla. No se puede saltar con
  una errata.

Antes de etiquetar, comprueba: ¿arregla algo de seguridad? Entonces la mínima es esta misma versión. La CI lo comprueba
con `tests/test_031_ayudante.py` y `tests/test_031_cierre.py` (la regla está en `tests/regla_version_minima.py`): que la
mínima tenga forma `vX.Y.Z`, que no sea posterior al `pyproject.toml`, que cada versión posterior a la 0.3.0 lleve su línea,
y que con `Seguridad: sí` sea la propia versión.

## Qué fija la etiqueta

- El código del motor y de la web.
- `requirements.lock`: cada dependencia con su versión exacta y sus hashes. Se regenera con
  `uv pip compile pyproject.toml --generate-hashes --universal --python-version 3.11 -o requirements.lock`
  y `tests/test_dependencias.py` comprueba que cuadra con `pyproject.toml`. El instalador del paso 8
  instalará con `pip install --require-hashes --no-deps`: así la firma cubre también lo que se
  descarga.
