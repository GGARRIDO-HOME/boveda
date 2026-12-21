"""0.7.3: rotar la clave con la que la bóveda entra en sus nodos y destinos (docs/DISENO-0.7.md, «Claves SSH como
secreto»: «nueva clave por la conexión que ya hay, y después se retira la vieja»). Lo llama la página «Destinos».

    python -I -B -m boveda.motor.clave_entrada estado | empezar | seguir | cancelar

Esa clave no es un secreto del repo: vive en el estado (`.ssh/id_ed25519_nodos`). La fase la dicen los ficheros, así
que un corte a medias se retoma con `seguir`:

  ninguna    solo la clave de ahora.
  anadiendo  hay `….nueva`: se suma en cada destino POR LA CONEXIÓN DE AHORA (`entrada anadir`: la misma línea, con
             las mismas restricciones, otra clave). Cuando la tienen todos, la nueva pasa a ser la de entrar y la
             anterior queda como `….vieja`.
  retirando  hay `….vieja`: ssh ofrece las dos (`operaciones._opciones_ssh`), así que nada deja de contestar. En cada
             destino, entrando SOLO con la nueva, se deja solo ella (`entrada dejar`). Cuando todos entran solo con
             la nueva, se borra la vieja.

0.9.0: un nodo de Proxmox también, con `entrada nodo` (docs/DISENO-0.9.md, «La bóveda rota sola la clave con la que
entra en los nodos»). Un nodo con un receptor anterior la rechaza: entonces sigue el camino de antes, desde su consola
(la orden de «Nodos» otra vez, con la nueva ya como la de entrar, y `--retirar-clave-ssh` para la vieja).

`cancelar` (solo añadiendo) quita la nueva de donde llegó y la borra. Salida: JSON con la fase, las huellas (nunca
las claves privadas) y cómo está cada sitio. Códigos: 0 bien · 1 algo no se pudo (sale en `sitios`) · 2 petición
no válida.
"""
from __future__ import annotations

import dataclasses
import json
import os
import pathlib
import subprocess
import sys

from .. import nodos_conexion as NC
from ..conectores import elegir
from ..conectores import operaciones as op
from . import cerrojo as _cerrojo
from . import datos as _datos

SUFIJO_NUEVA = ".nueva"
ACCIONES = ("estado", "empezar", "seguir", "cancelar")


class ErrorClave(Exception):
    pass


def rutas(estado: pathlib.Path) -> dict:
    actual = estado / NC.CLAVE
    return {"actual": actual, "nueva": actual.with_name(actual.name + SUFIJO_NUEVA),
            "vieja": op.clave_vieja(actual)}


def _pub(clave: pathlib.Path) -> pathlib.Path:
    return clave.with_name(clave.name + ".pub")


def publica(clave: pathlib.Path) -> str:
    """«tipo blob» de la pública de `clave` (su .pub). Falla cerrado si no tiene esa forma."""
    try:
        partes = _pub(clave).read_text(encoding="ascii").split()
    except (OSError, UnicodeDecodeError):
        raise ErrorClave(f"no puedo leer {_pub(clave).name}") from None
    linea = " ".join(partes[:2])
    if len(partes) < 2 or not NC.LINEA_CLAVE.match(linea) or not op.of.linea_autorizable(linea.encode()):
        raise ErrorClave(f"{_pub(clave).name} no es una clave pública")
    return linea


def huella(linea: str) -> str:
    return NC.huella(linea.split()[1])


def fase(estado: pathlib.Path) -> str:
    """ninguna | anadiendo | retirando. Un renombrado que se cortó entre la vieja y la nueva se termina aquí."""
    r = rutas(estado)
    hay = {k: v.is_file() for k, v in r.items()}
    if hay["vieja"] and hay["nueva"] and not hay["actual"]:
        _mover(r["nueva"], r["actual"])                  # se cortó al promover: la nueva ya era la de entrar
        hay = {k: v.is_file() for k, v in r.items()}
    if not hay["actual"]:
        raise ErrorClave("la bóveda no tiene clave de entrada (.ssh/id_ed25519_nodos)")
    if hay["nueva"] and hay["vieja"]:
        raise ErrorClave("hay a la vez una clave nueva y una vieja en el estado: revísalo a mano antes de seguir")
    return "anadiendo" if hay["nueva"] else "retirando" if hay["vieja"] else "ninguna"


def _mover(de: pathlib.Path, a: pathlib.Path) -> None:
    os.replace(_pub(de), _pub(a))
    os.replace(de, a)


def _generar(destino: pathlib.Path, keygen: str = "ssh-keygen") -> None:
    for f in (destino, _pub(destino)):
        if f.exists():
            f.unlink()
    r = subprocess.run([keygen, "-q", "-t", "ed25519", "-N", "", "-C", "boveda-nodos", "-f", str(destino)],
                       capture_output=True, timeout=60)
    if r.returncode != 0 or not destino.is_file():
        raise ErrorClave("ssh-keygen no pudo crear la clave nueva")
    os.chmod(destino, 0o600)


def _sitios(c) -> list:
    """[(nombre, clase)] con clase restringido | libre | nodo."""
    nodos = sorted(n for n in c.conexiones if n not in c.maquinas)
    return ([(n, "restringido") for n in sorted(c.maquinas)] + [(n, "libre") for n in sorted(c.libres.conexiones)]
            + [(n, "nodo") for n in nodos])


def _solo_la_de_ahora(c) -> None:
    """Que este conector entre solo con la clave de ahora (sin ofrecer la vieja): para saber si un sitio ya la tiene."""
    for tabla in (c.conexiones, c.libres.conexiones):
        for n, cx in list(tabla.items()):
            tabla[n] = dataclasses.replace(cx, con_vieja=False)


def _intentar(sitio: dict, hacer) -> bool:
    try:
        hacer()
        sitio["estado"] = "hecho"
        return True
    except op.ErrorConexion as e:
        sitio.update(estado="error", motivo=f"no contesta: {e}")
    except op.OrdenRechazada as e:
        sitio.update(estado="error", motivo=f"{e} (si su receptor es anterior a la 0.7.3, vuelve a pegar la línea "
                                            "del alta para ponerlo al día)")
    except op.ErrorOrden as e:
        sitio.update(estado="error", motivo=str(e))
    return False


A_MANO = "a mano"
RECEPTOR_VIEJO = ("su receptor es anterior a la 0.9.0: cuando la nueva sea la de entrar, pega una vez más en su Shell "
                  "la orden de «Conectar un nodo»; desde entonces la bóveda la rota sola")


def _lugar(c, s: dict):
    return c.lugar_nodo(s["nombre"]) if s["clase"] == "nodo" else c.lugar(s["nombre"])


# Lo que contesta un receptor anterior a la 0.9.0 a `entrada nodo` (orden_forzada.ejecutar de la 0.7.3 a la 0.8.14).
RECHAZO_DE_ANTES = "se cambia desde su consola"


def _en_nodo(c, s: dict, accion: str, linea: str) -> bool | None:
    """0.9.0: `entrada nodo` en un nodo. -> True/False como `_intentar`, o None si su receptor es anterior y la
    rechaza (entonces va por su consola, como antes). Otro rechazo (ya hay dos claves…) es un error del sitio."""
    de_antes = []

    def hacer():
        try:
            c.entrada(_lugar(c, s), accion, linea)
        except op.OrdenRechazada as e:
            if RECHAZO_DE_ANTES not in str(e):
                raise
            de_antes.append(True)
    hecho = _intentar(s, hacer)
    return None if de_antes else hecho


def _anadir(c, nueva: str, sitios: list) -> bool:
    todo = True
    for s in sitios:
        if s["clase"] == "nodo":
            hecho = _en_nodo(c, s, "anadir", nueva)
            if hecho is None:
                s.update(estado=A_MANO, motivo=RECEPTOR_VIEJO)
                continue
            todo = hecho and todo
            continue
        todo = _intentar(s, lambda s=s: c.entrada(c.lugar(s["nombre"]), "anadir", nueva)) and todo
    return todo


def _retirar(c, nueva: str, sitios: list) -> bool:
    todo = True
    for s in sitios:
        if s["clase"] == "nodo":
            hecho = _en_nodo(c, s, "dejar", nueva)
            if hecho is not None:
                todo = hecho and todo
                continue
            def probar(n=s["nombre"]):
                try:
                    c.cerrojo_leer(c.lugar_nodo(n))
                except op.NoExiste:
                    pass
            if not _intentar(s, probar):
                s.update(estado="pendiente", motivo="aún no entra con la nueva: " + RECEPTOR_VIEJO)
                todo = False
            else:
                s.update(estado=A_MANO, motivo="entra con la nueva; quita la vieja desde su Shell (abajo)")
            continue
        todo = _intentar(s, lambda s=s: c.entrada(c.lugar(s["nombre"]), "dejar", nueva)) and todo
    return todo


def ejecutar(accion: str, estado: pathlib.Path, conector=None, keygen: str = "ssh-keygen") -> tuple[int, dict]:
    if accion not in ACCIONES:
        raise ErrorClave("acción no válida")
    r = rutas(estado)
    f = fase(estado)

    def nuevo_conector():
        if conector is not None:
            return conector()
        try:
            topo = _datos.datos().topologia
        except _datos.ErrorDatos:
            topo = _datos.Topologia()
        c = elegir.conector(topo)
        # Sin nodos ni destinos el motor iría por el ssh del sistema: aquí no hay a quién darle la clave.
        return c if isinstance(c, elegir.OrdenFirmada) else elegir.OrdenFirmada({}, topo, estado)

    def informe(rc: int, sitios: list, texto: str, retirar: str = "") -> tuple[int, dict]:
        g = fase(estado)
        out = {"fase": g, "actual": huella(publica(r["actual"])), "sitios": sitios, "texto": texto}
        if g == "anadiendo":
            out["nueva"] = huella(publica(r["nueva"]))
        if g == "retirando":
            out["vieja"] = huella(publica(r["vieja"]))
        if retirar:
            out["retirar_en_nodos"] = retirar
        return rc, out

    if accion == "estado":
        return informe(0, [], {"ninguna": "sin rotación", "anadiendo": "añadiendo la clave nueva",
                               "retirando": "retirando la clave vieja"}[f])
    if accion == "empezar":
        if f != "ninguna":
            raise ErrorClave("ya hay una rotación de la clave de entrada a medias: síguela o cancélala")
        _generar(r["nueva"], keygen)
        f = "anadiendo"
    if accion == "cancelar":
        if f != "anadiendo":
            raise ErrorClave("solo se cancela mientras se añade la clave nueva")
        c = nuevo_conector()
        actual = publica(r["actual"])
        sitios = [{"nombre": n, "clase": k} for n, k in _sitios(c)]
        todo = True
        for s in sitios:
            if s["clase"] == "nodo":
                hecho = _en_nodo(c, s, "dejar", actual)
                if hecho is None:                        # receptor anterior: la nueva nunca llegó a él
                    s.update(estado="hecho", motivo="no la tenía")
                    continue
                todo = hecho and todo
                continue
            todo = _intentar(s, lambda s=s: c.entrada(c.lugar(s["nombre"]), "dejar", actual)) and todo
        if not todo:
            return informe(1, sitios, "no se pudo quitar la nueva de todos: vuelve a cancelar cuando contesten")
        for x in (r["nueva"], _pub(r["nueva"])):
            x.unlink()
        return informe(0, sitios, "cancelada: la clave de entrada sigue siendo la de antes")
    if f == "ninguna":
        return informe(0, [], "no hay ninguna rotación a medias")
    if f == "anadiendo":
        c = nuevo_conector()
        sitios = [{"nombre": n, "clase": k} for n, k in _sitios(c)]
        if not _anadir(c, publica(r["nueva"]), sitios):
            return informe(1, sitios, "la clave nueva no llegó a todos los destinos: sigue cuando contesten")
        r["vieja"].unlink(missing_ok=True)
        _mover(r["actual"], r["vieja"])
        _mover(r["nueva"], r["actual"])
    vieja = huella(publica(r["vieja"]))
    c = nuevo_conector()
    _solo_la_de_ahora(c)
    sitios = [{"nombre": n, "clase": k} for n, k in _sitios(c)]
    todo = _retirar(c, publica(r["actual"]), sitios)
    a_mano = any(s["clase"] == "nodo" and s.get("estado") in (A_MANO, "pendiente") for s in sitios)
    retirar = (f"python3 -I /usr/local/lib/boveda/instalar_nodo.py --retirar-clave-ssh {vieja}"
               if a_mano else "")
    if not todo:
        return informe(1, sitios, "la nueva ya es la de entrar; falta dejarla sola en algunos sitios", retirar)
    for x in (r["vieja"], _pub(r["vieja"])):
        x.unlink()
    return informe(0, sitios, "rotada: la bóveda entra solo con la clave nueva", retirar)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1 or args[0] not in ACCIONES:
        print("uso: python -m boveda.motor.clave_entrada " + "|".join(ACCIONES))
        return 2
    f = os.environ.get(elegir.VARIABLE, "").strip()
    if not f:
        print(json.dumps({"error": "el motor no sabe dónde está el estado de la bóveda"}, ensure_ascii=False))
        return 1
    try:
        if args[0] == "estado":
            rc, out = ejecutar(args[0], pathlib.Path(f).parent)
        else:
            # Lo que cambia la clave no corre a la vez que otra escritura: al promover, un instante no hay clave.
            with _cerrojo.escritor("rotación de la clave de entrada"):
                rc, out = ejecutar(args[0], pathlib.Path(f).parent)
    except _cerrojo.Ocupado as e:
        print(json.dumps({"error": str(e)}, ensure_ascii=False))
        return 1
    except op.ErrorConexion as e:
        print(json.dumps({"error": str(e)}, ensure_ascii=False))
        return 1
    except (ErrorClave, NC.ErrorNodos, OSError) as e:
        print(json.dumps({"error": str(e) if not isinstance(e, OSError) else f"{type(e).__name__} en el estado"},
                         ensure_ascii=False))
        return 1
    print(json.dumps(out, sort_keys=True, ensure_ascii=False))
    return rc


if __name__ == "__main__":
    sys.exit(main())
