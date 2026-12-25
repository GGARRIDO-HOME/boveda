"""0.9.10 · Auditoría de 2026-12: sobrantes del vault, avisos de versión, el mapa con claves repetidas y los guiones que
root ejecuta sobre carpetas de la bóveda."""
import pathlib
import re
import subprocess

import pytest

from boveda import avisos as AV
from boveda.motor import registro as R

RAIZ = pathlib.Path(__file__).resolve().parents[1]


# ── un valor sin mapa no se pisa ────────────────────────────────────────────────────────────────────

def test_nuevo_secreto_no_pisa_un_sobrante(abierto, doble):
    doble.vault["services"]["SOBRANTE"] = "valor-viejo"
    r = abierto.post("/secretos/nuevo", {"nombre": "sobrante", "seccion": "services", "modo": "externa",
                                         "valor": "valor-nuevo-largo"})
    assert r.status_code == 400 and "Sobrantes" in r.get_data(as_text=True)
    assert doble.vault["services"]["SOBRANTE"] == "valor-viejo" and "sobrante" not in doble.texto_mapa


# ── cambiar de versión avisa, buscar no ─────────────────────────────────────────────────────────────

def test_buscar_versiones_no_dice_que_se_instalo_nada():
    assert "versiones-actualizar" not in AV.DE_LA_AUDITORIA


def test_el_aviso_de_una_version_sale_antes_de_volver(tmp_path):
    enviados = []
    av = AV.Avisos(tmp_path, enviar=lambda c: enviados.append(c) or (True, ""))
    av.ruta.write_text('{"canales": [{"id": "a", "tipo": "webhook", "nombre": "x", "datos": {}, "comprobado": "si"}]}')
    av.avisar("version", "ana pidió instalar la versión v9.9.9 de la bóveda.", esperar=5)
    assert len(enviados) == 1, "sin esperar, el reinicio de la web mata el hilo antes de enviar"


# ── el mapa con una clave dos veces ─────────────────────────────────────────────────────────────────

def test_una_clave_repetida_en_el_mapa_se_encuentra():
    mapa = "services:\n  a:\n    destinos: [{ct: 1}]\n    nota: x\n    destinos: [{ct: 2}]\n  b: {rotacion: interna}\n"
    assert R.claves_repetidas(mapa) == [("services/a", "destinos", 3, 5)]
    assert R.claves_repetidas("a: 1\nb: [{c: 1}, {c: 2}]\n") == []


def test_diagnostico_ensena_la_clave_repetida(tmp_path, monkeypatch, capsys):
    """La salida del motor y lo que la web saca de ella: antes el motor lo decía y la web lo tiraba."""
    from boveda.motor import interpretes as I
    from boveda.motor.verificacion import coherencia as C
    (tmp_path / "ops").mkdir()
    (tmp_path / "ops/vault-mapa.yaml").write_text("services: {}\ninfrastructure:\n  a:\n    destinos: []\n    destinos: []\n")
    (tmp_path / "vault/sops").mkdir(parents=True)
    (tmp_path / "vault/sops/infrastructure.sops.yaml").write_text("a: x\n")
    monkeypatch.setenv("BOVEDA_DATOS", str(tmp_path))
    rc = C.main()
    d = I.coherencia(re.sub(r"\x1b\[[0-9;]*m", "", capsys.readouterr().out), rc)
    assert any("infrastructure/a tiene «destinos» dos veces" in a for a in d["avisos"]), d


def test_la_pagina_de_diagnostico_pinta_los_avisos(abierto, doble, monkeypatch):
    aviso = "en el mapa, infrastructure/a tiene «destinos» dos veces (líneas 1 y 2): solo vale la segunda. Júntalas."
    monkeypatch.setattr(doble, "coherencia", lambda clave=None: (None, {"ok": True, "lineas": [], "fallos": [],
                                                                        "avisos": [aviso]}))
    assert aviso in abierto.get("/salud").get_data(as_text=True)


# ── lo que root hace dentro de /var/lib/boveda, lo hace como boveda ─────────────────────────────────

def _funcion(nombre):
    texto = (RAIZ / "empaquetado/arranque-proxmox.sh").read_text()
    return re.search(rf"^{nombre}\(\) \{{.*?^\}}", texto, re.S | re.M).group(0)


@pytest.mark.parametrize("guion", ["instalar.sh", "arranque-proxmox.sh", "conectar-datos.sh"])
def test_root_no_cambia_duenos_dentro_de_la_carpeta_de_la_boveda(guion):
    texto = (RAIZ / "empaquetado" / guion).read_text()
    malas = [l for l in texto.splitlines() if re.search(r"^\s*(install -d|chown|chmod).*(\.ssh|SSHD|nodos-ofrecidos)", l)]
    assert not malas, malas


def test_la_oferta_de_un_nodo_no_sigue_un_enlace_plantado(tmp_path):
    ofrecidos = tmp_path / "var/lib/boveda/nodos-ofrecidos"
    ofrecidos.mkdir(parents=True)
    ajeno = tmp_path / "de-root"
    ajeno.write_text("intacto\n")
    (ofrecidos / ".pve.tmp").symlink_to(ajeno)
    (ofrecidos / "pve.json").symlink_to(ajeno)
    guion = 'runuser() { shift 3; "$@"; }\n' + _funcion("ct_oferta") + "\nct_oferta pve 192.0.2.10 ssh-ed25519 AAAA\n"
    r = subprocess.run(["bash", "-euc", guion], env={"PATH": "/usr/bin:/bin", "BOVEDA_RAIZ_CT": str(tmp_path)},
                       capture_output=True, text=True, timeout=20)
    assert r.returncode == 0, r.stderr
    assert ajeno.read_text() == "intacto\n"
    oferta = ofrecidos / "pve.json"
    assert not oferta.is_symlink() and '"host": "192.0.2.10"' in oferta.read_text()
    assert oferta.stat().st_mode & 0o777 == 0o600
