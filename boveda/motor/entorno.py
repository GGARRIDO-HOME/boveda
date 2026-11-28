"""Piezas compartidas por las herramientas del motor: el parser de .env y cómo
llegar a un guest.

Trasladado tal cual de las herramientas de antes (`ops/lib/entorno.py`, paso 2a). Lo único que
cambia: la topología (qué guest es VM y en qué nodo vive) ya no está escrita
aquí, se lee de los datos (`boveda.motor.datos`).

POR QUÉ EXISTE EL PARSER: estaba reimplementado en cuatro sitios —vault-ensayo,
vault-capturar, vault-render y un bloque embebido dentro de
desplegar-secretos.sh— y NO se comportaban igual: unos recortaban espacios y
comillas y otros no. Mientras cada herramienta se compare consigo misma el
veredicto sale bien, pero basta que alguien toque uno para que la cadena
diverja en silencio.

INVARIANTES, que es lo que antes no estaba escrito en ninguna parte:

  1. Las claves SIEMPRE se recortan.
  2. Los valores se conservan TAL CUAL salvo que se pida recortar. Recortar por
     defecto destruiría un secreto que legítimamente acabe en espacio.
  3. Clave duplicada: gana la última, que es el comportamiento de un dict y el
     de la mayoría de cargadores de .env.
  4. Se ignoran las líneas vacías, las de comentario y las que no llevan '='.
"""
from __future__ import annotations

from . import datos as _datos
from .huellas import h as _h


def _topo(topologia: _datos.Topologia | None) -> _datos.Topologia:
    return topologia if topologia is not None else _datos.datos().topologia


def nodo_de(guest, topologia: _datos.Topologia | None = None) -> str:
    """En qué nodo Proxmox vive un guest."""
    return _topo(topologia).nodo_de(guest)


def es_vm(guest, topologia: _datos.Topologia | None = None) -> bool:
    return _topo(topologia).es_vm(guest)


def orden_ejecucion(guest, topologia: _datos.Topologia | None = None) -> str:
    """El comando que ejecuta un script por stdin dentro del guest.

    --pass-stdin 1 NO ES OPCIONAL para una VM. Sin él, `qm guest exec` no
    reenvía el script al invitado: `sh -s` se queda sin nada que leer, termina
    bien, y la respuesta es {"exitcode": 0, "exited": 1} SIN out-data. Es decir,
    éxito aparente y salida vacía — que es indistinguible de "el comando no
    encontró nada".

    Se descubrió el 2026-08-28 persiguiendo por qué un token se guardaba en el
    vault como la cadena literal "{'exitcode': 0, 'exited': 1}": el capturador
    había guardado el envoltorio del comando en vez de su salida. Los
    contenedores LXC usan `pct exec`, que sí pasa stdin, y por eso nunca dio la
    cara.
    """
    guest = _datos._guest(guest, "orden_ejecucion")
    return (f"qm guest exec {guest} --pass-stdin 1 -- sh -s" if es_vm(guest, topologia)
            else f"pct exec {guest} -- sh -s")


def comillas(valor) -> str:
    """Un dato entre comillas simples POSIX, para meterlo en un guion remoto.

    POR QUÉ (3d-i): los guiones de verificación llevaban la ruta, la variable o la sección
    metidas entre comillas simples a mano. Un `'` dentro cerraba la cadena antes de tiempo,
    y un `$(...)` en un campo del registro se ejecutaba como root en el guest. El esquema ya
    rechaza esos caracteres (boveda PR 8), pero el código no puede depender de eso.

    Siempre entre comillas, aunque el valor no lo necesite: el guion tiene la misma forma
    para cualquier dato.
    """
    return "'" + str(valor).replace("'", "'\\''") + "'"


def huella(valor: str) -> str:
    """SHA256 recortado a 10. Es lo único que se puede imprimir de un secreto."""
    return _h(valor)


def parsear_env(texto: str, recortar_valores: bool = False) -> dict:
    """Un .env como diccionario. Ver los invariantes en la cabecera."""
    fuera = {}
    for linea in texto.splitlines():
        # OJO: se mira la línea recortada para decidir si se ignora, pero se
        # PARTE la original. Recortar la línea entera se lleva por delante los
        # espacios finales del valor, y un secreto que acabe en espacio se
        # trunca en silencio. Lo pilló test_los_valores_se_conservan_tal_cual.
        if not linea.strip() or linea.strip().startswith("#") or "=" not in linea:
            continue
        clave, valor = linea.split("=", 1)
        if recortar_valores:
            valor = valor.strip().strip('"').strip("'")
        fuera[clave.strip()] = valor
    return fuera


def claves_en_orden(texto: str) -> list:
    """Las claves tal y como aparecen. parsear_env pierde el orden."""
    return [l.split("=", 1)[0].strip() for l in texto.splitlines()
            if l.strip() and not l.strip().startswith("#") and "=" in l]
