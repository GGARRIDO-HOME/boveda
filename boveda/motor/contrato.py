"""El contrato entre la web y el motor (opción C de docs/ANALISIS.md).

La web solo habla con un `Motor`. Hay dos: el driver del paquete
(`paquete.MotorPaquete`), que ejecuta el motor como procesos hijos, y el doble
en memoria (`doble.MotorDoble`) de las pruebas.

Reglas del contrato:
  - Los métodos con `clave` necesitan la identidad desbloqueada; el driver la
    pasa al hijo SOLO por la variable SOPS_AGE_KEY.
  - Un valor entra SOLO como `bytes`/`bytearray` y el driver lo pasa por stdin.
  - Todo `Resultado.texto` llega ya sin ANSI y tapado con los valores de la
    operación: se puede enseñar.
  - Las escrituras del repo (mapa, plantillas) van bajo `escritor()` y con
    comparar-e-intercambiar.
  - Si el motor no está anclado, todo lo que ejecuta código del motor o escribe
    lanza `MotorDesanclado` (la web responde 409).
"""
import abc
import contextlib
import copy
import functools
from dataclasses import dataclass, field

import yaml

CONTRATO = 6          # 6: `solo` y `de` al desplegar. 3: `huella_captura` y `entregar_destino`. 4: rotar en BD, derivada en pasos y `marcar_bd`. 5: `rotar_interna` con quien firma (`por`)

# El código con el que el desplegador se niega: quitaría variables que solo tiene la máquina, y no ha escrito nada.
SE_PERDERIAN = 3
# El de «Verificar» un secreto sin haber comparado NADA (ningún destino suyo tiene lector, o falta la clave): ni
# coincide ni deja de coincidir. La pasada general no lo usa.
SIN_COMPARAR = 4
# 0.16.1: lo que dice quien rota cuando el valor nuevo ya está puesto y su prueba no pasa. La web lo busca para no decir «Hecho».
NO_PASA = "EL VALOR NUEVO NO PASA LA PRUEBA"


@functools.lru_cache(maxsize=2)
def _mapa_de(texto: str) -> dict:
    return yaml.safe_load(texto) or {}


def leer_mapa(texto: str) -> dict:
    """El registro ya leído. 0.17.0: con el de verdad, analizarlo cuesta 0,1 s, y cada página lo pedía entre cinco y quince veces: se
    analiza una vez por texto y cada quien se lleva su copia (nadie le cambia el suyo a otro)."""
    return copy.deepcopy(_mapa_de(texto))


class ErrorMotor(Exception):
    pass


class MotorDesanclado(ErrorMotor):
    pass


class Ocupado(ErrorMotor):
    pass


class CambiadoPorOtro(ErrorMotor):
    pass


@dataclass
class Resultado:
    rc: int
    texto: str = ""

    @property
    def ok(self) -> bool:
        return self.rc == 0


@dataclass
class EstadoMotor:
    anclado: bool
    head: str = ""
    ancla: str = ""
    sucio: list = field(default_factory=list)      # ficheros vigilados de los datos cambiados sin commit
    diff_stat: str = ""
    motivo: str = ""
    modo: str = "produccion"                       # "produccion" (motor verificado), "personal" o "taller" (sin firma)
    datos_head: str = ""                           # HEAD del repo de datos: lo que el dueño acepta
    datos_ancla: str = ""                          # el commit de datos aceptado


class Motor(abc.ABC):
    contrato = CONTRATO

    # ── Datos (sin ejecutar código del motor) ────────────────────────────────
    @abc.abstractmethod
    def mapa(self) -> dict: ...

    @abc.abstractmethod
    def mapa_texto(self) -> str: ...

    @abc.abstractmethod
    def plantilla(self, servicio: str) -> str | None: ...

    @abc.abstractmethod
    def estado_motor(self) -> EstadoMotor: ...

    @abc.abstractmethod
    def aceptar_motor(self, esperado: str, datos_esperado: str | None = None) -> str: ...
    # ancla `esperado` (y los datos `datos_esperado`) SOLO si siguen siendo los que se revisaron

    @abc.abstractmethod
    def huella_estado(self) -> str: ...   # digest de lo que lee una entrega o rotación: mapa, plantillas, vault, HEAD

    def diff_motor(self) -> str:             # lo que hay que leer antes de aceptar
        return self.revision()[0]

    def revision(self) -> tuple:             # (eso mismo, ¿está entero?): si no lo está, no se puede aceptar
        return "", True

    @abc.abstractmethod
    def ocupado(self) -> str | None: ...

    @abc.abstractmethod
    def huellas(self) -> dict: ...

    @abc.abstractmethod
    def claves_en_vault(self) -> dict: ...          # {seccion: set(claves)} sin descifrar

    @abc.abstractmethod
    def cambios(self) -> dict: ...                  # {"ficheros": [...], "secretos": [...]}

    # ── Herramientas sin clave ───────────────────────────────────────────────
    @abc.abstractmethod
    def huellas_comprobar(self) -> tuple: ...       # (Resultado, {"ok", "problemas"})

    @abc.abstractmethod
    def coherencia(self, clave: str | None = None) -> tuple: ...   # (Resultado, {"ok", "lineas"})

    @abc.abstractmethod
    def estado_cli(self) -> tuple: ...              # (Resultado, {"despliegues", "abiertas"})

    @abc.abstractmethod
    def verificar(self, secreto: str | None = None, recien: bool = False, ct=None) -> tuple: ...   # (Resultado, filas)

    @abc.abstractmethod
    def ensayar_destino(self, destino: dict) -> tuple: ...
    # (Resultado, info): dónde escribiría la bóveda `destino`, leyendo el fichero real. SOLO LECTURA.
    # info = {"ok", "accion", "formato", "clave", "linea", "longitud", "unidad", "filas", "modo_actual",
    #         "texto", "motivo"}; el valor nunca sale: `texto` lo lleva tapado (•••• y su longitud).

    # ── Herramientas con clave ───────────────────────────────────────────────
    @abc.abstractmethod
    def ensayo(self, ct: int, clave: str) -> tuple: ...             # (Resultado, bloques)

    @abc.abstractmethod
    def previa(self, ct: int, clave: str, de: str = "") -> Resultado: ...
    # 0.9.10: ¿se negaría `desplegar` (rc SE_PERDERIAN)? Solo lectura. Se pregunta ANTES de cambiar el vault: con el
    # freno saltando después, el vault tenía el valor nuevo y la máquina el viejo.

    @abc.abstractmethod
    def desplegar(self, ct: int, clave: str, quitar: list | None = None, ajenos: list | None = None,
                  solo: list | None = None, de: str = "") -> Resultado: ...
    # 0.9.9: el desplegador no escribe si la máquina tiene variables que la plantilla no tiene, salvo las de
    # `quitar` (las que la persona confirmó que sobran).
    # 0.17.0: `solo`, los únicos programas del CT que se escriben y reinician; `de`, los que usan ese secreto. Sin ninguno, todos.

    @abc.abstractmethod
    def poner(self, nombre: str, seccion: str, valor: bytes, clave: str) -> Resultado: ...

    @abc.abstractmethod
    def huellas_regenerar(self, clave: str) -> Resultado: ...

    @abc.abstractmethod
    def rotar_interna(self, nombre: str, aplicar: bool, clave: str, por: str = "") -> tuple: ...  # (Resultado, plan)
    # `por`: quien firma la operación en el diario (la web pasa «login@web»). Vacío: el del CLI.

    @abc.abstractmethod
    def reanudar(self, clave: str) -> Resultado: ...

    @abc.abstractmethod
    def quitar_del_vault(self, nombre: str, seccion: str, clave: str) -> Resultado: ...

    @abc.abstractmethod
    def revelar(self, nombre: str, seccion: str, clave: str) -> bytearray: ...

    @abc.abstractmethod
    def destinatarios(self) -> list: ...             # 0.14.0: las claves públicas que abren el vault de servicios. Sin descifrar; [] si no se sabe

    @abc.abstractmethod
    def entornos(self) -> dict | None: ...           # 0.8.4: {"rutas", "por_maquina" (0.8.14), "destinatarios"} sin descifrar; None si no hay

    @abc.abstractmethod
    def revelar_entorno(self, ruta: str, clave: str, maquina: str | None = None) -> bytearray: ...

    @abc.abstractmethod
    def capturar(self, ct: int, clave: str, secretos: list | None = None) -> Resultado: ...
    # 0.9.7: con `secretos`, solo esas entradas del mapa (las demás del CT ni se capturan ni se comparan).

    @abc.abstractmethod
    def huella_captura(self, ct: int, ruta: str, var: str, seccion: str, tipo: str = "env_key") -> tuple: ...
    # (Resultado, {"ok", "huella", "longitud", "motivo"}): la huella CON PIMIENTA de la variable `var` del
    # .env `ruta` del CT. SOLO LECTURA; el valor nunca sale. Sin clave: no descifra nada.
    # 0.10.0: `tipo`, otra forma de leer (`adopcion.TIPOS_ALTA`); en las de fichero entero `var` va vacía.

    @abc.abstractmethod
    def comparar_maquina(self, ct) -> tuple: ...
    # 0.9.8 (Resultado, {"ok", "motivo", "secretos": [{nombre, seccion, tipo, ruta, var, estado, motivo, huella_nueva}]}):
    # cada secreto que se captura de `ct`, comparado con lo que hay allí ahora. estado: igual | distinta | fallo |
    # sin_huella. Solo lectura, sin clave: ningún valor sale, solo huellas con pimienta.

    @abc.abstractmethod
    def importar_env(self, ct, ruta: str, secretos: dict | None = None) -> tuple: ...
    # 0.7.2 (Resultado, dict): sin `secretos`, {"ok", "variables": [{nombre, gestionable, motivo}]} de un .env que ya
    # existe; con {VAR: secreto}, {"ok", "plantilla", "huellas": {VAR: huella con pimienta}}. Solo lectura, sin clave.

    @abc.abstractmethod
    def borrar_plantilla(self, servicio: str) -> None: ...
    # 0.7.2: deshace la plantilla recién creada de una importación que falló. Necesita el escritor.

    @abc.abstractmethod
    def nodo(self, accion: str, nodo: str, clave: str | None = None) -> Resultado: ...
    # 0.5, página «Nodos»: `comprobar` (solo lectura, sin clave) o `configurar` (firma y manda la configuración del
    # nodo; necesita la clave). El nodo tiene que estar conectado (boveda/nodos_conexion.py).

    @abc.abstractmethod
    # 0.7.4, «Darle acceso directo»: el nodo instala en su CT `guest` el receptor de la máquina `nombre`. JSON en
    # `texto` (receptor, clave_servidor); la web lo da de alta en «Destinos».

    @abc.abstractmethod
    def clave_entrada(self, accion: str) -> Resultado: ...
    # 0.7.3, página «Destinos»: rotar la clave con la que la bóveda entra en nodos y destinos
    # (motor/clave_entrada.py). `estado` (solo lectura) | `empezar` | `seguir` | `cancelar` (con el escritor). JSON en
    # `texto`: fase, huellas y cómo está cada sitio.

    @abc.abstractmethod
    def entregar_destino(self, nombre: str, indice: int, clave: str) -> Resultado: ...
    # Escribe UN destino con formato del secreto `nombre` (su posición `indice` en `destinos`). El valor
    # lo lee el proceso hijo del vault; la web no lo ve.

    @abc.abstractmethod
    def buscar_copias(self, nombre: str, clave: str) -> Resultado: ...

    # ── Rotación de modos que no son `interna` ni `externa` (paso 6a, B3) ─────
    @abc.abstractmethod
    def rotar_clave_bd(self, nombre: str, rol: str, aplicar: bool, clave: str) -> Resultado: ...
    # ALTER ROLE / SET PASSWORD (`rotar_clave_bd`). Ensayo: solo comprueba que la clave ACTUAL conecta.
    # Aplicar: el motor escribe el vault, cambia la clave, despliega, verifica y revierte si falla.

    @abc.abstractmethod
    def derivada_ensayo(self, nombre: str, clave: str) -> tuple: ...
    # (Resultado, info): solo lectura. info = {"ok", "herramienta", "usuario", "cts", "destinos", "motivo"}.

    @abc.abstractmethod
    def derivada_entregar(self, nombre: str, clave: str) -> tuple: ...
    # (Resultado, info): genera la contraseña y la deja en un fichero 0600 de /dev/shm. No cambia el
    # servidor. info = {"ok", "ruta", "motivo"}. La contraseña no sale por el texto.

    @abc.abstractmethod
    def derivada_aplicar(self, nombre: str, ruta: str, clave: str) -> Resultado: ...
    # Lee la contraseña de `ruta` (una entrega de la bóveda), la aplica y destruye `ruta` pase lo que pase.

    @abc.abstractmethod
    def derivada_cancelar(self, ruta: str) -> Resultado: ...
    # Destruye una entrega sin cambiar nada. Funciona aunque el motor esté desanclado.

    @abc.abstractmethod
    def marcar_bd(self, op: str, bd: str, huella: str, por: str) -> Resultado: ...
    # Marca como hecha una copia en base de datos de la operación `op`, con la huella del valor nuevo.
    # rc 0: la operación se cierra; 3: quedan otras copias; otro: no se marcó (el texto dice por qué).

    # ── git ──────────────────────────────────────────────────────────────────
    @abc.abstractmethod
    def commit(self, mensaje: str) -> Resultado: ...

    @abc.abstractmethod
    def subir(self) -> Resultado: ...
    # 0.6.0: al remoto que se eligió en «Repositorio» (boveda/remoto.py). Rechazado si el remoto va por delante.

    @abc.abstractmethod
    def traer(self) -> Resultado: ...
    # 0.6.0: lo nuevo del remoto, solo si avanza (fast-forward). Lo que no escribió esta bóveda queda por aceptar.

    # ── Escrituras del repo y un solo escritor ───────────────────────────────
    @abc.abstractmethod
    def escritor(self, quien: str) -> contextlib.AbstractContextManager: ...

    @abc.abstractmethod
    def editar_mapa(self, funcion) -> None: ...     # funcion(texto) -> texto; bajo escritor()

    @abc.abstractmethod
    def editar_plantilla(self, servicio: str, funcion, crear: bool = False) -> None: ...


def rutas_entornos(datos: dict) -> dict:
    """0.8.14: el fichero de ficheros enteros admite una clave de primer nivel por máquina (`"111": {ruta: valor}`)
    además del formato de la 0.8.4 (rutas sueltas, sin máquina). -> {"rutas": [sueltas], "por_maquina": {m: [rutas]}}."""
    sueltas, por = [], {}
    for k, v in datos.items():
        if k == "sops":
            continue
        if isinstance(v, dict):
            por[str(k)] = sorted(str(r) for r in v)
        else:
            sueltas.append(str(k))
    return {"rutas": sorted(sueltas), "por_maquina": dict(sorted(por.items()))}
