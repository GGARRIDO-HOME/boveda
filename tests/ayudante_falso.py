"""Un ayudante FALSO para las pruebas de la web: el mismo protocolo (boveda/ayudante_protocolo.py) en un socket
Unix temporal, sin root ni systemd. Imita lo que hará el de verdad (fase A1) en lo que la web necesita:

- `comprobar_codigo` quema el código al acertarlo y también tras 5 fallos;
- `marcar_instalada` crea la marca (en la ruta que se le da);
- `estado` devuelve lo que se le configura (serve, funnel, versión verificada);
- `escribir_env` guarda los valores en memoria, solo para que la prueba los compruebe; `llamadas` solo
  guarda los NOMBRES de los argumentos, como el de verdad.
"""
import pathlib
import socket
import threading

from boveda import ayudante_protocolo as P

MAX_FALLOS = 5


class AyudanteFalso:
    def __init__(self, ruta: pathlib.Path, marca: pathlib.Path | None = None):
        self.ruta = str(ruta)
        self.marca = marca
        self.codigo_vigente: str | None = None
        self.fallos = 0
        self.serve = True
        self.funnel = False
        self.verificada = True
        self.env: dict = {}
        self.llamadas: list = []        # (verbo, nombres de argumentos): nunca valores
        self.reinicios = 0
        self.cuelga = False             # no contesta nunca
        self.respuesta_cruda: bytes | None = None
        self._parar = threading.Event()
        self._hilo = None
        self._srv = None

    # ── control desde la prueba ──────────────────────────────────────────────
    def emitir_codigo(self, codigo: str) -> None:
        self.codigo_vigente, self.fallos = codigo, 0

    def estado(self) -> dict:
        return {"instalada": bool(self.marca and self.marca.exists()), "codigo_vigente": self.codigo_vigente is not None,
                "boveda": {"activa": False},
                "tailscale": {"backend_state": "Running", "dns_name": "boveda.ts.net.", "serve": self.serve,
                              "funnel": self.funnel},
                "version": {"actual": "v0.3.0", "verificada": self.verificada}}

    # ── servidor ─────────────────────────────────────────────────────────────
    def __enter__(self):
        self._srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._srv.bind(self.ruta)
        self._srv.listen(8)
        self._srv.settimeout(0.1)
        self._hilo = threading.Thread(target=self._bucle, daemon=True)
        self._hilo.start()
        return self

    def __exit__(self, *_):
        self._parar.set()
        self._hilo.join(timeout=5)
        self._srv.close()
        pathlib.Path(self.ruta).unlink(missing_ok=True)

    def _bucle(self):
        while not self._parar.is_set():
            try:
                conn, _ = self._srv.accept()
            except (socket.timeout, OSError):
                continue
            with conn:
                conn.settimeout(5)
                self._atender(conn)

    def _atender(self, conn):
        datos = bytearray()
        try:
            while not datos.endswith(b"\n"):
                trozo = conn.recv(4096)
                if not trozo:
                    return
                datos += trozo
        except OSError:
            return
        if self.cuelga:
            self._parar.wait(10)
            return
        if self.respuesta_cruda is not None:
            conn.sendall(self.respuesta_cruda)
            return
        try:
            verbo, args = P.decodificar_peticion(bytes(datos))
        except P.ErrorProtocolo as e:
            conn.sendall(P.codificar_respuesta(False, error=str(e)))
            return
        self.llamadas.append((verbo, sorted(args)))
        conn.sendall(self._despachar(verbo, args))

    def _despachar(self, verbo: str, args: dict) -> bytes:
        if verbo == "estado":
            return P.codificar_respuesta(True, self.estado())
        if verbo == "comprobar_codigo":
            c = args["codigo"]
            if self.codigo_vigente is not None and c == self.codigo_vigente:
                self.codigo_vigente = None           # se quema al acertar
                return P.codificar_respuesta(True, {"valido": True})
            self.fallos += 1
            if self.fallos >= MAX_FALLOS:
                self.codigo_vigente = None           # se quema tras 5 fallos
            return P.codificar_respuesta(True, {"valido": False})
        if verbo == "escribir_env":
            self.env.update(args)
            return P.codificar_respuesta(True, {})
        if verbo == "marcar_instalada":
            if self.marca is None:
                return P.codificar_respuesta(False, error="no hay ruta de marca en la prueba")
            self.marca.parent.mkdir(parents=True, exist_ok=True)
            self.marca.write_text("instalada\n")
            return P.codificar_respuesta(True, {})
        if verbo == "reiniciar_boveda":
            self.reinicios += 1
            return P.codificar_respuesta(True, {})
        return P.codificar_respuesta(False, error=f"{verbo}: no lo hace el ayudante de prueba")
