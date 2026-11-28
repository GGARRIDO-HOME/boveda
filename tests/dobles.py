"""Un destino en memoria para las pruebas del desplegador y de los escritores (paso 10.9).

Implementa las operaciones del motor (`boveda.conectores.operaciones.Operaciones`) con el estado de un CT
de juguete: ficheros, copias `.bak-<sello>`, contenedores, unidades, un cerrojo en el nodo. Devuelve lo que
devolvería el envoltorio (`orden_forzada.traducir` lo comprueba igual que en producción), y registra cada
llamada: operación, argumentos y, aparte, el contenido por stdin. Así una prueba puede decir qué se hizo, en
qué orden, y que ningún valor llegó a un argumento.

Nada de esto toca un nodo, un CT ni un servicio real.
"""
import hashlib

from boveda.conectores import operaciones as op


class Destino(op.Operaciones):
    def __init__(self, ficheros=None, dentro=None):
        self.ficheros = dict(ficheros or {})          # ruta -> bytes
        self.modos = {}                               # ruta -> modo (como queda tras escribir)
        self.dentro = dict(dentro or {})              # (contenedor, ruta) -> bytes
        self.cerrojo = None                           # quién lo tiene (str; "" = fichero de 0 bytes)
        self.llamadas = []                            # [(operación, [argumentos], contenido o None)]
        self.docker = True                            # hay Docker en el CT
        self.estados = [("app", "Up 3 minutes (healthy)")]
        self.secuencia_estados = []                   # respuestas de `contenedores`, primero estas
        self.reinicios = {"/app": 0}
        self.unidades = {}                            # unidad -> estado de systemctl (active, …)
        self.fallidas = []                            # unidades en fallo del CT
        self.compose = set()                          # directorios con docker-compose.yml
        self.prueba = "200"                           # código HTTP que devuelve la prueba funcional
        self.fallos = {}                              # operación -> ErrorOrden que lanza
        self.alterar_al_escribir = None               # fn(ruta, contenido) -> contenido: simula otro escritor

    # ── lugares ──────────────────────────────────────────────────────────────
    def lugar(self, ct) -> op.Lugar:
        return op.Lugar("nodo1", str(ct))

    # ── la operación: estado, registro y la forma de la respuesta ───────────
    def _correr(self, lugar, opn, args, entrada, tope):
        self.llamadas.append((opn, list(args), entrada))
        if opn in self.fallos:
            raise self.fallos[opn]
        if opn in ("leer", "leer_dentro"):
            return self._leer(opn, args)
        if opn in ("escribir", "escribir_dentro"):
            return self._escribir(opn, args, entrada)
        if opn == "recrear":
            if args[0] not in self.compose:
                raise op.NoExiste("el directorio no tiene docker-compose.yml")
            return b""
        if opn == "reiniciar":
            return b""
        if opn == "estado":
            return self.unidades.get(args[0], "inactive").encode()
        if opn == "en_fallo":
            return "".join(f"{u}\n" for u in self.fallidas).encode()
        if opn == "contenedores":
            return self._contenedores()
        if opn == "prueba_http":
            return str(self.prueba).encode()
        if opn == "postfix_recargar":
            return b""
        if opn == "cerrojo_tomar":
            if self.cerrojo is not None:
                raise op.CerrojoOcupado("el cerrojo lo tiene otro")
            self.cerrojo = args[0]
            return b""
        if opn == "cerrojo_leer":
            if self.cerrojo is None:
                raise op.NoExiste("no hay cerrojo")
            return f"{len(self.cerrojo)}\n{self.cerrojo}".encode()
        if opn == "cerrojo_soltar":
            if self.cerrojo and self.cerrojo != args[0]:
                raise op.CerrojoOcupado("el cerrojo es de otro despliegue")
            self.cerrojo = None
            return b""
        raise AssertionError(f"operación no prevista en el destino de juguete: {opn}")

    def _leer(self, opn, args):
        if opn == "leer":
            ruta = args[0]
            if ruta not in self.ficheros:
                raise op.NoExiste(f"no existe {ruta}")
            return self.ficheros[ruta]
        clave = (args[0], args[1])
        if clave not in self.dentro:
            raise op.NoExiste(f"no existe {args[1]} dentro de {args[0]}")
        return self.dentro[clave]

    def _escribir(self, opn, args, contenido):
        dentro = opn == "escribir_dentro"
        if dentro:
            cont, ruta, modo, previo, dueno, sello, _huella = args
            almacen, clave = self.dentro, (cont, ruta)
        else:
            ruta, modo, previo, dueno, sello, _huella = args
            almacen, clave = self.ficheros, ruta
        actual = almacen.get(clave)
        if previo == "nuevo":
            if actual is not None:
                raise op.CambioConcurrente("el fichero existe y se esperaba nuevo")
        elif actual is None or hashlib.sha256(actual).hexdigest() != previo:
            raise op.CambioConcurrente("el fichero cambió desde que se leyó")
        if actual is not None:
            almacen[(clave[0], f"{clave[1]}.bak-{sello}") if dentro else f"{clave}.bak-{sello}"] = actual
        if self.alterar_al_escribir:
            contenido = self.alterar_al_escribir(ruta, contenido)
        almacen[clave] = contenido
        if not dentro:
            self.modos[ruta] = modo if modo != "-" else self.modos.get(ruta, "0644")
        modo_real = (modo if modo != "-" else self.modos.get(ruta, "0644")).lstrip("0") or "0"
        return f"sha256 {hashlib.sha256(contenido).hexdigest()} {modo_real} root:root\n".encode()

    def _contenedores(self):
        if not self.docker:
            return b"SIN_DOCKER\n"
        if self.secuencia_estados:
            self.estados = self.secuencia_estados.pop(0)
        lineas = ["DOCKER"] + [f"{n}\t{s}" for n, s in self.estados]
        lineas += ["--REINICIOS--"] + [f"{n} {c}" for n, c in self.reinicios.items()]
        return ("\n".join(lineas) + "\n").encode()

    # ── para las aserciones ──────────────────────────────────────────────────
    def operaciones(self) -> list:
        """Los nombres de las operaciones, en orden."""
        return [o for o, _, _ in self.llamadas]

    def contenidos_enviados(self) -> list:
        return [e for _, _, e in self.llamadas if e is not None]

    def argumentos(self) -> list:
        return [a for _, args, _ in self.llamadas for a in args]
