# La interfaz de la 0.8

La 0.8 adapta la web al prototipo «Bóveda 4», un HTML de demostración que hizo el dueño. El prototipo era una
aplicación de una sola página con datos de juguete. La web sigue siendo HTML del servidor (Flask y Jinja), con la
misma CSP (`default-src 'self'`): ningún guion ni estilo en línea, y todo funciona sin JS.

## Qué hay y de dónde sale

| Pantalla | Ruta | Qué enseña |
|---|---|---|
| Resumen | `/` | Cifras (equipos, servicios, secretos, claves SSH), «Por revisar», el mapa del secreto más compartido y los servicios (los que fallan, primero) |
| Infraestructura | `/infraestructura` | El árbol de nodos y máquinas a la izquierda; a la derecha, lo de la 0.4.15 (nodo → máquina → servicios) |
| Servicios | `/programas` | Tarjetas o lista (`?vista=lista`) y pestañas por estado de la última simulación (`?estado=error|cambios|sin_ensayar`) |
| Secretos | `/secretos` | Lo de la 0.5.1, con dos accesos rápidos nuevos: «Compartidos» (más de un servicio) y «Externos» (modo `externa`) |
| Claves SSH | `/claves-ssh` | Los secretos de tipo `ssh` y `wireguard`: pública, huella y a dónde va cada una. Enlaza con la rotación de la clave de entrada (Destinos) |
| Dependencias | `/dependencias?secreto=X` | El mapa secreto → servicios → máquinas, en SVG hecho en el servidor, y la misma información en una tabla |
| Operaciones | `/operaciones` | Por fases: a medias (diario), diferencias detectadas, sin comprobar, la última comprobación y las propuestas de agentes |
| Actividad | `/actividad` | Lo de siempre |
| Miembros | `/miembros` | Quién puede entrar (usuarios de acceso o logins de Tailscale) y cuántos tokens de agente hay |
| Configuración | `/configuracion` | Nodos, Destinos, Importar secretos detectados, Ficheros enteros (0.8.4), Repositorio, Versiones, Tokens de agente, Propuestas, Diagnóstico y Ayuda |
| Buscar | `/buscar?q=` | Servicios, equipos y secretos por nombre (y los secretos por lo que mira «Buscar» de Secretos). Nunca un valor |

La cabecera lleva el buscador (Ctrl+K lo enfoca), el tema claro u oscuro, la campana y la sesión. La campana cuenta
las operaciones a medias, si la última comprobación falló, y las máquinas cuya última simulación no cuadró. Lo hace
sin preguntar al motor: lee el diario y la caché de simulaciones, porque cada página la pinta.

Con la sesión abierta y algo pendiente, la cabecera lleva **«Publicar (N)»** (0.8.5; en la 0.8.3 eran «Guardar» y
«Subir»): abre un formulario que pide el mensaje, guarda y sube a la copia remota en un paso. Nada se publica solo.
Cuenta los ficheros que guarda la bóveda (`git status`) y los cambios guardados que la copia remota no tiene,
contra lo último que se trajo, sin red.

## Decisiones

- **Las acciones no se mueven.** Las pantallas nuevas solo leen. Lo que el prototipo simulaba (rotar, aplicar,
  autorizar una clave) se hace en las páginas de siempre, con su simulación y su confirmación en el servidor.
- **Sin roles en Miembros.** El prototipo dibuja Administración, Operaciones y Auditoría con permisos, pero la
  bóveda no los tiene: quien entra y desbloquea con la frase puede todo. La página lo dice, en vez de inventarlo.
- **«Salud» pasa a «Diagnóstico»**, bajo Configuración. Lo que había que revisar a diario está en Operaciones.
- **El mapa es SVG del servidor**, sin JS ni `style=""` (la CSP no los deja). Cada caja con ficha es un enlace. Debajo
  va una tabla con lo mismo, para quien no ve el dibujo.
- **El tema se guarda en el navegador** (`localStorage`), nunca en el servidor. Si no se elige, se usa el del
  sistema. `tema.js` va sin `defer` en `<head>` para que la página no parpadee.
- **Sin JS**: el menú lateral se ve entero (en el móvil, encima del contenido), el buscador es un formulario y el
  botón de tema no aparece.
- **Vocabulario, solo en la web**: Programas → Servicios, Ensayar → Simular cambios, Entregar → Aplicar cambios,
  Adoptar → Importar secretos detectados, Deriva → Diferencias detectadas, Testigos → Tokens de agente,
  Sin ensayar → Sin comprobar, Un solo escritor → Operación en curso. Las rutas, el motor, la CLI y el registro no
  cambian.
