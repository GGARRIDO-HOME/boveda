# Mutantes de la 0.5.2: el guion de una VM por stdin (prueba real en nodo5: un argumento largo tumba `qm guest exec`),
# el motivo del nodo en el error del cliente y las copias de la bóveda fuera de «Buscar». Misma forma que
# tests/mutantes.py.
V = "tests/test_050_orden_vm.py::"
W = "tests/test_050_web_inventario.py::"
OF = "boveda/conectores/orden_forzada.py"

MUTANTES = [
    ("052: el guion de la VM vuelve a ir como argumento", OF,
     '        interior = docker + ["sh", "-c", ARRANQUE_VM, "_", str(len(guion_vm(guion))), *args]',
     '        interior = docker + ["sh", "-c", guion, "_", *args]',
     f"{V}test_en_una_vm_ningun_argumento_largo_y_el_guion_por_stdin {V}test_escribir_y_leer_en_una_vm_va_por_qm_guest_exec"),
    ("052: el arranque ejecuta un guion cortado", OF,
     ' && [ "$(( $(printf %s "$g" | wc -c) ))" -eq "$1" ]',
     '',
     f"{V}test_el_arranque_de_la_vm_no_ejecuta_un_guion_cortado"),
    ("052: el guion no se pone delante de la entrada", OF,
     '        entrada = guion_vm(guion) + (entrada or b"")',
     '        entrada = entrada',
     f"{V}test_escribir_y_leer_en_una_vm_va_por_qm_guest_exec"),
    ("052: el motivo del nodo se pierde", "boveda/conectores/operaciones.py",
     '        if linea.startswith("orden forzada: "):',
     '        if False:',
     f"{V}test_el_error_del_cliente_lleva_el_motivo_del_nodo"),
    ("052: el motivo del nodo sin limpiar", "boveda/conectores/operaciones.py",
     '            return " ".join(limpia.split())[:160]',
     '            return linea[len("orden forzada: "):]',
     f"{V}test_el_error_del_cliente_lleva_el_motivo_del_nodo"),
    ("052: Buscar ofrece las copias de la bóveda", "boveda/app.py",
     '                       and not COPIA_BOVEDA.search(f[0])\n',
     '',
     f"{W}test_buscar_no_ofrece_las_copias_que_deja_la_boveda"),
]
