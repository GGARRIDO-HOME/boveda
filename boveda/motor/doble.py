"""Doble del motor en memoria, para las pruebas de la web.

Cumple el mismo contrato que el driver, sin procesos ni ficheros, y deja
inyectar fallos:

    m = MotorDoble()
    m.fallar["desplegar"] = "CT caído"       # ese método devuelve rc=1 con ese texto
    m.anclado = False                         # motor desanclado: escrituras -> MotorDesanclado
    m.ocupado_por = "otra persona"            # cerrojo ocupado

`m.llamadas` guarda (método, argumentos SIN valores) para comprobar el orden.
"""
import json
import contextlib
import copy
import hashlib
import re
import secrets
import threading

import yaml

from .. import mapa_texto
from .contrato import (SIN_COMPARAR, CambiadoPorOtro, EstadoMotor, ErrorMotor, Motor, MotorDesanclado, Ocupado,
                       Resultado, leer_mapa)

MAPA_DOBLE = """# Mapa del doble. Este comentario tiene que sobrevivir a las ediciones.
services:
  # comentario de una entrada
  api_token:
    rotacion: externa
    panel: https://ejemplo.invalid/tokens
    destinos:
    - ct: 201
      servicio: tienda
      var: API_TOKEN
  tienda_db:
    rotacion: interna
    destinos:
    - ct: 201
      servicio: tienda
      var: DB_PASSWORD
  libre_jwt:
    rotacion: interna
    destinos: []
infrastructure:
  cert_key:
    rotacion: no_rotar
    destinos: []
despliegues:
  tienda:
    ct: 201
    env: /opt/tienda/.env
  notas:
    ct: 202
    env: /opt/notas/.env
    mundo: desarrollo
"""

PLANTILLAS_DOBLE = {
    "tienda": "# plantilla de la tienda\nAPI_TOKEN=${SECRET:api_token}\nDB_PASSWORD=${SECRET:tienda_db}\nLOG_LEVEL=info\n",
    "notas": "# plantilla de notas\nNOTAS_PUERTO=8080\n",
}


class MotorDoble(Motor):
    def __init__(self):
        self.texto_mapa = MAPA_DOBLE
        self.plantillas = dict(PLANTILLAS_DOBLE)
        self.vault = {"services": {"API_TOKEN": "valor-api-de-prueba-123", "TIENDA_DB": "clave-db-de-prueba-456",
                                   "LIBRE_JWT": "jwt-de-prueba-789"},
                      "infrastructure": {"cert_key": "-----BEGIN-----\nAAAA\n-----END-----\n"}}
        self.anclado = True
        self.ocupado_por = None
        self.fallar = {}
        self.llamadas = []
        self.en_disco = {}              # 0.16.2: {ruta: valor} los ficheros enteros que hay en las máquinas
        self.solo_ct = {201: ["VIEJA_SOLO_CT"]}
        self.cambiados = {}             # 0.9.8: {ct: {secreto: huella nueva}} lo que «comparar» ve cambiado
        self.sin_env = set()            # CT cuyo .env aún no existe: el ensayo dice NUEVO (capturas de la guía)
        self.commits = []
        self.sucios = set()
        self._hilo = threading.Lock()
        self._dentro = False
        self.diario = None          # un Diario real (las pruebas de B4 lo ponen); None: sin diario
        self.entregas = {}          # ruta de entrega -> valor (derivada en pasos)
        self.ficheros_enteros = None  # 0.8.4: {ruta: contenido} de entornos-locales; None: el repo no lo tiene
        self.destinatarios_enteros = ["age1destinatariodeprueba"]
        self.destinatarios_servicios = []   # 0.14.0: quien quiera cifrar de verdad pone aquí una clave pública
        self.avisos = []            # 0.9.0: las cargas que se mandaron (JSON ya leído), en orden
        self.aviso_falla = ""       # 0.9.0: si no está vacío, el canal contesta este fallo
        # 0.9.0 (A10): lo que contesta la comprobación nocturna; None: todo contesta y nada cambió
        self.respuesta_nocturna = None
        self.respuesta_quien_entra = {"lugares": {}}        # 0.9.1
        self.firmados = []                                   # 0.9.2: lo que llegó con «--firmado»
        self.root_enviados = []                              # 0.9.3: las órdenes de root que se mandaron
        self.respuesta_root = None                           # None: «hecho» (o una pública, al generar)

    # ── utilidades ───────────────────────────────────────────────────────────
    def _anotar(self, metodo, *args):
        self.llamadas.append((metodo, *args))

    def _fallo(self, metodo):
        if metodo in self.fallar:
            return Resultado(1, str(self.fallar[metodo]))
        return None

    def _exigir_anclado(self):
        if not self.anclado:
            raise MotorDesanclado("HEAD del motor distinto del ancla")

    def _exigir_escritor(self):
        if not self._dentro:
            raise ErrorMotor("escritura fuera del cerrojo")

    # ── datos ────────────────────────────────────────────────────────────────
    def mapa(self):
        return leer_mapa(self.texto_mapa)

    def mapa_texto(self):
        return self.texto_mapa

    def plantilla(self, servicio):
        return self.plantillas.get(servicio)

    def estado_motor(self):
        if self.anclado:
            return EstadoMotor(True, "a" * 40, "a" * 40, datos_head="c" * 40, datos_ancla="c" * 40)
        return EstadoMotor(False, "b" * 40, "a" * 40, [], " ops/rotar.py | 3 ++-\n 1 file changed",
                           "HEAD del motor distinto del ancla", datos_head="c" * 40, datos_ancla="c" * 40)

    def aceptar_motor(self, esperado, datos_esperado=None):
        self._anotar("aceptar_motor")
        if esperado != self.estado_motor().head:
            raise CambiadoPorOtro("el motor cambió desde que lo revisaste")
        self.anclado = True
        return "b" * 40

    def huella_estado(self):
        estado = (self.texto_mapa, sorted(self.plantillas.items()),
                  sorted((s, sorted(d.items())) for s, d in self.vault.items()), self.estado_motor().head,
                  len(self.commits))                 # 0.15.0: como el de verdad, guardar mueve el HEAD de los datos
        return hashlib.sha256(repr(estado).encode()).hexdigest()

    revision_entera = True

    def revision(self):
        return ("" if self.anclado else "diff --git a/ops/rotar.py b/ops/rotar.py\n-viejo\n+nuevo\n",
                self.revision_entera)

    def ocupado(self):
        if self.ocupado_por:
            return self.ocupado_por
        if self._hilo.locked():
            return "la web, con otra operación en curso"
        return None

    def huellas(self):
        return {"version": 1, "secretos": {k: {"seccion": s, "huella": "0" * 16}
                                           for s, d in self.vault.items() for k in d}, "agujas": {}}

    def claves_en_vault(self):
        return {s: set(d) for s, d in self.vault.items()}

    def cambios(self):
        return {"ficheros": sorted(self.sucios), "secretos": sorted({n for n in self._tocados()})}

    def _tocados(self):
        return getattr(self, "_secretos_tocados", set())

    def _tocar(self, fichero, secreto=None):
        self.sucios.add(fichero)
        if secreto:
            self._secretos_tocados = self._tocados() | {secreto}

    # ── un solo escritor ─────────────────────────────────────────────────────
    @contextlib.contextmanager
    def escritor(self, quien):
        self._exigir_anclado()
        if self.ocupado_por:
            raise Ocupado(f"la bóveda está ocupada por: {self.ocupado_por}")
        if not self._hilo.acquire(blocking=False):
            raise Ocupado("la web ya tiene otra operación en curso")
        self._dentro = True
        try:
            yield
        finally:
            self._dentro = False
            self._hilo.release()

    def editar_mapa(self, funcion):
        self._exigir_escritor()
        leido = self.texto_mapa
        h = hashlib.sha256(leido.encode()).hexdigest()
        nuevo = funcion(leido)
        if hashlib.sha256(self.texto_mapa.encode()).hexdigest() != h:
            raise CambiadoPorOtro("el mapa cambió desde que se leyó")
        if nuevo != leido:
            self.texto_mapa = nuevo
            self._tocar("ops/vault-mapa.yaml")

    def editar_plantilla(self, servicio, funcion, crear=False):
        self._exigir_escritor()
        if servicio not in self.plantillas and not crear:
            raise ErrorMotor(f"no existe la plantilla de {servicio}")
        nuevo = funcion(self.plantillas.get(servicio, ""))
        self.plantillas[servicio] = nuevo
        self._tocar(f"services/{servicio}/.env.template")

    # ── herramientas sin clave ───────────────────────────────────────────────
    def huellas_comprobar(self):
        self._exigir_anclado()
        f = self._fallo("huellas_comprobar")
        if f:
            return f, {"ok": False, "secretos": None, "problemas": [f.texto]}
        n = sum(len(d) for d in self.vault.values())
        return Resultado(0, f"✓ al día: {n} secretos"), {"ok": True, "secretos": n, "problemas": []}

    def coherencia(self, clave=None):
        self._exigir_anclado()
        f = self._fallo("coherencia")
        if f:
            return f, {"ok": False, "lineas": [], "fallos": [f.texto], "avisos": []}
        return Resultado(0, "Las listas cuadran."), {"ok": True, "lineas": ["todo cuadra"], "fallos": [],
                                                     "avisos": []}

    def estado_cli(self):
        self._exigir_anclado()
        return Resultado(0, "Ninguna operación abierta."), {"despliegues": 2, "abiertas": [], "ninguna": True}

    def _destinos(self, secreto=None):
        m = self.mapa()
        for s in ("services", "infrastructure"):
            for n, e in (m.get(s) or {}).items():
                if secreto and n != secreto:
                    continue
                for d in (e or {}).get("destinos") or []:
                    yield n, d

    def verificar(self, secreto=None, recien=False, ct=None):
        self._exigir_anclado()
        self._anotar("verificar", secreto, *([ct] if ct is not None else []))
        f = self._fallo("verificar")
        filas = [{"ct": str(d["ct"]), "var": d.get("var", "—"), "estado": "OK" if not f else "DISTINTO"}
                 for _, d in self._destinos(secreto)]
        # 0.16.1: recién cambiado, un servicio con `reinicio: ninguno` sigue con lo anterior, como en el motor de verdad.
        desp = self.mapa().get("despliegues") or {}
        for fila, (_, d) in zip(filas, self._destinos(secreto)):
            if recien and not f and (desp.get(d.get("servicio")) or {}).get("reinicio") == "ninguno":
                fila["estado"] = "PENDIENTE"
        if ct is not None:
            filas = [x for x in filas if x["ct"] == str(ct)]
        if any(x["estado"] == "PENDIENTE" for x in filas):
            return Resultado(SIN_COMPARAR, "SIN VERIFICAR"), filas
        return (f or Resultado(0, "Todo coincide")), filas

    def ensayar_destino(self, destino):
        """Solo lectura: no toca el vault ni los destinos. Responde según lo que el doble tiene."""
        self._exigir_anclado()
        self._anotar("ensayar_destino", sorted(k for k in destino if k not in ("valor",)))
        f = self._fallo("ensayar_destino")
        if f:
            return f, {"ok": False, "accion": None, "motivo": str(f.texto), "texto": f"no puede: {f.texto}"}
        if destino.get("formato") in ("fichero", "pem", "clave_ssh"):
            ruta = str(destino.get("fichero") or "")
            hay = ruta in self.en_disco
            texto = f"{ruta} se reemplaza entero." if hay else f"{ruta} no existe: se crea entero."
            return Resultado(0, texto), {"ok": True, "accion": "reemplazar" if hay else "crear", "formato": destino["formato"],
                                         "clave": None, "linea": None, "longitud": None, "unidad": None, "filas": None,
                                         "modo_actual": None, "texto": texto, "motivo": ""}
        var = str(destino.get("var") or destino.get("clave") or "")
        if var.upper() in self.vault["services"] and destino.get("ct") is not None:
            n = len(self.vault["services"][var.upper()])
            texto = f"línea 3 de {destino.get('fichero') or 'el .env'}: {var}=•••• ({n} caracteres). Se parchea."
            return Resultado(0, texto), {"ok": True, "accion": "parchear", "formato": destino.get("formato") or "env_linea",
                                         "clave": var, "linea": 3, "longitud": n, "unidad": "caracteres",
                                         "filas": None, "modo_actual": None, "texto": texto, "motivo": ""}
        motivo = f"no hay la clave {var} en el destino"
        return Resultado(1, motivo), {"ok": False, "accion": None, "formato": destino.get("formato") or "env_linea",
                                      "clave": var or None, "linea": None, "longitud": None, "unidad": None,
                                      "filas": None, "modo_actual": None, "texto": f"no puede: {motivo}",
                                      "motivo": motivo}

    # ── herramientas con clave ───────────────────────────────────────────────
    def _exigir_clave(self, clave):
        if not clave or "AGE-SECRET-KEY-" not in clave:
            raise ErrorMotor("hace falta la identidad desbloqueada")

    def ensayo(self, ct, clave):
        self._exigir_anclado()
        self._exigir_clave(clave)
        self._anotar("ensayo", ct)
        f = self._fallo("ensayo")
        if f:
            return f, [{"ct": ct, "servicio": "?", "ruta": "?", "veredicto": "ERROR", "diff": [], "solo_ct": [],
                        "solo_tpl": [], "error": f.texto}]
        bloques = []
        for svc, e in (self.mapa().get("despliegues") or {}).items():
            if e.get("ct") == ct:
                solo = self.solo_ct.get(ct, [])
                if str(ct) in {str(x) for x in self.sin_env}:
                    nombres = [l.split("=", 1)[0] for l in (self.plantillas.get(svc) or "").splitlines()
                               if "=" in l and not l.startswith("#")]
                    bloques.append({"ct": ct, "servicio": svc, "ruta": e.get("env"), "veredicto": "NUEVO",
                                    "diff": [], "solo_ct": [], "solo_tpl": nombres, "error": ""})
                    continue
                bloques.append({"ct": ct, "servicio": svc, "ruta": e.get("env"),
                                "veredicto": "PARCIAL" if solo else "IDENTICO", "diff": [], "solo_ct": list(solo),
                                "solo_tpl": [], "error": ""})
        return Resultado(0, "ensayo del doble"), bloques

    def previa(self, ct, clave, de=""):
        self._exigir_anclado()
        self._exigir_clave(clave)
        self._anotar("previa", ct)
        return self._fallo("previa") or Resultado(0, "")

    def desplegar(self, ct, clave, quitar=None, ajenos=None, solo=None, de=""):
        self._exigir_anclado()
        self._exigir_escritor()
        self._exigir_clave(clave)
        self._anotar("desplegar", ct)
        if ajenos:
            self._anotar("desplegar-ajenos", ct, *sorted(ajenos))
        if quitar:
            self._anotar("desplegar-quitando", ct, *sorted(quitar))
        if solo:
            self._anotar("desplegar-solo", ct, *sorted(solo))
        if de:
            self._anotar("desplegar-de", ct, de)
        return self._fallo("desplegar") or Resultado(0, "✓ Despliegue completo")

    def poner(self, nombre, seccion, valor, clave):
        self._exigir_anclado()
        self._exigir_escritor()
        self._exigir_clave(clave)
        self._anotar("poner", nombre, seccion)
        f = self._fallo("poner")
        if f:
            return f
        k = nombre.upper() if seccion == "services" else nombre.lower()
        texto = bytes(valor).decode()
        if seccion == "services" and "\n" in texto:
            return Resultado(1, "El valor tiene saltos de linea: no cabe en un .env.")
        self.vault[seccion][k] = texto
        self._tocar(f"vault/sops/{'services.sops.env' if seccion == 'services' else 'infrastructure.sops.yaml'}",
                    nombre)
        return Resultado(0, f"OK {k}")

    def huellas_regenerar(self, clave):
        self._exigir_anclado()
        self._exigir_escritor()
        self._exigir_clave(clave)
        self._anotar("huellas_regenerar")
        self._tocar("vault/huellas.json")
        return self._fallo("huellas_regenerar") or Resultado(0, "huellas regeneradas")

    def rotar_interna(self, nombre, aplicar, clave, por=""):
        self._exigir_anclado()
        self._exigir_clave(clave)
        self._anotar("rotar_interna", nombre, aplicar)
        if aplicar:
            self._exigir_escritor()
        f = self._fallo("rotar_interna")
        if f:
            return f, {"plan": [], "reinicios": "", "error": f.texto, "completada": False}
        plan = [{"ct": d["ct"], "servicio": d.get("servicio"), "ruta": "/opt/x/.env", "var": d.get("var")}
                for _, d in self._destinos(nombre)]
        if not plan:
            return Resultado(1, f"{nombre} no tiene destinos"), {"plan": [], "reinicios": "",
                                                                 "error": f"{nombre} no tiene destinos",
                                                                 "completada": False}
        if aplicar:
            valor = "rotado-" + hashlib.sha256(nombre.encode()).hexdigest()[:20]
            self.vault["services"][nombre.upper()] = valor
            self._tocar("vault/sops/services.sops.env", nombre)
            self._abrir_con_copias(nombre, valor, por)
            if self.diario is not None and self.copias_bd(nombre):
                # como boveda_cli: rotado y verificado, pero la operación queda abierta hasta marcar las copias
                return Resultado(3, "rotado; faltan copias en bases de datos"), {
                    "plan": plan, "reinicios": "", "error": "", "completada": False}
        return Resultado(0, "plan"), {"plan": plan, "reinicios": "", "error": "", "completada": aplicar}

    # ── copias en bases de datos: como boveda_cli, la operación no se cierra hasta marcarlas ─────────
    def copias_bd(self, nombre):
        """[(clave de en_base_de_datos, pasos)] de las copias que declara el mapa para `nombre`."""
        return [(k, str(e.get("pasos") or "")) for k, e in ((self.mapa().get("en_base_de_datos")) or {}).items()
                if isinstance(e, dict) and e.get("secreto") == nombre]

    def _abrir_con_copias(self, nombre, valor, por=""):
        if self.diario is None:
            return None
        copias = self.copias_bd(nombre)
        op = self.diario.abrir("rotar", nombre, [f"bd:{k}" for k, _ in copias], por or "doble")
        for k, _ in copias:
            self.diario.paso(op, f"bd:{k}", "pendiente")
        self.diario.paso(op, "vault", "escrito", hashlib.sha256(valor.encode()).hexdigest()[:10])
        self.diario.paso(op, "verificado", "ok")
        return op

    def marcar_bd(self, op, bd, huella, por):
        self._exigir_anclado()
        self._exigir_escritor()
        self._anotar("marcar_bd", op, bd)
        if self.diario is None:
            return Resultado(1, "sin diario")
        o = self.diario.abiertas().get(op)
        if not o or o["hechos"].get(f"bd:{bd}") != "pendiente":
            return Resultado(1, f"`{bd}` no es un paso pendiente de {op}.")
        esperada = next((e.get("huella") for e in self.diario.leer() if e.get("op") == op
                         and e.get("destino") == "vault"), None)
        if huella != esperada:
            return Resultado(1, "La huella no es la del valor nuevo de la operación: no se marca.")
        self.diario.paso(op, f"bd:{bd}", "hecho", huella)
        restantes = [k for k, v in self.diario.abiertas().get(op, {}).get("hechos", {}).items()
                     if k.startswith("bd:") and v == "pendiente"]
        if restantes:
            return Resultado(3, f"Marcado {bd}. Faltan {len(restantes)} copia(s).")
        self.diario.cerrar(op, "completada")
        return Resultado(0, f"Marcado {bd} en {op}.")

    # ── rotar en BD y derivada en pasos (paso 6a, B3) ─────────────────────────────────────────────
    def rotar_clave_bd(self, nombre, rol, aplicar, clave):
        self._exigir_anclado()
        self._exigir_clave(clave)
        if aplicar:
            self._exigir_escritor()
        self._anotar("rotar_clave_bd", nombre, rol, aplicar)
        f = self._fallo("rotar_clave_bd")
        if f:
            return f
        if not aplicar:
            return Resultado(0, f"✓ la contraseña actual de {rol} conecta (ensayo)")
        self.vault["services"][nombre.upper()] = "bd-" + hashlib.sha256((nombre + rol).encode()).hexdigest()[:20]
        self._tocar("vault/sops/services.sops.env", nombre)
        return Resultado(0, f"Rotado. {rol}: contraseña nueva")

    def _derivada(self, nombre):
        e = (self.mapa().get("services") or {}).get(nombre) or {}
        if e.get("rotacion") != "derivada" or not e.get("herramienta"):
            return None, f"{nombre} no es una derivada con herramienta"
        cts = sorted({d["ct"] for d in e.get("destinos") or [] if isinstance(d, dict) and d.get("ct")})
        return {"herramienta": e["herramienta"], "usuario": e.get("usuario"), "cts": cts,
                "destinos": len(e.get("destinos") or [])}, ""

    def derivada_ensayo(self, nombre, clave):
        self._exigir_anclado()
        self._exigir_clave(clave)
        self._anotar("derivada_ensayo", nombre)
        f = self._fallo("derivada_ensayo")
        if f:
            return f, {"ok": False, "herramienta": None, "usuario": None, "cts": [], "destinos": 0,
                       "motivo": str(f.texto)}
        datos, motivo = self._derivada(nombre)
        if datos is None:
            return Resultado(1, motivo), {"ok": False, "herramienta": None, "usuario": None, "cts": [],
                                          "destinos": 0, "motivo": motivo}
        return Resultado(0, "Ensayo"), {"ok": True, "motivo": "", **datos}

    def derivada_entregar(self, nombre, clave):
        self._exigir_anclado()
        self._exigir_escritor()
        self._exigir_clave(clave)
        self._anotar("derivada_entregar", nombre)
        f = self._fallo("derivada_entregar")
        if f:
            return f, {"ok": False, "ruta": None, "motivo": str(f.texto)}
        if self._derivada(nombre)[0] is None:
            return Resultado(1, "no es una derivada"), {"ok": False, "ruta": None, "motivo": "no es una derivada"}
        ruta = f"/dev/shm/boveda-{secrets_hex(6)}"
        self.entregas[ruta] = (nombre, "contraseña-de-prueba-" + secrets_hex(8))
        return Resultado(0, "entregada"), {"ok": True, "ruta": ruta, "motivo": ""}

    def derivada_aplicar(self, nombre, ruta, clave):
        self._exigir_anclado()
        self._exigir_escritor()
        self._exigir_clave(clave)
        self._anotar("derivada_aplicar", nombre)
        f = self._fallo("derivada_aplicar")
        entrega = self.entregas.pop(ruta, None)     # se destruye pase lo que pase
        if f:
            return f
        if entrega is None or entrega[0] != nombre:
            return Resultado(1, "No hay una contraseña entregada en esa ruta (caducó o ya se usó).")
        self.vault["services"][nombre.upper()] = "derivada-" + hashlib.sha256(entrega[1].encode()).hexdigest()[:20]
        self._tocar("vault/sops/services.sops.env", nombre)
        return Resultado(0, "Rotado.")

    def derivada_cancelar(self, ruta):
        # Como el driver: solo una ruta de entrega de la bóveda. Cualquier otra, ErrorMotor (y nada se toca).
        if not re.fullmatch(r"/[^\0]+/boveda-[0-9a-f]{12}", ruta or ""):
            raise ErrorMotor("la entrega no es una ruta de la bóveda")
        self._anotar("derivada_cancelar")
        self.entregas.pop(ruta, None)
        return Resultado(0, "Entrega cancelada: no se ha cambiado nada.")

    def reanudar(self, clave):
        self._exigir_escritor()
        self._anotar("reanudar")
        return Resultado(0, "Nada que reanudar.")

    def quitar_del_vault(self, nombre, seccion, clave):
        self._exigir_anclado()
        self._exigir_escritor()
        self._exigir_clave(clave)
        self._anotar("quitar_del_vault", nombre, seccion)
        f = self._fallo("quitar_del_vault")
        if f:
            return f
        k = nombre.upper() if seccion == "services" else nombre.lower()
        self.vault[seccion].pop(k, None)
        self._tocar("vault/sops/services.sops.env", nombre)
        return Resultado(0, "")

    def destinatarios(self):
        return list(self.destinatarios_servicios)

    def entornos(self):
        if self.ficheros_enteros is None:
            return None
        from .contrato import rutas_entornos as _rutas_entornos
        return {**_rutas_entornos(self.ficheros_enteros), "destinatarios": list(self.destinatarios_enteros),
                "error": ""}

    def revelar_entorno(self, ruta, clave, maquina=None):
        self._exigir_clave(clave)
        self._anotar("revelar_entorno", ruta)
        sitio = (self.ficheros_enteros or {}).get(str(maquina)) if maquina else (self.ficheros_enteros or {})
        if not isinstance(sitio, dict) or not isinstance(sitio.get(ruta), str):
            raise ErrorMotor(f"no se pudo descifrar {ruta}")
        return bytearray(sitio[ruta].encode())

    def revelar(self, nombre, seccion, clave):
        self._exigir_clave(clave)
        self._anotar("revelar", nombre)
        k = nombre.upper() if seccion == "services" else nombre.lower()
        if k not in self.vault.get(seccion, {}):
            raise ErrorMotor(f"no se pudo descifrar {k}")
        return bytearray(self.vault[seccion][k].encode())

    def capturar(self, ct, clave, secretos=None):
        self._exigir_anclado()
        self._exigir_escritor()
        self._exigir_clave(clave)
        self._anotar("capturar", ct, *(sorted(secretos) if secretos else []))
        f = self._fallo("capturar")
        if f:
            return f
        for s in ("services", "infrastructure"):
            for n, e in (self.mapa().get(s) or {}).items():
                c = (e or {}).get("captura")
                if c and str(c[0]) == str(ct) and (not secretos or n in secretos):
                    self.vault[s][n.upper() if s == "services" else n] = "capturado-" + n
        return Resultado(0, "capturados")

    huellas_guest: dict = {}        # 0.10.0: (ct, ruta, var) -> huella, cuando una prueba quiere otra

    def huella_captura(self, ct, ruta, var, seccion, tipo="env_key"):
        self._exigir_anclado()
        self._anotar("huella_captura", ct)
        f = self._fallo("huella_captura")
        if f:
            return f, {"ok": False, "huella": None, "longitud": None, "motivo": str(f.texto)}
        import hashlib as _h
        huella = _h.sha256(f"{ct}|{ruta}|{var}|{seccion}".encode()).hexdigest()[:16]
        huella = self.huellas_guest.get((str(ct), ruta, var), huella)
        return Resultado(0, "ok"), {"ok": True, "huella": huella, "longitud": 24, "motivo": ""}

    def comparar_maquina(self, ct):
        self._exigir_anclado()
        self._anotar("comparar_maquina", ct)
        f = self._fallo("comparar_maquina")
        if f:
            return f, {"ok": False, "motivo": str(f.texto), "secretos": []}
        mapa = self.mapa()
        secretos = []
        for s in ("services", "infrastructure"):
            for n, e in (mapa.get(s) or {}).items():
                c = (e or {}).get("captura")
                if not c or str(c[0]) != str(ct):
                    continue
                cambio = self.cambiados.get(str(ct), {}).get(n)
                sin_huella = not ((e or {}).get("origen") or {}).get("huella")
                secretos.append({"nombre": n, "seccion": s, "tipo": c[1], "ruta": c[2] if c[1] in ("env_key", "entrecomillado", "fichero", "fichero_b64") else "",
                                 "var": c[3] if c[1] in ("env_key", "entrecomillado") else "",
                                 "estado": "sin_huella" if sin_huella and cambio else
                                 ("distinta" if cambio else "igual"), "motivo": "",
                                 "huella_nueva": cambio or ""})
        return Resultado(0, "comparado"), {"ok": True, "motivo": "", "secretos": secretos}

    # 0.7.2: los .env que hay «en el destino» para importar (las pruebas lo cambian). Ruta -> contenido.
    env_guest = {"/opt/vacio/.env": "# de la app\nDB_PASSWORD=\"uno dos\"\nPUERTO=8080\nAPI_TOKEN='tok'\nexport RARA=1\n"}

    def importar_env(self, ct, ruta, secretos=None):
        self._exigir_anclado()
        self._anotar("importar_env", ct, ruta, *(sorted(secretos) if secretos else []))
        f = self._fallo("importar_env")
        if f:
            return f, {"ok": False, "motivo": f.texto}
        from . import adopcion as _ad
        texto = self.env_guest.get(ruta)
        if texto is None:
            return Resultado(1, "no"), {"ok": False, "motivo": f"{ruta} no existe"}
        forma = _ad.LINEA_SECRET if ruta.startswith("/kubernetes/") else _ad.LINEA_ENV
        try:
            if secretos is None:
                return Resultado(0, "ok"), {"ok": True, "variables": _ad.variables_de_env(texto, forma)}
            plantilla, valores = _ad.plantilla_importada(texto, secretos, forma)
        except _ad.NoSeImporta as e:
            return Resultado(1, str(e)), {"ok": False, "motivo": str(e)}
        import hashlib as _h
        return Resultado(0, "ok"), {"ok": True, "plantilla": plantilla, "raras": _ad.lineas_raras(texto, forma),
                                    "huellas": {v: _h.sha256(f"{ct}|{ruta}|{v}".encode()).hexdigest()[:16]
                                                for v in valores}}

    def borrar_plantilla(self, servicio):
        self._exigir_escritor()
        self.plantillas.pop(servicio, None)
        self._tocar(f"services/{servicio}/.env.template")

    # 0.5: lo que contesta el doble a «inventario» y «buscar» (las pruebas lo cambian). 0.9.1: y el nivel del nodo.
    nivel_nodo = "secretos"
    inventario_nodo = [{"id": "201", "tipo": "ct", "nombre": "tienda", "estado": "running", "permitido": True},
                       {"id": "205", "tipo": "ct", "nombre": "vacio", "estado": "running", "permitido": True},
                       {"id": "130", "tipo": "vm", "nombre": "pdm", "estado": "running", "permitido": True,
                        "agente": "responde"},
                       {"id": "100", "tipo": "vm", "nombre": "ha", "estado": "running", "permitido": True,
                        "agente": "activado"},
                       {"id": "140", "tipo": "ct", "nombre": "boveda", "estado": "running", "permitido": False}]
    ficheros_guest = [["/opt/vacio/.env", 120, 1764000000], ["/opt/vacio/docker-compose.yml", 400, 1764000000]]
    # 0.7.2: lo que contesta a «explorar»: los ficheros de `ficheros_guest`, con los nombres de `variables_guest` en los
    # .env, y los servicios de `servicios_guest` (las pruebas lo cambian).
    servicios_guest = {"compose": [{"proyecto": "vacio", "dir": "/opt/vacio", "ficheros": ["/opt/vacio/docker-compose.yml"],
                                    "contenedores": ["vacio-web-1"], "dentro": True}],
                       "systemd": ["cron.service"]}
    variables_guest = {"/opt/vacio/.env": ["DB_PASSWORD", "PUERTO", "API_TOKEN"]}
    avisos_exploracion: list = []

    def nodo(self, accion, nodo, clave=None, guest=None):
        self._exigir_anclado()
        if accion == "configurar":
            self._exigir_clave(clave)
        self._anotar("nodo", accion, nodo, *([guest] if guest is not None else []))
        f = self._fallo("nodo")
        if f:
            return f
        if accion == "inventario":
            return Resultado(0, json.dumps({"guests": self.inventario_nodo, "nivel": self.nivel_nodo}))
        if accion == "buscar":
            return Resultado(0, json.dumps({"ficheros": self.ficheros_guest}))
        if accion == "explorar":
            return Resultado(0, json.dumps({
                "servicios": self.servicios_guest, "avisos": self.avisos_exploracion,
                "ficheros": [[*f, self.variables_guest.get(f[0])] for f in self.ficheros_guest]}))
        if accion == "comprobar":
            return Resultado(0, f"el nodo {nodo} contesta por su orden forzada")
        return Resultado(0, f"el nodo {nodo} aceptó la configuración (serie 1 huella 0123456789abcdef)")

    # 0.7.4: «Darle acceso directo»; `clave_servidor_guest` la cambian las pruebas.
    clave_servidor_guest = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGJvdmVkYS1kb2JsZS1jbGF2ZS1kZS1zZXJ2aWRvciEh"

    # 0.7.3: la rotación de la clave de entrada, sin red: la fase avanza con cada acción; `sitios_clave` lo cambian las
    # pruebas (un sitio con estado «error» deja la fase donde está).
    fase_clave = "ninguna"
    sitios_clave: list = []

    def enviar_aviso(self, carga):
        self._anotar("enviar_aviso")
        self.avisos.append(json.loads(carga))
        if self.aviso_falla:
            return Resultado(1, json.dumps({"ok": False, "motivo": self.aviso_falla}))
        return Resultado(0, json.dumps({"ok": True, "motivo": "enviado"}))

    def nocturna(self, cts):
        self._exigir_anclado()
        self._anotar("nocturna", *[str(c) for c in cts])
        f = self._fallo("nocturna")
        if f:
            return f
        if self.respuesta_nocturna is not None:
            return Resultado(0, json.dumps(self.respuesta_nocturna))
        return Resultado(0, json.dumps({"nodos": {}, "destinos": {},
                                        "ficheros": {str(c): {"ok": True, "ficheros": {}} for c in cts}}))

    def quien_entra(self):
        self._exigir_anclado()
        self._anotar("quien_entra")
        f = self._fallo("quien_entra")
        if f:
            return f
        return Resultado(0, json.dumps(self.respuesta_quien_entra))

    def root(self, accion, pedido):
        """0.9.3: como motor/root.py, sin red. El sitio: un nodo es él mismo; un número, un CT de «nodo5»; otro nombre,
        un destino (`local`). `preparar` arma un lote de verdad."""
        self._exigir_anclado()
        if accion not in ("preparar", "enviar"):
            raise ErrorMotor("orden de root no válida")
        if accion == "enviar":
            self._exigir_escritor()
        p = json.loads(pedido)
        self._anotar("root", accion, p["op"])
        f = self._fallo("root")
        if f:
            return f
        import base64 as _b64
        from ..conectores import operaciones as _op
        s = p["sitio"]
        nodo, objetivo = ((s["nombre"], "nodo") if s["clase"] == "nodo" else ("nodo5", s["nombre"])
                          if s["nombre"].isdigit() else (s["nombre"], "local"))
        if accion == "preparar":
            lote = _op.armar_lote([(nodo, p["op"], [objetivo, *p["args"]], _b64.b64decode(p["contenido"]))],
                                  int(__import__("time").time()))
            return Resultado(0, json.dumps({"lote": _b64.b64encode(lote).decode(), "nodo": nodo, "objetivo": objetivo}))
        self.root_enviados.append(p)
        if p["op"] == "dar_acceso" and self.respuesta_root is None:
            return Resultado(0, json.dumps({"ok": True, "salida": json.dumps(
                {"receptor": "0.9.10", "clave_servidor": self.clave_servidor_guest})}))
        if self.respuesta_root is not None:
            return Resultado(0 if self.respuesta_root.get("ok") else 1, json.dumps(self.respuesta_root))
        salida = "hecho\n"
        if p["op"] == "root_clave_generar":
            salida = "ssh-ed25519 " + _b64.b64encode(b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20"
                                                     + bytes(range(32))).decode() + "\n"
        return Resultado(0, json.dumps({"ok": True, "salida": salida}))

    def clave_entrada(self, accion, firmado=None):
        self._exigir_anclado()
        if accion not in ("estado", "empezar", "seguir", "cancelar", "preparar"):
            raise ErrorMotor("acción de la clave de entrada no válida")
        if accion not in ("estado", "preparar"):
            self._exigir_escritor()
        self._anotar("clave_entrada", accion, *(["--firmado"] if firmado is not None else []))
        f = self._fallo("clave_entrada")
        if f:
            return f
        if firmado is not None:
            self.firmados.append(json.loads(firmado))
        sitios = [dict(s) for s in self.sitios_clave]
        if accion == "preparar":
            # 0.9.2: un lote de verdad (armar_lote), con una orden por sitio que pide firma.
            from ..conectores import operaciones as _op
            lote = _op.armar_lote([(s["nombre"], "entrada", ["nodo", "anadir"], b"x\n") for s in sitios
                                   if s.get("estado") == "firma"] or [("n", "entrada", ["nodo", "anadir"], b"x\n")],
                                  int(__import__("time").time()))
            import base64 as _b64
            return Resultado(0, json.dumps({"fase": self.fase_clave, "lote": _b64.b64encode(lote).decode(),
                                            "ordenes": [{"sitio": s["nombre"], "accion": "anadir",
                                                         "clave": "SHA256:" + "B" * 43} for s in sitios]}))
        if firmado is not None:
            for s in sitios:
                if s.get("estado") == "firma":
                    s["estado"] = "hecho"
            self.sitios_clave = sitios
        atasco = any(s.get("estado") in ("error", "firma") for s in sitios)
        rc, texto = 0, ""
        if accion == "empezar":
            if self.fase_clave != "ninguna":
                return Resultado(1, json.dumps({"error": "ya hay una rotación de la clave de entrada a medias"}))
            self.fase_clave = "anadiendo"
        if accion == "cancelar":
            if self.fase_clave != "anadiendo":
                return Resultado(1, json.dumps({"error": "solo se cancela mientras se añade la clave nueva"}))
            self.fase_clave, texto = "ninguna", "cancelada"
        elif accion in ("empezar", "seguir") and self.fase_clave != "ninguna":
            if atasco:
                rc, texto = 1, "falta en algunos sitios"
            else:
                self.fase_clave, texto = "ninguna", "rotada: la bóveda entra solo con la clave nueva"
        out = {"fase": self.fase_clave, "actual": "SHA256:" + "A" * 43, "sitios": sitios, "texto": texto or "sin rotación"}
        if any(s.get("estado") == "firma" for s in sitios):
            out["firma"] = True
        if self.fase_clave == "anadiendo":
            out["nueva"] = "SHA256:" + "B" * 43
        return Resultado(rc, json.dumps(out))

    def entregar_destino(self, nombre, indice, clave):
        self._exigir_anclado()
        self._exigir_escritor()
        self._exigir_clave(clave)
        self._anotar("entregar_destino", nombre, indice)
        f = self._fallo("entregar_destino")
        if f:
            return f
        destinos = (self.mapa().get("services") or {}).get(nombre) or (self.mapa().get("infrastructure") or {}).get(nombre) or {}
        lista = destinos.get("destinos") or []
        if not isinstance(indice, int) or not 0 <= indice < len(lista):
            return Resultado(1, "no hay ese destino")
        d = lista[indice]
        if d.get("formato") in ("fichero", "pem", "clave_ssh"):
            self.en_disco[str(d.get("fichero"))] = self.vault["services"].get(nombre.upper())
        return Resultado(0, f"entregado {nombre} en el destino {indice}")

    def buscar_copias(self, nombre, clave):
        self._exigir_anclado()
        self._exigir_clave(clave)
        self._anotar("buscar_copias", nombre)
        return self._fallo("buscar_copias") or Resultado(0, "Ninguna copia fuera de lo declarado.")

    # ── git ──────────────────────────────────────────────────────────────────
    def commit(self, mensaje):
        self._exigir_anclado()
        self._exigir_escritor()
        f = self._fallo("commit")
        if f:
            return f
        if not self.sucios:
            return Resultado(1, "No hay cambios de la bóveda que guardar.")
        self.commits.append((mensaje, sorted(self.sucios)))
        self.sucios.clear()
        self._secretos_tocados = set()
        return Resultado(0, "commit hecho")

    def subir(self):
        self._exigir_anclado()
        self._exigir_escritor()
        self._anotar("subir")
        return self._fallo("subir") or Resultado(0, "subido")

    def traer(self):
        self._exigir_anclado()
        self._exigir_escritor()
        self._anotar("traer")
        return self._fallo("traer") or Resultado(0, "traído")

    def copia(self):
        return copy.deepcopy(self)


__all__ = ["MotorDoble", "mapa_texto"]


def secrets_hex(n: int) -> str:
    return secrets.token_hex(n)
