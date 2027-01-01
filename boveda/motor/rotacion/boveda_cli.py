#!/usr/bin/env python3
"""CLI de la bóveda (fase 2 del plan, 2026-10-09). Primeras órdenes.

Trasladado tal cual de las herramientas de antes (`ops/boveda.py`, paso 3c del plan de la bóveda completa). Lo que cambia:
las rutas salen de `boveda.motor.datos`, las herramientas que llama son módulos del paquete y la
paridad se mide con el arnés `ops/paridad/paridad.py`. Los textos que imprime no cambian, aunque
citen `ops/…`: son instrucciones para quien usa las herramientas de antes.

    python3 ops/boveda.py estado                     # operaciones abiertas, registro
    python3 ops/boveda.py rotar <secreto>            # ensayo: qué líneas y qué reinicios
    python3 ops/boveda.py rotar <secreto> --aplicar  # de verdad
    python3 ops/boveda.py reanudar                   # completa hacia delante lo que se cortó
    python3 ops/boveda.py marcar-bd OP BD --huella H # copia en base de datos hecha (la huella del valor nuevo)
    python3 ops/boveda.py marcar-bd OP BD --sin-huella "motivo" # sin huella: queda en el diario y la auditoría
    (con --por QUIEN, el diario lo firma QUIEN: la bóveda web pasa «login@web»)

QUÉ CAMBIA FRENTE A rotar.py, y por qué: rotar.py vuelve a generar cada .env
entero desde su plantilla, y eso exige descifrar TODOS sus valores. Aquí solo
se reescribe la línea que usa el secreto (ops/lib/parche_env.py + formato
env_linea), se recrea el servicio sin tocar el resto (desplegar-secretos.sh
--reiniciar) y se verifica contra el proceso vivo. Todo bajo un cerrojo y con
un diario que nunca guarda valores. Si algo se corta, `reanudar` genera OTRO
valor y lo aplica a todos los destinos: con valores generados no hace falta
recordar el pendiente (plan §4).

Rota secretos `interna`. Los destinos .env se reescriben línea a línea; los de
cualquier otro formato (`fichero`, `pem`, `yaml`, `yaml_lista`, `php`…) los escribe el
escritor de su formato (boveda.motor.escritores), con el mismo cerrojo, diario y
`reanudar`. Los modos `derivada`, `postgres` y `mysql` siguen en rotar.py y
rotar-clave-bd.py.

Copias en bases de datos (`en_base_de_datos` con `secreto:`): rotar el secreto abre un
paso manual por cada copia. La operación NO se cierra hasta que una persona marca las
copias como hechas (`marcar-bd`). Exige `--huella` con la huella del valor nuevo; sin ella, solo con
`--sin-huella "<motivo>"`, que queda en el diario y en la auditoría (decisión 6, 2026-11-16).

NO IMPRIME NI UN VALOR: nombres, rutas y huellas.
"""
import getpass, os, pathlib, re, sys, time

from .. import cerrojo, claves, diario, escritores, huellas, parche_env, registro
from ... import registros as _registros
from .. import datos as _datos
from . import _orden
from . import rotar as rot

VERDE, ROJO, AMAR, GRIS, FIN = "\033[32m", "\033[31m", "\033[33m", "\033[90m", "\033[0m"


# Lo que se anota en `verificado` cuando nadie ha podido mirar: la rotación está aplicada y se cierra, pero no es «ok».
SIN_VERIFICAR = "sin-verificar"


class NoRotable(Exception):
    pass


def _mapa(mapa: dict = None) -> dict:
    import yaml
    return mapa or yaml.safe_load(_datos.datos().mapa.read_text())


def _interna(nombre: str, mapa: dict) -> list:
    """Los destinos de un secreto `interna`. Lanza NoRotable si no lo es o no tiene destinos."""
    e = (mapa.get("services") or {}).get(nombre)
    if not isinstance(e, dict):
        raise NoRotable(f"{nombre} no está en services del mapa")
    if e.get("rotacion") != "interna":
        raise NoRotable(f"{nombre} es «{e.get('rotacion')}»: esta orden solo rota «interna» (usa rotar.py)")
    destinos = e.get("destinos") or []
    if not destinos:
        raise NoRotable(f"{nombre} no tiene destinos")
    for d in destinos:
        if isinstance(d, dict) and d.get("escritura", "").startswith("manual"):
            raise NoRotable(f"{nombre}: un destino es «escritura: manual» (ver {d.get('fichero', '?')}): "
                            "la bóveda no lo escribe, da los pasos")
    return destinos


def planificar_formatos(nombre: str, mapa: dict = None) -> list:
    """-> [destino] de formato no .env (fichero, pem, yaml_lista…), para su escritor."""
    return [d for d in _interna(nombre, _mapa(mapa)) if isinstance(d, dict) and d.get("formato")]


def pasos_bd(nombre: str, mapa: dict = None) -> list:
    """Las copias en bases de datos de este secreto: [clave de en_base_de_datos]."""
    return [k for k, e in ((_mapa(mapa).get("en_base_de_datos")) or {}).items()
            if isinstance(e, dict) and e.get("secreto") == nombre]


def planificar(nombre: str, valor: str, mapa: dict = None, plantilla_de=None) -> list:
    """-> [(ct, servicio, ruta_env, variable, línea)] que hay que reescribir en los .env.

    Los destinos de otro formato no están aquí: van por `planificar_formatos`.
    Lanza NoRotable si el secreto no es `interna`, si un .env no es del registro, o si
    alguna línea de la plantilla mezcla dos secretos.
    """
    mapa = _mapa(mapa)
    destinos = _interna(nombre, mapa)
    regs = registro.despliegues()
    plantilla_de = plantilla_de or (lambda svc: _datos.datos().plantilla(svc).read_text())
    plan = []
    for d in destinos:
        if d.get("formato"):
            continue
        svc = d.get("servicio")
        if not d.get("var") or svc not in regs or regs[svc]["ct"] != d.get("ct"):
            raise NoRotable(f"destino {d} no es un .env del registro ni tiene formato: usa rotar.py")
        try:
            lineas = parche_env.lineas_para(plantilla_de(svc), nombre, valor)
        except parche_env.NoSePuedeParchear as ex:
            raise NoRotable(f"{svc}: {ex}")
        if d["var"] not in lineas:
            raise NoRotable(f"la plantilla de {svc} no usa ${{SECRET:{nombre}}} en {d['var']}")
        plan.append((d["ct"], svc, regs[svc]["env"], d["var"], lineas[d["var"]]))
    return plan


def _reiniciar(ct, svc) -> bool:
    r = _orden.correr([*_orden.PYTHON, "-m", "boveda.motor.desplegador", str(ct), "--reiniciar",
                       "--servicio", svc, "--aplicar", "--desatendido"], None, tiempo=900)
    for l in r.stdout.splitlines():
        if any(x in l for x in ("HEALTHY", "UNHEALTHY", "Reiniciado", "ERROR", "NO reinici")):
            print(f"      {GRIS}{l.strip()}{FIN}")
    return r.returncode == 0


def tipo_de(nombre: str, mapa: dict = None):
    """0.7.3: el `tipo` del secreto (ssh, wireguard) o None si es una cadena."""
    e = (_mapa(mapa).get("services") or {}).get(nombre)
    return e.get("tipo") if isinstance(e, dict) else None


def generar_como(rot, nombre: str) -> str:
    """Igual que rotar.py: misma longitud (32-64) y mismo prefijo que el valor
    actual. Solo se descifra ESTE secreto, para medirlo; nunca se imprime.
    0.7.3: una clave con `tipo` se genera con su algoritmo (no se descifra la vieja)."""
    tipo = tipo_de(nombre)
    if tipo:
        return claves.generar(tipo)
    viejo, _ = rot.valor_del_vault(nombre)
    viejo = viejo or ""
    return rot.conservar_prefijo(viejo, rot.generar(max(32, min(len(viejo), 64))))


ESPERA_LISTO = (12, 5)      # intentos y segundos entre ellos: un minuto


def funciona_tras_arrancar(rot, ent, valor, espera=ESPERA_LISTO, dormir=time.sleep) -> bool:
    """La prueba funcional, con margen para que el servicio termine de arrancar.

    POR QUE (2026-10-09): tras recrearlo, Qdrant tardó ~20 s en contestar, y el
    healthcheck del deployer ya decía HEALTHY porque el contenedor estaba en
    marcha. Una sola prueba nada más arrancar habría dejado abierta una rotación
    correcta. Sin prueba declarada (None) no hay nada que esperar.
    """
    intentos, pausa = espera
    for i in range(intentos):
        r = rot.prueba_funcional(ent, valor, f"con el valor NUEVO (intento {i + 1})")
        if r is None or r is True:
            return True
        if i + 1 < intentos:
            dormir(pausa)
    return False


def con_rotado(texto: str, nombre: str, fecha: str) -> str:
    """El mapa con `rotado: <fecha>` en el bloque de `nombre`. Edita el TEXTO
    (no vuelca el YAML) para conservar los comentarios, que son media
    documentación. Si el bloque no aparece exactamente una vez, no adivina."""
    return con_campo(texto, nombre, "rotado", fecha)


def con_campo(texto: str, nombre: str, campo: str, valor: str) -> str:
    """`campo: valor` en el bloque de `nombre` (lo cambia si está, lo añade si no). Lo usan `rotado` y, desde la
    0.7.3, `publica` (la parte pública de una clave, que cambia al rotarla)."""
    lineas = texto.split("\n")
    cab = [i for i, l in enumerate(lineas) if l == f"  {nombre}:"]
    if len(cab) != 1:
        raise NoRotable(f"{nombre}: {len(cab)} bloques en el mapa, se esperaba 1")
    i = cab[0] + 1
    fin = i
    while fin < len(lineas) and (lineas[fin].startswith("    ") or not lineas[fin].strip()):
        fin += 1
    for j in range(i, fin):
        if lineas[j].startswith(f"    {campo}:"):
            lineas[j] = f"    {campo}: {valor}"
            return "\n".join(lineas)
    lineas.insert(i, f"    {campo}: {valor}")
    return "\n".join(lineas)


PUBLICA_OK = re.compile(r"[A-Za-z0-9+/= -]{16,8192}")


def con_publica(texto: str, nombre: str, publica: str) -> str:
    """El mapa con la `publica` nueva de una clave. Entre comillas dobles: el base64 no lleva ni comillas ni
    barras invertidas, y así ningún carácter (`:` o `#`) cambia el sentido de la línea."""
    if not PUBLICA_OK.fullmatch(publica):
        raise NoRotable("la parte pública de la clave no tiene la forma esperada")
    return con_campo(texto, nombre, "publica", f'"{publica}"')


def apuntar_publica(nombre: str, publica: str, mapa: pathlib.Path = None) -> None:
    mapa = mapa or _datos.datos().mapa
    leida = cerrojo.huella(mapa)
    cerrojo.escribir_si_no_cambio(mapa, leida, con_publica(mapa.read_text(), nombre, publica))


def marcar_rotado(nombre: str, fecha: str, mapa: pathlib.Path = None) -> None:
    mapa = mapa or _datos.datos().mapa
    leida = cerrojo.huella(mapa)
    cerrojo.escribir_si_no_cambio(mapa, leida, con_rotado(mapa.read_text(), nombre, fecha))


def _reinicios_formato(formatos: list) -> set:
    """Un destino de formato reinicia su servicio solo si el registro lo declara en ese CT. authorized_keys no reinicia
    nada (sshd lo lee en cada conexión)."""
    regs = registro.despliegues()
    return {(d["ct"], d["servicio"]) for d in formatos
            if d.get("servicio") in regs and regs[d["servicio"]]["ct"] == d.get("ct")
            and d.get("formato") != "authorized_keys"}


def _cerrar_si_listo(op: str, nombre: str) -> int:
    """Cierra la operación si la rotación está verificada y todas las copias en bases
    de datos están marcadas. Si faltan copias, 3; si la rotación no está verificada, 1
    (marcar una copia no basta para cerrar algo que no se ha aplicado)."""
    if diario.abiertas().get(op, {}).get("hechos", {}).get("verificado") not in ("ok", SIN_VERIFICAR):
        print(f"  {AMAR}La rotación de {op} no está verificada: `reanudar` la completa.{FIN}")
        return 1
    pendientes = [k for k, v in diario.abiertas().get(op, {}).get("hechos", {}).items()
                  if k.startswith("bd:") and v == "pendiente"]
    if pendientes:
        print(f"  {AMAR}Rotado, pero faltan {len(pendientes)} copia(s) en bases de datos:{FIN}")
        for k in pendientes:
            print(f"    · {k[3:]}  →  python3 ops/boveda.py marcar-bd {op} {k[3:]} --huella <huella>")
        print(f"  {GRIS}La operación sigue abierta hasta que se marquen (`estado`).{FIN}")
        return 3
    diario.cerrar(op, "completada")
    try:
        marcar_rotado(nombre, time.strftime("%Y-%m-%d"))
    except (NoRotable, cerrojo.CambiadoPorOtro) as ex:
        print(f"  {AMAR}Rotado, pero no se anotó `rotado:` en el mapa ({ex}): ponlo a mano.{FIN}")
    return 0


# Lo que da quien marca una copia sin huella: una frase de 8 a 200 caracteres, sin saltos de línea.
MOTIVO_SIN_HUELLA = re.compile(r"[^\x00-\x1f\x7f]{8,200}")


def _auditar_sin_huella(op: str, bd: str, motivo: str, por: str) -> None:
    """La auditoría de la web (`auditoria.jsonl`), junto al diario, con el motivo. Sin BOVEDA_AUDITORIA
    (la web la pasa al motor), va al lado del diario, que es el mismo directorio de estado por defecto."""
    ruta = os.environ.get("BOVEDA_AUDITORIA") or str(diario.ruta_diario().parent / "auditoria.jsonl")
    _registros.Auditoria(pathlib.Path(ruta)).anotar("marcar-bd-sin-huella", por, operacion=op, copia=bd,
                                                    motivo=motivo)


def marcar_bd(op: str, bd: str, huella: str = None, sin_huella: str = None, por: str = "cli") -> int:
    """Una persona confirma que la copia en la base de datos ya tiene el valor nuevo.

    Exige UNA de dos cosas: `huella`, la del valor nuevo que quedó en el diario (así no se marca como hecha
    una copia con un valor que no es el de la rotación), o `sin_huella`, un motivo escrito que queda en el
    diario y en la auditoría. Las dos a la vez, o ninguna, es un error de uso (2)."""
    if bool(huella) == (sin_huella is not None):
        print(f"  {ROJO}Hace falta una de las dos: --huella <la del valor nuevo> o --sin-huella \"<motivo>\".{FIN}")
        return 2
    motivo = (sin_huella or "").strip()
    if sin_huella is not None and not MOTIVO_SIN_HUELLA.fullmatch(motivo):
        print(f"  {ROJO}El motivo de --sin-huella tiene que tener de 8 a 200 caracteres, en una sola línea.{FIN}")
        return 2
    o = diario.abiertas().get(op)
    if not o:
        print(f"  {ROJO}No hay ninguna operación abierta con el id {op}.{FIN}")
        return 1
    if o["hechos"].get(f"bd:{bd}") != "pendiente":
        print(f"  {ROJO}`{bd}` no es un paso pendiente de {op}.{FIN}")
        return 1
    esperada = next((e.get("huella") for e in diario.leer()
                     if e.get("op") == op and e.get("destino") == "vault"), None)
    if huella and huella != esperada:
        print(f"  {ROJO}La huella no es la del valor nuevo de {op}: no se marca.{FIN}")
        return 1
    with cerrojo.escritor(f"boveda marcar-bd {op} {bd}"):
        diario.paso(op, f"bd:{bd}", "hecho", huella, motivo=None if huella else motivo)
        if not huella:
            print(f"  {AMAR}Sin huella: nadie puede comprobar que la copia tiene el valor nuevo. "
                  f"Motivo: {motivo}{FIN}")
            _auditar_sin_huella(op, bd, motivo, por)
    print(f"  {VERDE}Marcado{FIN} {bd} en {op}.")
    return _cerrar_si_listo(op, o["secreto"])


def rotar(nombre: str, aplicar: bool, por: str, sustituye: str = None) -> int:
    """`sustituye`: la operación cortada que esta completa (la cierra al abrir la
    suya, nunca antes, para no perder el rastro si esta falla al empezar)."""
    try:
        plan = planificar(nombre, "x")      # primero, ¿se puede? sin descifrar nada
        pf = (rot.entrada(nombre)[1] or {}).get("prueba_funcional")
        if isinstance(pf, dict) and pf.get("tipo") == "http":
            try:
                rot.orden_curl(pf, "x")
            except ValueError as ex:
                raise NoRotable(f"{nombre}: {ex}") from None
        nuevo = generar_como(rot, nombre)
        plan = planificar(nombre, nuevo)
    except NoRotable as ex:
        print(f"  {ROJO}{ex}{FIN}")
        return 1
    formatos = planificar_formatos(nombre)
    bd = pasos_bd(nombre)
    cuenta = f"{len(plan)} línea(s)" + (f" y {len(formatos)} destino(s) de formato" if formatos else "")
    print(f"\n{'═'*72}\n  Rotar {nombre} (interna) · {cuenta}\n{'═'*72}")
    for ct, svc, ruta, var, linea in plan:
        print(f"  CT{ct} {svc:<18} {ruta}  {var}  → huella de la línea {huellas.h(linea)}")
    for d in formatos:
        if d.get("formato") == "authorized_keys":
            print(f"  CT{d['ct']} authorized_keys    de {d.get('fichero', '')}  → se añade la nueva y, al final, "
                  "se quita la vieja")
            continue
        print(f"  CT{d['ct']} {d['formato']:<18} {d.get('fichero', '')}  {d.get('var') or ''}  → escritor de formato")
    reinicios = sorted({(ct, svc) for ct, svc, *_ in plan} | _reinicios_formato(formatos))
    # 0.16.1: con `reinicio: ninguno` se pedía el reinicio igual; el desplegador se negaba y la rotación acababa en «no arrancó
    # bien», abierta y con el valor ya escrito.
    suyos = rot.los_reinicia_su_dueno(rot.entrada(nombre)[1] or {})
    reinicios = [(c, s) for c, s in reinicios if f"{s}@CT{c}" not in suyos]
    print(f"  Reinicios: {', '.join(f'{s}@CT{c}' for c, s in reinicios) or 'ninguno'}"
          + (f" · lo reinicias tú: {', '.join(suyos)}" if suyos else ""))
    for k in bd:
        print(f"  {AMAR}Copia en base de datos: {k} → paso manual (bloquea el cierre hasta marcarlo){FIN}")
    if isinstance(pf, dict) and pf.get("tipo") == "http":
        print(f"  Prueba funcional: se manda el valor de ahora y el nuevo a {pf['url']}")
    if not aplicar:
        print(f"\n  {GRIS}Ensayo. Añade --aplicar para rotar de verdad.{FIN}\n")
        return 0

    with cerrojo.escritor(f"boveda rotar {nombre} ({por})"):
        ent = rot.entrada(nombre)[1]
        if sustituye:
            # Tras un corte, la deriva entre vault y proceso es justo lo que se
            # viene a arreglar: no se exige que no la haya.
            print(f"\n  0/5 completando {sustituye}: sin comprobación previa de deriva")
        else:
            print(f"\n  0/5 el proceso vivo usa hoy lo del vault, y el valor de hoy sirve...")
            vivo = rot.verificar_vivo(secreto=nombre)
            if vivo is None:
                print(f"      {AMAR}SIN VERIFICAR: ningún lector sabe mirar sus destinos.{FIN}")
            elif not vivo:
                print(f"  {ROJO}Deriva previa: no se rota encima de ella (arréglala primero).{FIN}")
                if suyos:
                    print(f"  {AMAR}Reinicia antes: {', '.join(suyos)}. Puede que siga con el valor de antes.{FIN}")
                return 1
            # Si la prueba no pasa con el valor de hoy, la prueba está mal, no el
            # secreto: sin esta pasada, una prueba rota parece una rotación rota.
            if rot.prueba_funcional(ent, rot.valor_del_vault(nombre)[0] or "", "con el valor ACTUAL") is False:
                print(f"  {ROJO}La prueba funcional no pasa ni con el valor actual: arréglala antes.{FIN}")
                return 1
        op = diario.abrir("rotar", nombre, [f"{c}:{r}" for c, _, r, _, _ in plan]
                          + [f"{d['ct']}:{d.get('fichero', '')}" for d in formatos]
                          + [f"bd:{k}" for k in bd], por)
        for k in bd:
            diario.paso(op, f"bd:{k}", "pendiente")
        if sustituye:
            diario.cerrar(sustituye, f"sustituida-por-{op}")
        print(f"  1/5 escribiendo en el vault (una clave, por stdin)...")
        clave = nombre.upper()
        r = _orden.correr([*_orden.PYTHON, "-m", "boveda.motor.vault.poner", clave], None, nuevo, tiempo=120)
        if r.returncode == _orden.AGOTADO:
            print(f"  {ROJO}Guardar en el vault no acabó a tiempo: puede tener ya el valor nuevo. "
                  f"Operación ABIERTA (reanudar).{FIN}")
            return 1
        if r.returncode != 0:
            print(f"  {ROJO}No se pudo escribir en el vault: {(r.stdout + r.stderr).strip()[:200]}{FIN}")
            diario.cerrar(op, "fallo-vault")
            return 1
        diario.paso(op, "vault", "escrito", huellas.h(nuevo))
        # 0.7.3: una clave SSH se rota sin dejar a nadie fuera. Primero se AÑADE la pública nueva a cada
        # authorized_keys (la vieja sigue valiendo), luego van las privadas nuevas, y solo al final se quita la vieja.
        autorizadas = [d for d in formatos if d.get("formato") == "authorized_keys"]
        formatos = [d for d in formatos if d.get("formato") != "authorized_keys"]
        tipo = tipo_de(nombre)
        if tipo:
            try:
                publica = claves.publica(tipo, nuevo)
                apuntar_publica(nombre, publica)
            except (claves.ClaveNoValida, NoRotable, cerrojo.CambiadoPorOtro) as ex:
                print(f"  {ROJO}No se pudo apuntar la parte pública nueva en el mapa ({ex}). "
                      f"Operación ABIERTA (reanudar).{FIN}")
                return 1
            diario.paso(op, "publica", "apuntada", huellas.h(publica))
        for d in autorizadas:
            if not escritores.escribir(str(d["ct"]), "authorized_keys_anadir", d.get("fichero", ""), nuevo,
                                       secreto=nombre):
                print(f"  {ROJO}No se pudo añadir la clave nueva a authorized_keys de {d.get('fichero')} "
                      f"(CT {d['ct']}). La vieja sigue puesta. Operación ABIERTA (reanudar).{FIN}")
                return 1
            diario.paso(op, f"{d['ct']}:{d.get('fichero', '')}", "anadida", huellas.h(nuevo))
        print(f"  2/5 reescribiendo {len(plan)} línea(s)" + (f" y {len(formatos)} destino(s) de formato" if formatos else "")
              + ", sin descifrar las demás...")
        for ct, svc, ruta, var, linea in plan:
            if not escritores.escribir(str(ct), "env_linea", ruta, linea, clave=var):
                print(f"  {ROJO}Falló CT{ct} {ruta}. La operación queda ABIERTA: "
                      f"`python3 ops/boveda.py reanudar` la completa con otro valor.{FIN}")
                return 1
            diario.paso(op, f"{ct}:{ruta}", "aplicado", huellas.h(linea))
        for d in formatos:
            ok = escritores.escribir(str(d["ct"]), d["formato"], d.get("fichero", ""), nuevo,
                                     clave=d.get("clave") or d.get("var"), dentro=d.get("dentro"),
                                     seccion=d.get("seccion"), **escritores.permisos(d))
            if not ok:
                print(f"  {ROJO}Falló CT{d['ct']} {d.get('fichero', '')}. La operación queda ABIERTA: "
                      f"`python3 ops/boveda.py reanudar` la completa con otro valor.{FIN}")
                return 1
            diario.paso(op, f"{d['ct']}:{d.get('fichero', '')}", "aplicado", huellas.h(nuevo))
        print(f"  3/5 recreando los servicios...")
        for ct, svc in reinicios:
            if not _reiniciar(ct, svc):
                print(f"  {ROJO}{svc}@CT{ct} no arrancó bien. Operación ABIERTA (reanudar).{FIN}")
                return 1
            diario.paso(op, f"{ct}:{svc}", "reiniciado")
        for d in autorizadas:
            # Las privadas ya son las nuevas: ahora sí se quita la pública vieja.
            if not escritores.escribir(str(d["ct"]), "authorized_keys", d.get("fichero", ""), nuevo, secreto=nombre):
                print(f"  {ROJO}No se pudo quitar la clave vieja de authorized_keys de {d.get('fichero')} "
                      f"(CT {d['ct']}). Operación ABIERTA (reanudar).{FIN}")
                return 1
            diario.paso(op, f"{d['ct']}:{d.get('fichero', '')}", "aplicado", huellas.h(nuevo))
        print(f"  4/5 comprobando contra el proceso vivo...")
        vivo = rot.verificar_vivo(secreto=nombre, recien=True)
        if vivo is False:
            print(f"  {ROJO}El proceso no usa el valor nuevo. Operación ABIERTA (reanudar).{FIN}")
            return 1
        sirve = rot.esperan_todos(ent, suyos) or funciona_tras_arrancar(rot, ent, nuevo)
        if not sirve and not suyos:       # con `suyos` no queda abierta: puede que la prueba conteste por uno sin reiniciar
            print(f"  {ROJO}El proceso cogió el valor, pero NO SIRVE. Operación ABIERTA.{FIN}")
            return 1
        diario.paso(op, "verificado", "ok" if vivo and not suyos else SIN_VERIFICAR)
        print(f"  5/5 {VERDE}Rotado{FIN} {nombre}: huella nueva {huellas.h(nuevo)}")
        rot.decir_reinicios(ent, suyos, sirve)
        if not vivo and not suyos:
            print(f"  {AMAR}SIN VERIFICAR: ningún lector sabe mirar sus destinos. Comprueba a mano que el servicio "
                  f"funciona.{FIN}")
        print(f"  {GRIS}Commitea: git add vault/sops/services.sops.env ops/vault-mapa.yaml && git commit{FIN}\n")
        return _cerrar_si_listo(op, nombre)


def estado() -> int:
    abiertas = diario.abiertas()
    print(f"\n  Registro: {len(registro.despliegues())} despliegues")
    if not abiertas:
        print(f"  {VERDE}Ninguna operación abierta.{FIN}\n")
        return 0
    print(f"  {AMAR}{len(abiertas)} operación(es) abierta(s):{FIN}")
    for op, o in abiertas.items():
        hechos = ", ".join(f"{k}={v}" for k, v in o["hechos"].items()) or "ningún paso"
        print(f"    {op}  {o['tipo']} {o['secreto']}  desde {o['abierta']}  ({hechos})")
        for k, v in o["hechos"].items():
            if k.startswith("bd:") and v == "pendiente":
                print(f"      copia en base pendiente: {k[3:]}  →  marcar-bd {op} {k[3:]} --huella <huella>"
                      f" (o --sin-huella \"<motivo>\")")
    print(f"  {GRIS}`python3 ops/boveda.py reanudar` las completa hacia delante.{FIN}\n")
    return 1


def reanudar(por: str) -> int:
    abiertas = diario.abiertas()
    if not abiertas:
        print(f"  {VERDE}Nada que reanudar.{FIN}")
        return 0
    rc = 0
    for op, o in abiertas.items():
        if o["tipo"] == "rotar-bd":
            print(f"  {AMAR}{op} ({o['secreto']}): una contraseña de base de datos no se reanuda sola. Comprueba cuál "
                  f"de las dos entra en la base, deja esa en el vault y en los destinos, y márcala como resuelta.{FIN}")
            rc = 1
            continue
        if o["tipo"] != "rotar":
            print(f"  {AMAR}{op}: tipo «{o['tipo']}» sin reanudación automática{FIN}")
            rc = 1
            continue
        if o["hechos"].get("verificado") in ("ok", SIN_VERIFICAR):
            print(f"  {op} ({o['secreto']}) ya está aplicada: solo faltan sus pasos en bases de datos.")
            rc |= _cerrar_si_listo(op, o["secreto"])
            continue
        print(f"  Reanudando {op} ({o['secreto']}) con un valor nuevo para TODOS sus destinos...")
        rc |= rotar(o["secreto"], True, por, sustituye=op)
    return rc


def _valor_de(args: list, nombre: str):
    """El valor de una opción (después de OP y BD), o None si no está. Sin valor, error de uso."""
    if nombre not in args[3:]:
        return None
    i = args.index(nombre, 3)
    if i + 1 >= len(args) or args[i + 1].startswith("--"):
        raise ValueError(f"{nombre} necesita un valor")
    return args[i + 1]


def main() -> int:
    args = sys.argv[1:]
    por = f"{getpass.getuser()}@cli"
    # --por QUIEN: quien lanza la orden, para el diario (la web pasa «login@web»).
    if "--por" in args:
        i = args.index("--por")
        if i + 1 >= len(args) or not re.fullmatch(r"[A-Za-z0-9._@+-]{1,80}", args[i + 1]):
            print("--por necesita un nombre (letras, cifras y ._@+-)")
            return 2
        por = args[i + 1]
        del args[i:i + 2]
    if not args or args[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    if args[0] == "estado":
        return estado()
    if args[0] == "rotar" and len(args) >= 2:
        return rotar(args[1], "--aplicar" in args, por)
    if args[0] == "reanudar":
        return reanudar(por)
    if args[0] == "marcar-bd" and len(args) >= 3:
        try:
            huella, sin = _valor_de(args, "--huella"), _valor_de(args, "--sin-huella")
        except ValueError as ex:
            print(f"  {ROJO}{ex}{FIN}")
            return 2
        return marcar_bd(args[1], args[2], huella, sin, por)
    print(__doc__)
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except cerrojo.Ocupado as e:
        sys.exit(f"{ROJO}{e}{FIN}")
