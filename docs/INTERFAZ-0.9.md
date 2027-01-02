# La interfaz de la 0.9: menos pantallas, menos pasos

Aprobada (D1–D4 sí), sin aplicar aún. El prototipo navegable, con datos de ejemplo, está en
[`prototipo-0.9.html`](prototipo-0.9.html): ábrelo en el navegador; cada vista lleva una nota de qué cambia y por qué.
Donde este texto y el prototipo no coincidan, manda «Lo que fijó el prototipo», al final. Revisa la web de la 0.8.13 vista a vista. Para cada una dice si **desaparece** (y adónde
va lo que tenía), si **se fusiona** con otra, si **se mantiene** o si **se amplía**. También dice qué pasos que
hoy encadena el usuario a mano puede hacer la bóveda sola, y qué pantallas pasan a ser una **hoja**, un cuadro
modal.

Va antes de la 0.9.0 (avisos) del [diseño de la 0.9](DISENO-0.9.md). La 0.9 añade vistas (Avisos, niveles por
máquina, inventario de claves, passkey, catálogo), y conviene que entren ya en la estructura nueva.

## Lo que se repite hoy

| Qué | Dónde está |
|---|---|
| «Conectar equipo» o «Conectar un nodo» | Resumen, Infraestructura (dos veces), la lista vacía del Resumen, Nodos |
| Lo que hay que revisar | Resumen («Por revisar»), Infraestructura (recuadro con enlace a Salud), Operaciones, Diagnóstico, la campana y el aviso de «por migrar» de la cabecera |
| Las máquinas de cada nodo | El árbol de Infraestructura, las secciones de nodo de Infraestructura y la página del nodo |
| Comprobar, Enviar configuración y Quitar | La lista de Nodos y la página del nodo; la lista de Destinos |
| «Comprobar los destinos ahora» | Operaciones y Diagnóstico |
| Diferencias y máquinas sin simular | Operaciones (por máquina) y Diagnóstico (tabla por servicio) |
| Operaciones a medias | Operaciones (lista) y Diagnóstico (tabla con Reanudar y Cerrar) |
| Importar lo que ya hay en una máquina | «Más acciones» de la máquina, Configuración › Importar secretos detectados, «Importar» de Explorar y el «adoptar» de Diagnóstico y del ensayo. Son dos formularios casi iguales (`adoptar.html` e `importar.html`) |
| A dónde va un secreto | La ficha del secreto («Dónde se usa»), Dependencias (mapa y tabla) y el mapa pequeño del Resumen |
| Los datos de entrega de un servicio | En la ficha del servicio salen dos veces: «Cómo se entrega» para leerlos y «Más opciones › Datos del servicio» para cambiarlos |
| Publicar y Traer | El botón de la cabecera, la página Publicar y la de Repositorio |
| La clave de entrada de la bóveda | Destinos (rotación) y Claves SSH (enlace a Destinos) |
| Tokens de agente | Miembros (cuántos hay) y Configuración (dos filas: Tokens y Propuestas) |

## Lo que el usuario encadena a mano

1. **Simular, revisar, aplicar y confirmar.** Cada cambio pasa por dos pantallas: la simulación y luego el
   resultado. Además, «Aplicar» abre un diálogo «¿Seguro?» aunque la simulación ya era la confirmación.
2. **Poner la bóveda al día tras traer datos o instalar una versión.** Son cinco o seis botones en tres pantallas:
   Diagnóstico › Aceptar (frase) › Regenerar huellas › Simular los pendientes › Publicar › Comprobar los destinos.
   Si hay un nodo, también «Actualizar la lista de CT y VM» y «Enviar configuración».
3. **Rotar.** Primero «Buscar copias no declaradas», un botón aparte, y solo después se puede rotar.
4. **Retirar un secreto que aún tiene destinos.** La página da una lista de pasos manuales: quitar la variable de
   cada plantilla, quitar el destino y volver a entregar. Dice «en la v1 la web no quita destinos», pero
   `mapa_texto` ya lo hace desde la 0.8.
5. **Publicar.** Tras cada cambio hay que escribir una frase y pulsar Publicar, aunque la bóveda sabe qué hizo.
6. **Entregar y luego volver a simular.** Tras entregar, Diagnóstico dice «entregado después: vuelve a simular para
   confirmarlo».
7. **Los valores sobrantes duplicados.** Se quitan uno a uno aunque tengan el mismo valor que un secreto del mapa y
   no se pierda nada.

## Hojas (modales): cuándo sí y cuándo no

**Cómo sería.** Un `<dialog>` nativo que abre `interfaz.js`. Los enlaces y formularios marcados con `data-hoja`
siguen apuntando a su URL de siempre. Con JS, la bóveda pide esa URL, saca el `<main>` de la respuesta y lo enseña
en la hoja. Sin JS es una página normal, como hoy. No hace falta ningún guion en línea, así que la CSP no cambia.

**En el móvil.** Por debajo de 40rem la hoja ocupa toda la pantalla (`100dvh`, sin márgenes). Lleva una barra fija
arriba con «← Cerrar» y el título, y el botón principal fijo abajo, al alcance del pulgar. Abrirla hace
`history.pushState`, para que el botón «atrás» del teléfono la cierre en vez de sacarte de la página. Bloquea el
desplazamiento del fondo. En el móvil se comporta como una página, con una ventaja: al cerrarla vuelves a donde
estabas, con el filtro y el desplazamiento intactos. Por eso no empeora el móvil, siempre que se respeten las reglas
de abajo.

**Reglas**

- Una hoja es para **una decisión corta**: simular, ver el plan, aplicar y ver el resultado, todo en la misma hoja.
  Lo que es **un sitio** (máquina, secreto, servicio) sigue siendo una página con su URL.
- **Pasos con espera fuera de la bóveda** siguen siendo páginas: pegar una orden en otra consola (alta de destino o
  de nodo), registrar una clave de despliegue (Repositorio), leer un parche antes de aceptarlo, instalar una versión
  (la web se reinicia), importar un `.env` (una tabla grande). En una hoja se perderían al recargar.
- **Nunca una hoja dentro de otra.** Si un paso dentro de una hoja pide confirmación, se confirma ahí mismo: el
  botón pasa a «Pulsa otra vez para retirar», o se marca una casilla. No se abre un segundo diálogo.
- **Una tabla de más de cuatro columnas o de más de una pantalla va en una página.**
- **Al cerrar una hoja que reveló un valor se borra su contenido** (`replaceChildren()`), no solo se oculta. Es
  mejor que hoy: ahora la página revelada se queda en el historial del navegador, aunque lleve `no-store`.
- Si la sesión caduca con una hoja abierta, la hoja enseña el desbloqueo. Al desbloquear sigue donde estaba.
- Al cerrar una hoja que cambió algo, la página de debajo se recarga para que las etiquetas de estado cuadren.

## Automatizaciones

| # | Qué hace sola la bóveda | Qué se ahorra |
|---|---|---|
| A1 | **Una sola hoja «plan de cambio»** (`_plan.html`) para todo lo que se simula: entregar, valor nuevo, rotar, cambios del servicio, destino de otro formato, nodo, retirar y sobrante. Enseña qué cambia, dónde y el veredicto, con «Aplicar» y luego el resultado en la misma hoja. El «¿Seguro?» extra solo se queda en lo irreversible: retirar, quitar y rotar de verdad | Dos pantallas y un diálogo por cambio. Siete plantillas pasan a ser una |
| A2 | **Tras entregar, vuelve a simular y comprueba** solo las máquinas tocadas, y la deja marcada como IDÉNTICA o con su diferencia real | El «vuelve a simular para confirmarlo» y el «Comprobar los destinos» de después |
| A3 | **Publicar sola** (decisión D1). Cada cambio aplicado se guarda con un mensaje que escribe la bóveda («rotar `x` en 3 destinos», «retirar CT 121»; nunca un valor). Si hay copia remota, se sube. El botón «Publicar» solo sale si la subida falla | Una frase y un clic tras cada cambio |
| A4 | **«Poner al día»** tras traer datos, aceptar o instalar una versión, en un solo trabajo con su progreso: aceptar (pide la frase una vez), regenerar las huellas, comprobar la coherencia, simular todas, comprobar los destinos y, si hay nodos, actualizar su inventario | Cinco o seis botones en tres pantallas |
| A5 | **Rotar busca las copias al abrirse.** Es solo lectura | Un botón y una recarga |
| A6 | **Retirar un secreto con destinos** en un solo plan: quita la variable de cada plantilla y sus destinos del mapa, entrega en las máquinas, lo quita del vault y recuerda revocarlo fuera | La lista de pasos manuales, con su texto obsoleto |
| A7 | **Nodos.** «Comprobar» también actualiza la lista de CT y VM, y al abrir Infraestructura se actualiza si tiene más de un día. Tras instalar una versión con receptor nuevo, una sola línea: «Los nodos tienen el receptor viejo: actualizar todos» (pide la sesión abierta, porque firma) | «Actualizar la lista de CT y VM» y «Enviar configuración», nodo a nodo |
| A8 | **Un solo «Importar» por máquina.** Junta lo que vio Explorar (ficheros con secretos) y las variables «solo en la máquina» del último ensayo. Explorar guarda su resultado con fecha y no hay que repetirlo para verlo | Tres entradas y dos formularios |
| A9 | **«Quitar los duplicados»** de una vez: los sobrantes que valen lo mismo que un secreto del mapa no pierden nada. Los que no tienen igual siguen yendo uno a uno, con su aviso | Una simulación por clave |
| A10 | **Comprobación nocturna** (decisión D2): sin la sesión abierta y en solo lectura, mira si nodos y destinos responden y si algún fichero entregado cambió fuera de la bóveda. Si algo se movió, avisa por los canales de la 0.9.0 | Ir a mirar |
| A11 | **Desbloquear sin perder el sitio**: una acción que pide la sesión abierta abre el desbloqueo en una hoja y sigue con lo que ibas a hacer | Volver a buscar la página |
| A12 | **«Nueva clave»** de Claves SSH abre «Nuevo secreto» con el tipo SSH ya elegido. «Añadir servicio» desde una máquina, o desde un fichero de Explorar, llega relleno | Elegir lo que ya se sabe |

## El menú

| Hoy | Propuesta |
|---|---|
| Resumen | Resumen |
| Infraestructura | Infraestructura (con Nodos y Destinos dentro) |
| Servicios | Servicios |
| Secretos | Secretos |
| Claves SSH | Claves SSH (con la clave de entrada) |
| Dependencias | — (se va a la ficha de cada secreto) |
| Operaciones | **Pendiente** (decisión D3): todo lo que hay que hacer, con su botón |
| Actividad | Actividad |
| Miembros | Miembros (personas y agentes) |
| Configuración, con 10 filas | Configuración, con 6: Repositorio, Versiones, **Avisos** (0.9.0), Ficheros enteros, Diagnóstico y Ayuda |

Salen del menú o de Configuración: Dependencias, Nodos, Destinos, Importar secretos detectados, Tokens de agente y
Propuestas. Ninguna función se pierde: cada una vive en la vista que le toca.

**Cabecera.** Siguen el buscador, el tema, la campana y la sesión. Publicar solo sale si la subida falla (con A3).
Sin A3, se queda como hoy. Sale el aviso amarillo de «máquinas por migrar»: pasa a Pendiente y a la cuenta de la
campana.

## Vista a vista

### Principales

**Resumen** (`inicio.html`): **se mantiene y adelgaza.**
- Sale «Conectar equipo», que vive en Infraestructura.
- Cada línea de «Por revisar» lleva a su acción concreta, no a la lista general.
- La rejilla de servicios repetía la página Servicios. Ahora solo enseña los que tienen algo pendiente, y si no hay
  ninguno dice «todo al día».
- «Ampliar» del mapa abre la ficha de ese secreto.

**Infraestructura** (`infraestructura.html`): **se amplía. Absorbe Nodos y Destinos.**
- Hoy las mismas máquinas salen dos veces: en el árbol y en las secciones. Queda una sola lista agrupada por nodo,
  plegable, con las mismas pestañas de filtro que Servicios (Con diferencias, Sin comprobar).
- Cada nodo lleva su etiqueta y un menú con Comprobar, Enviar configuración y Quitar. El grupo «SSH directo» tiene
  lo mismo por destino.
- El recuadro de avisos con enlace a Salud se va (la campana y Pendiente ya lo dicen). Queda una línea: «N sin
  comprobar · Simular todas».
- Un solo «Conectar equipo» abre una hoja que pregunta qué conectar: un nodo de Proxmox, una máquina por SSH o un CT
  con acceso directo. Lleva al alta que toque, que sigue siendo una página.
- «Listos para conectar» sale arriba como aviso, con el botón Conectar.

**Nodos** (`nodos.html`): **desaparece como lista.**
- «Conectados» pasa a las secciones de nodo de Infraestructura.
- «Listos para conectar» pasa al aviso de Infraestructura.
- «Prepara un nodo» y «Conéctalo a mano» pasan a la página de alta a la que lleva «Conectar equipo».
- La URL `/nodos` sigue existiendo y redirige.

**Ficha del nodo** (`nodo.html`): **se mantiene, sin la lista repetida.**
- Sale la lista de máquinas, que ya está en Infraestructura.
- Queda el estado del nodo, la versión de su receptor y sus límites, y en la 0.9.1 su nivel por máquina.
- «Actualizar la lista de CT y VM» desaparece, porque se automatiza (A7).
- Quitar el nodo se hace en una hoja.

**Destinos** (`destinos.html`): **desaparece como página.**
- La tabla va al grupo «SSH directo» de Infraestructura. Comprobar, Enviar configuración y Quitar van a la ficha de
  cada máquina.
- «Añadir un destino» pasa a «Conectar equipo». El formulario sigue en su página, que lleva al alta.
- «Por migrar» pasa a Pendiente.
- «Clave de entrada» se va a Claves SSH, que ya enlazaba aquí.

**Alta de un destino** (`destino_alta.html`): **se mantiene como página**, porque hay que pegar una orden en otra
consola y esperar.

**Máquina** (`maquina.html`): **se amplía.**
- Si es un destino o un CT de un nodo, lleva sus acciones (Comprobar, Enviar configuración, Quitar).
- Un solo «Importar» (A8): en la misma tabla, los ficheros que vio Explorar y las variables solo en la máquina. Sale
  el «Más acciones: adoptar».
- «Darle acceso directo» pasa a una hoja desde un menú «Más», con el CT ya relleno.
- En la 0.9.1, una sección «Claves SSH de esta máquina»: las que tiene, las autorizadas y quién entra.

**Importar** (`adoptar.html` e `importar.html`): **se fusionan** en una página «Importar de `<máquina>`». Es una
tabla grande, así que se queda como página. Tiene las mismas columnas: variable, qué es, nombre del secreto y
rotación. Adoptar desde el ensayo y desde Diagnóstico lleva aquí.

**Importar secretos detectados** (`adoptar_lista.html`): **desaparece.**
- Cada máquina dice «N variables solo en la máquina · Importar».
- Pendiente lista las máquinas que tienen alguna.

**Servicios** (`programas.html`): **se mantiene igual.**

**Ficha del servicio** (`programa.html`): **se simplifica.**
- «Cómo se entrega» y «Datos del servicio» se juntan en un solo bloque con «Editar», que abre una hoja con el
  formulario y su plan (A1).
- Hoy el desplegable «Más opciones» esconde cuatro secciones. Quedan a la vista como contenido las tablas de
  variables, valores de configuración y destinos de otro formato.
- Los formularios para añadir pasan a hojas: Añadir valor, Añadir variable con secreto nuevo, y añadir o editar un
  destino de otro formato (`destino_form.html`).
- «Mover» y «Retirar» van a un menú «Más», cada uno con su hoja de plan.

**Nuevo servicio** (`nuevo_programa.html`): **se mantiene como página**, porque es un formulario largo con tabla.
Llega relleno (A12).

**Secretos** (`secretos.html`): **se mantiene.** «Nuevo secreto» pasa a ser una hoja.

**Ficha del secreto** (`secreto.html`): **se amplía. Absorbe Dependencias.**
- «Dónde se usa» lleva el mapa (`_mapa.html`) encima de su tabla.
- Rotar, Cambiar valor y Ver el valor pasan a hojas.
- Retirar pasa a una hoja con el plan completo (A6).

**Dependencias** (`dependencias.html`): **desaparece.**
- Enseñaba el mismo mapa y la misma tabla que la ficha del secreto, con un selector.
- `/dependencias?secreto=X` redirige a la ficha.

**Cambiar valor** (`valor.html` y `valor_confirmar.html`): **se fusionan en una hoja**: el valor nuevo, luego el
plan, luego Aplicar. Hoy son dos pantallas, y además el «¿Cambiar el valor?».

**Ver el valor** (`revelar.html` y `revelado.html`): **se fusionan en una hoja**: la frase y luego el valor. Al
cerrarla se borra.

**Rotar** (`rotar.html` y `rotar_confirmar.html`): **se fusionan en una hoja con pasos.**
- Las copias se buscan solas (A5).
- Lleva el plan y «Rotar de verdad», que conserva su confirmación porque es irreversible.
- La rotación derivada sigue en dos tiempos (generar, y cambiar el servidor cuando la tienes guardada), dentro de la
  misma hoja.
- Si la bóveda se cae a medias, lo abierto se reanuda desde Pendiente, como hoy desde Diagnóstico.

**Retirar** (`retirar.html`): **pasa a hoja** con el plan de A6. Sale la lista de pasos manuales.

**Claves SSH** (`claves_ssh.html`): **se mantiene y se amplía.**
- Recibe la rotación de la clave de entrada, que hoy está en Destinos.
- «Nueva clave» llega con el tipo ya elegido (A12).
- En la 0.9.1, el inventario por máquina: las claves de cada CT o VM, las autorizadas, generar una en una máquina y
  repartir su pública.

### Supervisión

**Pendiente** (hoy `operaciones.html`): **se amplía. Es la única lista de cosas por hacer.**
- Va en orden, cada cosa con su botón:
  1. Versión o datos por aceptar, con enlace a la página de aceptar, porque hay que leer el parche.
  2. Operaciones a medias, con Reanudar y Cerrar en hoja.
  3. Huellas.
  4. Máquinas con diferencias o sin simular.
  5. La última comprobación.
  6. Sobrantes, con «Quitar los duplicados» (A9).
  7. Variables por importar.
  8. Máquinas por migrar.
  9. Propuestas de agentes pendientes.
- Arriba, **«Poner al día»** (A4) cuando haya más de una cosa que la bóveda puede hacer sola.
- Las acciones que hoy están en Diagnóstico vienen aquí.

**Diagnóstico** (`salud.html`): **se reduce a solo lectura.**
- Queda el detalle técnico: versión y datos anclados, cerrojo, huellas, coherencia línea a línea, y las tablas
  completas de verificación y de deriva.
- Las acciones pasan a Pendiente.
- Se sale de él la aceptación de versión y datos, que pasa a su propia página (`aceptar.html`): el parche, la frase
  y el botón. Es la pantalla que más hay que leer antes de decidir, así que no va en una hoja.

**Sobrantes** (`sobrantes.html`): **desaparece.**
- La lista va a Pendiente.
- Cada «Quitar» abre la hoja del plan.
- La tabla completa queda en Diagnóstico.

**Actividad** (`actividad.html`): **se mantiene.**

**Simulación y resultado** (`ensayo.html`, `resultado.html`, `programa_confirmar.html`, `destino_confirmar.html` y
`nodos_confirmar.html`): **se fusionan** en la hoja `_plan.html` (A1). Sin JS se ven como página, igual que hoy.

### Miembros y configuración

**Miembros** (`miembros.html`): **se amplía.**
- Dos pestañas: Personas y Agentes.
- Agentes recibe la página de Tokens (`agentes.html`). Crear un token pasa a una hoja, que enseña el valor una vez
  (`testigo_nuevo.html`).
- El historial de propuestas sale en Agentes.
- En la 0.9.2, cada persona lista sus passkeys de root.

**Tokens de agente y Propuestas** (`agentes.html` y `propuestas.html`): **desaparecen de Configuración.**
- Los tokens pasan a Miembros › Agentes.
- Las propuestas pendientes pasan a Pendiente, y el historial a Miembros › Agentes.
- La página de cada propuesta (`propuesta.html`) **se mantiene**, porque hay que leerla antes de aprobar.

**Mi acceso** (`acceso_cuenta.html`): **se mantiene.** En la 0.9.2 pasa a registrar la passkey de root.

**Configuración** (`configuracion.html`): **se reduce** a seis filas: Repositorio, Versiones, Avisos (nueva en la
0.9.0), Ficheros enteros, Diagnóstico y Ayuda.

**Publicar** (`guardar.html`): **desaparece con A3.**
- Sus «cambios sin publicar» pasan a Repositorio.
- «Traer» queda solo en Repositorio.
- Sin A3, la página se queda solo como el «ver cuáles» del botón de la cabecera, y su «Traer» también se va a
  Repositorio.

**Repositorio** (`repositorio.html`): **se mantiene.** Recibe los cambios sin publicar y, con A3, el estado de la
última subida automática.

**Versiones** (`versiones.html`): **se mantiene.** Al instalar, la vuelta enseña «Poner al día» (A4 y A7).

**Avisos** (nueva, 0.9.0): la vista de canales del diseño de la 0.9, ya dentro de Configuración.

**Ficheros enteros** (`entornos.html`): **se mantiene.** Revelar un fichero (`revelar_entorno.html` y
`revelado_entorno.html`) pasa a una hoja, como «Ver el valor».

**Buscar, Ayuda y los «ⓘ»**: **se mantienen.** Los «ⓘ» ya son diálogos.

**Desbloquear** (`desbloquear.html`): **se mantiene como página**, y además se abre en una hoja cuando una acción lo
pide (A11).

**Instalación, Arranque, entrar y enlace de acceso, y error** (`instalar_*`, `arranque.html`, `acceso_*.html` y
`error.html`): **no cambian.**

## Cuentas

- Páginas del menú y de Configuración: de 19 a 14, con Avisos ya contada.
- Plantillas que desaparecen o se fusionan: `nodos`, `destinos`, `adoptar_lista`, `dependencias`, `sobrantes` y
  `guardar` (con A3). Además, `adoptar` con `importar`, `valor` con `valor_confirmar`, `revelar` con `revelado`,
  `rotar` con `rotar_confirmar`, y `ensayo`, `resultado`, `programa_confirmar`, `destino_confirmar` y
  `nodos_confirmar` en `_plan`. Son unas 15 menos.
- Clics del camino más común, cambiar el valor de un secreto con 3 destinos:
  - hoy: ficha › Cambiar valor (página) › Simular (página) › Cambiar el valor › «¿Seguro?» › resultado (página) ›
    Publicar › frase › Publicar. Son **4 pantallas y 7 clics**.
  - Propuesta: ficha › Cambiar valor (hoja) › Simular › Aplicar. Son **1 pantalla y 3 clics**.
- Poner la bóveda al día tras instalar:
  - hoy: **unos 8 clics en 4 pantallas**;
  - propuesta: «Poner al día», la frase y Aceptar, en 1 pantalla.

## Cómo se prueba

- Cada hoja también funciona sin JS. Sus pruebas hacen las mismas peticiones que hoy y comprueban las mismas
  respuestas, porque el servidor no cambia por tener hojas.
- El JS de las hojas se prueba en el navegador con Playwright, en escritorio y a 390 px de ancho:
  - abrir y cerrar con «atrás»;
  - el foco vuelve al botón;
  - una hoja revelada se vacía al cerrarse;
  - sin hoja dentro de hoja.
- Las automatizaciones, cada una con sus pruebas y sus mutantes, como siempre:
  - A2 no entrega dos veces;
  - A3 no sube un mensaje con un valor;
  - A4 se para en el primer paso que falla y dice cuál;
  - A6 no quita del vault lo que aún tiene destinos que no pudo tocar;
  - A9 solo quita los que tienen igual.
- Las URL que desaparecen redirigen a su sitio nuevo, para que no se rompan los marcadores.

## Fases

| Fase | Qué |
|---|---|
| I1 | El componente de hoja y `_plan.html` (A1), sin cambiar nada más. Pasan a hoja: Cambiar valor, Ver el valor, Rotar y Retirar |
| I2 | Las fusiones de vistas: Infraestructura con Nodos y Destinos, el secreto con Dependencias, Pendiente con las acciones de Diagnóstico, Miembros con Agentes, la página de aceptar y las redirecciones |
| I3 | Las automatizaciones A2, A4, A5, A6, A7, A8, A9, A11 y A12, y A3 si se decide que sí |
| 0.9.0 | Avisos, ya en Configuración, y A10, que los usa |

## Decisiones (aprobadas)

1. **D1. Publicar sola.** Propuesta: sí. Cada cambio aplicado se guarda con el mensaje que escribe la bóveda y se
   sube si hay remoto. Cambia el principio de la 0.8.5, «nada se publica solo». A favor: hoy nadie revisa nada al
   publicar, porque el mensaje solo describe lo que la bóveda ya sabe. Lo que no escribió la bóveda sigue sin
   publicarse ni aceptarse solo.
2. **D2. Comprobación nocturna.** Propuesta: sí, de solo lectura y sin abrir la identidad. Hoy simular pide la
   sesión abierta, porque descifra el vault para comparar, y la bóveda no debe guardar la identidad abierta para un
   temporizador. Por eso la nocturna hace solo lo que no necesita valores:
   - si los nodos y los destinos responden;
   - la versión de su receptor;
   - si cada fichero entregado existe y cambió después de la última entrega (fecha y tamaño).

   Si algo se movió, avisa: «el `.env` de X cambió fuera de la bóveda; simula para ver qué». La comparación completa
   por huellas, sin descifrar, queda por estudiar: depende de dónde guarde la pimienta.
3. **D3. Renombrar Operaciones a «Pendiente».** Propuesta: sí, porque es lo que enseña. El historial sigue en
   Actividad.
4. **D4. Orden.** Propuesta: I1, I2 e I3 antes de la 0.9.0, para que Avisos, niveles, passkey y catálogo nazcan en
   la estructura nueva.

## Lo que fijó el prototipo

Decidido al revisar el prototipo; corrige lo anterior donde choque.

- **El Resumen absorbe Pendiente; Pendiente desaparece del menú.** Arriba las cuatro cifras (Equipos, Servicios,
  Secretos, Claves SSH), cada una con cuántas hay que actuar y cuántas revisar; pulsarla abre su lista filtrada por
  lo más urgente. Debajo, «Poner al día», la lista entera de lo pendiente con su botón y la comprobación de los
  destinos. El número del menú y la campana van al Resumen; `/pendiente` lleva al Resumen. Sustituye a D3.
- **El mapa de la infraestructura vive en Infraestructura › Ver como mapa.** Nodo → máquinas (CT o VM) →
  servicios, y SSH directo → servicios, con el color de lo peor de cada rama. Cada pendiente se pinta sobre el nodo,
  la máquina o el servicio al que toca (`en: nodo:N | maq:K | svc:S`), y su «Ver en el mapa» abre ahí con la caja
  marcada. Pulsar una caja abre su detalle con las acciones. En móvil es un árbol en lista.
- **Mismas pestañas de estado** en Infraestructura, Servicios, Secretos y Claves SSH: Todos, Hay que actuar, Por
  revisar, Al día, con los colores del mapa. Secretos sigue siendo tabla, y sus categorías pasan a un desplegable
  «Tipo».
- **Lista o mapa.** Infraestructura y Claves SSH tienen el mismo botón «Ver como mapa / Ver como lista». La lista de
  Claves SSH va por la máquina en la que se entra (como los nodos de Infraestructura), sin tabla debajo. El mapa
  es: dónde está la privada → clave → dónde entra y como quién. Pulsar una clave abre su detalle (desautorizar,
  guardarla en la bóveda, rotar).
- **Servicios: tarjetas o mapa.** Como Infraestructura y Claves SSH, un botón «Ver como mapa»: máquina → servicio →
  secretos que recibe. Un secreto compartido sale una vez, con un cable a cada servicio, así se ve qué servicios
  quedan unidos por él. Las pestañas de estado también filtran el mapa; en móvil es un árbol servicio → secretos.
  Cada caja abre su ficha.
- **Mapas en las fichas.** La del secreto: secreto → servicios → máquinas. La del servicio, el inverso: máquina →
  servicio → secretos. Secretos se queda en tabla, sin mapa general: con decenas de secretos hay que comparar
  columnas, y su mapa ya está en el de Servicios.
- **Repositorio**: un solo cuadro «Copia remota» (dirección, con qué entra, última subida, datos aceptados, copia
  local). «Cambiar» convierte la dirección en un campo en el sitio; la clave de despliegue y la huella del servidor
  se confirman dentro del mismo cuadro, no en una hoja, porque hay que ir al proveedor y volver.
- **Versiones**: la instalada con su firmante; si hay nuevas, un solo «Instalar <la última>» (las intermedias van
  incluidas); «Volver a esta» en cada versión anterior firmada, instalada antes o no, siempre que no baje de la
  **versión mínima**. La mínima solo sube cuando una versión lo declara (firmada no es segura: una sesión robada
  podría bajar a una versión con un fallo conocido); bajar de ella, solo desde la consola de root. Se confirma en
  una hoja escribiendo la versión.
- **Avisos**: la hora de la comprobación nocturna se elige (por defecto 03:30). Aviso nuevo: una operación se
  queda a medias.
- **Diagnóstico desaparece.** Datos aceptados → Repositorio, y si hay por aceptar → Pendiente. Versión y firmante
  → Versiones, y una versión nueva → Pendiente como información. Operaciones a medias → Pendiente y «Por revisar»
  del Resumen, con «Reanudar» y «Marcarla como resuelta». Huellas y coherencia → Pendiente, solo cuando fallan.
  Última comprobación y deriva → cada máquina y el mapa. El informe técnico → Ayuda, para copiarlo al pedir ayuda.
  `/diagnostico` redirige.
- **Cerrojo en la cabecera**: un candado que solo sale mientras alguien lo tiene; al pulsarlo dice quién, qué hace
  y desde cuándo. Mientras está cogido, o hay una operación a medias, «Aplicar» se desactiva y dice por qué.
- **Ficheros enteros van a la máquina de la que salieron.** Son los `.env` de desarrollo de una máquina concreta
  (hoy, los de la VM de desarrollo de un nodo), guardados enteros por si se pierde. En la ficha de esa máquina,
  una sección «Ficheros guardados enteros» con «Revelar» en cada uno; en la lista de Infraestructura, la fila dice
  cuántos tiene. No son servicios: no se entregan ni se rotan. `/entornos` lleva a esa máquina.
  - **Cambio de datos:** hoy `vault/sops/entornos-locales.sops.yaml` guarda las rutas relativas al `$HOME`, sin
    decir de qué máquina son. Necesita la máquina: una clave de primer nivel por máquina (`vm-NNN:` → rutas), y
    migrar las actuales a la suya. Si los mismos ficheros se mudan de máquina, se mueven de clave.
  - Con la máquina conocida, más adelante la nocturna puede avisar si el fichero de la máquina cambió y la copia
    se quedó atrás (hoy `guardar` solo corre a mano).
- **Configuración** queda en cuatro filas: Repositorio, Versiones, Avisos y Ayuda.
- **Por estudiar:** avisar en el Resumen cuando un fichero entero repita las variables de un servicio gestionado
  («impórtalo en X y deja de guardar la copia»), comparando sin descifrar.

## Hecho en la 0.8.14

**I1.** `static/hoja.js` (un `<dialog>` con la URL real de respaldo; «atrás» lo cierra y se vacía al cerrar) y
`templates/_plan.html`. Abren en hoja: cambiar valor, revelar, rotar, retirar, el resultado, el ensayo de entrega y
el plan del servicio. «¿Seguro?» solo en lo irreversible; dentro de una hoja es una segunda pulsación.

**I2.**
- Lo pendiente sale de un solo sitio, `boveda/pendiente.py`: lo leen el Resumen, la campana, los colores del mapa,
  las pestañas de estado y la ficha de cada máquina.
- El Resumen lleva las cifras con su estado y todo lo pendiente. `/operaciones` lleva a `/#pendiente` y
  `/dependencias` a la ficha del secreto. `/salud` queda como informe técnico de solo lectura, enlazado desde Ayuda.
  Aceptar una versión o unos datos tiene su página, `/aceptar`.
- Infraestructura absorbe Nodos y Destinos:
  - un solo «Conectar equipo» (`/conectar`);
  - lista por nodo con sus acciones, o mapa con detalle;
  - `/nodos` y `/destinos` quedan para el alta.
  - Comprobar, Enviar configuración y Quitar de un destino van a la ficha de su máquina.
- Servicios, Secretos y Claves SSH llevan las mismas pestañas de estado:
  - Servicios en tarjetas, lista o mapa;
  - Secretos con el desplegable «Tipo»;
  - Claves SSH por máquina o mapa.
  - La clave de entrada está en `/claves-ssh/entrada`.
- Mapas en las fichas del secreto y del servicio.
- Ficheros enteros:
  - van en la ficha de su máquina si el fichero dice cuál es: `"111": {ruta: …}`, leído con
    `motor.contrato.rutas_entornos`;
  - los del formato de antes siguen en `/entornos`, en «Sin máquina».
- Configuración:
  - cuatro filas: Repositorio (un cuadro, con los datos aceptados), Versiones, Avisos (apagada hasta la 0.9.0) y
    Ayuda;
  - en Versiones, de las nuevas solo se instala la última firmada, y hay «Volver a esta» en cada anterior firmada que
    no baje de la mínima;
  - tokens y propuestas, en Miembros.
- El candado del cerrojo va en la cabecera. Con el cerrojo cogido o con una operación a medias, «Aplicar» sale
  apagado y dice por qué.

**I3.**
- A2: tras entregar, `comprobar_entregadas` vuelve a simular (solo lectura) las máquinas tocadas.
- A3: `Config.publicar_solo` (`BOVEDA_PUBLICAR_SOLO`, encendido por defecto). Tras un POST que salió bien, se guarda
  con `mensaje_automatico` (nombres sacados de la auditoría, nunca un valor) y se sube si hay remoto. No con una
  operación a medias ni con el cerrojo de otro.
- A4: `/poner-al-dia`, ofrecido en el Resumen cuando hay más de una cosa que la bóveda puede hacer sola, y en
  `/aceptar` («Aceptar y poner al día»).
- A5: Rotar busca las copias al abrirse si no hay una búsqueda vigente (una hora, mismo estado).
- A6: `_plan_retirar`. Un destino sin servicio deja sin plan (se dice por qué).
- A7: `nodos_web.refrescar_viejos` al abrir Infraestructura con la sesión abierta; `/nodos-configurar-todos`. La
  versión del receptor de un nodo no se conoce, así que la línea sale siempre que haya más de un nodo.
- A8: `exploraciones.json` y una sola sección «Importar de…» en la ficha.
- A9: `/vault/sobrantes-duplicados/ensayo|aplicar`.
- A11: un POST sin sesión enseña el desbloqueo (en la hoja si vino de una) y vuelve a la página del campo `_desde`
  (lo pone `static/confirmar.js`; la web no manda Referer).
- A12: «Nueva clave» con el tipo elegido; «Añadir servicio» desde una máquina o un fichero ya llegaba relleno.

## Hecho en la 0.9.0

- Avisos en Configuración (`boveda/avisos.py`, `avisos_web.py`, `templates/avisos.html`): canales de correo,
  Telegram y webhook, comprobados con un código; los envía `boveda.motor.avisos`.
- A10 (`avisos_web.comprobacion_nocturna`, `boveda.motor.nocturna`): nodos y destinos, receptor, fechas de los
  ficheros entregados, operaciones a medias y personas nuevas, sin la identidad. Corre en el hilo de `servidor.py`
  una vez al día, pasada su hora.

## Hecho en la 0.9.1

- Niveles en los límites (`orden_forzada.exigir_nivel`, `instalar_nodo.py --nivel`). Lo que dijo cada máquina queda
  en `niveles.json` (`boveda/niveles.py`); la ficha de la máquina y la del nodo lo enseñan con la orden de consola.
- «Quién entra dónde» en Claves SSH (`boveda/quien_entra.py`, `boveda.motor.quien_entra`, operación `claves_listar`),
  y «Claves SSH de esta máquina» en su ficha.

## Hecho en la 0.9.2

- Configuración › Firma (`boveda/firma_web.py`, `boveda/passkeys_firma.py`, `templates/firma.html`,
  `static/firma.js`): alta y baja de passkeys de firma y la orden de consola de cada una.
- `/firmar`: la página que firma un lote pendiente de la sesión; la clave de entrada la usa cuando un sitio pide firma.

## Hecho en la 0.9.3

- «Root (firmado)» en la ficha de una máquina y en la de un nodo con nivel `root` (`boveda/root_web.py`,
  `templates/_root.html`, `boveda.motor.root`): el formulario arma la orden, `/firmar` la firma y
  `/root/resultado` enseña una vez lo que contestó la máquina. Sin canal de aviso comprobado, el formulario sale
  apagado.
- «Claves generadas en sus máquinas» en Claves SSH (`boveda/claves_fuera.py`) y «generada por la bóveda en…» en el
  cruce de quién entra dónde.
- «Renunciar: quedarse en…» y «Volver al nivel de la consola» en «Cambiar el nivel» (`niveles.renuncias`).

## Hecho en la 0.9.4

- La ayuda «Una clave por uso» en el aviso «Entra en N máquinas» y en «Claves generadas en sus máquinas», que lleva
  a `docs/CLAVES-POR-USO.md`; la de «Root (firmado)».

## 0.17.0: fichas por apartados y un solo «Comparar»

Lo que se aprobó el 1 de enero de 2027, tras medir las pantallas con un registro de verdad (la ficha de un servicio tenía 54 botones, 59 campos y cinco
pantallas y media). Reglas para todas las fichas:

1. **Una línea de estado arriba** (`_apartados.html`, `linea_estado`) con un solo botón, y debajo lo que haya que decidir, cada cosa con los suyos.
2. **Apartados en pestañas que son URL** (`?ver=…`): sin JavaScript funcionan igual, «atrás» vuelve a la anterior y solo se pinta la que se mira.
3. **Un «Cambiar» por fila** que abre una hoja. Ningún desplegable con todos los secretos en cada fila.
4. **Nombres antes que códigos:** la huella de una clave, al abrirla.
5. **Comparar** es una sola cosa (`boveda/comparar.py`): el fichero frente a lo que escribiría la bóveda, lo que usa el proceso, y quién cambió. Para esto último se
   guarda la huella de la última vez que las dos coincidían (`comparaciones.json`).
6. **Se aplica por servicio:** el desplegador toca solo los de `--solo`, o los que usan el secreto de `--de`. Sin ninguno de los dos, todos, como antes.

Se dejaron como estaban las pantallas que hacen una sola cosa: Servicios, Actividad, Configuración, Versiones, Repositorio, Avisos, Firma y Ayuda.

## 0.18.0: las listas

- **Secretos por grupos plegados** (`boveda/agrupar.py`): por servicio, por proveedor (absorbe «Proveedores») o en una lista. Con 123 secretos pasa de once
  pantallas a dos y media. Un secreto compartido sale en todos sus grupos y cuenta una vez. Al buscar se abren los que casan.
- **Infraestructura:** una fila por máquina; las que no tienen servicios, plegadas. Lo que la bóveda hace sola con un nodo, en su menú.
- **«Nuevo servicio»** empieza por elegir la máquina y usa su ficha («Añadir servicio»), en vez de otro formulario.
- **Miembros:** personas y agentes, en dos pestañas. Los agentes solo los ve quien administra y con la bóveda abierta.

## 0.19.0: los ajustes y la noche

- **Propuesta de ajustes** (`agentes.py`, tipo `ajuste`): una tabla con el valor de ahora y el que propone. Al guardarla, «Ver y aplicar» solo para ese servicio.
- **La comprobación nocturna compara de verdad** (`motor/sin_clave.py`): los ajustes en claro y los secretos por su huella, sin la identidad. Lo que ve se guarda
  en `comparaciones.json` (`noche`) y vale hasta que se vuelva a comparar o a aplicar, así que sale donde siempre: Resumen, máquina y servicio.
- **Un ajuste cambiado a mano** es una cosa por decidir, con «El de la máquina» y «El de la bóveda». Quién cambió se sabe igual que con un secreto: por la huella de la
  última vez que coincidían.
- La fecha de un fichero solo cuenta para lo que no se sabe comparar.

## Siguiente paso

La 0.9 está completa. Lo que falta es probarla en una instalación de verdad, pantalla por pantalla.
