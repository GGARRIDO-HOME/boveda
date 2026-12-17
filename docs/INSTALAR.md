# Instalar la bóveda

Elige dónde la instalas. Cada guía es una lista de pasos seguida, con cada orden lista para copiar.

| | Dónde | Para qué |
|---|---|---|
| [**Tu ordenador**](instalar/ordenador.md) | Linux, WSL o macOS, sin root | Tus secretos, solo para ti |
| [**Un servidor Linux**](instalar/servidor.md) | Una VM, una máquina o un CT, como root | La bóveda de tu red, con el motor protegido |
| [**Proxmox**](instalar/proxmox.md) | Un CT propio en tu Proxmox | Lo mismo, y que la bóveda escriba los `.env` de tus otros CT |
| [**Docker**](DOCKER.md) | Cualquier máquina con Docker (servidor, VPS, NAS), sin root dentro | La bóveda de tu red en un contenedor, detrás de Tailscale o de un proxy HTTPS |

[Si algo falla](instalar/problemas.md). Qué protege cada forma y qué no: [`PERSONAL.md`](PERSONAL.md#qué-protege-y-qué-no)
y [`MODELO-DE-AMENAZAS.md`](MODELO-DE-AMENAZAS.md).

**Por qué se comprueba la firma.** Todas las guías descargan el repo y, antes de instalar nada, comprueban con `git`
que la versión está firmada por su autor (la huella está en el [README](../README.md#la-firma-de-las-versiones)).
`main` es donde se trabaja y no se firma: se instala siempre una versión (una etiqueta como `v0.4.2`). Lo comprueba
`git`, que no es parte de la bóveda, para que nadie pueda colar un instalador que diga que todo está bien.

Probadas en contenedores Debian 13 limpios. La de Proxmox, además, en un nodo real.
