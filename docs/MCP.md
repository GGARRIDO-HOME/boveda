# El servidor MCP: la bóveda para un agente (0.12.0)

`boveda-mcp.py` deja que un agente (Claude, Codex o cualquiera que hable [MCP](https://modelcontextprotocol.io)) lea los **nombres** de
tu bóveda y **proponga** cambios. Tú los revisas y los aplicas en la web. Es un solo fichero de Python 3.9 o posterior, sin nada
más que instalar, y se ejecuta en la máquina del agente, no en la de la bóveda.

## Conectarlo

1. **En la bóveda**, Miembros › **Conectar un agente**. La primera vez, «Abrir en la red local».
2. **En la máquina del agente**, las dos órdenes que enseña esa página: una baja el fichero de la versión que tienes y la otra
   comprueba que es el mismo. También se puede descargar desde la página.
3. **En la bóveda**, crea el código: un nombre, «leer y proponer» y la IP de la máquina del agente.
4. **En la máquina del agente**, pega el código cuando lo pida. Vale una vez y caduca a los 15 minutos:

   ```bash
   python3 boveda-mcp.py conectar
   ```

5. Al acabar te da la orden para tu agente, con las rutas de esa máquina:

   ```bash
   claude mcp add --scope user boveda -- /usr/bin/python3 /ruta/boveda-mcp.py
   codex mcp add boveda -- /usr/bin/python3 /ruta/boveda-mcp.py
   ```

`python3 boveda-mcp.py comprobar` dice si llega a la bóveda, o por qué no.

## Qué puede hacer el agente

| Herramienta | Qué hace |
|---|---|
| `salud`, `secretos`, `programa`, `donde_se_usa` | Leer: nombres, servicios, máquinas, ficheros. Nunca un valor, una huella ni una longitud |
| `proponer_programa`, `proponer_asignacion`, `proponer_destino` | Proponer un servicio, qué secreto recibe una variable, o escribirlo en otro fichero |
| `proponer_alta` | Proponer guardar un secreto que ya está en una máquina: dice dónde, y la bóveda lo lee cuando aceptas |
| `proponer_ajuste` | Proponer valores que no son secretos (un modelo, un límite), hasta 64 de un servicio. Tú ves el de ahora al lado |
| `proponer_rotacion` | Proponer que cambies un valor |
| `estado_propuesta` | Cómo van las suyas |

No hay ninguna para ver un valor, aprobar o aplicar. La bóveda tampoco lo permitiría: esas reglas están en su API
([`API-AGENTES.md`](API-AGENTES.md)), no en este programa.

Para que un agente pueda proponer algo que toca una máquina, la bóveda tiene que saber cuáles le están vetadas:
`BOVEDA_AGENTES_PROHIBIDOS` en `boveda.env` (vacía, si no hay ninguna). Pon ahí la máquina del propio agente.

## Sin una persona delante: un contenedor o un pod

En vez de `conectar`, por el entorno. Si hay alguna de estas variables, la conexión guardada no se usa:

| Variable | Qué es |
|---|---|
| `BOVEDA_URL` | `https://dirección:puerto` |
| `BOVEDA_TESTIGO_FILE` | Un fichero con el testigo, solo legible por su usuario (0600). O `BOVEDA_TESTIGO`, con el testigo |
| `BOVEDA_HUELLA` | El sha256 del certificado de la bóveda, si es el suyo propio. Sale en «Huella del certificado» |

Un testigo creado a mano en Miembros → Agentes vale por la dirección de la web y por Tailscale. El de la red local solo se da con
un código: conecta una vez con `BOVEDA_MCP_CARPETA=/una/carpeta` y monta esa carpeta en el contenedor.

`BOVEDA_MCP_CARPETA` cambia dónde se guarda la conexión (por defecto `~/.config/boveda-mcp`). Sirve también para tener dos bóvedas.

## Que los ajustes no se cambien a mano

Lo que un agente cambia en el `.env` de una máquina, la bóveda lo deshace la próxima vez que aplica. Dile en sus instrucciones que use
`proponer_ajuste`. Si aun así alguien lo cambia allí, la comprobación nocturna dice qué variable es y tú eliges cuál es el bueno.

## Qué protege

- **El certificado se compara antes de mandar nada**, en cada conexión. Si alguien ocupa la IP de tu bóveda, el programa cuelga.
- **El testigo se guarda con permisos 0600** y solo se manda a la dirección con la que llegó. Si el fichero lo puede leer alguien más, no
  se usa. No va en los argumentos ni sale en pantalla, en un error o en lo que ve el agente.
- **A otro equipo, siempre cifrado.** Solo hay http hacia la propia máquina, o por el túnel de Tailscale si se sale por él. No sigue
  redirecciones ni usa el proxy del entorno.

**Lo que no protege:** quien controla la cuenta donde corre el agente puede leer su testigo, y con él ver nombres y mandar propuestas desde esa
máquina. Revócalo en Miembros → Agentes. Un agente engañado puede proponer algo dañino: por eso lo que propone se lee antes de aplicarlo.

## Si no llega

| Dice | Qué pasa |
|---|---|
| «colgó sin contestar» | La bóveda no tiene esa IP en la lista. «Conectar un agente» enseña qué máquina ha llamado: crea el código con esa IP |
| «ahí no escucha nadie» | El canal está cerrado, o la dirección es otra |
| «NO es tu bóveda» | El certificado no es el del código. O la bóveda lo cambió (conéctala otra vez), o hay otra máquina en su IP |
| «su certificado no vale para este equipo» | Por la dirección de la web, con una autoridad propia: `SSL_CERT_FILE=/ruta/ca.pem` |
| «el testigo no vale» | Está revocado: pide otro código |

## Versiones del protocolo

Habla la vigente (`2026-07-28`, sin saludo inicial) y las que empiezan con `initialize` (de `2024-11-05` a `2025-11-25`), a la vez. Las pruebas
(`tests/test_0120_mcp.py`) lo ejecutan contra una bóveda con el canal abierto y comprueban que sus herramientas son las de la API.
