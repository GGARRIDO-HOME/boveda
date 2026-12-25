# Diseño 0.9: root con permiso por máquina, catálogo de operaciones y avisos

Estado: **propuesta**, pendiente de revisión. Nada de esto está programado.

## Objetivo

Que la bóveda pueda hacer como root lo que hoy se hace a mano en cada máquina (claves SSH, ficheros fuera de las
carpetas de un programa, usuarios, servicios), **solo donde la persona lo permita** y con pasos de seguridad que un
intruso no tenga aunque haya entrado en la bóveda.

La bóveda es pública: lo descarga e instala cualquiera. Nada de este diseño puede depender del homelab de quien la
escribió (ni de su bot de Telegram, ni de su correo, ni de Proxmox). Cada instalación da de alta sus propios canales de
aviso.

## De dónde partimos

| Pieza | Qué hace hoy | Dónde |
|---|---|---|
| Límites del nodo | Qué CT, qué carpetas y qué usuarios SSH puede tocar la bóveda. Solo se amplían desde la consola del nodo | `/etc/boveda/orden-forzada-limites.json`, `docs/ORDEN-FORZADA.md` |
| Configuración firmada | La bóveda dice qué ficheros y servicios toca, dentro de los límites; el nodo comprueba la firma | `firma-nodos.age` (cifrada para la identidad), `orden_forzada.configurar` |
| Catálogo cerrado | La orden forzada solo ejecuta operaciones de una tabla, con argumentos validados; nunca una shell | `conectores/orden_forzada.py` |
| Claves SSH como secreto | Generar, entregar la privada (`clave_ssh`), autorizar la pública (`authorized_keys`), rotar sin dejar a nadie fuera | 0.7.3 |
| Modo libre de una máquina | La clave entra sin orden forzada: consola completa como ese usuario. Marcado en rojo | 0.7.1 |

Lo que el modelo de amenazas ya dice con franqueza (`docs/MODELO-DE-AMENAZAS.md` §3 y §5): la clave SSH de los nodos
está en claro en el CT de la bóveda, y mientras la bóveda está desbloqueada la identidad vive en la memoria del proceso.
**Quien tome el CT de la bóveda con la sesión abierta tiene la identidad y la clave de los nodos, sin necesitar la frase
ni el segundo factor.** Por eso el paso que protege el root no puede estar en el CT de la bóveda.

## La idea en una frase

El nivel de cada máquina lo fija la persona **en la máquina** (una vez, desde su consola). Dentro de un nivel «root»,
cada operación de root va firmada **por la passkey de la persona** y la comprueba **la propia máquina**, y cada una se
avisa por los canales que la persona haya dado de alta.

## 1. Niveles por máquina

En los límites de cada nodo o máquina, un nivel por objetivo (cada CT, cada VM, el propio nodo):

| Nivel | Qué puede la bóveda | Para qué |
|---|---|---|
| `lectura` | Inventario, explorar, leer lo que listan los límites, inventario de claves SSH | Ver qué hay antes de decidir |
| `secretos` | Lo de hoy: los ficheros de sus programas, dentro de sus carpetas, y reiniciar sus servicios | El valor por defecto, y el de todas las instalaciones de antes |
| `root` | Además, las operaciones del catálogo de root (§3), firmada cada una por la passkey (§2) | Claves SSH, ficheros del sistema, usuarios |

- Se fija desde la consola: `instalar_nodo.py --nivel 142=root --nivel 917=secretos --nivel nodo=lectura`. Sin
  `--nivel`, todo queda en `secretos`: una instalación de antes no cambia.
- **La bóveda no puede subirse el nivel.** Una configuración firmada que pida más de lo que dicen los límites se rechaza,
  como hoy (`comprobar_limites`). Bajar sí puede: la bóveda puede renunciar a root en una máquina desde la web.
- La página de cada máquina dice su nivel y, si no es el que hace falta para algo, la orden exacta para la consola.

## 2. Cada operación de root, firmada por la passkey

Lo que un intruso con el CT de la bóveda no tiene es **el dedo de la persona en su passkey**. Así que eso es lo que se
exige, y lo comprueba la máquina de destino, no la bóveda:

1. Al poner un objetivo en `root`, la consola de la máquina registra también **la parte pública de una o varias
   passkeys** de la persona (las de «Mi acceso»; la orden la da la web, con la huella para comprobarla). Queda en los
   límites, que solo se cambian desde la consola.
2. En la web, la persona pide una operación del catálogo («autorizar esta clave en `root@142`»). La bóveda vuelve a
   pedir la frase y prepara la orden: máquina, objetivo, operación, argumentos, huella del contenido, un número de un
   solo uso y una caducidad de 5 minutos.
3. El navegador pide a la passkey que firme **esa orden** (WebAuthn, con verificación del usuario: huella, PIN o cara).
   La pantalla del navegador enseña lo que se firma.
4. La máquina comprueba la firma de la passkey contra las públicas de sus límites, el origen, el contador (si la passkey lo lleva: las sincronizadas suelen ir a 0), la caducidad
   y que el número no se ha usado. Solo entonces ejecuta, y lo anota en su propio registro.

Qué consigue cada pieza:

| Quien tiene… | Puede hacer root |
|---|---|
| El CT de la bóveda, con la sesión abierta | No: le falta la passkey |
| La frase y la contraseña de la persona | No: le falta la passkey |
| La passkey, sin entrar en la web | No: le falta una sesión y la frase |
| Login, segundo factor (passkey) e identidad | Sí: es la persona (lo que aceptaste) |

Si se pierden todas las passkeys, el root se recupera desde la consola de cada máquina registrando otra. Los niveles
`lectura` y `secretos` no cambian: siguen sin passkey, como hoy.

## 3. El catálogo de root

Operaciones fijas, cada una con sus argumentos validados, su registro y, donde se puede, su forma de deshacerse. **No hay
una operación «ejecutar comando».**

| Operación | Qué hace | Deshacer |
|---|---|---|
| `claves_listar` (nivel `lectura`) | Por usuario: claves privadas de `~/.ssh` (solo huella y comentario) y líneas de `authorized_keys` (tipo, huella, comentario, opciones `from=`/`command=`). Nunca contenido | — |
| `clave_generar` | Genera una clave Ed25519 **en el destino**, para un usuario y una ruta; devuelve solo la pública. La privada no sale de esa máquina | Borrarla |
| `autorizar` / `desautorizar` | Añade o quita una línea en el `authorized_keys` de cualquier usuario, también root, con opciones (`from=`, `restrict`, `command=`). Las líneas de la bóveda llevan `boveda:<nombre>` | La inversa |
| `fichero_escribir` / `fichero_leer` | Cualquier ruta, con huella previa y copia, salvo las protegidas (abajo) | La copia previa |
| `servicio` | Reiniciar, parar o arrancar cualquier unidad de systemd | La inversa |
| `usuario` | Crear un usuario de sistema, bloquearlo o desbloquearlo. No borrar | La inversa |

**Lo que ni el root de la bóveda puede tocar**, para que el techo siga en la consola: los límites, el firmante, las
passkeys registradas, el propio receptor (`/etc/boveda`, `/usr/local/lib/boveda`) y la línea con la que la bóveda entra.
Esto es un freno a errores, **no una barrera**: el nivel `root` equivale a root completo. Escribir un fichero en
`/etc/cron.d` o una unidad de systemd ejecuta lo que sea como root, también lo que cambia los límites. Lo que protege es tu
firma: cada orden se firma una a una con la passkey, y antes de firmar se enseña entera, con el contenido del fichero
(auditoría 2026-12; hasta la 0.9.9 este documento prometía menos que root).

Con el catálogo, «crear una clave en el CT X y dar su pública a los CT que la necesiten» es:
`clave_generar` en X → la bóveda guarda la pública (un secreto de tipo ssh **sin privada**: «clave de fuera») →
`autorizar` en cada CT que deba aceptarla. Retirarla es `desautorizar` en cada uno y borrarla en X.

## 4. Avisos: canales que da de alta cada instalación

**Configuración → Avisos.** La persona da de alta uno o varios canales. Cada uno se comprueba al darlo de alta: la bóveda
manda un código y la persona lo escribe en la web.

| Canal | Qué pide | Notas |
|---|---|---|
| Correo | Servidor SMTP, puerto, usuario, contraseña, remitente y destinatario | La contraseña es un secreto más de la bóveda |
| Telegram | Token del bot y chat. La página explica cómo crear el bot con @BotFather y averiguar el chat, con un botón «Enviar prueba» | El token es un secreto más |
| Webhook | Una URL y, si hace falta, una cabecera. Envía un JSON fijo | Sirve para ntfy, Gotify, Discord, Slack, Matrix y lo que acepte un POST |

Qué se avisa:

- Cada operación de root: al pedirla (quién, qué, dónde) y su resultado.
- Una firma de passkey rechazada por una máquina, o una orden caducada o repetida.
- Una passkey nueva, un usuario nuevo, un inicio de sesión desde un sitio nuevo.
- Un nivel que cambió en una máquina (la bóveda lo ve en el inventario).
- Una rotación o una entrega que quedó a medias.

**Regla:** el nivel `root` no se puede usar hasta que haya al menos un canal comprobado. Sin canal, la web lo dice y no
deja pedir la operación.

Dónde se guarda el secreto de cada canal (decidido al hacer la 0.9.0): en el estado de la bóveda
(`avisos-secretos.json`, 0600), no en el vault. La comprobación nocturna avisa sin la sesión abierta, y la bóveda no
guarda la identidad abierta para un temporizador (D2); un inicio de sesión desde un sitio nuevo se avisa también
antes de desbloquear. Lo que da ese secreto es mandar mensajes por ese canal, nada más. Los envía un hijo del motor
(`boveda.motor.avisos`), con el secreto por stdin: la web sigue sin abrir conexiones.

Honestidad: los avisos los manda la bóveda. Un intruso en el CT de la bóveda puede callarlos, pero no puede hacer root
sin la passkey (§2). Lo que sí queda siempre es el registro de cada máquina, fuera del CT de la bóveda.

## 5. Qué no se protege

- **El root de la máquina** sigue pudiendo cambiar sus límites y sus passkeys. La barrera es para la bóveda, no para el
  operador de la máquina.
- **Una passkey robada junto con la sesión y la frase** es la persona.
- **El modo libre** sigue existiendo y sigue en rojo: en él no hay catálogo ni passkey.
- **Los avisos** dependen de que el canal funcione y de que la bóveda no esté tomada.
- **Lo que hace el root una vez hecho** (un fichero escrito, una clave autorizada) no se deshace solo: el catálogo da la
  operación inversa, y la copia previa de cada fichero queda en la máquina.

## 6. Fases

| Versión | Contenido |
|---|---|
| 0.9.0 | Avisos: canales (correo, Telegram, webhook) con comprobación y eventos de lo que ya existe (sesiones, passkeys, entregas y rotaciones a medias). La comprobación nocturna (A10). La clave de entrada de los nodos se rota desde la bóveda, avisando de cada cambio. **Hecha** |
| 0.9.1 | Niveles en los límites (`lectura`, `secretos`, `root`) y `claves_listar`: en «Claves SSH», quién entra dónde, cruzando huellas. **Hecha.** Renunciar a un nivel desde la web (la configuración firmada ya puede bajarlo) llega con el catálogo de la 0.9.3, que es cuando `root` empieza a servir |
| 0.9.2 | Passkeys registradas en la máquina y orden firmada por la passkey, comprobada por el receptor. Con passkeys registradas, cambiar la clave de entrada de un nodo también la pide. **Hecha.** Las passkeys de firma son aparte de las de entrar (valen en cualquier modo de acceso); un lote lleva varias órdenes para que una rotación sea un solo toque |
| 0.9.3 | El catálogo de root: claves, `authorized_keys` de cualquier usuario, ficheros, servicios, usuarios. «Clave de fuera». **Hecha.** Las operaciones se llaman `root_*` en el receptor. La clave de fuera se guarda en el estado (`claves-fuera.json`, solo la pública), no como secreto del vault: no es secreta y así generar una no pide publicar. Renunciar a un nivel desde la web, también aquí |
| 0.9.4 | Guía para partir una clave que entra en todo (como `control111_key`) en claves por uso, con el catálogo. **Hecha**: `docs/CLAVES-POR-USO.md` y la ayuda del aviso «Entra en N máquinas» |

Cada fase con sus pruebas y sus mutantes. Las del receptor, contra un `sshd` de verdad en la CI, como en la 0.7. La 0.9.1
y la 0.9.2 cambian el receptor: hay que volver a pegar la línea de instalación en cada nodo y máquina.

## Decisiones tomadas

- Catálogo de operaciones, no comandos libres.
- Avisos con canales que da de alta cada instalación; nada del homelab del autor.
- **El propio nodo, en `secretos` por defecto** (21-12-2026). Es lo de hoy: escribe los ficheros que fijan sus límites
  (`nodo_ficheros`, como `/etc/postfix/sasl_passwd` de n5 y ser6) y nada más. Los secretos del nodo no necesitan root.
  `--nivel nodo=root` se puede poner, pero la página lo desaconseja: el root del nodo es el root de todos sus CT.
- **Una clave se genera en la máquina que la usa** (`clave_generar`), y la bóveda guarda solo la pública («clave de
  fuera»). Rotarla es, por este orden: generar la nueva en esa máquina, autorizar su pública en cada máquina que debe
  aceptarla, comprobar que entra con la nueva, y solo entonces desautorizar la vieja en todas y borrar su privada.
  Nunca se borra antes de comprobar: así nadie se queda fuera. Si la máquina se pierde, no se restaura la privada: se
  genera otra. La bóveda solo guarda la privada (lo de la 0.7.3) cuando la misma clave tiene que estar en varias
  máquinas.
- **Los avisos son recomendables, no obligatorios**, tampoco para root. Una máquina en `root` sin ningún canal de aviso
  dado de alta sale con un aviso amarillo, en su ficha y en el Resumen.
- El orden de las fases es el de la tabla: los avisos van primero porque ya sirven sin root.
- **La bóveda rota sola la clave con la que entra en los nodos** (21-12-2026). Hasta la 0.8.14 hacía falta la consola
  de cada nodo (la orden de «Nodos» otra vez y `--retirar-clave-ssh`). Desde la 0.9.0, como en las máquinas de la 0.7:
  - por la conexión de ahora, `entrada anadir` y `entrada dejar` también en un nodo;
  - la línea nueva es una copia de la de ahora con otra clave: mismas restricciones (`command=`, `restrict`, `from=`);
    la bóveda no puede cambiarlas;
  - como mucho dos claves de la bóveda a la vez, la de ahora y la nueva; una tercera se rechaza. Así quien tome el CT
    no puede ir sumando claves suyas;
  - cada cambio queda en el registro del nodo y sale por los canales de aviso;
  - con passkeys registradas en el nodo (0.9.2), cambiarla pide además la firma de la passkey: el doble factor lo
    comprueba el propio nodo.
  - Hace falta pegar una última vez la orden de «Nodos» en cada nodo, para que tenga el receptor que lo permite.
  - Riesgo aceptado: sin passkey, quien tome el CT de la bóveda con la sesión abierta puede cambiar la clave de
    entrada (no ampliar lo que esa clave puede hacer). El aviso lo dice al momento.
