# Rotación y revocación de claves

Este documento dice cómo se cambia cada clave de la bóveda y cómo se quita la anterior. Cada procedimiento
tiene una comprobación al final y una vuelta atrás. Lo que el código hace solo, lo que hay que hacer a
mano y lo que todavía no tiene procedimiento están marcados.

Ningún paso lleva valores secretos. Las rutas son las de la instalación por defecto (`/etc/boveda`,
`/var/lib/boveda`); si `BOVEDA_ESTADO` o las rutas de `boveda.env` cambian, cambian también aquí.

Las pruebas que ensayan la rotación de la clave de firma de los nodos y del firmante de las versiones están en
`tests/test_rotacion.py`, con claves desechables. Las de las órdenes de 0.3.1 (`rotar-firma`, `huellas regenerar`, `kit
--salida`) están en `tests/test_nodos_config.py`, `tests/test_031_consola.py` y `tests/test_031_cierre.py`; las de
`instalar_nodo.py` (`--anadir-firmante`, `--reemplazar-firmante`, `--retirar-clave-ssh`), en `tests/test_031_nodo_rotacion.py`.

## 0. Antes de rotar cualquier cosa

1. Copia del estado de la bóveda (`BOVEDA_ESTADO`), en un sitio que no sea la misma máquina. Incluye
   `firma-nodos.age`, `firma-nodos.pub` y `series-nodos.json`. Sin `series-nodos.json`, la serie vuelve a
   empezar desde la hora actual (ver §2.4).
2. Copia de los ficheros de la consola que se van a editar a mano: `/etc/boveda/allowed_signers`,
   `/etc/boveda/orden-forzada-firmante` y `authorized_keys` de root en cada nodo.
3. Anota el motivo y la fecha. Una rotación por sospecha de compromiso no espera a un momento tranquilo.

### 0.1 Con qué usuario se lanza cada orden

El estado (`BOVEDA_ESTADO`) es del usuario `boveda`. Las órdenes que lo escriben se niegan si las lanza otro euid, root
incluido: dejarían ficheros de root que la web no puede leer ni escribir. El mensaje de la negativa dice la forma exacta.
Las variables de `/etc/boveda/boveda.env` pasan con `runuser -m`.

| Orden | Usuario | Forma |
|---|---|---|
| `boveda nodos rotar-firma` | `boveda` (se niega si no) | `set -a; . /etc/boveda/boveda.env; set +a` y luego `runuser -u boveda -m -- /opt/boveda/actual/venv/bin/boveda nodos rotar-firma …` |
| `python -I -B -m boveda.pasos_recuperacion huellas regenerar` | `boveda` (se niega si no) | `runuser -u boveda -m -- /opt/boveda/actual/venv/bin/python -I -B -m boveda.pasos_recuperacion huellas regenerar` |
| `python -I -B -m boveda.pasos_recuperacion kit --salida CARPETA` | `boveda` (se niega si no) | `runuser -u boveda -m -- /opt/boveda/actual/venv/bin/python -I -B -m boveda.pasos_recuperacion kit --salida /var/tmp/boveda-kit` |
| `instalar_nodo.py` (`--anadir-firmante`, `--reemplazar-firmante`, `--retirar-clave-ssh`) | `root`, **en el nodo** | `python3 -I <fuente>/boveda/conectores/instalar_nodo.py …`, con la copia de §0.2 |
| `boveda nodos configurar`, `cifrar-pendiente`, `reabrir kit`, `retomar nodos` | `boveda` (todavía **sin** la guarda: ver §5) | igual que `rotar-firma` |

`CARPETA` de `kit --salida` tiene que ser escribible por `boveda` y estar fuera del repo de datos y del estado. Por
ejemplo: `install -d -m 0700 -o boveda -g boveda /var/tmp/boveda-kit`. Al acabar, como root, el kit se mueve a sitio seguro
y se borra la carpeta. La identidad llega por `SOPS_AGE_KEY_FILE` (legible por `boveda`) o se pide la frase sin eco en la
terminal.

### 0.2 La copia verificada de `instalar_nodo.py` (en un incidente)

Las órdenes de los nodos (§2.2, §3.4) corren desde una copia del código que el propio nodo ha verificado. El guion de
arranque lo hace solo y borra la copia al salir (`empaquetado/arranque-proxmox.sh`, función `nodo_fuente`). En un
incidente, a mano, como root en el nodo, con el firmante FIJADO de la instalación (el `/etc/boveda/allowed_signers` del
CT, copiado al nodo; no el que se descargue de nuevo):

```bash
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
git_nodo() {
  GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 git \
    -c core.fsmonitor=false -c core.hooksPath=/dev/null -c transfer.fsckObjects=true \
    -c gpg.program=/bin/false -c gpg.format=ssh -c gpg.ssh.program=ssh-keygen \
    -c "gpg.ssh.allowedSignersFile=$FIRMANTE" "$@"
}
git_nodo clone --quiet --no-checkout --template= ORIGEN "$T/fuente"    # ORIGEN: el repo, o un git bundle de la etiqueta
salida=$(git_nodo -C "$T/fuente" verify-tag -v refs/tags/vX.Y.Z 2>&1)
grep -q '^Good "git" signature' <<<"$salida" || { echo "etiqueta no verificada: no seguir"; exit 1; }
mkdir "$T/nodo"
git_nodo -C "$T/fuente" archive --format=tar refs/tags/vX.Y.Z \
  boveda/conectores/instalar_nodo.py boveda/conectores/orden_forzada.py | tar -x -C "$T/nodo"
python3 -I "$T/nodo/boveda/conectores/instalar_nodo.py" …   # la orden que toque, con las mismas opciones
```

Si la etiqueta no verifica, no se sigue: la copia de `$T` no sirve. `vX.Y.Z` es la versión instalada en la bóveda
(`/opt/boveda/actual`).

Las copias del servidor `copias` **no** llevan `pimienta-huellas` ni `/var/lib/boveda/.ssh` (exclusiones del guion de
arranque). La pimienta va en el kit de recuperación cifrada (§4.1). La clave SSH de los nodos no tiene copia: si se
pierde, se regenera y se instala de nuevo (§3).

---

## 1. El firmante de las versiones

Es la clave SSH con la que se firman las etiquetas `vX.Y.Z` (`docs/FIRMA.md`). Su clave pública está en
`/etc/boveda/allowed_signers` de cada instalación, y el instalador verifica cada versión contra ese fichero.
Ese fichero es **el ancla**: no está dentro del artefacto firmado, así que una etiqueta no puede añadir una clave
a sí misma. Solo se cambia desde la consola de la instalación. El instalador se niega a cambiarlo
(`instalar.sh --firmantes` solo lo acepta si es idéntico al fijado) y la web lo muestra de solo lectura.

### 1.1 Desde el principio: una clave de reserva

Cuanto antes, y en todo caso antes de la siguiente instalación de producción, crea una segunda clave de firma,
**offline**, y guárdala aparte de la principal (otra máquina o un medio sin conexión). Es el seguro contra la pérdida
del portátil.

Con llave física, mejor (`ed25519-sk`, como en `docs/FIRMA.md`). Sin ella:

```bash
ssh-keygen -t ed25519 -C "firma boveda reserva" -f ~/.ssh/firma_boveda_reserva
ssh-keygen -lf ~/.ssh/firma_boveda_reserva.pub     # anota la huella
```

Comprobación: la huella anotada coincide con `ssh-keygen -lf` del `.pub` que guardaste.

Fija las dos claves en el mismo fichero, una línea por clave, la primera vez:

```
principal@ejemplo namespaces="git" ssh-ed25519 AAAA… principal
reserva@ejemplo namespaces="git" ssh-ed25519 AAAA… reserva
```

```bash
sudo ./empaquetado/instalar.sh --version vX.Y.Z --firmantes allowed_signers   # producción, la primera vez
```

Comprobación: `git -c gpg.format=ssh -c gpg.ssh.allowedSignersFile=allowed_signers verify-tag vX.Y.Z` acepta la etiqueta, y lo
mismo con una etiqueta firmada por la reserva. Las pruebas `test_dos_claves_en_allowed_signers_aceptan_las_etiquetas_de_cualquiera`
y `test_etiqueta_de_una_clave_ajena_no_pasa_con_dos_firmantes` lo cubren con `--prefijo`.

Si el instalador ya fijó un firmante distinto, no se puede añadir la reserva desde el instalador. Eso es
un paso de consola (§1.4).

### 1.2 Pérdida o robo de la clave principal

1. **Deja de firmar con la principal.** Firma con la reserva lo siguiente que haya que publicar
   (`git tag -s`, con `user.signingkey` apuntando a la reserva).
2. **Revisa lo firmado desde la fecha del riesgo.** `git verify-tag` sobre cada `vX.Y.Z` posterior a esa fecha. Si
   hay una etiqueta que no reconoces, no se instala y se trata como un incidente.
3. **En la consola de cada instalación** (cada CT de la bóveda), quita la línea de la principal de
   `/etc/boveda/allowed_signers`. Deja la de la reserva. Es un paso manual como root; el instalador no lo hace.
4. **Comprueba** con una etiqueta firmada por cada clave:

   ```bash
   git -c gpg.format=ssh -c gpg.ssh.allowedSignersFile=/etc/boveda/allowed_signers verify-tag vX.Y.Z   # firmada por la reserva: pasa
   git -c gpg.format=ssh -c gpg.ssh.allowedSignersFile=/etc/boveda/allowed_signers verify-tag vA.B.C   # firmada por la principal: falla
   ```

   La prueba `test_quitar_la_principal_del_fijado_revoca_sus_etiquetas` hace esta comprobación con el
   instalador.

5. **Crea una reserva nueva** en cuanto la anterior se haya usado para firmar. Repite §1.1 con la nueva, y
   añádela a `allowed_signers` con el paso de §1.4.

**Vuelta atrás:** restaura `allowed_signers` desde la copia del paso 0. Si lo escribiste mal y ninguna clave
verifica, el instalador se niega a instalar cualquier versión, pero la versión que corre sigue en marcha: un
fallo cerrado, no una caída.

**Lo que este procedimiento no limpia.** Una etiqueta maliciosa ya instalada en una máquina se queda instalada.
Quitar la clave impide instalar más versiones de esa clave, no deshacer las que ya están. Para bajar, hace
falta la consola (`boveda-ayudante volver vX.Y.Z`), y solo a una versión ya instalada y verificada.

### 1.3 Si la principal se queda sin usar (sin pérdida)

Se retira igual que en §1.2, pasos 3 y 4, cuando ya no hay etiquetas que firmar con ella. Se anota la
fecha. No se vuelve a usar.

### 1.4 Añadir o quitar una clave en la consola

`instalar.sh` no cambia un firmante fijado. Para añadir o quitar, edita `/etc/boveda/allowed_signers` a mano, como
root, dejando el fichero con permisos 0644 y propietario root. Después ejecuta §1.2, paso 4.

> **Pendiente de código:** no hay orden que añada una clave con su comprobación. Hoy es un paso manual.

---

## 2. La clave de firma de las configuraciones de nodo

La bóveda firma la configuración de cada nodo (`boveda nodos configurar`, verbo `configurar` de la orden
forzada). El nodo acepta una configuración si la firma es de su firmante fijado, cabe en sus límites duros y
su `serie` es mayor que la instalada.

Ficheros:

| Dónde | Qué | Quién lo cambia |
|---|---|---|
| bóveda, `BOVEDA_ESTADO/firma-nodos.age` | la clave privada, cifrada para la identidad y para la de rescate | `cifrar-pendiente` (una vez); `boveda nodos rotar-firma` (§2.2) |
| bóveda, `BOVEDA_ESTADO/firma-nodos.pub` | la clave pública | igual |
| bóveda, `BOVEDA_ESTADO/series-nodos.json` | el contador de cada nodo | la bóveda, en cada envío |
| nodo, `/etc/boveda/orden-forzada-firmante` | una línea `boveda-nodos <tipo> <clave>` por firmante | `instalar_nodo.py --anadir-firmante` / `--reemplazar-firmante`, como root en el nodo |

### 2.1 Cómo se conserva el contador

La serie de cada envío es `max(última serie + 1, milisegundos desde 1970)`. Se guarda en
`series-nodos.json`. Por eso:

- **Rotar la clave no toca el contador.** Lo que cambia es la clave; el fichero de series sigue con sus
  valores. Nunca se borra ni se pone a cero al rotar.
- El nodo solo exige que la serie sea mayor que la instalada. Una configuración firmada con la clave nueva
  y una serie mayor se acepta; una firmada con la vieja se rechaza por la firma, aunque su serie sea mayor
  (`test_rotacion_de_la_clave_de_firma_del_nodo`).

### 2.2 Rotar la clave de firma del nodo

**Orden de consola (0.3.1), como `boveda` (§0.1):**

```bash
set -a; . /etc/boveda/boveda.env; set +a
runuser -u boveda -m -- /opt/boveda/actual/venv/bin/boveda nodos rotar-firma --datos <repo de datos> \
  --destinatario <clave pública de la identidad> --destinatario <clave pública del rescate>
```

`--datos` (o `BOVEDA_DATOS`) es el repo de datos: de él salen las claves de la instalación. Cada destinatario tiene que ser
una de ellas; una clave ajena se rechaza sin tocar nada. Cada intento queda en la auditoría (`rotar-firma` con la huella, o
`rotar-firma-rechazada` con el motivo).

Hace, en una sola orden, lo que antes eran los pasos 1 a 3 de este procedimiento: genera la clave nueva dentro de
`/dev/shm` (tmpfs, 0600, en una carpeta propia que se borra al acabar, también si falla), la cifra para la identidad y la
de rescate, copia la vieja **cifrada** a `BOVEDA_ESTADO/firmas-retiradas/<sello>/` (con su `firma-nodos.pub`), y pone la
nueva como `firma-nodos.age`. No pide la identidad (solo las claves públicas) y no toca `series-nodos.json`: el contador
no se rota. Imprime la pública nueva **y su huella** (`SHA256:…`). Si falla antes de escribir, la clave activa no cambia.
Entre la escritura de `firma-nodos.pub` y la de la clave hay una ventana: un corte ahí deja la pública nueva con la clave
vieja. Se repite la orden con los mismos destinatarios; la clave vieja queda archivada cifrada en `firmas-retiradas/`.

Comprobación: `firma-nodos.age` ha cambiado; `firmas-retiradas/<sello>/firma-nodos.age` es **igual** que el
`firma-nodos.age` de antes (la copia del paso 0 lo confirma); la huella impresa es la que da
`ssh-keygen -lf BOVEDA_ESTADO/firma-nodos.pub`; y no queda ninguna clave en claro en `BOVEDA_ESTADO` ni en `/dev/shm`.

Después de rotar, **regenera el kit de recuperación** (§4.2): el kit lleva `firma-nodos.age`, y el de antes tiene la clave
vieja.

Secuencia completa, en orden. Los pasos 1 a 3 son la orden de la bóveda; el 4 a 7 se hacen después. Cada nodo se
toca con la copia de §0.2:

- **Bóveda:** `boveda nodos rotar-firma` (pasos 1 a 3).
- **Nodo (root, desde la copia verificada):** `instalar_nodo.py --anadir-firmante` (paso 4).
- **Bóveda:** `boveda nodos configurar` con la clave nueva (paso 5).
- **Nodo (root):** `instalar_nodo.py --reemplazar-firmante` (paso 6).
- **Bóveda:** el borrado de la vieja (paso 7).


4. **Fija la clave pública nueva en el nodo, con solape.** Como root, en el nodo, desde la copia verificada del
   código (la misma que usa el guion de arranque):

   ```bash
   python3 -I <fuente>/boveda/conectores/instalar_nodo.py --anadir-firmante <nueva.pub>
   ```

   `--anadir-firmante` suma la clave a las que hay y no toca nada más: los límites, la configuración, su serie y
   `authorized_keys` quedan como estaban. Si la clave ya está, no escribe. Durante el solape el fichero tiene
   **dos líneas** (la vieja y la nueva), y `ssh-keygen -Y verify` acepta lo firmado por cualquiera de las dos
   (`test_solape_con_dos_firmantes_en_el_nodo`). Sin esa opción, `instalar_nodo.py` **se niega** a cambiar un firmante
   fijado (`ya hay otro firmante fijado en este nodo`). Las dos opciones de firmante son explícitas y dejan rastro en
   syslog (`auth`, etiqueta `instalar_nodo`), con huellas y sin contenido.

   Comprobación: `ssh-keygen -lf <nueva.pub>` tiene que dar **la huella que imprimió `rotar-firma`**. Si no coinciden,
   para: la clave que vas a fijar no es la que firma. El nodo sigue aceptando configuraciones firmadas con la clave vieja,
   y la nueva aún no se ha probado.

5. **Envía una configuración firmada con la nueva.** `boveda nodos configurar NODO --host … --clave … --known-hosts …`
   (sin `--solo-mostrar`). La respuesta debe ser `serie N huella H`, con N mayor que la última.

   Comprobación: el registro del nodo tiene la línea `op=configurar … resultado=ok serie N`.

6. **Quita la clave vieja del nodo.** Como root, en el nodo:

   ```bash
   python3 -I <fuente>/boveda/conectores/instalar_nodo.py --reemplazar-firmante <nueva.pub>
   ```

   El firmante queda SOLO con la nueva; los límites y la serie no se tocan. Lo firmado con la vieja ya no se acepta
   (comprobado en `test_rotacion_de_la_clave_de_firma_del_nodo`). Exige que la nueva ya esté en el firmante
   (paso 4, el solape): sin ella, la orden se niega y no cambia nada.

   Comprobación: un envío firmado con la clave vieja (si conservas una copia para esta prueba, en una
   configuración de prueba) devuelve «firma no válida».

7. **Retira la clave vieja.** Borra `BOVEDA_ESTADO/firmas-retiradas/<sello>/` y la copia de seguridad de la vieja, o
   guárdala solo si la política lo exige. Una clave de firma retirada no debe quedar utilizable. La orden no la borra:
   el paso es tuyo, cuando el nodo ya no acepte la vieja (paso 6).

   Comprobación: `ls BOVEDA_ESTADO/firmas-retiradas/` ya no lista la carpeta del sello.

**Vuelta atrás.** Antes del paso 6, copia `firmas-retiradas/<sello>/firma-nodos.age` (y `firma-nodos.pub`) de vuelta a
`BOVEDA_ESTADO/`, quita la línea nueva del firmante del nodo (`instalar_nodo.py --reemplazar-firmante <vieja.pub>` si ya
no hay otra en el firmante, o `--anadir-firmante <vieja.pub>` para volver a tener las dos), y la bóveda vuelve a firmar
con la clave vieja. El contador no se revierte.

### 2.3 Si la clave de firma se compromete

Quien tenga la clave privada puede firmar configuraciones dentro de los límites duros del nodo: los CT y las
raíces que la configuración del nodo permite (no la lista negra, que es fija). Prioridad:

1. Rota (§2.2). Los pasos 4 y 6 no pueden esperar: el solape debe durar lo mínimo.
2. Revisa en cada nodo `/etc/boveda/orden-forzada.json` y el registro (`op=configurar`) desde la fecha del
   riesgo. Una configuración con una serie que no reconoces es un incidente.
3. Revisa los destinos que esa configuración toca: los ficheros de `cts` y `nodo_ficheros`.

### 2.4 Si se pierde el estado (`series-nodos.json`)

La bóveda vuelve a la serie `milisegundos desde 1970` de ahora. Eso es un reloj que va hacia delante: la
serie nueva es mayor que cualquiera anterior, y los nodos la aceptan. Es seguro, no se puede volver atrás, y
no hay que tocar el nodo.

Hay un caso que **no** queda cubierto: si se pierde ese fichero **y** el reloj de la bóveda va atrasado
respecto a la última configuración enviada, la serie nueva puede ser menor que la instalada. El nodo la
rechaza hasta que el reloj pase de esa serie. No es una brecha; es un bloqueo. Lo fija
`test_sin_estado_y_con_el_reloj_atrasado_la_serie_puede_bajar`.

Qué hacer: no edites la serie instalada en el nodo. Corrige el reloj de la bóveda (NTP) y espera, o envía
desde una máquina con la hora correcta.

### 2.5 Si se pierde la clave (`firma-nodos.age`) y no el estado

Se rota (§2.2). Mientras tanto, los nodos siguen aceptando las configuraciones firmadas con la clave que
tienen fijada, pero la bóveda no puede firmar nuevas hasta que la clave esté cifrada otra vez.

---

## 3. La clave SSH de los nodos

La bóveda entra a cada nodo con una clave SSH (`/var/lib/boveda/.ssh/id_ed25519_nodos`). En el nodo, su línea
de `authorized_keys` de root tiene `command=` (la orden forzada), `restrict` y `from="<IP de la bóveda>"`. La clave
privada está en claro en el disco del CT, con permisos 0600, y excluida de las copias. `docs/MODELO-DE-AMENAZAS.md`
dice qué protege cada límite y qué no.

### 3.1 Generar la clave nueva

En el CT de la bóveda, como el usuario de la bóveda:

```bash
ssh-keygen -t ed25519 -N '' -C boveda-nodos -f /var/lib/boveda/.ssh/id_ed25519_nodos_nueva
chmod 0600 /var/lib/boveda/.ssh/id_ed25519_nodos_nueva
```

Comprobación: la clave pública tiene una sola línea `ssh-ed25519 …`.

### 3.2 Instalarla en el nodo

En el nodo, como root, desde la copia verificada del código (el mismo procedimiento que el guion de arranque):

```bash
python3 -I <fuente>/boveda/conectores/instalar_nodo.py --nodo <nombre> --clave-pub <nueva.pub> \
    --ip-boveda <IP del CT> --ct <CT>[,…] --raices <raíces>
```

El instalador **añade** la línea de la clave nueva (con `command=`, `restrict` y `from=`). **No quita** la vieja:
`test_instalar_nodo_con_clave_ssh_nueva_no_retira_la_vieja` lo fija así. Las dos claves funcionan a la vez
hasta el paso 3.4.

Comprobación: `authorized_keys` tiene dos líneas con `command=`, una por clave. La huella de la clave vieja es la de
`ssh-keygen -lf <vieja.pub>`; la usarás en §3.4.

### 3.3 Probarla

Desde el CT, con la clave nueva, una petición de solo lectura a un nodo (por ejemplo, la configuración con
`boveda nodos configurar … --solo-mostrar` no envía nada; para probar la conexión hace falta un envío
real, que es válido porque lleva la misma configuración con una serie nueva).

Comprobación: la respuesta es `serie N huella H`.

### 3.4 Retirar la vieja

Como root, en el nodo, desde la copia verificada del código:

```bash
python3 -I <fuente>/boveda/conectores/instalar_nodo.py --retirar-clave-ssh SHA256:<huella de la vieja>
```

Quita de `authorized_keys` de root **solo** las líneas de la orden forzada de la bóveda (con `command=` exacto) cuya
**primera** clave tiene esa huella (la forma es `SHA256:` seguido de 43 caracteres, la de `ssh-keygen -lf`). Una clave
ajena, una línea sin ese `command=` y un comentario que cite la clave no se tocan. Las demás líneas, comentarios incluidos,
quedan como estaban. Si ninguna línea tiene esa huella, se niega y no escribe nada. Si quitarla dejaría el fichero sin
ninguna clave, también se niega. En Proxmox `/root/.ssh/authorized_keys` es un enlace a
`/etc/pve/priv/authorized_keys`: el programa escribe en ese destino, y solo si el enlace apunta literalmente a él; el
enlace queda como está. Queda en syslog. A mano sigue valiendo lo mismo: editar el destino, no el enlace.

Comprobación: `ssh -i <vieja>` falla con «Permission denied», y `ssh -i <nueva>` sigue funcionando.

### 3.5 Limpieza

Borra la clave privada vieja del CT y de la copia de seguridad. No se guarda una clave SSH de un nodo que ya no
la acepta.

**Vuelta atrás.** Antes del paso 3.4, la clave vieja funciona: basta con dejar la configuración tal cual y
volver a la vieja en el CT. Después del paso 3.4, restaura la línea de la vieja desde la copia que tomaste
antes de editar.

---

## 4. La pimienta y la identidad

### 4.1 La pimienta de las huellas

`BOVEDA_PIMIENTA` (por defecto `/var/lib/boveda/pimienta-huellas`, 0600) es la clave HMAC con la que se calculan
las huellas de los secretos (`vault/huellas.json`, en el repo de datos). Con ella, quien tenga el repo no puede
probar valores candidatos contra las huellas. No es un secreto de cifrado: los valores siguen cifrados con la
identidad.

Se guarda en el kit de recuperación (`pimienta-huellas.age`, cifrada para la identidad y para la de rescate)
y está excluida de las copias del servidor `copias`.

**Si se pierde:** no hay pérdida de datos. Las huellas se regeneran desde los valores, que se abren con la identidad.
La web las regenera después de cada escritura, y la orden `huellas regenerar` (paso 3) lo hace a mano, sin escribir
ningún valor.

**Si se compromete (procedimiento ensayado, 0.3.1):**

1. Guarda una copia de la pimienta vieja **fuera de la máquina**, por si hay que comparar huellas antiguas. Si está
   comprometida, no la uses para nada más.
2. Quita la vieja y genera una nueva de 0600 en la ruta de `BOVEDA_PIMIENTA` (el paso de la pimienta del asistente no
   pisa una existente):

   ```bash
   umask 077 && python3 -c 'import secrets; print(secrets.token_hex(32))' > "$BOVEDA_PIMIENTA"
   ```

3. Regenera las huellas con la pimienta nueva, como `boveda` (§0.1). La orden descifra con la identidad, **sin escribir
   ningún valor**:

   ```bash
   set -a; . /etc/boveda/boveda.env; set +a
   runuser -u boveda -m -- /opt/boveda/actual/venv/bin/python -I -B -m boveda.pasos_recuperacion huellas regenerar
   ```

   La identidad llega por `SOPS_AGE_KEY_FILE` (legible por `boveda`) o, si no está, se pide la frase sin eco y no se guarda.
   Solo funciona con un repo de datos que la bóveda creó (su registro en el diario, no la marca de `boveda.yaml`), con el
   HEAD que la bóveda escribió, con el cerrojo del motor libre (si la web tiene una operación en curso, se niega) y sin
   ejecutar hooks ni configuración global o del sistema. Si algo de eso falla, no escribe nada.

   Límite: quien pueda escribir en `BOVEDA_ESTADO` (el uid `boveda`, o root) puede falsificar el diario que comprueba la
   orden. Eso ya es control total de la bóveda, no un hueco nuevo (`docs/MODELO-DE-AMENAZAS.md`, §5).

   Comprobación: el commit nuevo de `BOVEDA_DATOS` toca **solo** `vault/huellas.json` (`git show --stat HEAD`); la orden
   imprime «commit …», y el diario de la bóveda lo tiene como HEAD propio. Si vuelves a lanzarla sin cambios, dice «nada
   que confirmar» y no hace commit.

Las huellas viejas que quedan en el historial siguen siendo comprobables por quien tenga la pimienta vieja. Como las
huellas solo detectan secretos ya escritos en otro sitio, el riesgo es bajo, pero hay que decirlo.

### 4.2 La identidad (`humano.age`) y la clave de rescate

- `humano.age` es la identidad age cifrada con una frase (scrypt, `boveda-crear-identidad`). La frase no se guarda.
- La clave de rescate es una identidad age que se enseña **una vez** al crear la bóveda. No se guarda en la
  máquina. Es la segunda clave a la que están cifrados los secretos (`.sops.yaml`) y la pimienta.

**Si se pierde la frase pero se conserva la clave de rescate:** los secretos siguen abiertos con la de
rescate. Hay que cambiar la identidad (abajo), porque la frase ya no sirve para nada. Hoy no hay orden de
consola que haga el cambio de identidad completo; el procedimiento es:

1. Genera una identidad nueva y guárdala cifrada con una frase nueva:
   `age-keygen | boveda-crear-identidad <ruta nueva>`.
2. En el repo de datos, cambia los destinatarios de `.sops.yaml` por la clave pública nueva y la de rescate.
3. Para cada fichero cifrado, `sops updatekeys` con la identidad que aún abre (la de rescate). Un commit por
   tanda.
4. Comprueba: `sops -d` de un fichero con la identidad nueva abre, y con la vieja no abre el commit nuevo.
5. Retira `humano.age` viejo cuando el commit esté en la rama principal.

**Lo que no se arregla con esto:** los commits anteriores siguen cifrados para la identidad vieja. Quien tenga
la vieja y el historial abre lo que había. Si la identidad vieja se ha comprometido, **los secretos también
se rotan**, no solo su cifrado.

**Kit de recuperación tras el cambio:** el kit (`boveda-kit-recuperacion-*.tar`) se genera una vez desde el asistente.
Después de cambiar la identidad o la pimienta, el kit que tienes contiene la identidad vieja y no sirve para abrir el
repo nuevo. Se regenera por consola, con la bóveda instalada:

```bash
set -a; . /etc/boveda/boveda.env; set +a
install -d -m 0700 -o boveda -g boveda /var/tmp/boveda-kit
runuser -u boveda -m -- /opt/boveda/actual/venv/bin/python -I -B -m boveda.pasos_recuperacion kit --salida /var/tmp/boveda-kit
```

La identidad llega por `SOPS_AGE_KEY_FILE` (legible por `boveda`) o se pide la frase sin eco. La orden **verifica el kit antes de escribirlo**:
la identidad tiene que abrir la pimienta del kit y dar la pimienta de disco; `humano.age` y, si existe,
`firma-nodos.age` tienen que ser los de disco. Si algo no cuadra, no sale ningún fichero. Sale a `CARPETA`, que no puede
estar dentro del repo de datos ni del estado. Tiene las mismas garantías que el del asistente: tar sin compresión, miembros
0600, `LEEME.txt`, nada de su contenido en logs ni en la auditoría (solo consta `kit-regenerado`). No sobrescribe un kit del
mismo día. No marca el kit del asistente (`kit-recuperacion.json`): eso es de la instalación.

La clave de rescate **no** está en el kit, como antes. Guarda el kit nuevo y retira el anterior cuando el repo nuevo esté
en la rama principal.

**Si se pierden la frase y la clave de rescate a la vez:** el repo no se abre. No hay recuperación posible
desde la bóveda. Por eso la clave de rescate se guarda fuera de la máquina, en dos sitios, y se comprueba al
menos una vez al año con `age -d` sobre una copia.

**Si se compromete la frase (no el fichero):** cambia la identidad como arriba. La frase sola no abre nada sin
`humano.age`, así que el riesgo es el fichero y la frase juntos.

---

## 5. Huecos conocidos (resumen)

Lo que este documento marca como manual o pendiente, y por qué. Las filas marcadas «0.3.1» están cubiertas por una orden
con pruebas; el resto sigue a mano.

| Hueco | Dónde | Consecuencia |
|---|---|---|
| No hay orden para añadir una clave a `allowed_signers` | §1.4 | es una edición manual como root |
| Rotar la clave de firma de los nodos | §2.2 | **0.3.1:** `boveda nodos rotar-firma` (pasos 1 a 3) y `instalar_nodo.py --anadir-firmante` / `--reemplazar-firmante` en el nodo (pasos 4 y 6). Quedan a mano el 5 (envío, que ya es una orden) y el 7 (borrado) |
| Huellas con la pimienta nueva | §4.1 | **0.3.1:** `huellas regenerar`, sin valores, con commit propio |
| Órdenes de consola sin la guarda del dueño (`cifrar-pendiente`, `nodos configurar`, `reabrir kit`, `retomar nodos`) | §0.1 | **0.3.2:** solo `rotar-firma`, `huellas regenerar` y `kit --salida` se niegan como otro usuario; las demás se lanzan como `boveda` a mano |
| Kit de recuperación tras cambiar la identidad o la pimienta | §4.2 | **0.3.1:** `kit --salida`, verificado antes de escribir. El cambio de identidad en sí sigue a mano |
| Quitar una clave SSH vieja de `authorized_keys` de root | §3.4 | **0.3.1:** `instalar_nodo.py --retirar-clave-ssh <huella>`, solo esa línea |
| Escritura en `/etc/pve/priv/authorized_keys` (pmxcfs) probada solo con dobles | §3.2, §3.4 | sin quórum real, el fallo se ve con el mensaje de `instalar_nodo.py` y se deshace lo escrito; falta probarlo en un nodo |
