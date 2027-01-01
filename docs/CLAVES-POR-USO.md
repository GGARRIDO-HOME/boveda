# Partir una clave que entra en todo (0.9.4)

Una sola clave SSH que entra en todas las máquinas es cómoda y es el peor caso: quien la tenga entra en todo, como
cualquier usuario que la acepte, y quitarla de un sitio rompe lo que la usaba en otro. Esta guía la cambia por
**una clave por uso**: cada una generada en la máquina que la usa (su privada no sale de allí) y autorizada solo
donde hace falta, como el usuario justo y, si se puede, con `from=` y `command=`.

Hace falta la 0.9.3 o posterior, con el nivel `root` en las máquinas que se tocan (desde su consola:
`instalar_nodo.py --nivel OBJ=root`), una passkey de firma registrada en ellas y un canal de aviso comprobado.

Si la clave es de un servicio que entra fuera (un repositorio de GitHub, por ejemplo), no hace falta nada de esto: la bóveda la crea, la guarda
y la escribe en su máquina. Está en [`DESTINOS.md`](DESTINOS.md), «Una clave por servicio».

## 1. Ver dónde entra

Claves SSH → **Quién entra** → «Mirar las claves de las máquinas». Una clave que entra en tres máquinas o más
sale en amarillo («si es de un servicio, mejor una por uso»). Si es la de tu portátil o la de un equipo tuyo, pulsa «Es mía»: ahí está bien así. Su
fila dice:

- dónde está su privada (qué máquina y qué usuario), o que la bóveda no sabe de quién es;
- dónde entra, como qué usuario, y si lleva `from=` o `command=`.

Apunta cada **uso**: «la máquina A entra en B como `copias` para las copias», «A entra en C como root para
desplegar»… Cada línea de «Dónde entra» que alguien usa es un uso. Las que nadie use se quitan (paso 4), pero compruébalo antes: la bóveda no ve si alguien
entra con ella.

## 2. Una clave nueva por uso, en la máquina que la usa

En la ficha de la máquina A → **Root (firmado)** → «Generar una clave SSH»: el usuario que la usa (el que lanza las
copias, por ejemplo) y un nombre que diga el uso (`id_ed25519_copias_b`). Firma con tu passkey. La página da la
parte pública; la privada se queda en A. Desde ese momento sale en Claves SSH → «De los servicios», en «Generadas por la bóveda en sus
máquinas».

## 3. Autorizarla solo donde hace falta

En la ficha de B → Root (firmado) → «Autorizar o quitar una clave», acción «añadir»:

- el usuario de B como el que entra (no root si no hace falta);
- la clave pública del paso 2;
- **Desde (from=)**: la IP de A;
- **Orden forzada (command=)**: si el uso es siempre el mismo (un `rsync --server …`, un script), esa orden;
- **restrict** marcado (sin reenvíos ni terminal), salvo que el uso los necesite;
- comentario `boveda:copias-b`.

Cambia en A lo que usaba la clave vieja para que use la nueva (`-i ~/.ssh/id_ed25519_copias_b`, o su
`~/.ssh/config`) y comprueba que funciona. Si hay que escribir un fichero de A como root, también desde Root
(firmado): «Leer un fichero» da su huella, que se pone en «Huella de lo que hay» al escribirlo; queda copia previa.

Repite 2 y 3 por cada uso. «Mirar las claves» otra vez: cada clave nueva entra solo donde debe.

## 4. Quitar la clave vieja

Cuando ningún uso dependa de ella, en cada máquina donde entraba → Root (firmado) → «Autorizar o quitar una
clave», acción «quitar», con su clave pública. Se compara la clave entera: no se lleva por delante otra línea.
Después, en la máquina que tenía su privada, «Borrar una clave SSH» (o bórrala a mano si no la generó la bóveda).

«Mirar las claves» una última vez: la vieja ya no sale.

## Lo que no se puede (y por qué)

- La clave con la que entra la bóveda no se toca desde aquí: se rota en Claves SSH → «La de la bóveda».
- Ningún `authorized_keys` se escribe entero, ni los ficheros de la bóveda en la máquina. Es un freno a errores: con el
  nivel `root`, otro fichero (una tarea de cron, una unidad) puede dar cualquier permiso. Por eso antes de firmar se ve
  entero lo que se va a escribir.
- Cada paso es una orden firmada y cada una sale por tus avisos. Si algo no lo pediste tú, lo sabrás.
