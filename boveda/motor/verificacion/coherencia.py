#!/usr/bin/env python3
"""Cruza las CUATRO listas paralelas del sistema de secretos y grita si divergen.

Trasladado tal cual de las herramientas de antes (`ops/comprobar-coherencia.py`, paso 3a del plan de la
bóveda completa). Lo que cambia: las rutas salen de `boveda.motor.datos` (incluidas las
plantillas, según `disposicion.plantillas`), y el registro es el del paquete. Los textos
que imprime no cambian.

El dominio "qué servicios hay y dónde viven" está declarado en cuatro sitios
distintos, cada uno para un propósito legítimo:

  1. ops/vault-mapa.yaml        — secreto -> origen + destinos
  2. CÓMO se extrae cada secreto: el campo `captura` de cada entrada del mapa
     (desde el 2026-10-09; CAPTURAS de vault-capturar.py se deriva de él)
  3. y 4. qué se despliega dónde: desde el 2026-10-09 ya NO son listas
     paralelas. El deployer (CT_SVC/CT_RUTA) y el ensayo (SERVICIOS) lo DERIVAN
     de la sección `despliegues` del mapa (ops/lib/registro.py). Aquí solo se
     comprueba que el registro es válido y que cada despliegue tiene plantilla.
  5. ops/censo-secretos.tsv     — dónde buscar secretos en cada guest

No se pueden fusionar sin perder información: el mapa no sabe extraer, y el
deployer no sabe de secretos. Pero SÍ pueden divergir, y ya divergieron:
healthchecks_api_key estaba en el mapa y no en CAPTURAS, y el síntoma fue que
el .env de healthchecks renderizaba vacío, a tres saltos de la causa.

Esto convierte esa deriva en un error ruidoso, en un solo comando.

    python -m boveda.motor.verificacion.coherencia      # 0 si todo cuadra, 1 si no
"""
import re, sys, yaml

from .. import datos as _datos
from ..lineas import lineas
from .. import registro

VERDE, ROJO, AMAR, GRIS, FIN_ = "\033[32m", "\033[31m", "\033[33m", "\033[90m", "\033[0m"


def lista_capturas() -> set:
    """Secretos que saben extraerse de producción: los que tienen `captura` en el
    mapa. Desde el 2026-10-09 CAPTURAS de vault-capturar.py se deriva de ahí."""
    mapa = yaml.safe_load(_datos.datos().mapa.read_text()) or {}
    return {n for sec in ("services", "infrastructure")
            for n, e in (mapa.get(sec) or {}).items()
            if isinstance(e, dict) and e.get("captura")}


def servicios_registro() -> dict:
    """{servicio: (ct, ruta)} desde el registro único (sección `despliegues`).

    Sustituye a leer SERVICIOS de vault-ensayo.py y CT_SVC/CT_RUTA del deployer
    con expresiones regulares: esos dos ya no tienen tabla propia, la derivan.
    """
    # 0.5.5: una bóveda recién creada aún no tiene la sección `despliegues` (sale con el primer programa): sin
    # programas no hay destinos, como en la configuración del nodo (conectores/operaciones.py). Una sección que está
    # pero no vale sigue fallando cerrado.
    if "despliegues" not in (registro._leer(None) or {}):
        return {}
    return {n: (str(ct), ruta) for n, ct, ruta in registro.servicios_ensayo()}


def plantillas_existentes(d) -> set:
    """Los servicios con plantilla, según `disposicion.plantillas` (por defecto
    `services/{servicio}/.env.template`). Sale del mismo patrón que resuelve
    `Datos.plantilla`, para que una disposición distinta no deje esta lista vacía."""
    antes, despues = d.disposicion["plantillas"].split("{servicio}", 1)
    salida = set()
    for p in d.raiz.glob(d.disposicion["plantillas"].replace("{servicio}", "*")):
        rel = str(p.relative_to(d.raiz))
        salida.add(rel[len(antes):len(rel) - len(despues)])
    return salida


def main() -> int:
    d = _datos.datos()
    mapa = yaml.safe_load(d.mapa.read_text())
    capturas = lista_capturas()
    try:
        deployer = ensayo = servicios_registro()
        # 0.4.15: el registro admite `ct: web1`, pero solo si esa máquina está declarada en `topologia.maquinas`
        # (docs/MAQUINAS.md): un nombre suelto no dice a dónde va el valor.
        sueltas = sorted(f"{n} (ct: {ct})" for n, (ct, _) in deployer.items()
                         if not ct.isdigit() and ct not in d.topologia.maquinas)
        if sueltas:
            raise ValueError("máquina no declarada en boveda.yaml: " + ", ".join(sueltas))
    except Exception as e:  # registro inválido: es un fallo, no un aviso
        print(f"  {ROJO}El registro de despliegues no es válido: {e}{FIN_}")
        return 1
    plantillas = plantillas_existentes(d)

    fallos = []
    print(f"\n{'═'*72}\n  Coherencia de las listas del sistema de secretos\n{'═'*72}")

    # 1. mapa -> CAPTURAS: todo secreto que no esté en el vault viejo hay que
    #    saber extraerlo, o el render del servicio falla sin decir por qué.
    faltan_cap = []
    for sec in ("services", "infrastructure"):
        for n, ent in (mapa.get(sec) or {}).items():
            org = ent.get("origen") or {}
            if org.get("fichero") or not org.get("clave") or org.get("clave") == "-":
                continue
            # Sin destinos no hay nada que renderizar, y el fallo que esta
            # comprobacion persigue —un .env que sale vacio— necesita un destino
            # para existir. Exigir extractor a un secreto que no alimenta a nadie
            # convierte en rojo permanente lo que es un simple registro
            # (ct103_description_desconocida: hallazgo de auditoria, origen ya
            # limpiado el 2026-09-06, sin destino y marcado no_rotar).
            if not (ent.get("destinos") or []):
                continue
            if n not in capturas:
                faltan_cap.append((n, org.get("ct") or org.get("vm") or "?"))
    if faltan_cap:
        fallos.append(f"{len(faltan_cap)} secretos del mapa sin método de extracción")
        print(f"\n  {ROJO}El mapa declara secretos sin campo `captura` (no se sabe extraerlos):{FIN_}")
        for n, ct in faltan_cap:
            print(f"    {n:<40} guest {ct}")
    else:
        print(f"  {VERDE}OK{FIN_}  mapa → CAPTURAS: todo secreto tiene extractor")

    # 1b. mapa -> VAULT: que un secreto este declarado y tenga extractor no
    #     significa que alguien lo haya capturado. traefik_admin_apr1 vivio asi
    #     un tiempo: declarado, con destino, y ausente del fichero cifrado.
    #     Esto lo comprueba de verdad, mirando el contenido.
    import subprocess
    presentes = set()
    for l in d.infra.read_text().splitlines():
        if l and not l.startswith((" ", "\t", "#")) and ":" in l:
            presentes.add(l.split(":")[0])
    r = subprocess.run(["sops", "-d", str(d.servicios)],
                       capture_output=True, text=True, timeout=30)
    if r.returncode == 0:
        presentes |= {l.split("=")[0].lower() for l in lineas(r.stdout)
                      if "=" in l and not l.startswith("#")}
        sin_capturar, esperando_clave = [], []
        for sec in ("services", "infrastructure"):
            for n, ent in (mapa.get(sec) or {}).items():
                if not (ent.get("destinos") or []):
                    continue
                # Coincidencia EXACTA, o con subclaves `nombre__base` (el mismo formato que
                # busca valor_para en verificar-vivo). Antes `x.startswith(n)`: `app` se daba
                # por capturado con `app_token`, y un secreto sin capturar pasaba en verde.
                if n in presentes or any(x.startswith(n + "__") for x in presentes):
                    continue
                # Los que necesitan la clave 'infra' NO se pueden capturar desde
                # la bóveda: esa clave vive fuera de la instalación, y es a propósito.
                # Que falten aqui no es incoherencia, es la segmentacion
                # funcionando. Se informan, pero no hacen fallar.
                (esperando_clave if ent.get("requiere_clave_infra") else sin_capturar).append((sec, n))
        if esperando_clave:
            print(f"\n  {AMAR}Registrados y pendientes de capturar con la clave 'infra':{FIN_}")
            for sec, n in esperando_clave:
                print(f"    {sec}.{n}")
            print(f"  {GRIS}No es un fallo: esa clave no vive en ninguna maquina.{FIN_}")
        if sin_capturar:
            fallos.append(f"{len(sin_capturar)} secretos declarados y sin capturar")
            print(f"\n  {ROJO}Declarados en el mapa CON destino, pero ausentes del vault:{FIN_}")
            for sec, n in sin_capturar:
                print(f"    {sec}.{n}")
        else:
            print(f"  {VERDE}OK{FIN_}  mapa → vault: todo lo declarado está capturado")
    else:
        print(f"  {GRIS}mapa → vault: no se pudo descifrar services (¿vault cerrado?){FIN_}")

    # 2. registro -> plantillas: lo que se despliega tiene que tener plantilla.
    #    (Hasta el 2026-10-09 aquí se cruzaban deployer y ensayo; ahora los dos
    #    salen del mismo registro y no pueden divergir.)
    sin_plantilla = sorted(set(deployer) - plantillas)
    if sin_plantilla:
        fallos.append(f"{len(sin_plantilla)} despliegues sin plantilla")
        print(f"\n  {ROJO}El registro despliega servicios que no tienen plantilla:{FIN_}")
        for s_ in sin_plantilla:
            print(f"    {s_:<40} CT {deployer[s_][0]}  (services/{s_}/.env.template)")
    else:
        print(f"  {VERDE}OK{FIN_}  registro → plantillas: todo lo desplegable tiene plantilla")

    # 4. Toda plantilla debería tener quien la despliegue, o es decorativa.
    huerfanas = sorted(plantillas - set(deployer))
    if huerfanas:
        print(f"\n  {AMAR}AVISO{FIN_} plantillas que nadie despliega ni verifica:")
        for s in huerfanas:
            print(f"    {s}")
        print(f"  {GRIS}No es un fallo: adguard, edge-proxy y moodle no usan .env.")
        print(f"  Pero una plantilla que no usa nadie se dará por viva.{FIN_}")

    # 5. Una clave escrita dos veces en el mapa: vale la segunda y la primera se pierde sin que nada lo diga.
    for ruta, clave, antes, vale in registro.claves_repetidas(d.mapa.read_text()):
        # Con AVISO delante: es lo que recoge la web (interpretes.coherencia).
        print(f"  AVISO en el mapa, {ruta} tiene «{clave}» dos veces (líneas {antes} y {vale}): solo vale la segunda. "
              "Júntalas.")

    print(f"\n{'─'*72}")
    print(f"  mapa: {sum(len(mapa.get(s) or {}) for s in ('services','infrastructure'))} secretos · "
          f"CAPTURAS: {len(capturas)} · despliegues: {len(deployer)} · "
          f"plantillas: {len(plantillas)}")
    if fallos:
        print(f"  {ROJO}INCOHERENTE: {'; '.join(fallos)}{FIN_}\n")
        return 1
    print(f"  {VERDE}Las listas cuadran.{FIN_}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
