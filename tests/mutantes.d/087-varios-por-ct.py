# Mutantes de la 0.8.7: varios programas en un CT (boveda/despliegues.py, boveda/motor/desplegador.py, boveda/app.py).
T = "tests/test_087_varios_por_ct.py::"
DP = "boveda/despliegues.py"
DS = "boveda/motor/desplegador.py"
AP = "boveda/app.py"

MUTANTES = [
    ("087: dos programas en el mismo fichero pasan", DP,
     '        if (e["ct"], env) in ficheros:', '        if False:',
     f"{T}test_dos_programas_en_el_mismo_fichero_no"),
    ("087: vuelven a valer dos principales", DP,
     '        elif e["ct"] in principal:', '        elif False:',
     f"{T}test_siguen_sin_valer_dos_principales_ni_secundarios_sueltos"),
    ("087: el desplegador solo ve el primer secundario", DS,
     '        dep.secundarios = list(secundarios.get(ct, []))', '        dep.secundarios = list(secundarios.get(ct, []))[:1]',
     f"{T}test_se_comparan_escriben_y_reinician_todos {T}test_reiniciar_uno_de_los_secundarios"),
    ("087: no se comparan los secundarios antes de escribir", DS,
     '            if texto2 is None or not self.diff_envs(texto2, self.ct, ruta2):\n                return 1\n'
     '            if _k8s(ruta2) and not self.mirar_kubernetes(svc2, ruta2, texto2):\n                return 1\n'
     '        if not aplicar and not previa:',
     '            pass\n        if not aplicar and not previa:',
     f"{T}test_se_comparan_escriben_y_reinician_todos {T}test_si_falla_el_ultimo_no_se_escribe_ninguno"),
    ("087: el nuevo programa no se marca secundario", AP,
     '        entrada = {**entrada, "secundario": True}', '        pass',
     f"{T}test_varios_programas_nuevos_en_un_ct {T}test_importar_un_segundo_fichero_de_la_misma_carpeta"),
    ("087: retirar el principal no asciende a nadie", AP,
     '        return MT.fijar_clave_despliegue(despues, del_ct[0], "secundario", None)', '        return despues',
     f"{T}test_retirar_el_principal_asciende_al_primer_secundario"),
    ("087: el nombre propuesto repite el del programa", AP,
     '                svc = f"{svc}-{fichero}"[:64]', '                pass',
     f"{T}test_importar_un_segundo_fichero_de_la_misma_carpeta"),
]
