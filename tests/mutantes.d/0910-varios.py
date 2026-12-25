"""0.9.10 · Mutantes de sobrantes, avisos de versión, mapa y guiones de root."""
MUTANTES = [
    ('0910: un secreto nuevo pisa un sobrante', 'boveda/app.py',
     '        _nombre_libre(nombre, motor().mapa())\n',
     '',
     'tests/test_0910_auditoria_varios.py::test_nuevo_secreto_no_pisa_un_sobrante'),
    ('0910: el aviso de versión muere con la web', 'boveda/avisos.py',
     '            if esperar:\n                hilo.join(esperar)',
     '            pass',
     'tests/test_0910_auditoria_varios.py::test_el_aviso_de_una_version_sale_antes_de_volver'),
    ('0910: una clave repetida en el mapa no se ve', 'boveda/motor/registro.py',
     '                if nombre in vistas:\n                    salida.append(',
     '                if False:\n                    salida.append(',
     'tests/test_0910_auditoria_varios.py::test_una_clave_repetida_en_el_mapa_se_encuentra'),
    ('0910: la oferta con un temporal de nombre fijo', 'empaquetado/arranque-proxmox.sh',
     't=$(mktemp "$1/.oferta.XXXXXX")',
     't="$1/.$2.tmp"',
     'tests/test_0910_auditoria_varios.py::test_la_oferta_de_un_nodo_no_sigue_un_enlace_plantado'),
]
