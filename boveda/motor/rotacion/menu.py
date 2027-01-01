#!/usr/bin/env python3
"""Menu interactivo para rotar las credenciales que necesitan una persona.

Trasladado tal cual de las herramientas de antes (`ops/rotar-menu.py`, paso 3c del plan de la bóveda completa). Lo que cambia:
las rutas salen de `boveda.motor.datos`, las herramientas que llama son módulos del paquete y la
paridad se mide con el arnés `ops/paridad/paridad.py`. Los textos que imprime no cambian, aunque
citen `ops/…`: son instrucciones para quien usa las herramientas de antes.

Reune en un solo sitio lo que antes eran cinco pasos sueltos y facil de dejar a
medias: mirar el panel, pegar en el vault, desplegar, verificar y revocar. La
mitad de los sustos de estos dias vienen de que el cuarto paso se olvidaba.

QUE NO HACE, a proposito:

  · No revoca por ti. Revocar es entrar al panel y borrar la anterior, y si el
    script dijera "revocado" sin serlo seria peor que no decir nada.
  · No toca `infrastructure`: esa clave no vive en ninguna maquina.
  · No enseña ningun valor. Ni al escribirlo ni despues. Solo huellas.

    python3 ops/rotar-menu.py
"""
import getpass, subprocess, sys, yaml, hashlib

from .. import datos as _datos
from ..contrato import SIN_COMPARAR
from . import _orden
V, R, A, G, N, FIN = ("\033[32m", "\033[31m", "\033[33m", "\033[90m",
                      "\033[1m", "\033[0m")


def _d():
    return _datos.datos()


def _sops():
    return _d().servicios


def h(v): return hashlib.sha256(v.encode()).hexdigest()[:10]


def correr(cmd, entrada=None, t=600):
    return subprocess.run(cmd, cwd=_d().raiz, env=_orden.entorno(), input=entrada,
                          capture_output=True, text=True, timeout=t)


def vault() -> dict:
    r = correr(["sops", "-d", str(_sops())], t=60)
    if r.returncode:
        sys.exit(f"{R}No se pudo descifrar el vault.{FIN} {r.stderr[:200]}")
    d = {}
    for l in r.stdout.splitlines():
        if "=" in l and not l.strip().startswith("#"):
            k, _, v = l.partition("=")
            d[k.strip()] = v
    return d


def candidatos(mapa):
    """Externas de `services`. Las de `infrastructure` quedan fuera aposta."""
    out = []
    for nombre, e in (mapa.get("services") or {}).items():
        if not isinstance(e, dict) or e.get("rotacion") != "externa":
            continue
        if nombre == "cloudflare_account_id":
            continue          # es un identificador, no una credencial
        out.append((nombre, e))
    # Orden alfabetico y punto. Quien rota decide el orden y cuando; el script
    # no opina sobre eso. Lo que si sale es el `aviso_rotacion` del mapa, que es
    # una propiedad del secreto —"esta contrasena es la misma en tres nodos"— y
    # no una decision de un dia concreto.
    return sorted(out)


def menu(lista, claves):
    print(f"\n{'═'*72}\n  {N}Rotar una credencial externa{FIN}\n{'═'*72}")
    print(f"  {G}El valor no se vera al teclearlo. Ctrl-C para salir en cualquier momento.{FIN}\n")
    for i, (nombre, e) in enumerate(lista, 1):
        cts = sorted({str(d["ct"]) for d in (e.get("destinos") or [])
                      if isinstance(d, dict) and d.get("ct")})
        # TRES estados, no dos. `none` y ausente se veian igual y no son lo
        # mismo: `none` afirma que no hay forma de comprobarlo, ausente
        # significa que nadie lo ha pensado todavia. La segunda es un hueco.
        decl = e.get("prueba_funcional")
        pf = (f"{V}✓{FIN}" if isinstance(decl, dict)
              else f"{G}·{FIN}" if decl == "none"
              else f"{A}!{FIN}")
        hu = h(claves[nombre.upper()]) if nombre.upper() in claves else "?"
        print(f"   {i:2}. {pf} {nombre:38} {G}{hu}  CT {','.join(cts) or '—'}{FIN}")
    print(f"\n  {V}✓{FIN}{G} el proveedor confirma si vale   "
          f"{FIN}{G}·{FIN}{G} no hay forma de comprobarlo   "
          f"{A}!{FIN}{G} nadie lo ha pensado todavia{FIN}")


def con_env(ent) -> list:
    """Los CT a los que este secreto llega por su .env (los escribe el desplegador)."""
    return sorted({str(d["ct"]) for d in (ent.get("destinos") or [])
                   if isinstance(d, dict) and d.get("ct") and not d.get("formato")})


def desplegar(nombre, ent, valor) -> bool:
    ok = True
    for ct in con_env(ent):
        print(f"  {G}desplegando el .env del CT{ct}...{FIN}")
        r = correr([*_orden.PYTHON, "-m", "boveda.motor.desplegador", ct, "--aplicar", "--desatendido",
                    "--de", nombre])
        for l in r.stdout.splitlines():
            if any(x in l for x in ("desplegado", "HEALTHY", "UNHEALTHY", "ERROR", "reinicio: ninguno")):
                print(f"      {G}{l.strip()}{FIN}")
        ok = ok and r.returncode == 0
    for d in (ent.get("destinos") or []):
        if not (isinstance(d, dict) and d.get("formato")):
            continue
        cmd = [*_orden.PYTHON, "-m", "boveda.motor.escritores",
               "--ct", str(d["ct"]), "--ruta", d["fichero"], "--formato", d["formato"]]
        if d.get("var"):    cmd += ["--clave", d["var"]]
        if d.get("dentro"): cmd += ["--dentro", d["dentro"]]
        r = correr(cmd, entrada=valor, t=300)
        print("      " + (r.stdout or r.stderr).strip()[:160])
        ok = ok and r.returncode == 0
    return ok


def main() -> int:
    mapa = yaml.safe_load(_d().mapa.read_text())
    claves = vault()
    lista = candidatos(mapa)
    menu(lista, claves)

    try:
        sel = input(f"\n  Numero (Enter para salir): ").strip()
    except (EOFError, KeyboardInterrupt):
        print(); return 0
    if not sel:
        return 0
    if not sel.isdigit() or not (1 <= int(sel) <= len(lista)):
        print(f"  {R}Eso no es un numero de la lista.{FIN}"); return 1
    nombre, ent = lista[int(sel) - 1]
    CLAVE = nombre.upper()
    actual = claves.get(CLAVE)

    print(f"\n{'═'*72}\n  {N}{nombre}{FIN}   {G}huella actual {h(actual) if actual else '(no esta)'}{FIN}\n{'═'*72}")
    if ent.get("panel"):
        print(f"  {A}Panel:{FIN} {ent['panel']}")
    if ent.get("revocar"):
        print(f"  {A}Revocar:{FIN} {ent['revocar']}")
    if ent.get("aviso_rotacion"):
        print(f"  {A}Aviso:{FIN} {ent['aviso_rotacion']}")
    for d in (ent.get("destinos") or []):
        if isinstance(d, dict):
            print(f"  {G}destino: CT{d.get('ct')} · "
                  f"{d.get('fichero') or d.get('var')}{FIN}")

    # PRUEBA DE BASE. Si la prueba declarada no pasa con el valor que hoy
    # funciona, esta mal escrita la prueba, no el secreto. Descubrirlo despues
    # de rotar convierte un fallo del mapa en un susto.
    if isinstance(ent.get("prueba_funcional"), dict) and actual:
        print(f"\n  {G}Comprobando que la prueba declarada pasa con el valor de hoy...{FIN}")
        r = correr([*_orden.PYTHON, "-m", "boveda.motor.rotacion.rotar",
                    "--secreto", nombre], t=120)
        linea = next((l for l in r.stdout.splitlines() if "prueba funcional" in l), "")
        print("  " + linea.strip() if linea else f"  {A}(sin salida de la prueba){FIN}")
        if "✗" in linea:
            # DOS CAUSAS, y la primera version solo contemplaba una. Decia
            # "arregla el mapa" y paraba, dando por hecho que la prueba estaba
            # mal escrita. La otra explicacion es mas comun: el valor del vault
            # YA no sirve porque acabas de revocarlo o rotarlo en el panel —un
            # Roll de Cloudflare invalida el anterior en el acto—. En ese caso
            # parar es justo lo contrario de lo que hace falta.
            print(f"\n  {A}La prueba no pasa con el valor que hay en el vault. Dos explicaciones:{FIN}")
            print(f"    a) {N}Ya lo has rotado o revocado en el panel{FIN} — el valor del vault esta")
            print(f"       muerto y lo que toca es justamente pegar el nuevo. Sigue adelante.")
            print(f"    b) {N}La prueba esta mal escrita{FIN} — entonces el mapa necesita un arreglo")
            print(f"       y rotar ahora dejaria la verificacion final sin valor.")
            print(f"\n  {G}Si es (a), produccion esta usando una credencial muerta ahora mismo.{FIN}")
            if input(f"  ¿Seguir y pegar el valor nuevo? [s/N] ").strip().lower() not in ("s", "si", "sí"):
                print(f"  {G}Parado. No se ha tocado nada.{FIN}\n")
                return 0

    print(f"\n  {A}1.{FIN} Genera el valor nuevo en el panel. {A}NO revoques todavia el anterior.{FIN}")
    try:
        nuevo = getpass.getpass("  2. Pegalo aqui (no se vera): ")
    except (EOFError, KeyboardInterrupt):
        print(f"\n  {G}Cancelado. No se ha tocado nada.{FIN}"); return 0
    nuevo = nuevo.strip("\n")
    if not nuevo:
        print(f"  {G}Vacio. No se ha tocado nada.{FIN}"); return 0
    if nuevo == actual:
        print(f"  {A}Es el mismo valor que ya hay. No se toca nada.{FIN}"); return 0

    resumen = f"\n  Vas a escribir {N}{len(nuevo)} caracteres{FIN}, huella {N}{h(nuevo)}{FIN}"
    if actual:
        resumen += f"{G}  (antes {h(actual)}, {len(actual)} car.){FIN}"
    print(resumen)
    if input(f"  ¿Seguir? [s/N] ").strip().lower() not in ("s", "si", "sí"):
        print(f"  {G}Cancelado. No se ha tocado nada.{FIN}"); return 0

    for ct in con_env(ent):
        r = correr(_orden.desplegador(ct, "--previa", "--de", nombre))
        if r.returncode:
            print(f"  {R}No se podría desplegar en el CT{ct}: no se ha tocado nada.{FIN} {_orden.motivo(r)}")
            return 1

    print(f"\n  {G}escribiendo en el vault...{FIN}")
    r = correr([*_orden.PYTHON, "-m", "boveda.motor.vault.poner", CLAVE], entrada=nuevo, t=120)
    print("  " + (r.stdout or r.stderr).strip().splitlines()[0] if (r.stdout or r.stderr).strip() else "")
    if r.returncode:
        print(f"  {R}No se escribio. Nada mas que hacer.{FIN}"); return 1

    if not desplegar(nombre, ent, nuevo):
        print(f"  {A}El despliegue dio error. Verifico igualmente para ver que ha quedado.{FIN}")

    print(f"\n  {G}verificando...{FIN}")
    r = correr([*_orden.PYTHON, "-m", "boveda.motor.rotacion.rotar",
                "--secreto", nombre, "--verificar"], t=900)
    print("\n".join("  " + l for l in r.stdout.splitlines() if l.strip()))

    if r.returncode == 0:
        print(f"\n  {V}Listo.{FIN} Ahora si: {N}revoca el valor anterior en el panel{FIN}.")
        if ent.get("revocar"):
            print(f"  {G}{ent['revocar']}{FIN}")
        print(f"  {G}Y commitea el vault:  git add {_sops().relative_to(_d().raiz)} && git commit{FIN}\n")
        return 0

    if r.returncode == SIN_COMPARAR:
        print(f"\n  {A}Guardado y entregado, SIN VERIFICAR.{FIN} Comprueba a mano que el servicio funciona ANTES de "
              f"revocar el anterior.\n")
        return 0

    print(f"\n  {R}NO ha quedado verificado.{FIN} {A}NO revoques el valor anterior:"
          f" es lo unico que sigue funcionando.{FIN}")
    print(f"  {G}Para volver atras:  git checkout -- {_sops().relative_to(_d().raiz)}"
          f"  y vuelve a desplegar.{FIN}\n")
    return 1


if __name__ == "__main__":
    sys.exit(main())
