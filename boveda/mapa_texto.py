"""Editar ops/vault-mapa.yaml y las plantillas como TEXTO, sin perder comentarios.

Por qué así (igual que `con_rotado` de ops/boveda.py): los comentarios del mapa
son media documentación, y volcar el YAML con pyyaml los borraría todos. Cada
edición se comprueba volviendo a leer el resultado: tiene que ser exactamente el
mapa anterior más (o menos) lo tocado. Si no, no se escribe.

Estas funciones son puras (texto -> texto). La escritura, bajo el cerrojo y con
comparar-e-intercambiar, la hace el driver del motor.
"""
import copy
import json
import re
import textwrap

import yaml


class EdicionImposible(Exception):
    pass


_PLANO = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./@-]*$")
_AMBIGUOS = {"true", "false", "yes", "no", "on", "off", "null", "none", "~", "y", "n"}


def _escalar(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, str):
        if _PLANO.match(v) and v.lower() not in _AMBIGUOS and not re.match(r"^[0-9.+-]", v):
            return v
        return json.dumps(v, ensure_ascii=False)     # una cadena JSON es YAML válido
    if isinstance(v, list) and all(isinstance(x, (str, int)) for x in v):
        return "[" + ", ".join(json.dumps(x, ensure_ascii=False) for x in v) + "]"
    return yaml.safe_dump(v, default_flow_style=True, allow_unicode=True, width=10**9).strip()


def _item_lista(d: dict, sangria: int) -> list:
    pre = " " * sangria
    lineas = []
    for i, (k, v) in enumerate(d.items()):
        lineas.append(f"{pre}{'- ' if i == 0 else '  '}{k}: {_escalar(v)}")
    return lineas


def bloque_entrada(nombre: str, entrada: dict) -> list:
    lineas = [f"  {nombre}:"]
    for k, v in entrada.items():
        if k == "destinos" and isinstance(v, list):
            if not v:
                lineas.append("    destinos: []")
                continue
            lineas.append("    destinos:")
            for d in v:
                lineas += _item_lista(d, 4)
        elif isinstance(v, dict):
            lineas.append(f"    {k}:")
            for k2, v2 in v.items():
                lineas.append(f"      {k2}: {_escalar(v2)}")
        else:
            lineas.append(f"    {k}: {_escalar(v)}")
    return lineas


def _cargar(texto: str) -> dict:
    try:
        return yaml.safe_load(texto) or {}
    except yaml.YAMLError:
        raise EdicionImposible("el mapa no es YAML válido") from None


def _limites_seccion(lineas: list, seccion: str) -> tuple:
    """Cabecera y fin de una sección de primer nivel. Una sección vacía en forma `seccion: {}` (la del mapa de un repo
    nuevo, `nuevo.MAPA_VACIO`) se abre aquí mismo como `seccion:` para poder meterle entradas (0.4, ensayo del 24-11:
    el primer alta de una bóveda nueva fallaba)."""
    cab = [i for i, l in enumerate(lineas) if re.match(rf"^{re.escape(seccion)}:\s*(#.*)?$", l)]
    vacias = [i for i, l in enumerate(lineas) if re.match(rf"^{re.escape(seccion)}:\s*\{{\s*\}}\s*(#.*)?$", l)]
    if not cab and len(vacias) == 1:
        lineas[vacias[0]] = re.sub(r"\{\s*\}\s*", "", lineas[vacias[0]], count=1).rstrip()
        cab = vacias
    if len(cab) != 1:
        raise EdicionImposible(f"la sección «{seccion}» aparece {len(cab)} veces en el mapa")
    fin = cab[0] + 1
    while fin < len(lineas) and not re.match(r"^[A-Za-z_]", lineas[fin]):
        fin += 1
    return cab[0], fin


def _flujo(d) -> str:
    """Un valor en estilo flujo de YAML, en una línea y en el orden de sus claves: `{ct: 121, var: X}`."""
    return yaml.safe_dump(d, default_flow_style=True, allow_unicode=True, width=10**9, sort_keys=False).strip()


def _destinos_en_bloque(lineas: list, j: int, nombre: str) -> int:
    """0.8.13: `    destinos: [{ct: 121, …}, …]` (en una línea) pasa a una lista de bloque, un `- {…}` por línea, para poder
    editarla. Devuelve cuántas líneas se añadieron. Con un comentario en la línea se niega: se perdería."""
    resto = lineas[j][len("    destinos:"):].strip()
    lista = None
    if resto.startswith("[") and "#" not in resto:
        try:
            lista = yaml.safe_load(resto)
        except yaml.YAMLError:
            lista = None
    if not (isinstance(lista, list) and all(isinstance(d, dict) for d in lista)):
        raise EdicionImposible(f"«{nombre}»: `destinos` está escrito en una sola línea; edítalo a mano")
    lineas[j:j + 1] = ["    destinos:"] + [f"    - {_flujo(d)}" for d in lista]
    return len(lista)


def _limites_entrada(lineas: list, seccion: str, nombre: str) -> tuple:
    cab, fin_sec = _limites_seccion(lineas, seccion)
    cabs = [i for i in range(cab + 1, fin_sec) if re.match(rf"^  {re.escape(nombre)}:\s*(#.*)?$", lineas[i])]
    if not cabs:
        # 0.8.13: una entrada en una línea (`  dashboard-v2:       {ct: 121, env: /opt/x/.env}`, como están los
        # despliegues del mapa de verdad) se pasa a bloque para editarla. Con un comentario al final no: se perdería.
        # `lineas` se cambia aquí mismo; quien llama compara el resultado con lo esperado (_verificar).
        flujo = [i for i in range(cab + 1, fin_sec)
                 if re.match(rf"^  {re.escape(nombre)}:[ \t]*\{{.*\}}[ \t]*$", lineas[i])]
        if len(flujo) == 1:
            d = yaml.safe_load(lineas[flujo[0]].split(":", 1)[1])
            if isinstance(d, dict):
                lineas[flujo[0]:flujo[0] + 1] = [f"  {nombre}:"] + [f"    {k}: {_escalar(v)}" for k, v in d.items()]
                cab, fin_sec = _limites_seccion(lineas, seccion)
                cabs = [flujo[0]]
    if len(cabs) != 1:
        raise EdicionImposible(f"«{nombre}»: {len(cabs)} bloques en el mapa, se esperaba 1")
    i = cabs[0]
    fin = i + 1
    while fin < fin_sec and (not lineas[fin].strip() or re.match(r"^ {3,}", lineas[fin])):
        fin += 1
    while fin - 1 > i and not lineas[fin - 1].strip():
        fin -= 1
    return i, fin


def _verificar(resultado: str, esperado: dict, que: str) -> str:
    try:
        nuevo = yaml.safe_load(resultado) or {}
    except yaml.YAMLError:
        raise EdicionImposible(f"{que}: el mapa no quedaba como YAML válido; no se escribe") from None
    if nuevo != esperado:
        raise EdicionImposible(f"{que}: el resultado cambiaba algo más del mapa; no se escribe")
    return resultado


def seccion_de(mapa: dict, nombre: str) -> str | None:
    for s in ("services", "infrastructure"):
        if nombre in (mapa.get(s) or {}):
            return s
    return None


def anadir_entrada(texto: str, seccion: str, nombre: str, entrada: dict) -> str:
    previo = _cargar(texto)
    if seccion_de(previo, nombre):
        raise EdicionImposible(f"«{nombre}» ya existe en el mapa")
    lineas = texto.split("\n")
    cab, _ = _limites_seccion(lineas, seccion)
    lineas[cab + 1:cab + 1] = bloque_entrada(nombre, entrada)
    esperado = dict(previo)
    esperado[seccion] = {nombre: entrada, **(previo.get(seccion) or {})}
    return _verificar("\n".join(lineas), esperado, "añadir")


def quitar_entrada(texto: str, seccion: str, nombre: str) -> str:
    previo = _cargar(texto)
    if nombre not in (previo.get(seccion) or {}):
        raise EdicionImposible(f"«{nombre}» no está en {seccion}")
    lineas = texto.split("\n")
    i, fin = _limites_entrada(lineas, seccion, nombre)
    del lineas[i:fin]
    esperado = dict(previo)
    esperado[seccion] = {k: v for k, v in (previo.get(seccion) or {}).items() if k != nombre}
    if not esperado[seccion]:
        # La última entrada: la sección vuelve a `seccion: {}`, no a un `seccion:` que YAML lee como null.
        cab, fin_sec = _limites_seccion(lineas, seccion)
        if not any(l.strip() and not l.lstrip().startswith("#") for l in lineas[cab + 1:fin_sec]):
            lineas[cab] = f"{seccion}: {{}}"
    return _verificar("\n".join(lineas), esperado, "quitar")


def anadir_destino(texto: str, nombre: str, destino: dict) -> str:
    """Añade `destino` a la lista `destinos` de un secreto, conservando todo lo demás."""
    previo = _cargar(texto)
    seccion = seccion_de(previo, nombre)
    if not seccion:
        raise EdicionImposible(f"«{nombre}» no está en el mapa")
    entrada = previo[seccion][nombre] or {}
    actuales = entrada.get("destinos") or []
    if destino in actuales:
        return texto                     # ya estaba: nada que hacer
    lineas = texto.split("\n")
    i, fin = _limites_entrada(lineas, seccion, nombre)
    pos = [j for j in range(i + 1, fin) if re.match(r"^    destinos:", lineas[j])]
    if not pos:
        lineas[fin:fin] = ["    destinos:"] + _item_lista(destino, 4)
    else:
        j = pos[0]
        resto = lineas[j][len("    destinos:"):].strip()
        if resto.startswith("[]"):
            lineas[j:j + 1] = ["    destinos:"] + _item_lista(destino, 4)
        else:
            if resto and not resto.startswith("#"):
                fin += _destinos_en_bloque(lineas, j, nombre)       # 0.8.13
            k = j + 1
            sangria = None
            while k < fin and (re.match(r"^ {4,}", lineas[k]) or not lineas[k].strip()):
                if sangria is None and re.match(r"^ *- ", lineas[k]):
                    sangria = len(lineas[k]) - len(lineas[k].lstrip())
                if lineas[k].strip() and sangria is not None and \
                        len(lineas[k]) - len(lineas[k].lstrip()) < sangria:
                    break
                k += 1
            while k - 1 > j and not lineas[k - 1].strip():
                k -= 1
            lineas[k:k] = _item_lista(destino, sangria if sangria is not None else 4)
    esperado = dict(previo)
    nueva = dict(entrada)
    nueva["destinos"] = list(actuales) + [destino]
    esperado[seccion] = {**previo[seccion], nombre: nueva}
    return _verificar("\n".join(lineas), esperado, "añadir destino")


def _items_destinos(lineas: list, j: int, fin: int) -> list:
    """(a, b, sangría) de cada elemento «- » de la lista `destinos` que empieza en la línea j."""
    items, k = [], j + 1
    while k < fin:
        m = re.match(r"^( *)- ", lineas[k])
        if not m:
            if lineas[k].strip() and len(lineas[k]) - len(lineas[k].lstrip()) <= 4:
                break
            k += 1
            continue
        ind = len(m.group(1))
        a, b = k, k + 1
        while b < fin and (not lineas[b].strip() or len(lineas[b]) - len(lineas[b].lstrip()) > ind):
            b += 1
        while b - 1 > a and not lineas[b - 1].strip():
            b -= 1
        items.append((a, b, ind))
        k = b
    return items


def cambiar_destino(texto: str, nombre: str, indice: int, nuevo: dict | None) -> str:
    """Sustituye el destino número `indice` de `nombre` por `nuevo`, o lo quita si `nuevo` es None.
    El resto del mapa y sus comentarios quedan como estaban; el resultado se comprueba."""
    previo = _cargar(texto)
    seccion = seccion_de(previo, nombre)
    if not seccion:
        raise EdicionImposible(f"«{nombre}» no está en el mapa")
    entrada = previo[seccion][nombre] or {}
    actuales = list(entrada.get("destinos") or [])
    if not 0 <= indice < len(actuales):
        raise EdicionImposible(f"«{nombre}» no tiene el destino {indice}")
    lineas = texto.split("\n")
    i, fin = _limites_entrada(lineas, seccion, nombre)
    cab = [x for x in range(i + 1, fin) if re.match(r"^    destinos:", lineas[x])]
    if not cab:
        raise EdicionImposible(f"«{nombre}»: no encuentro `destinos`")
    j = cab[0]
    resto = lineas[j][len("    destinos:"):].strip()
    if resto and not resto.startswith("#") and not resto.startswith("[]"):
        fin += _destinos_en_bloque(lineas, j, nombre)               # 0.8.13
    items = _items_destinos(lineas, j, fin)
    if len(items) != len(actuales):
        raise EdicionImposible(f"«{nombre}»: no encuentro cada destino en el texto; edítalo a mano")
    a, b, ind = items[indice]
    if nuevo is None:
        del lineas[a:b]
        restantes = len(actuales) - 1
        if restantes == 0:
            lineas[j] = "    destinos: []"
    else:
        lineas[a:b] = _item_lista(nuevo, ind)
    lista = list(actuales)
    if nuevo is None:
        del lista[indice]
    else:
        lista[indice] = nuevo
    esperado = dict(previo)
    esperado[seccion] = {**previo[seccion], nombre: {**entrada, "destinos": lista}}
    return _verificar("\n".join(lineas), esperado, "cambiar destino")


def anadir_despliegue(texto: str, nombre: str, entrada: dict) -> str:
    previo = _cargar(texto)
    if nombre in (previo.get("despliegues") or {}):
        raise EdicionImposible(f"el programa «{nombre}» ya existe en `despliegues`")
    lineas = texto.split("\n")
    if "despliegues" not in previo:
        base = texto if texto.endswith("\n") else texto + "\n"
        lineas = (base + "despliegues:\n").split("\n")
    _, fin = _limites_seccion(lineas, "despliegues")
    while fin - 1 > 0 and not lineas[fin - 1].strip():
        fin -= 1
    nuevo = [f"  {nombre}:"] + [f"    {k}: {_escalar(v)}" for k, v in entrada.items()]
    lineas[fin:fin] = nuevo
    esperado = dict(previo)
    esperado["despliegues"] = {**(previo.get("despliegues") or {}), nombre: entrada}
    return _verificar("\n".join(lineas), esperado, "añadir programa")


def marcar_campo(texto: str, nombre: str, campo: str, valor) -> str:
    """Pone `campo: valor` (escalar) en la entrada de un secreto."""
    previo = _cargar(texto)
    seccion = seccion_de(previo, nombre)
    if not seccion:
        raise EdicionImposible(f"«{nombre}» no está en el mapa")
    lineas = texto.split("\n")
    i, fin = _limites_entrada(lineas, seccion, nombre)
    linea = f"    {campo}: {_escalar(valor)}"
    hechas = [j for j in range(i + 1, fin) if re.match(rf"^    {re.escape(campo)}:", lineas[j])]
    if hechas:
        lineas[hechas[0]] = linea
    else:
        lineas.insert(i + 1, linea)
    esperado = dict(previo)
    esperado[seccion] = {**previo[seccion], nombre: {**(previo[seccion][nombre] or {}), campo: valor}}
    return _verificar("\n".join(lineas), esperado, f"marcar {campo}")


def quitar_campo(texto: str, nombre: str, campo: str) -> str:
    """Quita `campo: valor` (escalar, en su línea) de la entrada de un secreto. Si no está, el texto sale igual."""
    previo = _cargar(texto)
    seccion = seccion_de(previo, nombre)
    if not seccion:
        raise EdicionImposible(f"«{nombre}» no está en el mapa")
    lineas = texto.split("\n")
    i, fin = _limites_entrada(lineas, seccion, nombre)
    lineas[i + 1:fin] = [x for x in lineas[i + 1:fin] if not re.match(rf"^    {re.escape(campo)}:", x)]
    esperado = dict(previo)
    esperado[seccion] = {**previo[seccion], nombre: {k: v for k, v in (previo[seccion][nombre] or {}).items() if k != campo}}
    return _verificar("\n".join(lineas), esperado, f"quitar {campo}")


# ── Programas (ficha) ─────────────────────────────────────────────────────────

def _lineas_clave(clave: str, valor) -> list:
    """`    clave: valor` (escalar) o `    clave:` con los hijos de un dict de un nivel."""
    if isinstance(valor, dict):
        return [f"    {clave}:"] + [f"      {k}: {_escalar(v)}" for k, v in valor.items()]
    return [f"    {clave}: {_escalar(valor)}"]


def fijar_clave_despliegue(texto: str, nombre: str, clave: str, valor) -> str:
    """Pone `clave: valor` en el despliegue `nombre` conservando comentarios y el resto.
    `valor` None la quita (vuelve el valor por defecto del registro). El resultado
    se comprueba: tiene que ser exactamente el mapa anterior con esa clave cambiada."""
    previo = _cargar(texto)
    entradas = previo.get("despliegues") or {}
    if nombre not in entradas:
        raise EdicionImposible(f"el programa «{nombre}» no está en `despliegues`")
    actual = entradas[nombre] or {}
    ya_esta = (clave not in actual) if valor is None else (actual.get(clave) == valor)
    if ya_esta:
        return texto                                  # ya está así: no se reescribe ni una comilla
    lineas = texto.split("\n")
    i, fin = _limites_entrada(lineas, "despliegues", nombre)
    hechas = [j for j in range(i + 1, fin) if re.match(rf"^    {re.escape(clave)}:", lineas[j])]
    if hechas:
        j = hechas[0]
        k = j + 1
        while k < fin and re.match(r"^ {5,}\S", lineas[k]):      # hijos de un dict
            k += 1
        lineas[j:k] = [] if valor is None else _lineas_clave(clave, valor)
    elif valor is not None:
        k = fin
        while k - 1 > i and not lineas[k - 1].strip():
            k -= 1
        lineas[k:k] = _lineas_clave(clave, valor)
    esperado = copy.deepcopy(previo)
    entrada = dict(entradas[nombre] or {})
    if valor is None:
        entrada.pop(clave, None)
    else:
        entrada[clave] = valor
    esperado["despliegues"] = {**entradas, nombre: entrada}
    return _verificar("\n".join(lineas), esperado, f"fijar {clave} de {nombre}")


def _tocar_destinos(texto: str, svc: str, cambio) -> str:
    """Aplica `cambio(destino) -> destino | None` a los destinos de los secretos
    cuyo `servicio` es `svc`. None quita el destino. Si una lista se queda vacía
    escribe `destinos: []`. Se comprueba contra el resultado esperado."""
    previo = _cargar(texto)
    esperado = copy.deepcopy(previo)
    pendientes = []
    for seccion in ("services", "infrastructure"):
        for nombre, entrada in (previo.get(seccion) or {}).items():
            destinos = (entrada or {}).get("destinos") or []
            if not any(isinstance(d, dict) and d.get("servicio") == svc for d in destinos):
                continue
            nuevos = []
            for d in destinos:
                if isinstance(d, dict) and d.get("servicio") == svc:
                    r = cambio(dict(d))
                    if r is not None:
                        nuevos.append(r)
                else:
                    nuevos.append(d)
            esperado[seccion][nombre]["destinos"] = nuevos
            pendientes.append((seccion, nombre))
    for seccion, nombre in pendientes:
        texto = _editar_destinos_de(texto, seccion, nombre, svc, cambio)
    return _verificar(texto, esperado, f"destinos de {svc}")


def _editar_destinos_de(texto: str, seccion: str, nombre: str, svc: str, cambio) -> str:
    lineas = texto.split("\n")
    i, fin = _limites_entrada(lineas, seccion, nombre)
    cab = [j for j in range(i + 1, fin) if re.match(r"^    destinos:", lineas[j])]
    if not cab:
        raise EdicionImposible(f"«{nombre}»: no encuentro `destinos`")
    j = cab[0]
    resto = lineas[j][len("    destinos:"):].strip()
    if resto and not resto.startswith("#") and not resto.startswith("[]"):
        fin += _destinos_en_bloque(lineas, j, nombre)
    # Cada elemento empieza en una línea «- » y acaba antes del siguiente elemento
    # o de algo con sangría menor o igual que su guion.
    items, k = [], j + 1
    while k < fin:
        m = re.match(r"^( *)- ", lineas[k])
        if not m:
            if lineas[k].strip() and len(lineas[k]) - len(lineas[k].lstrip()) <= 4:
                break
            k += 1
            continue
        ind = len(m.group(1))
        a, b = k, k + 1
        while b < fin and (not lineas[b].strip() or len(lineas[b]) - len(lineas[b].lstrip()) > ind):
            b += 1
        while b - 1 > a and not lineas[b - 1].strip():
            b -= 1
        bloque = "\n".join(l[ind:] for l in lineas[a:b])
        items.append((a, b, ind, yaml.safe_load(bloque)[0]))
        k = b
    restantes = len(items)
    ediciones = []
    for a, b, ind, d in items:
        if d.get("servicio") != svc:
            continue
        nuevo = cambio(dict(d))
        if nuevo is None:
            ediciones.append((a, b, None))
            restantes -= 1
        elif nuevo.get("ct") != d.get("ct"):
            nueva = []
            hecho = False
            for l in lineas[a:b]:
                # 0.8.13: también en flujo, `- {ct: 917, servicio: …` (el valor acaba en la coma o la llave).
                if not hecho and re.match(r"^\s*(- )?\s*\{?\s*ct:", l):
                    l = re.sub(r"^((?:\s*- )?\s*\{?\s*ct:[ \t]*)[^,}\s#]+",
                               lambda m: m.group(1) + _escalar(nuevo["ct"]), l, count=1)
                    hecho = True
                nueva.append(l)
            if not hecho:
                raise EdicionImposible(f"«{nombre}»: un destino de {svc} sin `ct` no se puede mover")
            ediciones.append((a, b, nueva))
    for a, b, nueva in sorted(ediciones, reverse=True):
        lineas[a:b] = [] if nueva is None else nueva
    if restantes == 0:
        lineas[j] = "    destinos: []"
    return "\n".join(lineas)


def cambiar_ct_programa(texto: str, svc: str, ct_nuevo: int) -> str:
    """Mueve el programa `svc` a otro CT: su despliegue y los destinos de sus secretos."""
    texto = fijar_clave_despliegue(texto, svc, "ct", ct_nuevo)
    return _tocar_destinos(texto, svc, lambda d: {**d, "ct": ct_nuevo})


def retirar_programa(texto: str, svc: str) -> str:
    """Quita el programa de `despliegues` y de los destinos de los secretos. Los
    secretos se quedan en el vault; la plantilla del servicio no se borra."""
    texto = quitar_entrada(texto, "despliegues", svc)
    return _tocar_destinos(texto, svc, lambda d: None)


def quitar_linea_plantilla(texto: str, var: str) -> str:
    """Quita la línea `VAR=…` de una plantilla. Comprueba que lo demás queda igual."""
    lineas = (texto or "").split("\n")
    pos = [i for i, l in enumerate(lineas)
           if l.strip() and not l.startswith("#") and "=" in l and l.split("=", 1)[0].strip() == var]
    if len(pos) != 1:
        raise EdicionImposible(f"{var} aparece {len(pos)} veces en la plantilla")
    nuevo = lineas[:pos[0]] + lineas[pos[0] + 1:]
    # Comprobación: las variables son las de antes menos `var`, y nada más cambia.
    antes = [v["var"] for v in variables_plantilla(texto)]
    despues = [v["var"] for v in variables_plantilla("\n".join(nuevo))]
    if despues != [x for x in antes if x != var] or len(nuevo) != len(lineas) - 1:
        raise EdicionImposible("quitar: la plantilla cambiaba algo más")
    return "\n".join(nuevo)


# ── Plantillas ────────────────────────────────────────────────────────────────
P_SECRET = re.compile(r"\$\{SECRET:([a-z0-9_]+)\}")      # el mismo que vault-render.py


def variables_plantilla(texto: str) -> list:
    """-> [{var, secretos, linea}] de las líneas no comentadas, en orden."""
    out = []
    for linea in (texto or "").splitlines():
        if not linea.strip() or linea.startswith("#") or "=" not in linea:
            continue
        var, resto = linea.split("=", 1)
        out.append({"var": var.strip(), "secretos": P_SECRET.findall(resto)})
    return out


def valores_plantilla(texto: str) -> list:
    """-> [{var, valor}] de las líneas que NO referencian un secreto, en orden."""
    out = []
    for linea in (texto or "").splitlines():
        if not linea.strip() or linea.startswith("#") or "=" not in linea or "${SECRET:" in linea:
            continue
        var, valor = linea.split("=", 1)
        out.append({"var": var.strip(), "valor": valor})
    return out


def fijar_linea_plantilla(texto: str, var: str, linea: str) -> str:
    """La línea de VAR pasa a ser `linea` (VAR=…); si no estaba, se añade al final.
    Los comentarios y el resto de líneas quedan tal cual."""
    if "\n" in linea or "\r" in linea or not linea.startswith(var + "="):
        raise EdicionImposible("la línea de plantilla no es válida")
    lineas = (texto or "").split("\n")
    pos = [i for i, l in enumerate(lineas)
           if l.strip() and not l.startswith("#") and "=" in l and l.split("=", 1)[0].strip() == var]
    if len(pos) > 1:
        raise EdicionImposible(f"{var} aparece {len(pos)} veces en la plantilla; arréglalo a mano")
    if pos:
        lineas[pos[0]] = linea
        return "\n".join(lineas)
    base = texto if (texto.endswith("\n") or not texto) else texto + "\n"
    return base + linea + "\n"


def plantilla_nueva(servicio: str, variables: list) -> str:
    cab = (f"# Plantilla de {servicio} (creada desde la web de la bóveda)\n"
           "# Las referencias ${SECRET:x} se resuelven contra el vault al entregar.\n")
    return cab + "".join(f"{v}=\n" for v in variables)


def fijar_huella_origen(texto: str, nombre: str, huella: str) -> str:
    """0.9.8, «Quedarse con el valor de la máquina»: pone `origen.huella` de un secreto. Vale con `origen` en bloque
    (`      huella: …` debajo) o en una línea (`    origen: {ct: 917, clave: X, huella: …}`). Con un comentario en esa
    línea se niega: se perdería. El resultado se comprueba como en las demás ediciones."""
    if not re.fullmatch(r"[0-9a-f]{8,64}", huella or ""):
        raise EdicionImposible("la huella no tiene forma de huella")
    previo = _cargar(texto)
    seccion = seccion_de(previo, nombre)
    if not seccion:
        raise EdicionImposible(f"«{nombre}» no está en el mapa")
    origen = (previo[seccion][nombre] or {}).get("origen")
    if not isinstance(origen, dict):
        raise EdicionImposible(f"«{nombre}» no tiene `origen` en el mapa")
    lineas = texto.split("\n")
    i, fin = _limites_entrada(lineas, seccion, nombre)
    cab = [j for j in range(i + 1, fin) if re.match(r"^    origen:", lineas[j])]
    if len(cab) != 1:
        raise EdicionImposible(f"«{nombre}»: `origen` aparece {len(cab)} veces")
    j = cab[0]
    resto = lineas[j][len("    origen:"):].strip()
    if resto.startswith("{"):
        if "#" in resto:
            raise EdicionImposible(f"«{nombre}»: `origen` lleva un comentario en su línea; edítalo a mano")
        lineas[j] = f"    origen: {_flujo({**origen, 'huella': huella})}"
    elif not resto or resto.startswith("#"):
        hijos = [k for k in range(j + 1, fin) if re.match(r"^      huella:", lineas[k])]
        if hijos:
            lineas[hijos[0]] = f"      huella: {_escalar(huella)}"
        else:
            lineas.insert(j + 1, f"      huella: {_escalar(huella)}")
    else:
        raise EdicionImposible(f"«{nombre}»: `origen` tiene una forma que no se sabe editar")
    esperado = copy.deepcopy(previo)
    esperado[seccion][nombre]["origen"] = {**origen, "huella": huella}
    return _verificar("\n".join(lineas), esperado, f"huella de {nombre}")
