# Mutantes de la 0.5.6: una carpeta de compose puede ser la propia raíz de los límites (CT 110 en /root/n8n-docker).
# Misma forma que tests/mutantes.py: (nombre, fichero, texto original, texto mutado, pruebas que tienen que fallar).
CF = "tests/test_configuracion_firmada.py::"

MUTANTES = [
    ("056: el compose no puede ser la propia raíz", "boveda/conectores/orden_forzada.py",
     '            dentro(d, f"CT {ct}, directorio", igual=True)', '            dentro(d, f"CT {ct}, directorio")',
     f"{CF}test_compose_que_es_la_propia_raiz_se_acepta"),
    ("056: «igual a la raíz» vale también para los ficheros", "boveda/conectores/orden_forzada.py",
     "    def dentro(ruta: str, donde: str, *, igual: bool = False) -> None:",
     "    def dentro(ruta: str, donde: str, *, igual: bool = True) -> None:",
     f"{CF}test_un_fichero_que_es_la_propia_raiz_se_rechaza"),
    ("056: igual a la raíz se compara como prefijo de cadena", "boveda/conectores/orden_forzada.py",
     "(igual and ruta == r)", "(igual and r.startswith(ruta))",
     f"{CF}test_compose_padre_de_la_raiz_se_rechaza"),
    ("056: el compose basta con que empiece como la raíz", "boveda/conectores/orden_forzada.py",
     "(igual and ruta == r)", "(igual and ruta.startswith(r))",
     f"{CF}test_compose_de_un_hermano_de_la_raiz_se_rechaza"),
]
