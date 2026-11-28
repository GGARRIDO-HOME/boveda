# Mutantes de los fallos de la prueba de integración real (030-integracion). Misma forma que tests/mutantes.py: el
# texto a mutar aparece exactamente una vez en su fichero, y la prueba indicada tiene que fallar al mutarlo.
MUTANTES = [
    ("Ayudante: el fetch vuelve a leer el clon de la web con upload-pack (N-C3, 0.3.1)", "boveda/ayudante.py",
     '            paquete = self._copiar_bundle(etiqueta, tmp)\n',
     '            paquete = self.r.descargas\n',
     "tests/test_030_integracion.py::test_el_fetch_del_ayudante_trae_la_etiqueta_del_paquete_copiado"),
    ("Ayudante: reinicio sin pausa (la web no entrega su respuesta)", "boveda/ayudante.py",
     "        time.sleep(self.pausa_reinicio)\n", "",
     "tests/test_030_integracion.py::test_el_reinicio_espera_una_pausa_antes_de_parar_la_web"),
    ("Ayudante: tras instalar no sale (sigue con el código viejo)", "boveda/ayudante.py",
     "        self._reiniciar_boveda({})\n        self._salir_tras_responder = True\n        return {\"instalada\"",
     "        self._reiniciar_boveda({})\n        return {\"instalada\"",
     "tests/test_030_integracion.py::test_tras_un_cambio_de_version_el_ayudante_sale_despues_de_responder"),
    ("Ayudante: el bucle ignora la salida", "boveda/ayudante.py",
     "            if self._salir_tras_responder:\n                # Ya se contestó",
     "            if False:\n                # Ya se contestó",
     "tests/test_030_integracion.py::test_el_bucle_del_ayudante_termina_cuando_hay_que_salir"),
    ("Unidad del ayudante: Documentation sin URL", "empaquetado/boveda-ayudante.socket",
     "Documentation=https://github.com/GGARRIDO-HOME/boveda/blob/main/docs/INSTALADOR-WEB.md",
     "Documentation=https://github.com/GGARRIDO-HOME/boveda docs/INSTALADOR-WEB.md §2",
     "tests/test_030_integracion.py::test_las_unidades_del_ayudante_tienen_urls_validas_en_documentation"),
]
