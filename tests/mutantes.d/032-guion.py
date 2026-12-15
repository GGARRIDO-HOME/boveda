# Mutantes de la 0.3.2 para el guion de arranque (032-guion): cada arreglo del ensayo del 18-11 tiene el suyo.
# Misma forma que tests/mutantes.py: (nombre, fichero, texto original, texto mutado, pruebas que tienen que fallar).
import pathlib
import re

G = "tests/test_032_guion.py::"
GU = "empaquetado/arranque-proxmox.sh"

# La etiqueta por defecto del guion es la versión del paquete: se lee de pyproject.toml para que el mutante
# no caduque en cada versión.
_VERSION = re.search(r'(?m)^version = "([^"]+)"', (pathlib.Path(__file__).resolve().parents[2] / "pyproject.toml").read_text()).group(1)

MUTANTES = [
    # ── 1. ct_sops escribía en una carpeta que ct_preparar crea después ──────────────────────────────────────────
    ("032-guion-1: ct_sops vuelve a escribir en /root/boveda-arranque/sops.tmp", GU,
     "  t=$(mktemp)\n", "  t=/root/boveda-arranque/sops.tmp\n",
     f"{G}test_ct_sops_instala_con_descarga_simulada_sin_carpeta_previa"),

    # ── 2. el PATH del CT no incluye /usr/local/bin (sops y boveda-ayudante) ─────────────────────────────────────
    ("032-guion-2: en_ct vuelve al PATH sin /usr/local/bin", GU,
     "ENTORNO_CT='export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin ",
     "ENTORNO_CT='export PATH=/usr/sbin:/usr/bin:/sbin:/bin ",
     f"{G}test_en_ct_lleva_el_path_completo_y_un_locale_que_existe {G}test_ct_codigo_llama_a_boveda_ayudante_y_toma_la_ultima_linea"),

    # ── 3. fetch sin refspec: pide HEAD y un bundle sin HEAD falla ───────────────────────────────────────────────
    ("032-guion-3: ct_actualizar vuelve a fetch --tags sin refspec", GU,
     "fetch --quiet \"$1\" '+refs/tags/*:refs/tags/*'", "fetch --quiet --tags \"$1\"",
     f"{G}test_ct_actualizar_trae_etiquetas_de_un_bundle_sin_head_y_se_repite {G}test_ct_verificar_sigue_comprobando_la_firma_tras_actualizar_con_bundle"),

    # ── 4. la etiqueta por defecto no es la del paquete ──────────────────────────────────────────────────────────
    ("032-guion-4: ETIQUETA por defecto vuelve a v0.3.0", GU,
     f"\nETIQUETA=v{_VERSION}\n", "\nETIQUETA=v0.3.0\n",
     f"{G}test_etiqueta_por_defecto_es_la_version_del_paquete"),

    # ── 5. git sin init.defaultBranch: el bundle sin HEAD imprime «hint:» ────────────────────────────────────────
    ("032-guion-5: ct_clonar sin init.defaultBranch=main", GU,
     "ct_clonar() { git -c init.defaultBranch=main clone", "ct_clonar() { git clone",
     f"{G}test_ct_clonar_desde_bundle_sin_head_no_muestra_avisos_de_git"),

    # ── 6. el locale heredado del nodo (en_US.UTF-8, sin generar en el CT) ───────────────────────────────────────
    ("032-guion-6: en_ct deja el locale del nodo (sin LC_ALL=C.UTF-8)", GU,
     " LANG=C.UTF-8 LC_ALL=C.UTF-8; unset BOVEDA_RAIZ_CT'", " unset BOVEDA_RAIZ_CT'",
     f"{G}test_en_ct_lleva_el_path_completo_y_un_locale_que_existe"),

    # ── 7. BOVEDA_RAIZ_CT del entorno del nodo llega al CT ───────────────────────────────────────────────────────
    ("032-guion-7: en_ct no quita BOVEDA_RAIZ_CT del entorno", GU,
     "; unset BOVEDA_RAIZ_CT'", "'",
     f"{G}test_en_ct_lleva_el_path_completo_y_un_locale_que_existe"),

    # ── 8. los errores del CT se tragan (ocultar errores reales no vale) ─────────────────────────────────────────
    ("032-guion-8: en_ct manda los errores del CT a /dev/null", GU,
     "    2> >(sin_control >&2) | sin_control", "    2>/dev/null | sin_control",
     f"{G}test_en_ct_lleva_el_path_completo_y_un_locale_que_existe"),
]
