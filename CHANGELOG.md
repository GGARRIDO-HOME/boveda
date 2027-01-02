# Cambios

## 0.19.0
Seguridad: no

Los ajustes de un servicio, también desde la bóveda. No cambia el receptor: no hay que volver a pegar nada en los nodos. La versión
mínima sigue en v0.9.10.

- **Un agente puede proponer ajustes:** los valores de un `.env` que no son secretos (un modelo, un límite, un interruptor), hasta 64 de un servicio en una
  propuesta. Ves el valor de ahora al lado del nuevo, y decides. Hasta ahora solo podía proponer secretos, así que los ajustes se cambiaban a mano en la
  máquina y la bóveda los deshacía al aplicar. No entra nada que tenga la forma de una clave, ni una variable que rellena un secreto.
- **El programa del agente** (`boveda-mcp.py`) tiene una herramienta más, `proponer_ajuste`: hay que volver a descargarlo.
- **La comprobación nocturna dice qué variable ha cambiado.** Compara cada servicio con lo que guarda la bóveda, aunque esté cerrada, y lo que encuentra
  sale en el Resumen y en la ficha de la máquina. Antes solo miraba la fecha del fichero: avisaba también de uno que se había vuelto a guardar igual.
- **Si alguien cambia un ajuste a mano en la máquina, te lo dice** y eliges cuál es el bueno: «El de la máquina» o «El de la bóveda». Antes salía como un cambio
  de la bóveda sin aplicar.
- **Si no hay ningún canal de aviso** y la comprobación nocturna encuentra algo, el Resumen lo dice.
- **Un ajuste admite el símbolo `|`** (`modelo|reserva`).
- **Al guardar una propuesta**, el paso que falta («Ver y aplicar») sale con su botón.

## 0.18.0
Seguridad: no

Las listas, con las mismas reglas que las fichas de la 0.17.0. No cambia el receptor: no hay que volver a pegar nada en los nodos. La
versión mínima sigue en v0.9.10.

- **Secretos, agrupados por el servicio que los usa.** Cada grupo dice cuántos tiene y cómo están, y se abre al pulsarlo o al buscar. Un secreto que usan
  varios sale en cada uno, y dice dónde más está. La tabla de antes sigue en «En una lista».
- **«Proveedores» ya no es otra página:** es «Agrupar por › Proveedor», en Secretos. Sigue diciendo quién da cada clave, qué servicios la usan y cuáles se
  comparten. Los enlaces de antes llevan allí.
- **Infraestructura, una fila por máquina,** con sus servicios y si coincide. Las que no tienen servicios salen plegadas. Lo que la bóveda ya hace sola con un
  nodo está en su menú «Más».
- **La página de un nodo** va por pestañas: sus máquinas y sus ajustes.
- **«Nuevo servicio» empieza por la máquina:** la eliges y te ofrece buscar lo que ya hay en ella. Antes pedía su número y lo demás, a mano.
- **Los agentes están en Miembros,** en su pestaña, con lo que pueden hacer, desde dónde entran y «Revocar».

## 0.17.0
Seguridad: no

Las fichas, por pestañas y con menos botones, y un solo «Comparar». No cambia el receptor: no hay que volver a pegar nada en los nodos.
La versión mínima sigue en v0.9.10.

- **«Claves SSH» dice cómo se llama cada clave** y deja de aconsejar que quites las que no reconoce: podía ser la de tu portátil. Ahora pulsas «Es mía»
  y queda apuntada. Cómo quitar una sale con el aviso por delante.
- **Un solo «Comparar»** donde había cuatro botones («Simular cambios», «Simular los pendientes», «Comprobar si alguno cambió» y «Comprobar los destinos
  ahora»). Mira los ficheros y lo que usa cada servicio en marcha, y deja una lista de lo que hay que decidir. El resultado ya no se pierde al
  reiniciar la bóveda.
- **Te dice quién cambió,** la máquina o la bóveda, y eliges cuál es el bueno con un botón. Antes, tras rotar desde la bóveda, decía que había cambiado la
  máquina.
- **Aplicar va por servicio.** Solo se escribe y se reinicia lo que cambia; antes se reiniciaban todos los servicios de la máquina. Al rotar o cambiar un
  valor, solo los que lo usan.
- **Fichas por pestañas.** Máquina: servicios, secretos (ya se pueden abrir) y acceso. Servicio: secretos, configuración, claves y ficheros, y ajustes; cada
  variable tiene su «Cambiar». Secreto: dónde se usa, datos e historia. El mapa sigue ahí, en «Ver como mapa».
- **Panel, proveedor y nota** de un secreto se cambian desde su ficha. No admite el valor de un secreto: van en claro.
- **Las páginas abren mucho más rápido:** el registro se leía entero varias veces en cada una.
- **Volver atrás** (`--rollback`) devuelve los ficheros de todos los servicios que cambió ese despliegue. Antes, solo el del principal.
- **Un segundo servicio de systemd que no arranca** ya no pasa por bueno al aplicar.

## 0.16.2
Seguridad: no

Una clave SSH por servicio, creada desde la bóveda. No cambia el receptor: no hay que volver a pegar nada en los nodos. La versión mínima
sigue en v0.9.10.

- **«Nueva clave SSH para este servicio».** La bóveda la crea, la guarda y la escribe en la máquina del servicio en un solo paso, sin reiniciar nada.
  Después te enseña la pública, para darla de alta en GitHub o donde tenga que entrar. Nunca pisa un fichero que ya exista.
- **Cambiarla no deja al servicio sin entrar.** Si la pública está dada de alta fuera, «Rotar» te la enseña antes de tocar nada; al confirmar
  escribe la privada, y al final te dice cuál es la que tienes que borrar. Antes no se podía rotar.
- **Cambiar un valor llega a todos sus destinos.** «Cambiar valor» y «Rotar» un valor de un proveedor solo escribían los `.env`: un fichero, una línea de
  YAML o una fila de PostgreSQL seguían con el anterior. Lo que escribes tú a mano, ahora lo dice.
- **Rotar un fichero con dueño o permisos propios** ya no lo rechaza la máquina a medio camino.
- **Se puede simular un destino nuevo** de un fichero que la máquina aún no conocía.
- **«Claves SSH» del Resumen** cuenta también las que se han visto en las máquinas, y dice «sin mirar» si nunca se ha mirado. Antes ponía «0 · al día».
- **«Último cambio»** se apunta también al cambiar un valor de un proveedor: seguía saliendo «por revisar» recién cambiado.

## 0.16.1
Seguridad: no

Rotar la clave de un servicio con «Nada (lo reinicio yo)». No cambia el receptor. La versión mínima sigue en v0.9.10.

- **Ya no acaba en «no arrancó bien».** El valor nuevo se escribía, pero la bóveda pedía un reinicio que no le toca y dejaba la operación abierta. Ahora
  termina, y dice qué servicios te falta reiniciar.
- **Avisa de lo que pasa hasta entonces:** el servicio sigue con el valor anterior. Si es de un proveedor, no lo revoques todavía; si es de una
  base de datos, reinícialo ya.
- **Si la clave la usa también otro servicio,** prueba el valor nuevo. Si no pasa, no dice «Hecho»: te pide que reinicies lo que falta y lo
  compruebes. También avisa de que lo reinicies ya, porque los demás ya usan el valor nuevo.
- Si vuelves a rotar sin haberlo reiniciado, no lo hace y dice cuál falta.

## 0.16.0
Seguridad: no

De quién es cada clave y qué servicios la usan. No cambia el receptor: no hay que volver a pegar nada en los nodos. La versión mínima
sigue en v0.9.10.

- **«Proveedores»**, en el menú: agrupa las claves por quien las da (LiteLLM, OpenRouter, GitHub, Telegram…) o por el servicio que las usa.
- **Avisa de la clave que comparten varios servicios**: el proveedor no puede decir cuál de ellos la usa, y al cambiarla hay que cambiarla en todos.
- **Avisa cuando otros servicios entran con la clave propia de uno**, como la maestra de LiteLLM: quien la tiene puede administrarlo.
- **No hay que rellenar nada.** La bóveda deduce el proveedor de la dirección de la prueba o del panel, o del nombre del secreto. Si se equivoca, se corrige
  en la ficha («Cambiar el proveedor»), y también se puede escribir al dar de alta. Queda en el registro, en `proveedor`.
- Solo lee lo que la bóveda ya tiene apuntado: no pregunta nada al proveedor ni sabe cuánto se gasta.

## 0.15.0
Seguridad: no

La bóveda lleva también los servicios que corren en Kubernetes (k3s). **Cambia el receptor**, pero solo hace falta volver a pegar la línea del alta en
las máquinas donde quieras usar Kubernetes: las demás siguen igual. La versión mínima sigue en v0.9.10.

- **Un `Secret` es el `.env` de un servicio.** Se importa, se le ponen y quitan claves, se rota y se retira como los de siempre, despliegues como
  despliegues. La bóveda entra por SSH en el servidor, con su receptor. En [`docs/KUBERNETES.md`](docs/KUBERNETES.md).
- **Reinicia solo lo que usa ese `Secret`** y espera a que arranque con el valor nuevo. Si no arranca, dice cuál y por qué, y se puede volver atrás.
- **No quita una clave que un servicio necesita para arrancar**, y lo dice al simular. También dice qué servicio ya estaba caído antes de tocar nada.
- **Hasta dónde llega lo fijas tú** al dar de alta el servidor: los espacios de nombres. Los del sistema no se pueden dar.
- **No pisa lo de otros**: se niega si el `Secret` lo crea otro recurso, y avisa si lo puso Helm, Argo CD, Flux o `kubectl apply`.
- «Explorar» y «Buscar copias» miran también los `Secret`.
- **«Aplicar cambios» justo después de crear o importar un servicio ya no dice «Vuelve a ensayar».** La bóveda guardaba el cambio sola y eso
  caducaba la simulación que acababas de ver.

## 0.14.0
Seguridad: no

Quien propone puede mandar también el valor, cifrado. No cambia el receptor: no hay que volver a pegar nada en los nodos. La versión mínima
sigue en v0.9.10.

- **El valor va dentro de la propuesta.** Quien consigue una clave nueva la escribe en su campo al proponer un secreto o un cambio de valor. Se cifra al
  llegar y solo la abre quien aprueba. Hasta ahora había que pasarla por otro sitio, normalmente un chat. En [`docs/ACCESO.md`](docs/ACCESO.md).
- **Quien aprueba decide con qué valor se queda**: el que le mandan u otro. Puede verlo antes con su frase, y la bóveda le avisa si ese valor ya está
  guardado o si parece mal pegado. A quien lo manda no se le dice.
- **Una rotación propuesta con su valor se hace sin volver a pegarlo**, y al terminar la propuesta queda hecha.
- **El valor cifrado se borra al cerrar la propuesta**: aplicada, rechazada o retirada.
- **«Retirar»**: quien propuso algo puede echarse atrás mientras no se haya aplicado.
- Al quitar a una persona salen también los valores que mandó y se usaron, para rotarlos.
- Los agentes siguen sin poder mandar un valor: dicen dónde está.
- **Una variable que el servicio declara sin valor ya no sale como DISTINTO.** La comprobación en vivo se la pegaba al valor de al lado y daba por distinto uno
  que estaba bien (#1).

## 0.13.0
Seguridad: no

La bóveda, para un equipo: cada persona tiene un papel y su propia frase. No cambia el receptor: no hay que volver a pegar nada en los
nodos. La versión mínima sigue en v0.9.10. **Quien ya tiene usuario sigue pudiendo lo mismo**, y la frase de siempre no cambia.

- **Tres papeles**, en Miembros: **Proponer** (ve nombres y manda propuestas), **Aprobar** (abre la bóveda y trabaja con los secretos y los servicios) y
  **Administrar** (además, personas, agentes, máquinas, repositorio, versiones, avisos y firma). Hasta ahora, quien entraba y sabía la frase lo podía
  todo. En [`docs/ACCESO.md`](docs/ACCESO.md).
- **Cada persona abre la bóveda con su frase.** Se invita con un enlace de un solo uso y nadie tiene que decirle la suya a nadie.
- **Quitar a alguien no obliga a cambiar la frase de los demás.** La página enseña los valores que pidió ver, para rotarlos.
- **Quien solo propone tiene su propia parte**: pide guardar un secreto, dárselo a un servicio, añadir un servicio o cambiar un valor, y ve cómo va. Si pega
  por error el valor de un secreto, se le dice y no se guarda.
- **Los usuarios nuevos de la consola solo proponen**, salvo el primero o con `--papel`. `boveda acceso papel` lo cambia y `olvidar-frase` quita la frase propia.
- Avisos nuevos: al invitar, cambiar el papel o quitar a una persona, al cambiar una frase y cuando alguien propone algo.

## 0.12.0
Seguridad: no

El servidor MCP para los agentes va con la bóveda. No cambia el receptor: no hay que volver a pegar nada en los nodos. La versión
mínima sigue en v0.9.10.

- **`boveda-mcp.py`**, un solo fichero de Python 3.9 o posterior sin dependencias, conecta Claude, Codex u otro agente MCP con la bóveda.
  Lee nombres y propone cambios; no tiene herramienta para ver un valor, aprobar ni aplicar. Hasta ahora la bóveda tenía el canal y el
  código, pero el programa que los usa no estaba publicado. En [`docs/MCP.md`](docs/MCP.md).
- **Se baja de la propia bóveda** o de la etiqueta firmada en GitHub: Miembros › «Conectar un agente» da las órdenes y la huella que tiene que
  salir, la del fichero de la versión instalada.
- **`conectar` pega el código y ya está**: comprueba el certificado de la bóveda antes de mandar nada, guarda el testigo solo para tu
  usuario y da la orden exacta para Claude y para Codex.
- Habla la versión vigente del protocolo MCP (2026-07-28) y las anteriores.

## 0.11.0
Seguridad: no

Los agentes entran por la red local, sin Tailscale. No cambia el receptor: no hay que volver a pegar nada en los nodos. La versión
mínima sigue en v0.9.10.

- **Canal de agentes en la red local.** Un puerto aparte, solo para la API de agentes, en una IP privada de la máquina de la bóveda.
  Se abre y se cierra en Miembros › «Conectar un agente», sin reiniciar. Va con TLS y un certificado que crea la bóveda, y solo
  contesta a las máquinas de los agentes dados de alta. Hasta ahora el canal solo admitía una IP de Tailscale.
- **Un agente se conecta con un código de un solo uso.** Se pega en su máquina y ella recibe el token, que ya no pasa por tu
  pantalla y solo vale desde las máquinas que dijiste. El código lleva la huella del certificado: el agente no manda nada a quien no
  la tenga.
- **Con usuario y contraseña, los agentes no podían entrar.** Es el acceso de Docker y el de un proxy: la API contestaba 403 aunque el
  token fuera bueno. Ahora la dirección de la web también sirve la API de agentes, y lo que la abre es el token.
- **Docker:** `compose.agentes.yaml` publica el canal en la IP que digas.
- «Tokens de agente» dice desde qué máquina entra cada uno, y hay avisos al abrir el canal y al conectarse un agente nuevo.
- Cinco campos de formularios (nombres de token, de servicio y de passkey) vuelven a avisar al escribir algo que no vale: los
  navegadores ya no entendían su patrón. La bóveda lo comprobaba igual al enviar.

## 0.10.0
Seguridad: no

Los agentes proponen altas sin ver el valor, y el Resumen avisa de lo que hay fuera. No cambia el receptor: no hay que volver
a pegar nada en los nodos. La versión mínima sigue en v0.9.10.

- **Altas propuestas por un agente.** Para guardar una clave que ya está en una máquina, el agente dice cómo llamarla y dónde
  está (una variable de un `.env`, un valor entre comillas de un `build.gradle`, un fichero entero o un fichero en base64);
  tú lo revisas y la bóveda lee el valor. No pasa por el agente, ni por un terminal, ni por la página. Hasta ahora había que
  copiarlo a mano. En `docs/API-AGENTES.md`, el tipo `alta`.
- **Una propuesta se acepta en una página menos**: «Aprobar y ver qué cambia» enseña el cambio exacto, y se confirma ahí.
- **El Resumen avisa de una versión nueva y de los cambios del repositorio sin traer**, con su botón, y cuentan en la
  campana. Antes no salía nada hasta pulsar «Traer». Se mira al desbloquear y al abrir el Resumen, como mucho cada cuarto de
  hora, o con «Buscar novedades». Si las dos copias de los datos se han separado, lo dice en rojo.
- **«Traer»** lleva a la página de aceptar cuando lo que llega hay que revisarlo.
- **«Quedarse con el valor de la máquina»** vale también para un secreto que vive en un fichero suelto. Antes decía «desde la
  consola», aunque el valor cambiado fuera un token de una línea.
- El Resumen dice qué agente propone y qué; antes salía «?».

## 0.9.12
Seguridad: no

La comprobación de los destinos dice lo que encontró. No cambia el receptor. La versión mínima sigue en v0.9.10.

- **Lo que no se puede comprobar ya no es una diferencia.** El Resumen decía «encontró diferencias: 85 de 99 bien» y dejaba
  seis máquinas en «revisar», cuando lo que no era «OK» eran destinos que la bóveda no puede mirar desde aquí: los de
  infraestructura (su clave no está en ninguna máquina, a propósito), formatos que escribe pero no sabe leer de vuelta y
  los de escritura manual. Ahora salen como «N no se pueden comprobar desde aquí», con su «i».
- **Una máquina que no responde** es un aviso leve aparte («N máquina(s) no respondieron a la comprobación»), no una
  diferencia.
- **Los ficheros sueltos se ven.** La web no leía esa parte de la comprobación: un fichero distinto (el token del CI de una
  máquina, cambiado allí) solo hacía que saliera «encontró diferencias» sin decir cuál. Ahora sale con su nombre. Si la
  comprobación sale mal sin que ninguna fila diga por qué, se dice así y no se da por buena.
- **«Poner al día»** cuenta cada cosa por su nombre (bien, distintos, sin respuesta, no comprobables) en vez de llamar
  «distinto» a todo lo que no es «OK».
- El aviso de solo lectura dice dónde se acepta: en el Resumen, «Revisar y aceptar» (ya no hay «Salud» en el menú).

## 0.9.11
Seguridad: no

Lo que salió al repasar la bóveda de verdad tras la 0.9.10, y una Ayuda que enseña a usarla. No cambia el receptor: no hay
que volver a pegar nada en los nodos. La versión mínima sigue en v0.9.10.

- **Secretos partidos en el vault**: uno que se guarda en varias claves (`pdm_tokens` → `pdm_tokens__n5`, …) salía «falta
  en el vault» y contaba como «actuar» en el Resumen. Ahora cuenta como guardado. Al retirarlo, sus claves del vault no se
  tocan desde la web: se quitan desde la consola, y la página lo dice.
- **Destinos sin formato**: un destino que apunta a un fichero que no es un .env (un `config.php`) pero no dice su formato
  no salía en «Destinos de otro formato», así que no había cómo corregirlo. Ahora sale marcado «sin formato», con su
  «Editar», y el formulario obliga a elegir uno.
- **«Secretos que cambiaron en la máquina»** tiene un botón para volver a la máquina.
- **Ayuda**: abre con el informe técnico («Ver el informe técnico») y sigue con tutoriales paso a paso de cada pestaña del
  menú (qué es, qué se ve y cómo se hace cada cosa, con los nombres de los botones). Las explicaciones de cada «i» quedan
  plegadas al final, y un enlace a una de ellas la abre. El informe técnico lleva de vuelta a Ayuda.

## 0.9.10
Seguridad: sí

Sale de una auditoría de todo el código. Ningún fallo lo alcanzaba alguien de fuera: hacía falta poder escribir en el
repo de datos o ser root en una máquina, y que el dueño pulsara después. Cambia el receptor: tras actualizar, pega una vez
más la orden de «Conectar un nodo» en cada nodo (y la de alta en cada destino), y registra allí tu passkey de firma. La
versión mínima sube a v0.9.10.

- **«Traer»**: lo que llega del remoto es un dato hasta que lo aceptas. Git ya no ejecuta ningún hook al traer ni al
  comprobar; no se aceptan enlaces simbólicos ni submódulos; y al aceptar se enseña todo lo que cambia, con el contenido
  de las plantillas y del mapa y qué secretos empieza a pedir cada una. Los caracteres que no se ven salen con su código, y
  lo que no se pueda enseñar entero no se puede aceptar. Vale también en un repo que no creó la bóveda.
- **Las herramientas del motor** se lanzan siempre aisladas: un módulo de Python dentro del repo de datos no se carga.
- **«Importar»**: un `.env` que ya trae `${SECRET:…}` se rechaza, y no se guarda en claro lo que parece un secreto y no se
  puede marcar, las líneas que no se entienden ni los comentarios. Si el fichero cambia entre la página y el botón, se
  para. Un salto de línea raro (U+2028 y parecidos) no entra en el vault ni parte una línea al leerlo.
- **Simular** cuenta las variables repetidas y las líneas sin «=». Si la plantilla pide un secreto que el mapa no destina a
  ese programa, lo dice y hay que marcarlo para poder aplicar. Rotar, cambiar un valor y retirar se niegan mientras no
  esté en el mapa. **Si escribiste plantillas a mano**, declara sus destinos antes de rotar.
- **«Darle acceso directo»** a un CT pide la firma de tu passkey, siempre, y no se hace en uno que ya tiene receptor.
- **Postfix en un nodo**: de `/etc/postfix` la bóveda solo toca `sasl_passwd`. Y en un nodo no escribe ejecutables.
- **El nivel `root` equivale a root completo**, y ahora se dice: antes de firmar se ve entero el fichero que se va a
  escribir.
- **Entrar**: rellenar el nombre con espacios ya no estrena límite de intentos.
- **Volver a pegar la orden de un nodo** ya no amplía lo que la bóveda alcanza en él: se quedan las máquinas y las carpetas
  que tenga en sus límites. Antes reponía las de fábrica y pasaba una lista de máquinas a «todas». Para ampliar,
  `--cts-nodo` y `--raices`.
- **El ayudante** no deja a la web cambiar quién entra con la bóveda ya instalada.
- **Avisos**: instalar o volver de versión avisa antes de hacerse; si la configuración de los avisos no se puede leer, se
  dice en todas las páginas y no se reescribe vacía; una fecha imposible de una máquina no tumba la comprobación nocturna.
- **API de agentes**: los rechazos sin token se anotan agregados y no llenan el disco.
- **Un nombre que ya está en el vault sin entrada en el mapa** no se pisa al dar de alta o importar.
- **Diagnóstico** dice qué clave del mapa está escrita dos veces.
- **El vault no pasa nunca en claro por el disco**: se cifra en memoria y el fichero solo cambia cuando ya está cifrado.
  «Publicar» se niega si algo de `vault/sops/` no lo está.
- **Rotar una contraseña de base de datos**: si el cambio da error, la bóveda pregunta a la base cuál de las dos
  contraseñas vale antes de deshacer nada; si no se puede saber, la nueva se queda en el vault y la operación, abierta. Un
  paso que no acaba a tiempo deshace como cualquier otro fallo. Cada rotación de base queda en el diario.
- **Cambiar un valor o rotar** comprueba antes de tocar nada que se va a poder desplegar.
- **Verificar** sin haber podido comparar nada dice «SIN VERIFICAR», no «Todo coincide».
- **Buscar copias** compara la ruta declarada, no solo la máquina, y no da el visto bueno si un nodo no pudo listar las
  suyas. **Pueden salir copias que ya existían** y antes se daban por buenas: el sitio de donde salió un secreto ya no
  cuenta como destino.
- **La prueba funcional** de un secreto solo manda su valor por http o https, y se ve a qué dirección antes de rotar.
- **Variables que solo tiene la máquina**: también se ven y se confirman las que llevan `export`, punto o guion. «Retirar»
  quita cada variable solo en el `.env` de su programa.

## 0.9.9
Seguridad: no

Arreglos vistos al aplicar en una máquina de verdad y un fallo de la rotación de MySQL. No cambia el receptor: no hace
falta volver a pegar nada en los nodos. La versión mínima sigue en v0.9.3.

- **Aplicar ya no borra en silencio lo que solo tiene la máquina**: el `.env` se escribe entero, y lo que la plantilla
  no tenía desaparecía (en una máquina de verdad, las dos variables del proxy de scraping). Ahora el desplegador no
  escribe nada mientras quede alguna sin confirmar. Vale para todo lo que despliega: aplicar, rotar, cambiar un valor
  y retirar (que confirma solo las variables que retira). En la simulación sale la lista, con «Importarlas antes» y
  una casilla «Sí, sobran: quitarlas de la máquina»; el botón dice cuántas se quitan.
- **Rotar una clave de MySQL** leía al revés el resultado de escribir en los destinos con formato: si todo iba bien
  salía con error y la contraseña ya cambiada; si fallaba un destino decía «Rotado». Ahora, como el de PostgreSQL:
  si algo falla devuelve la anterior a la base, al vault (con los bytes de antes, no con `git checkout`) y a los
  destinos con formato.
- **Importar**: una variable que está en varios servicios de la misma máquina se importa en todos (un solo secreto,
  con un destino por servicio), y si su valor no es el mismo en todos los ficheros no se importa. Ya no se ofrece lo
  que la plantilla tiene: con una simulación vieja se podían duplicar secretos con otro nombre.
- **Secretos que cambiaron en la máquina**: los que no tienen huella en el registro también se pueden marcar; la
  bóveda guarda el valor de la máquina con su huella.

## 0.9.8
Seguridad: no

No cambia el receptor: no hace falta volver a pegar nada en los nodos. La versión mínima sigue en v0.9.3.

- **Secretos que cambiaron en la máquina**: en la ficha de cada máquina de la que la bóveda captura secretos,
  «Comprobar si alguno cambió» lee cada uno allí y lo compara con el que guarda la bóveda. Solo compara huellas con
  pimienta: el valor no sale de la máquina. Si alguno cambió (por ejemplo, lo cambió el propio proyecto), puedes
  marcarlo y pulsar «Quedarse con el valor de la máquina». La bóveda lo captura, guarda su huella nueva en el mapa,
  vuelve a simular y te lleva a la ficha. Si el valor cambió otra vez desde que se mostró, o la captura falla, no se
  toca nada. Si ese secreto también va a otras máquinas, la ficha avisa de que la próxima vez que apliques allí se
  escribirá el valor nuevo. Se anota en Actividad y en el diario.
- Sin quedarte con el valor nuevo, aplicar cambios en esa máquina sigue escribiendo el de la bóveda.
- El mensaje de una importación que falla por «HUELLA≠» dice dónde mirarlo.

## 0.9.7
Seguridad: no

Arreglos vistos al importar otra vez en una máquina de verdad. No cambia el receptor: no hace falta volver a pegar
nada en los nodos. La versión mínima sigue en v0.9.3.

- **Importar solo captura lo que marcas**: antes capturaba todos los secretos de la máquina. Si alguno que ya estaba
  en la bóveda había cambiado allí («HUELLA≠»), la captura entera se paraba y no se importaba nada. Ahora se
  capturan solo los marcados (`--secreto` se puede repetir). Los que cambiaron en la máquina se siguen viendo al
  simular, pero ya no impiden importar los nuevos.
- **Mientras la bóveda trabaja no se puede tocar nada**: un velo tapa la página y la difumina, con una rueda y lo
  que lleva. Lo de debajo no recibe clics ni teclas. Si pasan 45 s, deja quitar el aviso sin repetir la acción.

## 0.9.6
Seguridad: no

Arreglos vistos al importar en una máquina de verdad. No cambia el receptor: no hace falta volver a pegar nada en
los nodos. La versión mínima sigue en v0.9.3.

- **Importar lo que solo está en la máquina**: sin marcar nada, la página decía «Hecho. No se marcó ninguna
  variable.» y «Volver» llevaba al mismo formulario; parecía que había importado. Ahora vuelve al formulario con un
  error. Las variables que por su nombre parecen secretos (también `…_HASH`, `…_SESSION…`, `…_SIGNING…`, `…_KEYS`)
  vienen marcadas «secreto»; las demás siguen en «dejar» para que decidas tú.
- Tras importar, la bóveda vuelve a simular la máquina y te lleva a su ficha, que dice qué se importó. Lo importado
  ya no sale como «solo en la máquina». Si la simulación falla, lo importado se queda y la ficha lo dice.
- **Se ve cuando la bóveda trabaja**: al enviar un formulario, su botón enseña una rueda y no se puede volver a
  pulsar, y sale una barra arriba. Al ir a una página que tarda (por ejemplo «Importarlas», que calcula las huellas
  en la máquina), la misma barra. Dentro de una hoja, «Cargando…» con su rueda. Las descargas no se marcan.

## 0.9.5
Seguridad: no

Arreglos de interfaz vistos al probar la 0.9.4. No cambia el receptor: no hace falta volver a pegar nada en los nodos.

- **Desbloquear**: en la hoja, el campo de la frase ya no se estira al lado del texto; el texto va debajo. La regla
  de los diálogos de confirmación (botones en fila) ya no se aplica a los formularios de las hojas.
- **Campos de texto**: los que no llevan `type` y los de correo tienen el mismo estilo que los demás (antes salían
  pequeños y grises), y su texto ya no sale en negrita.
- **Avisos**: se elige el tipo de canal (Correo, Telegram, Webhook) con un botón y solo sale su formulario, con cada
  campo debajo de su etiqueta.
- **Versión mínima**: ya no sube en cada versión, solo en las que arreglan algo de seguridad (`docs/FIRMA.md`).
  La de esta es v0.9.3, la última con `Seguridad: sí`, y la regla de la CI no deja ponerla por debajo de esa. El
  suelo de una instalación nunca baja: donde ya se instaló la 0.9.4, sigue en v0.9.4.
- **Firma**: al dar de alta una passkey de firma, la página se recarga y la passkey sale en la lista sin tener que
  recargar a mano.

## 0.9.4
Seguridad: no

No cambia el receptor: no hace falta volver a pegar nada en los nodos.

- **Una clave por uso** (docs/CLAVES-POR-USO.md): la guía para partir una clave que entra en todas las máquinas en
  claves por uso con el catálogo de root: ver dónde entra (Quién entra dónde), generar una nueva en la máquina que la
  usa, autorizarla solo donde hace falta (con `from=`, `restrict` y, si se puede, `command=`), cambiar lo que usaba
  la vieja y quitarla de cada sitio. El aviso «Entra en N máquinas» de Claves SSH lleva a su ayuda.
- Ayuda «ⓘ» en «Root (firmado)».

## 0.9.3
Seguridad: sí

Cambia lo que la bóveda puede pedir a un nodo o una máquina: tras actualizar, pega una vez más la orden de «Conectar
un nodo» en cada nodo (y la de alta en cada destino). Donde el nivel no es `root`, todo sigue igual.

- **El catálogo de root** (docs/DISENO-0.9.md §3): en la página de una máquina o de un nodo con nivel `root`,
  «Root (firmado)». Una lista fija, sin «ejecutar un comando»: generar una clave SSH en la máquina para un usuario
  (la privada no sale de allí; vuelve la pública), borrarla, añadir o quitar una línea en el `authorized_keys` de
  cualquier usuario (con `from=`, `command=`, `restrict` y comentario `boveda:NOMBRE`), leer o escribir cualquier
  fichero (con la huella de lo que hay y copia previa), reiniciar, parar o arrancar un servicio y crear, bloquear o
  desbloquear un usuario. Cada orden la firma tu passkey y la comprueba la máquina; cada una, hecha o no, sale por
  los avisos. Sin un canal de aviso comprobado no se ofrece.
- **Lo que ni root toca**: los límites, el firmante, las passkeys y el propio receptor (`/etc/boveda`,
  `/usr/local/lib/boveda`, `/var/lib/boveda`), `/etc/pve/priv`, cualquier `authorized_keys` como fichero entero (se
  cambian línea a línea) y la línea con la que entra la bóveda: ni se quita ni se repite su clave sin la orden
  forzada. Las rutas se vuelven a mirar en la máquina con los enlaces resueltos. No se para `ssh` ni la interfaz de
  Proxmox, y root no se crea ni se bloquea.
- **Claves de fuera**: las que la bóveda hizo generar en una máquina salen en Claves SSH («Claves generadas en sus
  máquinas», solo la pública) y, en «Quién entra dónde», como «generada por la bóveda en…».
- **Renunciar a un nivel desde la web**: en «Cambiar el nivel», la bóveda puede quedarse por debajo de lo que le dio
  la consola (va en la configuración firmada, que solo puede bajarlo) y volver después a lo de la consola. Se avisa.

## 0.9.2
Seguridad: sí

Cambia lo que la bóveda puede pedir a un nodo o una máquina: tras actualizar, pega una vez más la orden de «Conectar
un nodo» en cada nodo (y la de alta en cada destino). Sin passkeys registradas en una máquina, todo sigue igual.

- **Passkeys de firma** (Configuración › Firma): una passkey (ES256 o RS256) que no sirve para entrar, sino para
  firmar lo que cada máquina reserva a tu firma. La bóveda guarda solo su parte pública y da la orden de consola que
  la registra en un nodo o una máquina (`instalar_nodo.py --passkey …`, con su huella para comprobarla allí;
  `--quitar-passkey ID` la quita). Necesitan `BOVEDA_URL` (https). Cada alta y baja sale por los avisos.
- **Orden firmada, comprobada por la máquina** (`firmada OBJETIVO ÍNDICE`): la web arma un lote de órdenes, lo
  firmas con la passkey y cada máquina comprueba ella misma, sin librerías, la firma (ES256 o RS256), el origen, el
  sitio, que la passkey comprobó a la persona, que el lote no ha caducado (cinco minutos), que la orden es para ella
  y que no se usó antes. Queda en su registro con el nombre de la passkey. Quien tomara la bóveda no podría firmar:
  le faltaría tu passkey.
- **Con passkeys registradas, la clave de entrada pide firma.** Rotarla en un nodo o destino que tenga alguna exige
  tu firma: la página lo dice y «Firmar con tu passkey» firma de una vez toda la rotación (añadir la nueva, dejarla
  sola o, si cancelas, volver a la de antes). Una firma que no vale, aquí o en una máquina, sale por los avisos.

## 0.9.1
Seguridad: sí

Cambia lo que la bóveda puede pedir a un nodo o una máquina: tras actualizar, pega una vez más la orden de «Conectar
un nodo» en cada nodo (y la de alta en cada destino). Sin `--nivel`, todo sigue como estaba (`secretos`).

- **Niveles por máquina** (docs/DISENO-0.9.md §1): `lectura` (ver lo que hay, sin escribir nada), `secretos` (lo de
  siempre) y `root` (para el catálogo de la 0.9.3, cada operación firmada por tu passkey). Los fija la persona en la
  consola de cada nodo o máquina, por CT, VM, el propio nodo o `local`: `instalar_nodo.py --nivel 142=root --nivel
  nodo=lectura`. La bóveda no puede subírselos: una configuración firmada que pida más se rechaza; bajar sí. El
  receptor rechaza cada operación que pide más nivel del que tiene su objetivo, con la orden de consola que lo sube.
- La página de cada máquina y la de cada nodo dicen su nivel, qué puede hacer la bóveda con él y la orden para
  cambiarlo. Un nivel que cambia (lo ve el inventario) sale por los avisos; una máquina en `root` sin ningún canal de
  aviso comprobado lo dice en amarillo.
- **Quién entra dónde** (Claves SSH): «Mirar las claves de las máquinas» pide a cada nodo, CT y VM encendidos y
  destino sus claves SSH (operación `claves_listar`, nivel `lectura`): por usuario, las privadas de `~/.ssh` (solo su
  huella) y las líneas de su `authorized_keys` (huella, usuario, `from=`, `command=`). Nunca sale el contenido de una
  clave: el receptor filtra cada línea y la bóveda vuelve a validar y solo guarda huellas. Se cruzan por huella, con
  las claves que guarda la bóveda y con su clave de entrada: avisa de una clave que entra y nadie conocido tiene, y de
  una que entra en tres máquinas o más.

## 0.9.0
Seguridad: sí

Cambia lo que la bóveda puede pedir a un nodo: tras actualizar, pega una vez más la orden de «Conectar un nodo» en
cada nodo. Es la última vez para la clave de entrada: desde ahora la bóveda la rota sola (docs/DISENO-0.9.md).

- **Avisos** (Configuración › Avisos): correo, Telegram o un webhook (ntfy, Gotify, Discord, Slack, Matrix…). Cada
  canal se comprueba con un código que la bóveda manda por él y tiene «Enviar prueba». Se avisa de: una persona que
  entra desde un sitio nuevo (dirección y navegador), una passkey nueva o quitada, una contraseña cambiada, muchos
  intentos de desbloqueo, una operación que queda a medias, cada paso de la clave de entrada, una versión instalada
  o aceptada, la copia remota, nodos y destinos dados de alta o quitados, un token de agente nuevo y los propios
  canales (quitar uno avisa antes por todos, también por él). Un aviso nunca lleva un valor. Recomendables, no
  obligatorios. La contraseña, el token o la URL del canal se guardan en el estado (`avisos-secretos.json`, 0600),
  no en el vault: la comprobación nocturna avisa sin la sesión abierta. Los manda un hijo del motor
  (`boveda.motor.avisos`): la web sigue sin abrir conexiones.
- **Comprobación nocturna** (A10), a la hora que se elija (03:30 si no se dice; vacía, no se hace) o con «Comprobar
  ahora». Sin abrir la identidad: si los nodos y destinos contestan, si su receptor está al día, si algún fichero que
  entrega la bóveda cambió después de la última entrega o simulación (o ya no está), operaciones a medias de más de
  una hora y personas o passkeys nuevas (también las dadas de alta en la consola). Si encuentra algo, avisa.
- **La bóveda rota sola la clave con la que entra en los nodos.** El receptor 0.9.0 acepta `entrada nodo
  leer|anadir|dejar` como el de una máquina: la línea nueva copia la de ahora (`command=`, `restrict`, `from=`), nunca
  hay más de dos claves de la bóveda, y en Proxmox se escribe `/etc/pve/priv/authorized_keys` solo si el enlace de
  root apunta exactamente ahí. El registro del nodo guarda la huella de cada clave que entra o sale, y cada paso sale
  por los avisos. Un nodo con el receptor de antes sigue por su consola, como hasta ahora.

## 0.8.14
Seguridad: no

La interfaz de la 0.9 (docs/INTERFAZ-0.9.md), sin los avisos, que llegan con la 0.9.0.

- **Menos pantallas.** El Resumen junta las cifras y todo lo pendiente (Operaciones y Diagnóstico ya no son páginas
  aparte). Infraestructura junta Nodos y Destinos, en lista o en mapa. Servicios, Secretos y Claves SSH llevan las
  mismas pestañas de estado. Configuración queda en cuatro filas.
- **Hojas.** Cambiar valor, Ver el valor, Rotar, Retirar, las simulaciones y sus resultados se abren encima de la
  página, sin salir de ella. Sin JS siguen siendo páginas.
- **Ficheros enteros por máquina.** Con el formato nuevo (`"111": {ruta: …}`), cada fichero sale en la ficha de su
  máquina. Los del formato de antes siguen en `/entornos`.
- **Tras entregar, se vuelve a simular** la máquina y dice si quedó idéntica o qué diferencia queda.
- **Publicar sola.** Cada cambio aplicado se guarda con un mensaje que escribe la bóveda (solo nombres, nunca un
  valor) y se sube si hay copia remota. «Publicar» solo sale si eso falla. `BOVEDA_PUBLICAR_SOLO=0` vuelve a lo de
  antes.
- **«Poner al día»** en un solo trabajo: aceptar (con la frase una vez), regenerar las huellas, comprobar la
  coherencia, simular todas, comprobar los destinos y actualizar los nodos. Se para en el primer paso que falla.
- **Rotar busca las copias al abrirse**, si no hay una búsqueda vigente.
- **Retirar un secreto con destinos** en un solo plan: quita la variable de cada plantilla, entrega, y solo si todo
  salió bien lo quita del vault y del mapa.
- **Nodos.** La lista de CT y VM se actualiza sola si tiene más de un día, y «Enviar la configuración a todos los
  nodos» va de una vez.
- **Un solo «Importar» por máquina**, con lo que vio Explorar (guardado con su fecha) y las variables que solo están
  en la máquina.
- **«Quitar los duplicados»** de los valores sin secreto en el mapa: los que valen lo mismo que uno del mapa, de una vez.
- **Desbloquear sin perder el sitio.** Una acción que pide la sesión abierta enseña el desbloqueo y vuelve a la página
  desde la que se pidió.
- **«Nueva clave»** de Claves SSH llega con el tipo SSH elegido.

## 0.8.13
Seguridad: no

- **«Retirar programa» y «Mover de CT» con el mapa escrito en una línea.** Los despliegues de una línea
  (`  dashboard-v2: {ct: 121, env: …}`), las listas de destinos en una línea (`destinos: [{ct: 121, …}]`) y los
  elementos `- {ct: 917, …}` acababan en «no se puede editar»: es como está escrito el mapa de verdad, y al retirar
  el Dashboard (CT 121) hubo que editarlo a mano. Ahora se pasan a bloque antes de editarlos, el resultado se sigue
  comprobando contra lo esperado, y una línea con un comentario al final se sigue negando (se perdería).

## 0.8.12
Seguridad: no

- **«Aplicar» ya no quita los PEM de un .env.** Las variables multilínea de un programa (destino `env_ml`, el par JWT
  del CT 121) van en lo que se entrega, escapadas como las escribe su destino. Antes la plantilla las tenía como
  comentario: la entrega escribía el PEM en su línea y, acto seguido, el .env entero sin ella; y la simulación las
  daba como «solo en el CT». Si el valor no se puede leer, la simulación se para en vez de entregar un .env sin él.
- **Las subclaves no son «valores sin secreto en el mapa».** `pdm_tokens__n5`, `ci_runner_credenciales__runner`,
  `calibre_web_keys__key`… son partes de un secreto que sí está en el mapa (de 12 avisos, quedan los 5 de verdad).
- **«Simular los pendientes» repite también las simulaciones que no salieron alineadas** (una vieja, de antes de
  adoptar o de entregar, seguía diciendo PARCIAL o DIFF), y **«Volver a simular todas»** las repasa todas. La tabla
  dice cuándo una se entregó después de simularla.
- **Los destinos del propio nodo ya no salen «SIN RESPUESTA» en «Comprobar los destinos».** El `sasl_passwd` de n5 y
  ser6 se lee con `leer`; la orden del nodo no acepta `vivo` sobre el nodo, y la respuesta vacía se contaba como caído.

## 0.8.11
Seguridad: no

- **«Ver el valor» a la vista.** En la ficha de un secreto el botón (con el icono del ojo) está junto a «Rotar» y
  «Cambiar valor»; antes estaba dentro de «Más acciones». En «Cambiar valor», «Ver el valor actual» enseña el de ahora
  y vuelve a esa página. Sigue pidiendo la frase otra vez y quedando anotado, como «Revelar».
- **«Comprobar los destinos» con varios programas en un CT.** La variable de un programa secundario se buscaba en el
  .env del principal y salía «n/d» (CT 139). Ahora cada programa se busca en su fichero.
- **Un PEM escapado en un .env ya no sale DISTINTO.** Las claves en una línea con `\n` (y el `\n` final, como en
  el CT 121) son el mismo valor que el del vault.

## 0.8.10
Seguridad: no

- **«Simular los pendientes» en Diagnóstico.** Los programas que no se han simulado nunca se simulan de una vez, con el
  mismo ensayo (solo lectura) que «Simular cambios» de cada máquina. Antes había que entrar en cada CT.
- **El botón que faltaba en la página de un nodo: «Actualizar la lista de CT y VM».** La acción existía desde la 0.5,
  pero ninguna página la ofrecía.

## 0.8.9
Seguridad: no

- **«Configuración» en Importar secretos detectados copia la línea del CT a la plantilla.** Antes no se tocaba: la
  página avisaba de «añádelas a mano», y la siguiente entrega completa quitaba esas variables del CT. En el CT 917
  eran 15 (interruptores, URLs, modelos). Ahora la línea pasa a la plantilla con el valor que tiene en el CT; el resto
  de variables del fichero se leen tapadas, y su valor no llega a la web. Una línea cuyo valor es un secreto del vault
  no se copia: hay que marcarla como secreto.

## 0.8.8
Seguridad: no

- **Regenerar las huellas desde Diagnóstico.** Cuando el vault cambia fuera de la bóveda (un commit desde otra
  máquina), las huellas se quedan de otra versión y «Comprobar los destinos» se para («sin huellas al día»). Solo se
  regeneraban como efecto de otra escritura. Ahora, con la bóveda desbloqueada, Diagnóstico → Huellas tiene el botón
  «Regenerar las huellas»; el fichero queda para «Publicar».
- **Infrastructure sin cubrir es un aviso, no un fallo.** Una bóveda sin la clave «infra» no puede abrir
  infrastructure ni regenerar sus huellas, y Diagnóstico decía «Las huellas no están al día» para siempre. Ahora lo
  explica en gris y no cuenta como algo que revisar. Services sin cubrir sigue siendo un fallo.
- **Lo pendiente de verdad.** El último ensayo de un programa que ya no está en el registro (retirado, o de una prueba)
  ya no sale en «Diferencias detectadas» ni cuenta como cambios sin entregar. Y los programas que no se han simulado
  nunca salen como pendientes, con el enlace a su máquina: hasta simularlos no se sabe si su CT está alineado.

## 0.8.7
Seguridad: no

- **Varios programas en un CT.** Un CT tenía como mucho un programa principal y uno secundario, y al importar un
  segundo `.env` de un CT que ya tenía programa la bóveda se negaba («ya está el programa…»). Pasó en el CT 139, que
  tiene tres ficheros con secretos en la misma carpeta. Ahora un CT tiene un principal (el del healthcheck y el de
  `--rollback`) y tantos secundarios como ficheros: importar o añadir un programa en un CT con principal lo marca
  `secundario`. Al desplegar el CT se comparan todos antes de escribir ninguno, y se escriben y reinician todos.
- Sigue sin valer que dos programas escriban el mismo fichero de un CT (el registro lo rechaza), dos principales,
  o secundarios sin principal. Si se retira o se mueve el principal, el primer secundario pasa a principal.
- Al importar un segundo fichero de una carpeta ya importada, el nombre propuesto lleva el del fichero
  (`weadding-staging-secretos`) en vez de repetir el de la carpeta.

## 0.8.6
Seguridad: no

- **«Publicar» en un repo de datos sin autor.** Un repo traído de fuera (un clon) puede no tener `user.name`, y el
  usuario del servicio no tiene configuración global: git se negaba a guardar («Author identity unknown»). Pasó
  en producción con el primer «Publicar». Ahora la bóveda firma como `boveda`, igual que en los repos que crea; si
  el repo ya tiene autor, se respeta.
- **Los hooks del repo de datos usan el motor de la bóveda.** El pre-commit de homelab-ops comprueba huellas y
  colados llamando al motor por `ops/lib/envoltorio.py`, que buscaba un motor instalado aparte en `$HOME` (el de
  antes de la bóveda) y abortaba el commit. La bóveda le pasa ahora su propio intérprete (`BOVEDA_PYTHON`).

## 0.8.5
Seguridad: no

- **«Publicar»**: Guardar y Subir en un paso. El botón de la cabecera, «Publicar (N)», abre un formulario que pide
  el mensaje (si hay algo sin guardar), lo guarda y lo sube a la copia remota. Si guardar falla, no se sube nada;
  si subir falla, lo dice y el botón sigue avisando. Sin copia remota, se queda guardado aquí. «Guardar» sale de
  Configuración: lo pidió el dueño, no tenía sentido ahí ni como dos pasos.
- El botón y «Publicar» cuentan solo los ficheros que guarda la bóveda. Los demás cambios del repo de datos salen
  aparte en la página Publicar. Antes, un fichero ajeno dejaba el botón encendido para siempre.

## 0.8.4
Seguridad: no

- **Ficheros enteros** (Configuración → Ficheros enteros, `/entornos`): los `.env` de una máquina de desarrollo que
  el repo de datos guarda enteros en `vault/sops/entornos-locales.sops.yaml`. La lista sale sin descifrar (en un
  YAML de SOPS las rutas van en claro), y cada fichero se revela como un secreto: pidiendo la frase otra vez, una
  vez y anotado en la auditoría sin el contenido. Si el fichero no está cifrado para la bóveda, la página lo dice
  y da la clave pública que hay que añadir con `sops updatekeys`. La auditoría del 18-12 los encontró guardados
  pero fuera del alcance de la bóveda.

## 0.8.3
Seguridad: no

- **«Guardar (N)» / «Subir (N)» en la cabecera** cuando hay algo pendiente: ficheros cambiados sin guardar, o
  cambios guardados que la copia remota aún no tiene (contado sin red, contra lo último que se trajo). Lleva a la
  página Guardar, que ahora dice que nada se guarda ni se sube solo y cuántos cambios faltan por subir. La 0.8 quitó
  «Guardar» del menú y nada avisaba: en producción quedaron sin guardar claves nuevas y valores quitados.

## 0.8.2
Seguridad: no

- **Valores sin secreto en el mapa** (`/vault/sobrantes`, enlazada desde Diagnóstico): las claves que siguen en el
  vault cuando su entrada del mapa se quitó a mano o en un cambio del repo de datos. Solo nombres, sin descifrar
  nada. Dice si el valor es igual al de un secreto del mapa (por la huella), y deja quitar del vault las de
  `services`, con simulación, confirmación, diario y auditoría, como «Retirar». Las de infrastructure no, porque
  piden la clave «infra». Salió con `PANEL_HEALTHCHECKS_CLAVE`, que era una copia de `healthchecks_api_key` y no
  se podía quitar desde la bóveda.

## 0.8.1
Seguridad: no

**La imagen Docker** (`docs/DOCKER.md`), lo último de la 0.7 (`docs/DISENO-0.7.md`).

- `Dockerfile`: la web y el motor en modo personal, sin root y sin ayudante, con el estado en el volumen
  `/var/lib/boveda`. La base va fijada por digest (Debian 13) y sops por sha256 (el mismo del CI). Las dependencias
  salen de `requirements.lock` con sus hashes, y el código queda de solo lectura, como en producción.
- `empaquetado/docker/`: tres compose para llegar a la web sin que deje de escuchar solo en `127.0.0.1`.
  `compose.yaml` va con Tailscale (`serve`, funnel prohibido), `compose.proxy.yaml` con Caddy y `compose.local.yaml`
  con la red del anfitrión. Todos llevan el sistema de ficheros de solo lectura, ninguna capacidad, ni volcados de
  memoria ni swap.
- `BOVEDA_EMPAQUETADO=docker`: la página Versiones dice cómo se actualiza (imagen nueva de la etiqueta firmada). En
  modo personal ya no dice «Modo taller».
- La versión del menú sale del `pyproject.toml` que va junto al código. En producción salía vacía.
- `tests/docker-humo.sh`: construye la imagen, la arranca endurecida y comprueba lo que promete `docs/DOCKER.md`.

## 0.8.0
Seguridad: no

**La interfaz nueva**, la del prototipo «Bóveda 4» (`docs/INTERFAZ-0.8.md`).

- **Menú lateral** sin «Más», en tres grupos: Resumen; Gestión (Infraestructura, Servicios, Secretos, Claves SSH,
  Dependencias); Supervisión (Operaciones, Actividad). Abajo, Miembros y Configuración. En la cabecera van el
  buscador (Ctrl+K), el tema claro u oscuro, la campana de avisos y la sesión.
- **Pantallas nuevas**: Resumen (la portada; la infraestructura pasa a `/infraestructura`, con el árbol a la
  izquierda), Buscar, Claves SSH, Dependencias (el mapa secreto → servicios → máquinas), Operaciones (por fases),
  Miembros y Configuración.
- **Servicios** en tarjetas o en lista, con pestañas por estado. **Secretos** con «Compartidos» y «Externos».
- **Vocabulario de la web**: Servicios, Simular cambios, Aplicar cambios, Importar secretos detectados, Diferencias
  detectadas, Tokens de agente, Sin comprobar, Operación en curso. «Salud» es ahora «Diagnóstico», en
  Configuración.
- Todo sigue funcionando sin JS, con la misma CSP y sin enseñar ningún valor.

## 0.7.5
Seguridad: no

- **La sesión desbloqueada no se cierra con el dueño delante.** Antes solo contaban las peticiones: leer una página o
  rellenar un formulario largo durante `BOVEDA_SESION_MIN` minutos bloqueaba la bóveda. Ahora el navegador cuenta el
  uso de verdad (teclado, ratón, rueda, tocar) y se lo dice al servidor como mucho una vez por minuto
  (`POST /sesion/seguir`, con CSRF).
- **Aviso como el de los bancos**, dos minutos antes del bloqueo por inactividad: «¿Sigues ahí?», con cuenta atrás,
  «Seguir trabajando» y «Bloquear ahora». Antes de avisar pregunta al servidor (`GET /sesion/estado`, que ni alarga
  la sesión ni va al registro): si otra pestaña la usó, no molesta. Al llegar a cero lleva a «Desbloquear» y vuelve
  a la misma página.
- **Tope de horas** (`BOVEDA_SESION_MAX_HORAS`, 12 por defecto, `0` = sin tope): desde que se desbloquea, se use o
  no; el aviso lo dice y ya no ofrece alargar.
- La cabecera dice «abierta» sin los minutos, que engañaban: el aviso llega a tiempo.

## 0.7.4
Seguridad: no

Última parte de la 0.7 (`docs/DISENO-0.7.md`), sin la imagen Docker (queda para después de la 0.8).

- **Darle acceso directo a un CT**, en su página: el nodo le instala el receptor de una máquina con lo que ya permite
  (carpetas, firmante, IP de origen) y la bóveda lo da de alta en «Destinos» con la clave de servidor que llega por el
  nodo. Operación nueva `dar_acceso` del receptor (0.7.4); `python -m boveda.motor.nodos acceso NODO CT NOMBRE`.
- La instalación de un nodo deja también `instalar_nodo.py` junto al receptor (lo necesita `dar_acceso`): vuelve a
  pegar la orden de «Nodos» para tenerlo.

## 0.7.3
Seguridad: no

Cuarta parte de la 0.7 (`docs/DISENO-0.7.md`): **claves SSH y de WireGuard como secreto**, y rotar la clave con la
que entra la bóveda.

- **Secretos de tipo clave** (`tipo: ssh` o `wireguard` en `services`, con su `publica` en el mapa): la bóveda la
  genera (Ed25519, X25519) o comprueba la que pegas; la ficha enseña la pública y su huella. Una clave SSH con frase
  se rechaza.
- **Formatos nuevos**: `clave_ssh` (la privada entera, `0600`), `authorized_keys` (la línea pública
  `tipo blob boveda:<secreto>` en el `authorized_keys` de un usuario), `wireguard` (`PrivateKey` del `[Interface]`) y
  `wireguard_par` (`PublicKey` del `[Peer]` marcado `# boveda: X`).
- **Receptor 0.7.3**: operaciones `autorizar` y `autorizadas`, solo para los usuarios que la persona deja en los
  límites (`--ssh-usuario`, o el campo nuevo del alta) y solo con las líneas `boveda:*`; corren como ese usuario.
  Operación `entrada` (solo en una máquina) para rotar la clave de la bóveda. Hay que volver a pegar la línea del
  alta para tenerlo.
- **Rotar una clave SSH** sin dejar a nadie fuera: añade la pública nueva, entrega las privadas, reinicia, quita la
  vieja y verifica. El verificador compara `authorized_keys` y los `.conf` de WireGuard con el mapa y el vault.
- **Rotar la clave de entrada** desde «Destinos» (`python -m boveda.motor.clave_entrada`): la nueva se suma por la
  conexión de ahora, pasa a ser la de entrar y se retira la vieja; mientras dura, ssh ofrece las dos. Los nodos de
  Proxmox, desde su consola.
- Alfabeto **Wi-Fi** en los generadores (sin caracteres que se confunden, hasta 63).
- `cryptography` pasa a ser dependencia propia (ya se instalaba con `webauthn`; la versión no cambia).
- La CI contra `sshd` real prueba además `authorized_keys` con un inicio de sesión de verdad y la rotación de la
  clave de entrada.

## 0.7.2
Seguridad: no

Tercera parte de la 0.7 (`docs/DISENO-0.7.md`): **ver qué hay en una máquina e importarlo**, y la rotación de las
contraseñas de base de datos sin `pct exec`.

- **Explorar**, en la página de cualquier máquina (guest de un nodo o destino): proyectos de `docker compose`,
  unidades de systemd activas y ficheros con aspecto de secreto, con los **nombres** de las variables de cada
  `.env` (las que parecen secretas, resaltadas). Nunca un valor. Operación nueva de solo lectura `servicios` en el
  receptor (`docs/ORDEN-FORZADA.md`); en modo libre, raíces fijas (`/opt`, `/srv`, `/home`, `/root`, `/var/www`)
  con la lista negra de una máquina. Con un receptor anterior, avisa de que hay que actualizarlo.
  `python -m boveda.motor.nodos explorar NODO GUEST` (o `explorar DESTINO`) desde la consola.
- **Importar un `.env` que ya funciona**: eliges el servicio, qué variables son secreto y cómo se rota cada una, y la
  bóveda crea el programa (el fichero como plantilla, con `${SECRET:x}` en las marcadas), guarda los valores cifrados
  con la huella que tenían al leerlos y termina en el ensayo. Si algo falla a medias, se deshace todo. No escribe en
  la máquina.
- **Adoptar en cualquier destino**, no solo en los CT, y aviso en todas las páginas de las máquinas de la 0.4 que
  quedan por migrar.
- **Las contraseñas de PostgreSQL y MySQL se rotan por operaciones** (`postgres_rol`, `postgres_probar`,
  `mysql_usuario`, `mysql_probar`): la clave por stdin con su sha256 anunciado, el rol declarado en la configuración
  firmada (sale de `bases_de_datos`). Funciona en un destino y por la orden forzada; `rotar_clave_bd` ya no usa
  `pct exec`. `ct_bd` y `postgres_ct` aceptan el nombre de un destino.
- **`destino:` en el mapa se rechaza** con un aviso que dice que se escriba `ct:` (se descartó el sinónimo: ver
  «Decisiones tomadas»).
- **El árbol de infraestructura enseña los destinos.**
- **CI contra un `sshd` de verdad** (`tests/test_072_sshd_real.py`): el programa de alta real, la configuración
  firmada con `ssh-keygen`, explorar, importar, entregar, `vivo`, buscar copias y los rechazos. Ensayado también en un
  CT Debian 13.
- **Ensayo de la web en una instalación real** (Caddy, sin Proxmox; un destino restringido con Docker y un
  `compose.yaml`, y uno libre con una unidad de systemd): alta, Explorar, Importar, ensayo, entregar, buscar copias,
  rotar y «Comprobar los destinos», de punta a punta. Destapó cinco fallos, cuatro de antes de la 0.7.2:
  - **`recrear` solo conocía `docker-compose.yml`**: con `compose.yaml` (el nombre de hoy) la entrega acababa en un
    `systemctl restart` de una unidad que no existe. Ahora vale cualquiera de los cuatro nombres de compose.
  - **No se podía rotar un secreto de un destino**: buscar copias no declaradas lo trataba como un nodo de Proxmox
    («inventario del nodo»). Ahora mira la propia máquina (con su receptor, o por ssh en libre, comparando en la
    bóveda), con su lista negra.
  - **Rotar y «Comprobar los destinos» no funcionaban con nodos conectados ni con destinos**: el verificador del
    proceso vivo (`motor/verificacion/vivo.py`) entraba con `ssh … pct exec … sh -s`, que la orden forzada rechaza.
    Operación nueva de solo lectura **`vivo`** en el receptor: el entorno de los contenedores que la configuración
    firmada declara, solo con las variables pedidas, y cuándo arrancaron sus unidades y cambiaron sus ficheros; los
    ficheros se leen con `leer`. El camino de siempre sigue para lo que no va por las operaciones.
  - **El healthcheck de un servicio de systemd por la orden forzada reventaba** (desde la 0.5): un atributo de
    `OrdenFirmada` (`estado`, la carpeta) tapaba la operación `estado`. Ahora es `ruta_estado`.
  - **Un destino libre y uno restringido con la misma máquina y el mismo usuario se pisaban**: la clave de la bóveda
    es una y `sshd` aplica una sola línea por clave. El alta lo rechaza.

## 0.7.1
Seguridad: no

Segunda parte de la 0.7 (`docs/DISENO-0.7.md`): **destinos por SSH**. La bóveda entrega a cualquier máquina Linux a la
que llegue por SSH, con su propia clave y sin Proxmox (`docs/DESTINOS.md`).

- **Página «Destinos».** Nombre, dirección, usuario, modo y carpetas. La bóveda prepara un programa de alta y enseña
  una línea para pegar en la máquina (`curl` + `sha256sum -c` + `python3 -I`). El código sirve una vez y caduca en 15
  minutos; la bóveda guarda solo su sha256. Sin curl o sin confianza en el certificado, «Descargar el programa».
  Después, «Escanear» y «Confirmar» con la huella que imprimió el programa, como con un nodo.
- **El receptor: la orden forzada en modo `maquina`** (`conectores/orden_forzada.py`, `instalar_nodo.py --maquina`).
  Las operaciones de servicio van a `local`, sin `pct`; la configuración firmada lleva una entrada `maquina`; lista
  negra propia (`/etc/boveda`, `/boot`, `/home/*/.ssh`… y ningún `.ssh` ni `.gnupg` en la ruta, dada o resuelta);
  el fichero de un servicio puede ser de su usuario, sus carpetas tienen que ser de root. `inventario` da la versión
  del receptor y los contenedores Docker. `docs/ORDEN-FORZADA.md`, «Modo máquina».
- **Modo libre**, en rojo: solo la clave (`restrict,from=`), sin receptor, con el usuario que pega la línea. Quien
  entra en la bóveda tiene una shell allí. Para máquinas sin `python3`.
- **Transporte SSH directo** (`elegir.OrdenFirmada`, `operaciones.SshLibre`): un destino restringido va a su receptor;
  uno libre, con los guiones de siempre. Si `estado/destinos.json` no se puede leer, no se entrega a nadie.
- **Migración de las máquinas de la 0.4.** Las de `boveda.yaml` con `ssh:` salen en Destinos «por migrar»; un destino
  con el mismo nombre las sustituye sin tocar el mapa. Hasta entonces siguen igual.
- **Quitar un destino** enseña la línea que retira la clave en la máquina. En una máquina, `--retirar-clave-ssh`
  puede dejar `authorized_keys` vacío (en un nodo sigue negándose).
- `python -m boveda.motor.nodos comprobar|inventario|configurar NOMBRE` vale también para un destino.
- Ensayo real contra un CT con `sshd`: la clave del receptor no da `id`, ni pty, ni reenvío, ni lee `/etc/shadow`
  ni escribe `authorized_keys`. De él salieron tres arreglos: dos destinos en la misma máquina comparten la clave de
  servidor (quitar uno no la borra), el inventario libre sin permiso de Docker no falla, y retirar en una máquina.

- **Ensayo de la web en una instalación real** (Caddy con `tls internal`, sin Proxmox): alta, escanear, confirmar,
  enviar configuración, programa nuevo, ensayo, «Entregar» y quitar, en restringido y en libre. Destapó tres fallos:
  - **El ensayo y el plan de rotación de una máquina con nombre salían vacíos** («(sin leer)», ERROR, sin poder
    entregar): el intérprete de la salida del motor solo aceptaba CT numéricos (`motor/interpretes.py`). Venía de la
    0.4 y afectaba también a las máquinas de `boveda.yaml`.
  - **Sin la clave de firma no había forma de crearla desde la web.** Quien instala sin Proxmox desmarca «usaré
    nodos» en el asistente y la clave queda pospuesta; el alta mandaba a Salud, que no la ofrece. Ahora Destinos
    tiene «Crear la clave de firma» (cifrada para la identidad y el rescate, como el asistente), la casilla del
    asistente habla también de máquinas por SSH, y un destino libre ya no la necesita.
  - **Con una autoridad propia, curl se niega**: la página del alta ofrece la misma línea con `curl -k`, igual de
    segura porque la huella se comprueba antes de ejecutar.

**En una instalación existente.** Nada cambia hasta dar de alta un destino. `destino:` en el mapa llega en la 0.7.2;
hasta entonces, `ct: NOMBRE`.

## 0.7.0
Seguridad: no

Primera parte de la 0.7 (`docs/DISENO-0.7.md`): **la bóveda se instala en cualquier servidor sin Tailscale** y deja de
llevar dentro nada de quien la escribió. Incluye la 0.6.0.

- **Qué hay delante de la web: `BOVEDA_FRENTE`** (`boveda/frente.py`, `docs/ACCESO.md`). `tailscale` (lo de siempre,
  y lo que vale si no se dice nada), `proxy` (tu proxy HTTPS en la misma máquina: Caddy, nginx, Traefik…, con
  `BOVEDA_URL=https://nombre`) o `local` (`http://localhost:8470`, o un túnel SSH). El asistente y el ayudante ya no
  exigen `tailscale serve` con proxy o local; con Tailscale, todo sigue igual.
- **Con proxy y local, la puerta es usuario y contraseña** (passkeys opcionales). La web no arranca, y el ayudante no
  marca la instalación, con `BOVEDA_ACCESO=tailscale` o con `BOVEDA_LOGINS` sin `BOVEDA_ACCESO=clave`: detrás de un
  proxy que da a Internet, la cabecera de Tailscale la puede poner cualquiera.
- **`instalar.sh --frente proxy --url https://NOMBRE`** y **`--frente local`** lo dejan escrito en `boveda.env`.
  `--tailscale` es `--frente tailscale`. Ejemplos de Caddy y nginx en `docs/ACCESO.md`.
- **El firmante de las versiones ya no va en el código.** El bloque que se pega en un nodo Proxmox lleva el firmante
  que el instalador fijó en `/etc/boveda/allowed_signers` (de root, solo lectura para la web), todas sus líneas si hay
  varias. Quien publica su propia versión firma con su clave. Sin ese fichero, o con una línea rara, no hay bloque.
- Los mensajes ya no mandan a `ops/instalar-motor.sh` ni a Bitwarden.
- **Copia remota en una carpeta local: «Conectar» comprueba que se puede escribir** (ensayo real de la 0.7.0). El
  servicio solo escribe en sus carpetas (`ProtectSystem=strict`): «Conectar» decía que sí y «Subir» fallaba con
  «unable to create temporary object directory». Ahora no se guarda el remoto y se dice cómo permitirlo
  (`ReadWritePaths` en un drop-in de `boveda.service`, o el dueño de la carpeta).
- `tests/mutantes.py`: la comprobación final («Restaurado») va por tandas. De golpe, en un proceso, el sistema la
  mataba por memoria y decía «NO PASAN» sin que fallara ninguna prueba.

**En una instalación existente.** Nada cambia: sin `BOVEDA_FRENTE` es Tailscale. Para pasar a un proxy propio: pon
`BOVEDA_FRENTE=proxy`, `BOVEDA_URL=https://nombre` y `BOVEDA_ACCESO=clave` en `/etc/boveda/boveda.env` (o repite
`instalar.sh` con `--frente proxy --url …`), crea tu usuario si no lo tienes (`boveda-ayudante acceso enlace NOMBRE`)
y reinicia `boveda.service`.

## 0.6.0
Seguridad: no

La bóveda no depende de ninguna máquina ni de ninguna cuenta concreta para guardar su copia: **dónde se guardan los
secretos se elige y se cambia desde la interfaz.** Incluye la 0.5.6 (la orden del nodo cambia: vuelve a instalarla
en cada nodo).

- **«Repositorio» (Más → Repositorio).** Enseña dónde está el repo de datos cifrado y su copia remota, y deja elegirla,
  cambiarla, probarla, traer de ella, subir a ella o dejar de usarla. Vale cualquier servidor git por SSH (GitHub,
  GitLab, Codeberg, Gitea, Forgejo, uno propio con puerto) o una carpeta de la máquina (un repo «bare» en otro disco).
  https no: obligaría a guardar una contraseña o un token de la cuenta.
- **La bóveda tiene su propia clave SSH** (`BOVEDA_ESTADO/remoto/clave`, 0600) y la enseña para registrarla como clave
  de despliegue con escritura de ESE repo. Usa `ssh -F /dev/null`, sin agente, con su propio `known_hosts`: nada de
  la configuración SSH de la máquina. Las instalaciones de antes, sin clave propia, siguen con el `ssh` del sistema
  hasta que elijas el remoto en «Repositorio».
- **La clave del servidor no se acepta a ciegas.** Se enseña su huella, la persona la confirma, y se vuelve a leer al
  confirmar: si cambió entre medias, no se guarda nada. La de github.com se compara con la que publica GitHub.
- **«Traer»** (en Repositorio y en Guardar) trae lo nuevo del remoto solo si avanza, también con cambios sin guardar
  en otros ficheros. Si las dos copias se separaron, no las mezcla: lo dice. Lo que no escribió esta bóveda queda en
  solo lectura hasta aceptarlo en Salud, como siempre. **«Subir»** rechazado porque el remoto va por delante dice que
  hay que traer antes (antes salía el error de git).
- **En el asistente de instalación, «Ya tengo un repo de datos en otro sitio» se hace en la web**: dirección, clave,
  huella y «Traer el repo». Ya no hace falta `gh`, ni una cuenta de GitHub abierta en el servidor, ni la consola.
  «Comprobar acceso» trae solo lo que se subió para dar acceso a la identidad nueva.
- Los hooks de `.git/hooks` no se ejecutan al traer ni al subir (solo los de `ops/hooks`, vigilados por el ancla,
  como en el motor). git solo habla SSH y carpetas locales (`protocol.allow=never` para lo demás).
- `instalar.sh` avisa si falta `openssh-client`.

## 0.5.7
Seguridad: no

Lo que sacó abrir el canal de agentes en el CT 140 (2026-12-16): Tailscale iba en modo userspace, el canal no podía
escuchar en la IP de la tailnet, y la web seguía sin canal y sin ningún aviso.

- **El canal de agentes no muere sin avisar.** Si no puede escuchar (la IP aún no está en `tailscale0` al arrancar, o
  no lo estará nunca porque Tailscale va en modo userspace), reintenta 2 minutos con un aviso por intento. Después deja
  un ERROR claro en el diario («canal de agentes CERRADO … La web sigue; los agentes no entran», con lo que hay que
  mirar) y sigue probando cada minuto sin llenar el diario. Cuando la IP llega, abre solo. «Abierto» solo sale cuando
  escucha de verdad: antes, «canal de agentes en …» salía aunque el bind fallase. La web de las personas no espera al
  canal ni cae con él. Un fallo que no se esperaba queda con su traza en el diario y el canal vuelve a empezar. El
  mapa y el despachador de waitress son del canal, y sus hilos arrancan solo con el canal escuchando: un
  `create_server` fallido deja su trigger, su socket y sus hilos, y reintentar así los habría acumulado. Pruebas:
  `tests/test_057_canal_reintento.py` (con un bind real a una IP de la tailnet que no es del equipo, el mismo fallo
  que en el CT 140).
- **`boveda.service` arranca después de `tailscaled.service`** (`After=`, sin exigirlo). Hace innecesario el drop-in
  que esperaba a la IP.
- **El guion de Proxmox crea el CT con `/dev/net/tun`** (`--dev0`, Proxmox VE 8.1 o posterior, si el nodo lo tiene) y
  deja Tailscale con TUN. En un Proxmox más viejo, o sin el dispositivo, sigue en espacio de usuario y avisa de que el
  canal de agentes no podrá abrir, con la orden para arreglarlo. Un `--ct-existente` no cambia de configuración.
- **El primer `tailscale up` lleva `--accept-dns=false`,** en el guion de Proxmox y en `instalar.sh --tailscale`. Con
  TUN, Tailscale se quedaría el `/etc/resolv.conf` del equipo, y la bóveda no usa MagicDNS.
- **`instalar.sh --tailscale` avisa** si Tailscale queda en modo userspace, y más claro si `boveda.env` ya tiene
  `BOVEDA_AGENTES_ESCUCHA`.

**En una instalación existente.** Al actualizar desde «Versiones» llegan el reintento del canal y la unidad nueva (el
instalador escribe la unidad de la versión que instala). El modo de Tailscale no cambia: un CT en userspace que quiera
el canal tiene que pasarse a TUN a mano (`docs/API-AGENTES.md`, «Tailscale con TUN»). Un drop-in que espere a la IP
antes de arrancar la web (como `boveda.service.d/canal-agentes.conf`) sobra: se puede borrar, o dejar, porque no
estorba.

## 0.5.6
Seguridad: no

Lo que sacó la primera entrega real a n5 con el registro de homelab-ops (2026-12-16). **Cambia la orden del nodo:**
hay que volver a instalarla en cada nodo (`instalar_nodo.py`).

- **Una carpeta de compose puede ser la propia raíz de los límites.** n5 tiene servicios con su compose en `/root`
  (`/root/n8n-docker` en el CT 110). `/root` entero no puede ser raíz, y la raíz `/root/n8n-docker` no admitía su
  propia carpeta, porque todo tenía que colgar de una raíz. Así, la configuración firmada del nodo, que lleva todos sus
  CT, se rechazaba entera, y ninguna entrega a ese nodo funcionaba. Ahora el compose puede ser la raíz misma. Un
  fichero sigue teniendo que colgar de ella, y una carpeta hermana o padre sigue fuera.

## 0.5.5
Seguridad: no

Lo que sacó la primera prueba de la bóveda personal en WSL (2026-12-15). No cambia nada de producción ni la orden
del nodo.

- **`boveda servicio instalar` comprueba que la web responde.** Antes decía «Hecho» aunque la web muriera al abrir el
  puerto (`Address already in use`: en WSL lo ocupaba un programa de Windows) y systemd la daba por «running».
  Ahora pide `/entrar`, mira que conteste la bóveda y no otro programa, y si no, dice cómo ver quién usa el puerto.
- **`--puerto` y `--url` ya no se ignoran en silencio** cuando `boveda.env` existe y dice otra cosa: la orden se niega,
  no toca nada y dice qué cambiar.
- **El aviso «todavía no hay bóveda» lleva a Arranque.** Antes la nombraba sin enlace y no está en el menú.
- **Una bóveda personal recién creada sale sana en Salud.** El arranque crea la pimienta de las huellas (0600, junto a
  la identidad: `BOVEDA_ESTADO/pimienta-huellas`); una bóveda sin secretos ya no pide `huellas.json`; y la
  comprobación de coherencia acepta un mapa sin sección `despliegues` (sale con el primer programa), como ya hacía la
  configuración del nodo.
- **Salud dice por qué no cuadran las listas** cuando la comprobación se para antes de comparar (antes, la lista roja
  salía vacía).
- **Bóvedas personales de antes, sin pimienta:** se crea sola en el primer alta o cambio; el mensaje de antes mandaba a
  Bitwarden y a una orden de homelab-ops.
- **Un secreto recién creado tiene fecha.** «Último cambio» es la fecha de alta mientras no se rote; antes salía «sin
  fecha» y contaba en «Sin cambiar hace más de un año».

## 0.5.4
Seguridad: no

- **Actualizar desde «Versiones» ya no deja la web caída.** El ayudante corre con `UMask=0077` y el instalador
  construía la versión nueva con esa máscara: carpetas `0500` y ficheros `0400`, solo de root. La web (usuario
  `boveda`) no podía ejecutar `boveda-web` (203/EXEC) y la URL daba 502. Pasó en el CT 140 al instalar la v0.5.3
  el 2026-12-15. Ahora la versión se construye con `umask 022` y se deja legible (`a+rX`) antes de quitarle la
  escritura, como las instaladas desde la consola. Prueba: `test_produccion_con_umask_077_deja_la_version_legible_para_la_web`.
- **Para pasar de la 0.5.3 a la 0.5.4** cuenta el instalador de la versión que corre, la 0.5.3, que aún tiene el
  fallo: instálala desde la consola del CT o, si la instalas desde la web, arregla los permisos después
  (`chmod -R go=u,go-w /opt/boveda/versiones/v0.5.4` y `systemctl restart boveda`). A partir de la 0.5.4 ya no hace falta.

## 0.5.3
Seguridad: no

Menos pasos y sin jerga (petición del dueño del 2026-11-27: «lo que queremos es fluidez»). No cambia la orden del
nodo: no hace falta volver a pegar el bloque.

- **La versión elegida en «Versiones» queda aceptada.** Elegir la etiqueta firmada y escribirla para confirmar ya es la
  aceptación: tras el reinicio no se pide la frase otra vez. Solo se acepta ese commit exacto, verificado, y solo la
  versión: la configuración de los datos sigue con lo que aceptaste.
- **Lo que hay que revisar, al desbloquear y con la misma frase.** Una versión instalada desde la consola, o la
  configuración del repo de datos (`.sops.yaml`, `ops/`, hooks) cambiada fuera de la web, se enseña en la página de
  desbloqueo, en palabras normales, con una casilla «Lo he revisado». Sin marcarla, se abre en solo lectura, como
  antes. Ya no hay que ir a Salud y escribir la frase dos veces.
- **Aviso de versión nueva** en la página de desbloqueo, y búsqueda de etiquetas en segundo plano al desbloquear (como
  mucho cada 6 h; mientras el repo sea privado, no encuentra nada).
- **El bloque del nodo sale del código instalado** (`/opt/boveda/actual/fuente`), no de un clon en `/root/boveda`:
  coincide siempre con la versión de la bóveda y no hace falta traer etiquetas a mano en la consola.
- Sin «motor», «anclar» ni «HEAD» en la web: «versión aceptada», «datos aceptados», «solo lectura hasta que lo revises».
- **Repo público** (decisión del dueño del 2026-11-27): el código se publica en un repo nuevo, con un primer commit
  limpio. Las guías descargan con `git clone` sin cuenta; `gh` solo hace falta para conectar un repo de datos
  privado. La CI corre en los runners de GitHub, no en una máquina propia. Los ejemplos usan nombres genéricos de
  nodos (`nodo1`, `nodo2`, `nodo5`).
- **CI en verde en los runners de GitHub**: el instalador ya no deja que shellcheck lea el `/etc/os-release` de la
  máquina (en Ubuntu 24.04 define `VERSION`), y las pruebas no dependen de la configuración global de git del
  runner (filtros LFS, identidad sin poner).
- «Buscar copias» llama VM a las VM (`VM130`), no `CT130`.
- Mutantes al día con el código (9 tenían un texto que ya no estaba); el de la etiqueta por defecto del guion lee la
  versión de `pyproject.toml` y no caduca en cada versión.

## 0.5.2
Seguridad: no

Arreglos de la prueba real de la 0.5 en nodo5 (2026-11-26). **Cambia la orden del nodo: tras actualizar, pega el bloque
del nodo una vez más en cada nodo.**

- **Escribir en una VM no funcionaba.** El guion de escribir (unos 5.000 caracteres) iba como argumento de `qm guest
  exec`, y el agente de QEMU falla con un argumento así («QEMU guest agent is not running») y se queda colgado un
  rato. Ahora, en una VM, el guion va por stdin delante del valor, con un arranque corto que lee exactamente sus bytes
  y no ejecuta nada si llegan cortados. Leer y buscar ya funcionaban (sus guiones son cortos), y también van así.
- **El motivo del fallo, no solo el código.** Un error de la orden del nodo dice qué pasó («qm guest exec falló
  (¿agente parado?)», «rechazada: ruta no permitida») en vez de solo «código 4».
- «Buscar ficheros con secretos» ya no ofrece para adoptar las copias que deja la propia bóveda al entregar
  (`RUTA.bak-AAAAMMDD-HHMMSS`).

## 0.5.1
Seguridad: no

La lista de Secretos y Revelar, con lo que se toma del «Baúl de Claves» (plan § 11, decisión D12 del dueño del
2026-11-26: I1 a I5 en esta versión). No toca el motor ni la orden forzada: no hace falta volver a pegar el bloque
del nodo.

- **Buscar en todo (I1).** «Buscar» mira el nombre, los programas, las máquinas de los destinos (número, nombre o el
  nombre del inventario del nodo), las variables, la nota y el panel, sin distinguir mayúsculas ni tildes; con varias
  palabras, tienen que estar todas. Nunca mira los valores. Con JS, la tabla se filtra mientras escribes y
  `Alt+B` lleva al buscador; sin JS, «Filtrar» hace lo mismo.
- **Accesos rápidos con contador (I2)**, encima de la tabla: Todos, De programas, De infraestructura, Falta en la
  bóveda, Sin destinos y Sin cambiar hace más de un año (o sin fecha). Son enlaces: funcionan sin JS. «Más filtros»
  queda para «Cómo se cambia» y «Programa».
- **«Copiar» en Revelar (I3).** Copia el valor al portapapeles. A los 30 s el valor sale de la página y la bóveda
  intenta vaciar el portapapeles; la página avisa de que el historial del portapapeles (Win+V) puede guardar una
  copia. El valor no va en ningún atributo. Sin JS, la página es como antes.
- **Una lista que se lee sin abrir cada ficha (I4):** «Cómo se cambia» con su nombre, la nota bajo el nombre, la
  columna «Último cambio» («sin fecha» si no la hay) y las cabeceras Nombre, Último cambio y En la bóveda ordenan la
  tabla.
- **Revelar, accesible.** «30 s más» alarga el tiempo; el valor se puede enfocar con el teclado (queda seleccionado
  para Ctrl+C); se anuncia «Quedan 10 segundos» y «El valor ya no se enseña»; si el navegador repone la página al
  volver con «Atrás», el valor se quita. El título dice «Valor de …».
- **Nombre propuesto sin el prefijo repetido (I5).** En el programa `prueba`, la variable `PRUEBA_TOKEN` propone
  `prueba_token`, no `prueba_prueba_token`. Si ese nombre ya existe o choca con otra variable del mismo formulario,
  se queda el largo. Los nombres que ya existen no cambian. Un nombre que ya está en el vault sin estar en el mapa
  (propuesto o escrito a mano) se rechaza en vez de pisar su valor, y Nuevo programa rechaza dos variables que darían
  el mismo secreto antes de escribir nada.
- «Sin cambiar hace más de un año» no cuenta los que no se cambian nunca (`no_rotar`), y cada fila dice por qué está
  ahí («hace más de un año», «sin fecha» o «fecha no válida»). En tablet, la columna «Tipo» se oculta para que quepa
  la tabla.

## 0.5.0
Seguridad: sí

Cambia lo que la bóveda puede pedir a un nodo: tras actualizar, pega el bloque del nodo una vez más en cada nodo.

La bóveda llega a todo un nodo de Proxmox, VM incluidas, y puede llevar lo que ya tienes. Decisiones del dueño
(2026-11-26): todos los CT y VM menos los excluidos, carpetas `/opt`, `/srv`, `/etc/postfix` y `/etc/ssl/private`,
VM por el agente de QEMU y adoptar cualquier fichero de esas carpetas.

- **Todos los CT y VM del nodo menos los excluidos.** Antes, la orden del nodo tenía una lista fija de CT y un CT
  nuevo obligaba a volver a pegar el bloque. Ahora vale cualquiera de ese nodo menos la propia bóveda (y los que
  excluyas con `--excluir`). El nodo comprueba en cada operación que el guest es suyo.
- **VM por el agente de QEMU** (`qm guest exec`), probado en nodo5: el nodo decide si un guest es CT o VM, con
  `timeout` dentro de la VM (el `--timeout` de qm deja el proceso vivo). La página de una VM sin agente dice cómo
  ponerlo.
- **La portada enseña todos los CT y VM** de cada nodo conectado, también los que aún no tienen programas, con su
  nombre, si están apagados y si a una VM le falta el agente (verbo `inventario`; se actualiza al conectar y con
  «Comprobar»).
- **Buscar y llevar lo que ya hay**: en una máquina, «Buscar ficheros con secretos» (solo nombres, tamaño y fecha) →
  «Crear un programa con este fichero» → «Adoptar». Adoptar funciona con un nodo conectado (antes el nodo rechazaba
  `pct exec … sh -s`) y también en VM.
- **«Rotar» ya no queda bloqueado con un nodo conectado**: la búsqueda de copias va por el nodo (`huellas_copias`).
  Ningún contenido sale del nodo: la bóveda manda huellas y el nodo contesta dónde casan. Ahora busca valores enteros
  (no subcadenas) y mira las carpetas permitidas más `/var/www`.
- **Arreglado:** con un nodo conectado, un programa en una máquina con nombre de `boveda.yaml` no se podía entregar.
  Ahora va por ssh o en local, como sin nodos.
- **Instalación en el nodo:** `--ct todos --excluir N,M` y las cuatro carpetas por defecto. Tras actualizar a la 0.5,
  pega el bloque del nodo una vez más (página «Nodos»).

Lo que falta: los k3s (0.6); la captura `docker_json`/`docker_php` (dentro de un contenedor) aún solo por ssh.

## 0.4.16
Seguridad: no

Tercera y última parte de la web más limpia: el móvil, la Actividad y lo que quedaba de jerga. No se ha quitado
ninguna función.

- **Actividad, por días**: una sola lista con el diario de operaciones y lo hecho en la web, agrupada en «Hoy»,
  «Ayer» y fechas, con el nombre de cada acción para las personas («Abrió la bóveda», «Entregó a una máquina») y su
  código al lado. Se filtra por texto y por tipo (Todo, Operaciones, Uso de la web). Las páginas vistas ya no lo
  tapan todo: salen solo si se piden. Los pasos de una operación llevan el nombre de la que se abrió. «Ver más
  antiguas» lee más.
- **Fechas legibles** («25 nov 2026, 22:28») en Actividad, Salud, la historia de un secreto, Agentes, Propuestas,
  passkeys y la página de cada máquina. El navegador las pasa a la hora de quien mira.
- **Tablas en el móvil como tarjetas**: cada fila es una tarjeta con el nombre de cada dato. Sin JavaScript, la
  tabla se desplaza de lado como antes.
- **Accesibilidad**: todas las tablas tienen título para lectores de pantalla y cabeceras con su ámbito; los avisos
  que salen tras una acción se anuncian (error o hecho); el buscador y las casillas tienen 44 px en pantallas táctiles.
- **Sin jerga de git**: en Guardar ya no sale «commit» («Guardar los cambios», «Subir a la copia remota»); en Salud,
  «Comprobar los destinos ahora».
- **Secretos**: solo «Buscar» a la vista; el resto de filtros, en «Más filtros» (abierto si hay alguno puesto), y
  «Quitar filtros».

## 0.4.15
Seguridad: no

Segunda parte de la web más limpia: se navega como está montado de verdad, nodo → máquina → programas → secretos. No
se ha quitado ninguna función.

- **La portada es «Infraestructura»**: cada nodo de Proxmox, sus máquinas (CT o VM) y los programas de cada una, con
  el estado del último ensayo («Al día», «Cambios sin entregar», «Sin ensayar»). Arriba, una línea dice si hay algo
  que revisar (el detalle sigue en Salud). Entrar y desbloquear llevan aquí.
- **Página de cada nodo** (`/nodos/<nodo>`): su conexión, «Comprobar», «Enviar configuración» y sus máquinas.
- **Página de cada máquina** (`/maquinas/<destino>`): sus programas y secretos, «Ver qué se entregaría» (todo lo de la
  máquina de una vez), «Añadir programa aquí» y, en un CT, «Adoptar lo que ya hay».
- **Menú de cuatro entradas y «Más»**: Infraestructura, Secretos, Salud y Actividad; Programas, Nodos, Propuestas,
  Agentes, Adoptar, Versiones y Guardar, en «Más». En el móvil el menú va en su propia línea.
- **Migas de pan** en programa, máquina, nodo y secreto (Infraestructura › nodo › máquina › programa).
- **La página de un programa** empieza por dónde está y el último ensayo; «Cómo se entrega» (fichero, reinicio,
  prueba) queda plegado.
- **Arreglado:** un programa en una máquina con nombre de `boveda.yaml` (`ct: web1`, docs/MAQUINAS.md) no salía en
  ninguna lista y el motor no cargaba el registro. Ahora vale y sigue la regla de un programa principal por destino.

- **Arreglado:** justo después de «Entregar», la máquina seguía saliendo con «cambios sin entregar» (en Salud
  también). Ahora sale «Entregado» hasta el siguiente ensayo, y «Volver» lleva a la máquina.

Lo que falta: un CT sin programas no sale (la bóveda no sabe que existe hasta la 0.5, con el verbo para listar los
guest de un nodo); con un nodo conectado, entregar a una máquina con nombre aún no va (la orden forzada solo sirve
CT: 0.5); y los k3s aún no existen.

## 0.4.14
Seguridad: no

Primera parte de la web más limpia (la navegación por nodos y máquinas llega en la 0.4.15). No se ha quitado ninguna
función.

- **Botones «i» con su explicación.** Junto a cada opción que no se entiende a la primera sale un «i» que abre una
  ventana con qué es, qué elegir si dudas y qué pasa si te equivocas. Los párrafos largos de Nodos, Nuevo programa,
  Programa, Secreto, Rotar, Salud, Versiones, Testigos y Propuestas han pasado ahí. Todas juntas, en «Ayuda» (al pie de
  cada página, y adonde lleva el «i» si el navegador no tiene JavaScript). Los textos están en `boveda/ayudas.yaml`.
- **Nombres en vez de valores internos**: «docker compose» y «Nada (lo reinicio yo)» en vez de `compose` y `ninguno`;
  «De programas» y «De infraestructura» en vez de `services` e `infrastructure`; los modos y los alfabetos con su
  explicación. Lo que se envía al servidor no cambia.
- **Una acción principal por página.** En un secreto, «Rotar» y «Cambiar valor» arriba; «Revelar» y «Retirar» en «Más
  acciones». Los botones que borran o quitan (Retirar, Quitar, Marcar resuelta, Aceptar este motor) son rojos.
- **Salud dice en una línea si todo está en orden**; el detalle se abre solo cuando algo falla.
- **«¿Seguro?» propio** en vez del aviso del navegador, con «No, volver» elegido de entrada.
- **Arreglado:** en la página de un programa, una variable de configuración (sin secreto) salía con el primer secreto
  elegido en «Asignar»: un clic lo asignaba. Ahora sale «— elige un secreto —».
- **Arreglado:** «Cambiar valor» limitaba la longitud a 128 y ofrecía dos alfabetos; el servidor acepta 16 a 256 y
  cuatro. Ahora usa el mismo bloque que el alta.
- **«Nuevo programa» obliga a elegir qué reiniciar**: antes salía «Nada» marcado y un programa podía quedarse con el
  `.env` viejo sin que nadie lo decidiera.
- Accesibilidad: enlace «Saltar al contenido», menú con nombre y la página actual marcada, foco visible, bordes de los
  campos con contraste suficiente, tablas con encabezados para lectores de pantalla y botones más grandes en el móvil.
- Capturas de la guía (10 a 16) rehechas.

## 0.4.13
Seguridad: no

- **Arreglado:** retirar el último programa daba 400 «El registro no quedaría válido: el mapa no tiene sección
  `despliegues`». Retirarlo deja `despliegues: {}`, que es un registro sin programas, no uno roto
  (`boveda/despliegues.py`). Lo mismo valía para la configuración del nodo, que ahora sale sin CT en ese caso. Una
  sección que falta o que no es un diccionario sigue fallando.
- **Arreglado:** «Nuevo programa» en un CT que ya tiene programa dejaba dos principales en el mismo CT, y el registro
  dejaba de cargar (el ensayo fallaba sin explicar por qué). Ahora se comprueba antes de escribir nada y la web dice
  qué hacer: retirar el otro programa o usar otro CT. También se niega un programa nuevo que escribiría el mismo
  fichero que otro.
- En la página del programa, «Añadir una variable con un secreto nuevo» ya no exige el nombre del secreto: vacío, se
  usa `programa_variable` en minúsculas, como en «Nuevo programa».

## 0.4.12
Seguridad: sí

- **Arreglado:** el primer ensayo de un programa recién creado fallaba («No se puede leer o escribir el fichero en el
  CT», con «? ?»). El nodo solo deja tocar las rutas de su configuración firmada, y esa configuración se le mandaba al
  conectar o al «Entregar», nunca en un ensayo. Ahora el ensayo se la manda **solo si el registro cambió** desde la
  última enviada (`conectores/elegir.py`, modo `si-cambia`; lo último enviado, sin serie, en
  `nodos-config-enviada.json` del estado). Es la misma configuración que mandaría «Entregar», firmada y anotada en la
  auditoría: el ensayo no abre nada que el registro no diga ya. Por eso «Seguridad: sí».
- Un ensayo sin resultado enseña el motivo que da el motor (su última línea, sin valores) en vez de un texto genérico.

## 0.4.11
Seguridad: no

- **«Nuevo programa» en un solo formulario**: dónde (nombre, CT y fichero, con `/opt/NOMBRE/.env` por defecto), qué
  reiniciar (nada, docker compose o systemd, explicados) y sus variables secretas, una fila cada una: generar un valor,
  pegar el que tienes o usar un secreto que ya está en la bóveda. «Crear» guarda todo y enseña directamente qué se
  entregaría; lo siguiente es «Entregar». Antes eran cuatro idas y vueltas de ensayar y aplicar.
- **La página del programa, por uso**: arriba «Ensayar entrega» y las variables; lo demás (datos, valores de
  configuración, otros formatos, mover y retirar) plegado en «Más opciones». No se ha quitado nada.
- El ensayo de la entrega dice en palabras qué pasará («El fichero aún no existe en el CT: se creará»…).
- Guía de Proxmox: el primer secreto son tres pasos, con capturas nuevas.

## 0.4.10
Seguridad: no

- **Arreglado:** «Conectar» en «Nodos» fallaba en una bóveda recién creada con «el mapa no tiene sección
  `despliegues`» (y una traza en la web). Un repo nuevo no tiene esa sección hasta el primer programa: ahora la
  configuración del nodo sale sin CT (`conectores/operaciones.py`, `construir`). Una sección que está pero no vale
  sigue fallando, ahora con un mensaje en vez de una traza (`conectores/elegir.py`).

## 0.4.9
Seguridad: sí

- **Conectar un nodo es un botón.** Al pegar el bloque en la Shell del nodo, el nodo deja en el CT de la bóveda su
  nombre, la IP con la que la ve y su clave de servidor, leída por él mismo como root (`arranque-proxmox.sh`,
  `ct_oferta`). En «Nodos» sale en «Listos para conectar»: «Conectar» lo guarda, comprueba que contesta y le manda su
  configuración firmada. Ya no hay que escribir nombre e IP ni copiar la huella (sigue estando «Conéctalo a mano»).
- El bloque del nodo ya no pregunta la huella del firmante (`--si`): la clave del autor va escrita en el propio
  bloque. Sin el aviso largo de git («detached HEAD») al clonar.
- Guía de Proxmox: el nodo son dos pasos (pegar el bloque y «Conectar»), con capturas nuevas
  (`docs/instalar/capturas_uso.py`).

## 0.4.8
Seguridad: sí

- **Página «Nodos»** (`boveda/nodos_web.py`): conecta la bóveda con un nodo de Proxmox desde la web, con la bóveda
  desbloqueada. Enseña el bloque para la Shell del nodo, pide nombre e IP, trae la clave de servidor del nodo
  (`ssh-keyscan`) y solo la guarda si la persona confirma que su huella es la que imprimió el nodo. Después,
  «Comprobar» (solo lectura) y «Enviar configuración» (firmada). La web nunca pide la contraseña de root del nodo.
- **Las entregas a los CT van por la orden forzada del nodo** cuando hay nodos conectados
  (`boveda/conectores/elegir.py`). Hasta ahora el motor usaba siempre `ssh nodo pct exec`, que un nodo preparado con
  `arranque-proxmox.sh --solo-nodo` rechaza. Sin nodos conectados, sigue el transporte de antes.
- **La configuración firmada llega sola**: antes de la primera operación en cada nodo, si la bóveda está
  desbloqueada, el motor firma y manda la configuración que sale del registro de ese momento. Un programa declarado
  en la web llega al nodo sin un paso a mano.
- Con un solo nodo conectado y sin `topologia` en `boveda.yaml`, los CT viven en ese nodo (`motor/datos.py`).
- Guía de Proxmox: los pasos 10 a 12 son ahora la página «Nodos».
- Revisión de seguridad antes de la versión:
  - El bloque del nodo lleva escrita la clave del autor y ya no la lee del código copiado del CT. Antes, un bundle
    con su propio firmante habría pasado `verify-tag`.
  - Para conectar, la persona pega la huella que imprimió el nodo y la bóveda la compara; al reconectar un nodo,
    avisa de que cambia su clave.
  - La configuración firmada solo se manda al **aplicar** (o con «Enviar configuración»), nunca en un ensayo, y
    queda en la auditoría con su huella.

## 0.4.7
Seguridad: no

- **El paso del nodo, en un solo bloque** (`docs/instalar/proxmox.md`, paso 11): copia el código del CT a una carpeta
  temporal, comprueba la firma en el nodo, prepara el nodo y borra la carpeta. Ya no queda un clon del repo en el
  nodo ni hace falta copiar a mano la clave de firma.
- `arranque-proxmox.sh`: sin `--firmante-nodos`, lee del CT la clave pública de firma de la bóveda
  (`/var/lib/boveda/firma-nodos.pub`) si el asistente ya la creó, y enseña su huella. Es la misma confianza que la
  copia a mano con `pct exec … cat`; `instalar_nodo.py` la fija la primera vez y no la cambia después.

## 0.4.6
Seguridad: no

- **Arreglado el 502 al terminar la instalación.** Al pulsar «Lo he guardado: terminar la instalación», la web pedía
  el reinicio al ayudante y, antes de contestar, le volvía a preguntar el estado de los pasos. El ayudante atiende de
  uno en uno y estaba esperando para reiniciarla: la web se quedaba esperando a su propio reinicio y moría sin
  contestar (Tailscale daba 502). La instalación sí quedaba hecha. Ahora la página final se pinta con lo ya sabido,
  sin volver a preguntar (`boveda/instalacion_etapas.py`; prueba en `tests/test_045_etapas.py`).

## 0.4.5
Seguridad: no

- **El asistente, en cuatro partes** en vez de diez pasos (`boveda/instalacion_etapas.py`): **Tu identidad** (las
  comprobaciones y «quién entra» se hacen solas y solo se ven si fallan), **Tus datos**, **Preparar** (la frase una
  vez y «¿usarás nodos de Proxmox?»: pimienta, clave de firma y huellas, seguidos) y **Tu kit** (al confirmar que está
  guardado, ancla y termina sola). Por dentro siguen los diez pasos, cada uno repetible: si uno falla, la parte para
  ahí, lo dice y al volver a pulsar sigue desde el que falta. Lo que va bien se marca con ✔; solo se explica lo que
  falla. La frase no se guarda entre partes. Los diez pasos internos siguen en «Ver los diez pasos internos».
- Tras el código, la web lleva a la parte que toca. La página del código dice de dónde sale y cómo pedir otro.
- Capturas y guías con el recorrido nuevo. `tests/test_045_etapas.py`.

## 0.4.4 (en curso)
Seguridad: no

- **`empaquetado/conectar-datos.sh TU_CUENTA/TU_REPO`:** conecta la bóveda con su repo de datos en una orden. Entra
  en GitHub con `gh` si hace falta, crea una clave SSH del usuario `boveda` que **solo** sirve para ese repo, la
  registra como clave de despliegue con escritura, deja a `ssh` de `boveda` usándola para github.com (con la clave de
  servidor de GitHub fijada, sin salto de fe), clona el repo en la carpeta de datos y cierra **siempre** la sesión de
  `gh`. La guía deja esa sesión abierta desde la descarga del repo hasta «Datos», para entrar en GitHub una sola vez. Así la bóveda puede traer cambios y «Subir». Idempotente. «Datos» (opción 2) y las guías la usan.
  `tests/test_044_conectar_datos.py`.

## 0.4.3 (en curso)
Seguridad: no

- **El instalador crea tu usuario de la web:** al final pregunta el nombre (o `--usuario-web NOMBRE`) y da solo su
  enlace y el código del asistente, en ese orden. Si ya hay un usuario con contraseña, solo el asistente y el código.
- **Al poner la contraseña, la web lleva sola al asistente** (`/instalar/`) mientras se instala.
- **Sin el ruido de Tailscale** al aprobar el equipo («Success.», avisos de rutas de otros equipos): solo su enlace,
  que sale en cuanto Tailscale lo da.

## 0.4.2 (en curso)
Seguridad: no

Lo que enseñó la primera instalación real en Proxmox (24-11).

- **Guía en tres pestañas** ([`docs/INSTALAR.md`](docs/INSTALAR.md)): [tu ordenador](docs/instalar/ordenador.md),
  [un servidor Linux](docs/instalar/servidor.md) y [Proxmox](docs/instalar/proxmox.md), cada una una lista seguida
  de pasos con su orden, y [si algo falla](docs/instalar/problemas.md). Mientras el repo sea privado, se descarga con
  `gh` y se cierra la sesión al acabar. En Proxmox, el nodo copia el código del CT y comprueba la firma él mismo.
- **El asistente, en modo tutorial:** «Paso N de M», un recuadro con qué hace cada paso y por qué
  (`boveda/templates/instalar/ayuda/`), una línea de para qué es cada uno en la lista y el enlace al siguiente.
- **«Datos» con tres opciones:** empezar de cero, un repo de datos que ya tienes (con las órdenes para clonarlo con
  una clave de despliegue) o importar un vault sops de antes (`boveda importar`, ya con tus claves públicas). Si tu
  identidad no abre el repo, enseña también la clave de rescate y cómo traer el cambio.
- **Salida del instalador:** en producción, desde la consola, solo los pasos (`→ …`) y un resumen final con lo hecho,
  el usuario que crear y la dirección y el código del asistente juntos. El detalle técnico sale con `--detalle`
  (siempre en taller, con `--prefijo` y desde el ayudante). `systemctl enable` ya no llena la pantalla.
- **Guion del nodo:** la huella se compara con la del README, y `--solo-nodo` acaba con un resumen de lo que queda
  permitido.
- **Capturas del asistente en las guías** del servidor y de Proxmox, con qué pulsar en cada paso y por qué. Se
  regeneran con `docs/instalar/capturas.py` (la web con el ayudante de prueba y Chromium sin pantalla).
- **Instalando, la web ya no dice «Modo solo lectura: créala en Arranque»** (en producción no hay Arranque): dice que
  se sigue en el asistente. Y las etiquetas de estado («pendiente») ya no se parten en dos líneas.
- `tests/test_042_tutorial.py`.

## 0.4.1 (en curso)
Seguridad: no

Fase 0 del plan de la 0.5: instalar en un servidor o un CT sin órdenes a mano, y preparar el nodo aparte.

- **`instalar.sh --tailscale [--hostname NOMBRE]`:** instala Tailscale desde su repositorio oficial (Debian o
  Ubuntu; en un CT sin `/dev/net/tun`, en espacio de usuario), pide aprobar el equipo con su enlace (10 minutos),
  pone `tailscale serve` hacia la web, comprueba que no hay funnel con el criterio del ayudante y escribe
  `BOVEDA_URL` si no la había. Idempotente. Solo en producción y desde la consola (no con `--origen`).
- **El instalador genera la clave SSH de nodos** (`/var/lib/boveda/.ssh/id_ed25519_nodos`, como `boveda`) si falta.
  No desde el ayudante ni si ya existe.
- **`arranque-proxmox.sh --solo-nodo --ct-existente N`:** con la bóveda ya instalada dentro del CT, solo prepara el
  nodo (exclusiones de copia y orden forzada). No toca el CT.
- **Raíces por defecto de la orden forzada: `/opt,/srv`.** `/etc/postfix` y `/etc/ssl/private` se añaden con
  `--raices`. Las instalaciones existentes no cambian: sus límites ya están escritos en el nodo.
- **Guía** ([`docs/INSTALAR.md`](docs/INSTALAR.md)): rutas A y B, y Proxmox como la ruta B dentro de un CT más una
  orden en el nodo. El guion que crea el CT queda como atajo.
- `tests/test_041_instalar_tailscale.py`, pruebas nuevas de `--solo-nodo` en `tests/test_arranque_proxmox.py` y
  15 mutantes (`tests/mutantes.d/046-ruta-b.py`).

## 0.4.0 (en curso)
Seguridad: sí

Primera fase de la 0.4 genérica: **entrar sin Tailscale**. `Seguridad: sí` porque cambia la puerta de la web.

- **`BOVEDA_ACCESO=clave`** (por defecto sin `BOVEDA_LOGINS`): usuario y contraseña (bcrypt, con sha256 delante para
  que cuenten más de 72 bytes) y **passkeys** (WebAuthn, py_webauthn). Sesiones de 30 días sin uso, revocables,
  guardadas como sha256 en `BOVEDA_ESTADO/acceso.json` (0600). Límite de intentos por usuario y por origen.
  `boveda/acceso.py`, `boveda/acceso_web.py`, `boveda/passkeys.py`; pruebas en `tests/test_040_acceso.py`.
- **Primer acceso y recuperación por consola:** `boveda acceso enlace NOMBRE` (enlace de un solo uso, 15 min),
  `usuario`, `lista`, `cerrar-sesiones` y `borrar` (`boveda/acceso_cli.py`).
- **Tailscale opcional:** con `clave` y `BOVEDA_LOGINS`, se exige la cabecera además de la contraseña. Con
  `BOVEDA_ACCESO=tailscale` (lo que eligen solas las instalaciones con `BOVEDA_LOGINS`), todo sigue como antes.
- **La frase sigue siendo el segundo candado.** La sesión de la frase se ata a la sesión de acceso: al salir no la hereda
  nadie. Dar de alta una passkey vuelve a pedir la contraseña.
- **Modo instalación:** con `clave`, también se entra con usuario antes del código de un solo uso; el paso «Quién entra»
  se da por hecho.
- **Fase 2, `BOVEDA_MODO=personal`** ([`docs/PERSONAL.md`](docs/PERSONAL.md)): la bóveda en tu máquina, sin root, sin
  ayudante y sin `/instalar`. El motor es el paquete instalado; la identidad y los datos van por defecto a
  `BOVEDA_ESTADO`. No admite `BOVEDA_MOTOR`, `BOVEDA_SIN_TAILSCALE` ni el canal de agentes. Pruebas en
  `tests/test_040_personal.py`, del directorio vacío a la bóveda anclada.
- **Fase 3, máquinas** ([`docs/MAQUINAS.md`](docs/MAQUINAS.md)): `topologia.maquinas` en `boveda.yaml` declara
  máquinas por ssh (`usuario@máquina`, puerto) o `local`. Un destino `ct: <máquina>` escribe allí; la web acepta
  CT o máquina declarada en «Programa nuevo» y «Mover». La API de agentes sigue solo con CTs.
  Pruebas en `tests/test_040_maquinas.py` (con escritura real en local).
- **Fase 4, «Cambiar valor»** (`/secretos/<nombre>/valor`): cualquier secreto de services, pegado o generado.
  Ensayo, confirmación, vault, huellas, despliegue en cada programa y verificación (lo mismo que la rotación
  externa, ahora en `aplicar_valor_nuevo`). Avisa cuando el valor vive también en una base de datos.
  Pruebas en `tests/test_040_valor.py`.
- **Fase 5, `boveda servicio instalar|quitar|estado`** (`boveda/servicio.py`): la bóveda personal como servicio
  del usuario, con systemd `--user` (Linux y WSL con systemd) o launchd (macOS); sin ninguno, dice cómo arrancarla.
  Configuración en `~/.config/boveda/boveda.env`, que también lee `boveda acceso` si no hay `BOVEDA_MODO`.
  Instalación con `pipx install git+https://…` o `uv tool install`. Pruebas en `tests/test_040_servicio.py`.
- **Fase 6, nada de una instalación concreta en el paquete:**
  - `BOVEDA_PIMIENTA` (antes `HOMELAB_PIMIENTA`, que sigue valiendo); por defecto `~/.config/boveda/pimienta-huellas`.
  - La tabla de roles de base de datos que rota «Rotar» sale del código: `bases_de_datos` en `boveda.yaml`
    (`docs/ESQUEMA.md`). **Un repo de datos de la 0.3 tiene que añadirla** antes de rotar bases con la 0.4.
  - `boveda.yaml` pasa a ser vigilado, como `ops/` y `.sops.yaml`: decide a qué máquinas van los valores y qué
    bases se rotan, así que un cambio desancla hasta que se acepta en Salud.
  - La verificación en vivo ya no lleva una lista fija de nodos: una máquina es todo destino que no es un número, y
    se llega a ella con las mismas reglas que el conector (`topologia.maquinas` incluidas).
  - `boveda-demo` no necesita nada de fuera: arma el repo de juguete con las herramientas del paquete
    (`--motor` queda para las pruebas de contrato). Pruebas en `tests/test_040_demo.py`.
  - Comentarios, ejemplos, pruebas y documentos sin nombres de una instalación concreta. Los documentos de diseño
    de la v1 (`PLAN`, `ANALISIS`, `COMPETENCIA`, encargos e informes) salen del repo.
  - Se mantienen por compatibilidad: el cerrojo de los nodos `/run/lock/homelab-secrets.lock` y la disposición del
    repo de datos (`ops/vault-mapa.yaml`, `vault/sops/…`).
- **Arreglo:** con `clave` y sin bóveda creada, `/entrar` y `/arranque` se mandaban el uno al otro sin fin.
- **Arreglo:** `boveda acceso` ya no crea `BOVEDA_ESTADO` en producción (lanzada como root lo dejaba de root).
- **Una sola guía de instalación para cualquier sistema** ([`docs/INSTALAR.md`](docs/INSTALAR.md)): clonar, elegir la
  última versión, comprobar su firma y, según dónde, ruta A (tu ordenador: Linux, WSL o macOS), B (servidor Linux
  como root) o C (Proxmox, con el guion). La clave pública de firma se publica en
  [`empaquetado/allowed_signers`](empaquetado/allowed_signers), con su huella en el README; `tests/test_firmantes.py`
  vigila que coincidan. Ensayadas A y B, con la `v0.4.0` firmada de verdad, en contenedores limpios.
- **Guía de producción orden por orden** (hoy [`docs/INSTALAR.md`](docs/INSTALAR.md), rutas B y C), ensayada el 24-11 en un
  contenedor Debian 13 con systemd: instalación, primer usuario, asistente completo, desbloqueo y primer secreto. El
  ensayo encontró cuatro fallos, arreglados con sus pruebas (`tests/test_040_produccion.py`):
  - **«Terminar» exigía `BOVEDA_LOGINS`** aunque el acceso fuera por contraseña: el asistente de una 0.4 sin Tailscale
    en la lista no podía acabar. Ahora el ayudante pide quién pueda entrar según `BOVEDA_ACCESO`: logins con
    `tailscale`, al menos un usuario en `acceso.json` con `clave` (lo lee sin seguir enlaces y con tope de tamaño).
  - **No había forma de crear el primer usuario en producción**: `boveda` no lee `/etc/boveda/boveda.env` y el usuario
    `boveda` no puede leerlo. Nueva orden de consola de root `boveda-ayudante acceso …`, que lanza `boveda acceso …`
    como `boveda` con solo las variables `BOVEDA_*` de ese fichero.
  - **«Datos» acababa en `Read-only file system`**: nadie creaba `BOVEDA_DATOS` ni lo ponía en `ReadWritePaths`.
    `instalar.sh` crea la carpeta (vacía, de `boveda`, solo si no existe) y la añade a la unidad; solo admite rutas
    bajo `/srv` o `/var/lib`.
  - **El primer secreto de un repo nuevo no se podía dar de alta** (también en modo personal): el mapa nuevo trae
    `services: {}` y el editor de texto solo reconocía `services:`. Quitar la última entrada deja otra vez `{}`.
  - `arranque-proxmox.sh` escribe `BOVEDA_URL` con el nombre de Tailscale del CT (enlaces de acceso y passkeys) e
    imprime la orden del primer usuario. Sin `hint: master` al clonar ni el título del código repetido.
- Nueva dependencia: `webauthn` (y las suyas: `cryptography`, `cbor2`, `asn1crypto`, `pyopenssl`), fijadas en
  `requirements.lock`.

## 0.3.2 (pendiente de la firma del dueño)
Seguridad: sí

Bajas de la cuarta revisión (cuarta revisión, §2) que quedaron para esta versión, y lo que
enseñó el ensayo real del guion de arranque el 18-11 en nodo2 (con un CT desechable y Tailscale real). Cada línea cita su
prueba o su mutante: `tests/test_032_bajas.py` y `tests/test_032_guion.py`, con los mutantes de
`tests/mutantes.d/032-bajas.py` y `tests/mutantes.d/032-guion.py`. `Seguridad: sí` porque B1 y B3 cierran puertas de seguridad (rotación de la clave de firma y raíces del nodo).

### Lo que arregla (bajas de la cuarta ronda)
- **B1, `rotar-firma` valida a quién cifra.** Los destinatarios tienen que ser claves de la instalación (las de los vaults
  de servicios e infra, leídas del repo de datos con `--datos` o `BOVEDA_DATOS`); una clave ajena se rechaza sin tocar nada.
  Cada intento se audita (`rotar-firma` con la huella, o `rotar-firma-rechazada`). `firmas-retiradas/` se crea con permisos
  explícitos, no con el umask, y la `.pub` se escribe antes del cambio de la clave. Residual: un corte entre las dos
  escrituras deja la pública nueva con la clave vieja (documentado en `docs/ROTACION.md` §2.2).
- **B3, raíces del nodo.** Con `--raices-nodo`, el nodo veta enteros `/proc`, `/sys`, `/dev`, `/usr` y `/run`, y sus
  subárboles. Sigue admitido, por ser lo que pide la lista de arreglo y no un fallo: nada. Residuales sin tocar, solo con
  `--raices-nodo`: `/var/lib/vz`, `/var/lib/lxc` y `/etc/kernel/postinst.d`.
- **B5, ramas sin prueba.** Una prueba por rama que la pasada de mutantes dejó viva: `descargas/` como enlace,
  `fetch.fsckObjects`, el sello repetido y el orden archivar→sustituir de `rotar-firma`, la comparación de
  `firma-nodos.age` en el kit y un componente escribible por el grupo. `test_el_paquete_se_rehace_de_la_etiqueta_actual`
  ya no depende del directorio desde el que corre pytest.
- **B6, `kit --salida`.** Captura `ErrorNodos` y sale con código 1 y mensaje limpio, sin traza. Sin terminal no pide la
  frase (antes `getpass` la leía de stdin con eco).
- **B4, aprobación de Tailscale (solo documentación).** El enlace lo da el CT. `empaquetado/README.md` pide comprobar el
  nombre del equipo en la página de Tailscale antes de aprobar. No hay cambio de código: es un procedimiento del operador.

### Lo que arregla (ensayo del guion, 18-11)
- **`ct_sops` escribía en `/root/boveda-arranque/sops.tmp`**, carpeta que `ct_preparar` creaba después (`curl: (23)`).
  Ahora usa un temporal propio (`mktemp`).
- **`PATH` sin `/usr/local/bin` dentro del CT.** `sops` (`instalar.sh`) y `boveda-ayudante` (el último paso) no se
  encontraban. `en_ct` fija el `PATH` completo.
- **Locale del nodo sin generar en el CT** (`LANG=en_US.UTF-8`): avisos de perl y apt. `en_ct` fija `C.UTF-8`; los errores
  reales siguen saliendo por el canal de error.
- **Repetir con un bundle sin `HEAD`** paraba con `couldn't find remote ref HEAD`. `ct_actualizar` trae solo las etiquetas
  (`+refs/tags/*:refs/tags/*`) y la verificación de la firma sigue después.
- **`hint:` de `init.defaultBranch`** al clonar un bundle sin `HEAD`: `ct_clonar` y el clon del nodo fijan `main`.
- **Etiqueta por defecto `v0.3.0`**, que no está firmada: ahora es la versión del paquete, y una prueba obliga a que
  coincidan `ETIQUETA=` del guion y `pyproject.toml`.
- **Pruebas que no veían el código del CT.** `tests/test_032_guion.py` ejecuta `ct_preparar`, `ct_sops`, `ct_clonar`,
  `ct_actualizar`, `ct_verificar` y `ct_codigo` de verdad, fuera de `pct`, con `BOVEDA_RAIZ_CT` apuntando a un directorio
  temporal (vacío dentro del CT), y `en_ct` con un `pct` de prueba que ejecuta localmente la orden que le manda.

### Cambios de comportamiento
- `rotar-firma` necesita el repo de datos (`--datos` o `BOVEDA_DATOS`).

### Abierto (0.3.3 o posterior)
- **Residuales de B3** (`/var/lib/vz`, `/var/lib/lxc`, `/etc/kernel/postinst.d` con `--raices-nodo`), y la ventana de corte
  de B1.
- **Residual de M2** (0.3.1): `cifrar-pendiente`, `nodos configurar`, `reabrir kit` y `retomar nodos` no tienen la guarda del
  dueño.
- **Residual de M1** (0.3.1): quien puede escribir el estado puede falsificar el diario de HEAD (límite documentado).

## 0.3.1 (pendiente de la firma del dueño)
Seguridad: sí

Cierre de la cuarta revisión de seguridad, con lo que la tercera ronda pidió
para esta versión. Cada línea cita el PR que la trajo: #53, #54 y el de este
cierre. Con prueba y mutante en `tests/mutantes.d/031-cierre.py`.

### Lo que arregla (ronda 3)
- **N-C1, la regla de la versión mínima (#53).** Cada versión declara su mínima en `empaquetado/version-minima`, y con
  `Seguridad: sí` esa mínima es ella misma (`docs/FIRMA.md`). La cuarta ronda encontró una errata que la saltaba: corregida
  aquí (M3, abajo).
- **N-C3, root trae la etiqueta de la copia, no del clon (#53).** La web deja un `git bundle` con la etiqueta verificada.
  El ayudante lo copia con `O_NOFOLLOW` por componente, con tope de tamaño, y trae la etiqueta de esa copia.
- **N-C6, pruebas sin hacer (#53).** Un suelo mal formado no se usa, y las ruedas con otra versión en el nombre no cuadran
  aunque el hash sí.
- **N-C2 y N-C4, rutas del nodo (#54).** Ningún componente de la ruta dada puede ser un enlace (`lstat`). `/run`, `/dev`,
  `/proc`, `/sys` y `/var/lib` no son raíces, y la lista negra del nodo se amplía.
- **N-C5, salida del guion (#54).** La salida de los hijos en el CT pasa por un filtro, y la URL de aprobación de Tailscale
  solo se imprime con la forma exacta de un enlace de aprobación.
- **N7, pmxcfs sin quórum (#54).** Error claro y código 2, sin traza, y se deshace lo escrito en esa ejecución.
- **Rotación desde la consola (#53, #54).** `boveda nodos rotar-firma`, `huellas regenerar`, `kit --salida`, y en el nodo
  `instalar_nodo.py --anadir-firmante`, `--reemplazar-firmante` y `--retirar-clave-ssh`. Ver `docs/ROTACION.md`.

### Lo que arregla (cuarta ronda, este cierre)
- **M3, la regla no se salta con una errata.** Desde la 0.3.0 en adelante, cada versión lleva su línea `Seguridad: sí` o
  `Seguridad: no`, exacta. Cualquier línea que empiece por «Seguridad» y no sea exacta (en viñeta, en negrita, sin tilde, en
  minúsculas o con otro valor) hace fallar la regla.
- **M2, las órdenes de consola las lanza el dueño del estado.** `rotar-firma`, `huellas regenerar` y `kit --salida` se niegan
  si el euid no es el del estado (el uid `boveda`), y dicen la forma `runuser -u boveda -- …`. `docs/ROTACION.md` §0.1 lleva
  el usuario de cada orden.
- **M1, `huellas regenerar` no confirma un HEAD ajeno.** Exige que el repo de datos lo haya creado la bóveda (diario, no la
  marca de `boveda.yaml`) y que el HEAD sea el que la bóveda escribió (`head_aceptable`, como la web). Toma el cerrojo del
  motor, con lo que dos escritores no se pisan. Confirma con git desarmado: `core.hooksPath=/dev/null` y sin configuración
  global ni de sistema.
- **B2, `instalar_nodo.py`.** `--retirar-clave-ssh` quita solo las líneas de la orden forzada de la bóveda (`command=`
  exacto) cuya primera clave tiene esa huella; nunca una clave ajena, nunca una línea por su comentario, y no deja
  `authorized_keys` sin claves. `--reemplazar-firmante` exige que la clave nueva ya esté en el firmante (el solape con
  `--anadir-firmante`).
- **`rotar-firma` imprime la huella** de la clave nueva; `docs/ROTACION.md` §2.2 la compara con `ssh-keygen -lf`.
- **Documentación.** ROTACION cita `rotar-firma` en su tabla, manda regenerar el kit tras rotar la firma, lleva la copia
  verificada de `instalar_nodo.py` en un incidente, y quita el párrafo que decía que no había orden para las huellas.
  MODELO-DE-AMENAZAS: frases y celdas corregidas, la shell según las raíces, y el estado escrito por `boveda`.

### Abierto (0.3.2)
- **B1.** `rotar-firma` no valida que las claves de los destinatarios sean las de la bóveda, no anota en la auditoría, y
  `firmas-retiradas/` se crea con el umask.
- **B3.** `raiz_valida` admite como raíz de un nodo `/proc/sys/kernel`, `/sys/kernel`, `/run/udev`, `/var/lib/vz`,
  `/var/lib/lxc`, `/usr/sbin`, `/usr/share/perl5` y `/etc/kernel/postinst.d` (con `--raices-nodo`). Falta vetar `/proc`,
  `/sys`, `/dev`, `/run` y `/usr` enteros en el nodo.
- **B4.** Un CT hostil puede ofrecer un enlace de un equipo del atacante en la aprobación de Tailscale. Falta documentar que
  se compruebe el nombre del equipo en la página.
- **B5.** Ramas sin prueba: `descargas/` como enlace, `fetch.fsckObjects`, el orden archivar→sustituir y el sello repetido de
  `rotar-firma`, la comparación de `firma-nodos.age` en el kit, y un componente escribible por el grupo. Y
  `test_el_paquete_se_rehace_de_la_etiqueta_actual` falla fuera de un repo git.
- **B6.** `kit --salida`: `ErrorNodos` no se captura y sale una traza (sin secretos); sin terminal, `getpass` lee de stdin con
  eco.
- **Residual de M2.** `cifrar-pendiente`, `nodos configurar`, `reabrir kit` y `retomar nodos` no tienen la guarda del dueño.
- **Residual de M1.** Quien puede escribir el estado puede falsificar el diario de HEAD (límite documentado).
- **Pendiente de la 0.3.0, sin cambios:** N2 y N3 residuales; N7 sin pmxcfs real; Tailscale real; la prueba en un CT y la
  migración desde una 0.2.x real.

## 0.3.0 (pendiente de la firma del dueño)
Seguridad: sí

Instalador y operación desde la web: la bóveda se instala con un guion en el nodo Proxmox, se configura con un
asistente en el navegador, y se actualiza o vuelve atrás desde la página Versiones, con el mismo ayudante de root que
verifica cada etiqueta contra el firmante fijado. El contrato es `docs/INSTALADOR-WEB.md`. Cada línea de abajo cita
el PR que la trajo (#36 a #49 y el de este cierre).

### Las seis fases (contrato #36)
- **Fase A1, ayudante con root (#40).** `boveda-ayudante`, con una lista cerrada de verbos y su auditoría sin valores.
  Corre con su propia unidad endurecida y un socket de root:boveda 0660.
- **Fase A2, asistente en la web (#41).** `/instalar`, con el código de un solo uso que sale por consola (30 minutos).
  Pasos: comprobaciones, identidad, datos, pimienta, nodos, huellas, kit, anclar y terminar. Sin marca de instalada,
  la web solo sirve el asistente.
- **Fase B, guion de arranque en Proxmox (#38).** `empaquetado/arranque-proxmox.sh`: crea el CT, instala la etiqueta
  verificada, deja Tailscale aprobado y la web detrás de `tailscale serve`, nunca con funnel.
- **Fase C, pimienta, claves de nodos, huellas y kit de recuperación en el asistente (#43).**
- **Fase D, página Versiones (#42).** Actualizar, Instalar y Volver atrás desde la web, con la etiqueta escrita para
  confirmar. Lo que baja la web es solo para comodidad: lo que cuenta es lo que verifica el ayudante.
- **Fase E, configuración de los nodos firmada por la bóveda (#37).**

### Revisión de seguridad (tres rondas)
- **Primera ronda (#44 lado nodo, #45 ayudante, instalador y Versiones).** De sus 16 hallazgos, 12 quedan cerrados:
  el nodo ya no ejecuta código leído del CT; la línea previa de `authorized_keys` sin `command=` se sustituye; el
  reenvío entre nodos queda fijado por el nombre firmado; el socket vive en `/run/boveda`; la marca y los errores de
  permisos se tratan; el suelo de versión no baja desde la web; el funnel anidado y el nombre de la etiqueta se
  comprueban; las capacidades de la unidad se ajustan; y el contrato y el límite de intentos de la frase se cierran.
  Dos quedaban a medias (claves en claro en las copias, y la migración desde 0.2.x, que cerró N5 en la
  segunda ronda) y dos cerrados con resto (raíces del nodo, copia de ficheros con enlaces).
- **Prueba de integración real (#46).** Un CT desechable, como root, con `instalar.sh`, el asistente por HTTP y
  Versiones. Dos fallos que la prueba dejó abiertos se arreglaron: el `fetch` del ayudante (`safe.directory` en el
  `upload-pack`) y el reinicio que cortaba la respuesta a la web (pausa antes de reiniciar). También se corrigió la
  unidad del ayudante (`Documentation=` no era una URL) y el ayudante sale tras cambiar de versión.
- **Segunda ronda (#47 lado nodo, #48 web, ayudante e instalador).** Cerrados: la IP de `from=` se valida como IP y no
  admite `%` ni caracteres de control (N1); la web no descarga un `requirements.lock` sin verificar su etiqueta, y solo
  acepta líneas `nombre==versión --hash=sha256:…` (N2, en parte: ver lo abierto); la migración desde 0.2.x para si no
  puede poner la marca (N5); la copia de ruedas no se cuelga con una tubería (N6, `O_NONBLOCK`); el DNS y el código
  del CT se filtran antes de imprimirse (N9); la lista negra del nodo se amplía (N3, en parte); y el criterio de funnel
  es uno solo (N10).
- **Cierre (este PR).** Ver la sección siguiente.

### Cierre de la 0.3.0 (este PR)
- **Un solo criterio de funnel.** El ayudante usa `boveda/funnel.py` (`leer_estado` y `hay_funnel`), el mismo que el
  guion. Falla cerrado: una salida que no se entiende se rechaza. Se borró su copia propia.
- **Versiones y un 500.** Un intento fallido puede dejar una carpeta de versión de root con permisos cerrados. La
  página ya no falla: enseña esa versión como «no legible o incompleta». El ayudante quita la carpeta de un intento
  fallido (nunca la activa ni una con su marca de instalada).
- **Las ruedas guardadas se comprueban.** «Ya están» solo vale si cuadran con el lock de la etiqueta verificada, una
  rueda por requisito y con su sha256. Si no cuadran, se tiran y se bajan otra vez. El motivo de pip (`DO NOT MATCH THE
  HASHES`) llega al mensaje del ayudante.
- **Suelo de versión.** Cada versión declara su mínima en `empaquetado/version-minima`. Instalar deja el máximo entre
  el suelo y la mínima declarada, y nunca baja desde la web. «Volver» vale para cualquier versión instalada y
  verificada igual o superior al suelo. La 0.3.0 declara `v0.3.0`. La página enseña el suelo.
- **Actualizar desde 0.2.x, solo por consola.** La 0.2.x no tiene ayudante, y `instalar_version` usa el instalador de la
  versión instalada: la migración a la 0.3.0 se hace con `instalar.sh --version v0.3.0` en la consola. Desde la 0.3.0 en
  adelante, la actualización es desde la web.
- **Motor en modo taller.** El hijo del motor es `python -I -B -m boveda.motor.X` con el intérprete de la web. En
  producción ese intérprete es el venv verificado, que lleva `boveda` por su `.pth`; la web arranca con ese mismo
  intérprete y con `-IB`, así que el hijo encuentra el paquete. No cambia. Lo que sí depende de cómo se creó el venv
  son los entornos con `PYTHONPATH` (pruebas con un venv de `uv`).

### Lo que queda abierto
- **N4 (comprobación de la raíz en cada escritura del nodo).** No lo he confirmado en el código de esta versión: queda
  para la tercera ronda.
- **N7.** La escritura en `/etc/pve/priv/authorized_keys` no tiene prueba sobre pmxcfs. Sin quórum, el guion sale con
  una traza. Probarla en un nodo real.
- **N2, residual.** La descarga de ruedas corre con el mismo usuario de la web (`boveda`). La garantía es el hash del
  lock en el ayudante. Una unidad transitoria sin acceso al estado queda como mejora.
- **N3, residual.** La lista negra del nodo es incompleta por diseño. Una lista blanca de raíces queda para una 0.3.1.
- **Tailscale real.** En las pruebas, `tailscale` es falso. La aprobación del dueño y el `tailscale serve` real no se han probado.
- **Prueba en CT.** La de #46 es anterior a estos arreglos. El cierre de «instalar desde la web» se ha reproducido en
  local, como root con `umask 0077` (como la unidad), con PyPI real y sin systemd.
- **La migración desde una 0.2.x real** no se ha probado en un CT.

## 0.2.1 (sin firmar, pendiente de revisión)

Arreglos de la confirmación final de 0.2.0 («pendiente para después de 0.2.0»), más dos cambios de uso. Cada punto
tiene su prueba y su mutante en `tests/mutantes.py`.

### Cambios del motor firmado (para la paridad con el repo de datos)
- **`marcar-bd` exige la huella** (decisión 6 del dueño, opción b, `plans/boveda-council-pendientes-2026-11-16.md`
  en el repo de datos). La orden `boveda_cli.py marcar-bd OP BD` sin `--huella` ya no marca nada: sale con 2.
  - Sin huella solo con `--sin-huella "<motivo>"`: 8 a 200 caracteres, en una línea. Se anota en el diario (campo
    `motivo` del paso) y en la auditoría (`marcar-bd-sin-huella`, con operación, copia y motivo).
  - La auditoría de la CLI va junto al diario; la web le pasa la ruta exacta en `BOVEDA_AUDITORIA`.
  - Dar `--huella` y `--sin-huella` a la vez, o un `--huella` sin valor, es un error de uso (2).
  - La web no cambia: siempre manda la huella del valor nuevo.
  - Homelab-ops tiene que llevar el mismo cambio en su `ops/boveda.py`, o la paridad de `marcar-bd` diferirá.
- **`--ct-destino N` en el desplegador** (lo pidió el ensayo de restauración del 16-11). Despliega el programa del CT
  de origen en el CT N.
  - Solo con `--aplicar`; no vale con `--rollback` ni `--reiniciar`.
  - N tiene que ser un guest de 1 a 6 cifras, sin ceros delante, distinto del de origen, y no estar en
    `BOVEDA_AGENTES_PROHIBIDOS` si esa variable está definida. Un nodo de esa lista también lo excluye.
  - El diario anota un evento `redespliegue` con el origen, el destino y el programa, al aplicar.
  - Un destino no tiene `--rollback`: la copia previa se restaura a mano, y el mensaje final dice cuál es.
  - Sin la opción, nada cambia.
- **`diff_motor` dice cuando los datos retroceden.** Si el HEAD de los datos es un commit propio anterior al ancla,
  la salida empieza por «Los datos han RETROCEDIDO…». Si ningún fichero vigilado cambia, dice «ningún fichero
  vigilado cambia entre el ancla y el HEAD», en vez de salir vacía.
  - Diferencia de comportamiento: antes, ese caso daba una salida vacía o solo el parche.

### Orden forzada (N-B y N-C)
- **N-B, `GUION_POSTGRES`:** el temporal se crea con `set -C` y se escribe por el descriptor 3. Se ajusta con
  `chown` y `chmod` sobre `/proc/$$/fd/3`, como `GUION_ESCRIBIR`. La limpieza (`trap`) se arma solo tras crearlo: un
  enlace plantado en el nombre no se borra ni recibe el valor.
- **N-C, `GUION_LEER`, `GUION_CERROJO_LEER` y `GUION_CERROJO_SOLTAR`:** abren el nombre una vez con `exec N<`, sin
  seguir enlaces. Comprueban que el inodo del nombre es el del descriptor y leen del descriptor. Si el nombre cambia
  entre medias, fallan cerrado.
  - Diferencia de comportamiento: `GUION_CERROJO_SOLTAR` sin fichero sigue saliendo con 0. Un nombre que no es
    fichero regular (directorio, por ejemplo) sale con 6; antes, `rm -f` intentaba borrarlo.
  - Un `exec N> fichero` que falla es fatal para `sh`, así que sale con 2 y no con 6. Sigue siendo un fallo.
  - `GUION_CERROJO_TOMAR` no cambia: sigue con `set -C` sobre el nombre, sin descriptor. Queda pendiente.

### Agentes
- **Techo diario de propuestas, atómico.** `Almacen.crear_propuesta` recibe `techo` y lo comprueba dentro de su
  cerrojo, en el mismo paso que cuenta la propuesta. El rechazo por techo no cuenta como intento. La comprobación de
  antes de los datos se conserva como atajo, con el mismo 429; la que decide es la de dentro.
  - La auditoría de la propuesta se escribe antes del techo, así que una petición que pierde la carrera deja su
    línea y responde 429.

### Instalador (modo taller)
- `python3 -I -B` en todas las llamadas a Python del modo taller, y `PIP_CONFIG_FILE=/dev/null` en su `pip`, que ahora
  corre como `python -I -B -m pip`. Antes, el `pip` del venv iba sin `-I` ni `PIP_CONFIG_FILE`.

## 0.2.0 (pendiente de la firma del dueño)

Es la primera versión para producción. El motor de secretos deja de vivir en el repo de datos y pasa a este paquete.
La web lo ejecuta siempre como proceso hijo, desde una instalación firmada. Cada línea de abajo cita el PR que la trajo (#1 a #33).

### Motor en el paquete (pasos 2 y 3)
- Núcleo, escritores por formato, conectores, desplegador, verificación, adopción, búsqueda de copias y rotación,
  trasladados desde el repo de datos con paridad IGUALES frente al motor viejo (#1-#6, #10).
- Fallos heredados arreglados en los dos motores a la vez (#7, #8, #11-#13):
  - la verificación ya no da «Todo coincide» con un guest caído;
  - el vault no queda en claro si falla `sops -e`;
  - la vuelta atrás de rotar deshace también los destinos con formato;
  - el esquema 1 rechaza comillas y `$` en los campos que llegan a órdenes remotas.
- Modos nuevos de rotación: `derivada` con su herramienta, destinos de cualquier formato y copias en bases (#15).
- `requirements.lock` con hashes y las instrucciones de firma (#14).

### Web v2 (pasos 5 a 7)
- La web ejecuta el motor del paquete como hijo (`python -I -B -m boveda.motor.X`) (#17):
  - en producción, solo una instalación verificada, de solo lectura y anclada por el dueño;
  - el modo taller va sin firma y avisa en cada página.
- Ensayo de destino de solo lectura: el valor no sale del guest (#17).
- Ficha completa del programa: valores de configuración, cómo se reinicia, prueba funcional dentro del CT, editar, mover
  de CT y retirar (#16).
- Destinos de cualquier formato desde la ficha, con ensayo y entrega. «Adoptar» declara la huella con pimienta (#18).
- Rotar cualquier modo desde la ficha, con búsqueda de copias, verificación en vivo y copias en bases que hay que
  marcar (#20).
- API de agentes en `/api/agente/v1/` (#19, #22, #24):
  - testigos con alcance;
  - identificadores opacos;
  - propuestas atadas a su hash;
  - máquinas prohibidas desde la configuración;
  - límite de peticiones;
  - canal propio para un nodo etiquetado de Tailscale.
- Asistente de arranque, importador a un repo de datos propio y rechazo de un HEAD que la bóveda no escribió (#21).

### Orden forzada (paso 10.9, adelantado)
- El desplegador y los escritores trabajan por operaciones (leer, escribir con huella previa, recrear, estado),
  definidas una vez y ejecutadas por tres transportes: la orden forzada, ssh+pct y local (#23).
- **Escritura por renombrado**: un temporal con `mktemp` y luego `mv -T`, también para la copia previa. Un enlace
  simbólico plantado en el directorio se sustituye, no se sigue. El inodo cambia: un fichero montado suelto en un
  contenedor no ve el cambio hasta recrearlo (#23).
- Diferencias declaradas con los guiones viejos, en `tests/test_paridad_escritores.py`:
  - `yaml` entrecomilla cuando hace falta y conserva el comentario de la línea;
  - `php` entiende `\'`;
  - `postfix_sasl` ignora las líneas comentadas;
  - `yaml` y `php` ambiguos se rechazan;
  - `postgres_fila` no actualiza nunca más de una fila (#23).

### Revisión de seguridad (paso 8)
Tres rondas con **Claude Fable**. El dueño la aceptó como revisión externa el 2026-11-16, porque la de Codex o
Gemini no se podía lanzar desde la máquina de los agentes sin sus claves. Cada hallazgo se arregló con su prueba
y su mutante.
- **Primera ronda** (#22, #23, #24):
  - la etiqueta firmada se ata a su nombre;
  - el instalador solo usa lo verificado;
  - el motor de producción ancla de verdad (`fuente/` con `.git` y `safe.directory`);
  - `venv/` y el árbol del motor se comprueban;
  - las entregas no siguen enlaces;
  - el límite de intentos de la frase no se rebasa en paralelo;
  - el canal de agentes tiene doble barrera;
  - los nombres de nodo prohibidos se resuelven con la topología;
  - el importador no hereda la identidad vieja en git.
- **Revisión final** (#26 a #29):
  - la escritura en directorios ajenos va **por descriptor**: el temporal se crea en exclusiva y se retiene como
    `/proc/$$/fd/N`, y el inodo se comprueba después del `mv -T`;
  - el `hash` de las propuestas lleva su id aleatorio, y los dos caminos hacen el mismo trabajo en disco (sin
    oráculo por hash ni por tiempos);
  - el importador se reejecuta sin la identidad en su entorno inicial y lee solo blobs de `HEAD`;
  - los lanzadores de producción arrancan (`-IB`);
  - el instalador verifica con git desarmado, sin `gpg.program` del checkout ni de la configuración global;
  - solo se acepta el último HEAD propio de los datos;
  - el 403 de login no expone el estado del motor.
- El ejecutor de mutantes ya no cuenta como muerto un mutante cuya prueba no existe (#24). Las pruebas de
  carrera y de firma PGP tienen además una versión determinista (#27, #28).
- **Confirmación por lectura** (#30 a #33):
  - la ruta de destino también se trabaja por descriptor y no queda ningún `shred`;
  - un destino que es un enlace simbólico se rechaza, cambio declarado: ninguno de los 33 destinos reales lo es;
  - un reset al ancla ya no devuelve un vault anterior: solo vale el último HEAD propio;
  - el importador no descarga objetos de forma perezosa, lee la identidad antes que git y se reejecuta aislado;
  - cuarentena silenciosa para el testigo que acierta valores, con un techo diario de propuestas;
  - el instalador y el importador analizan la configuración de git (texto y `git config --list`) antes de la
    primera orden;
  - los cuatro lanzadores van con `-IB`, y el modo taller es igual de estricto que producción.
- Dictamen final del revisor: nada impide firmar 0.2.0.
- Al cerrar: 1347 pruebas, contrato 29/29 y 440 mutantes, todos muertos.

### Pendiente para después de 0.2.0
- Para la 0.2.1, de la confirmación final (bajos):
  - `GUION_POSTGRES`, `GUION_LEER` y el cerrojo, también por descriptor;
  - el techo diario de propuestas, comprobado dentro del cerrojo;
  - `-I` en las llamadas a Python del instalador en modo taller;
  - un texto propio en `diff_motor` cuando el HEAD de los datos retrocede.
- La paridad de contenido sobre los CT de la demo con postgres y postfix de juguete.
- La entrega de un destino con formato no recrea el servicio (la web sí lo hace al entregar el programa).
- Tailscale: comprobar en el CT si `tailscale serve` admite un destino `unix:`. Mientras tanto, es un riesgo
  aceptado y está escrito en `empaquetado/README.md`.
