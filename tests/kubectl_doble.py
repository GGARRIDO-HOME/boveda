#!/usr/bin/env python3
"""Un `kubectl` de mentira para las pruebas: hace lo justo de lo que pide el receptor (conectores/orden_forzada.py), sobre un
clúster que es un fichero JSON. El fichero va donde iría el kubeconfig (`--kubeconfig`).

    {"rv": 1, "reloj": epoch, "secrets": {"tienda/api-env": objeto}, "cargas": [objeto…], "arranca": true, "error": ""}

`rollout restart` pone pods nuevos arrancados «ahora»; con `arranca: false`, se quedan en CrashLoopBackOff. Que se porta como
uno de verdad en lo que importa lo comprueba tests/test_kubernetes_real.py contra un k3s, en la CI."""
import json
import re
import sys
import time


def iso(e):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(e))


def morir(texto):
    print(texto, file=sys.stderr)
    sys.exit(1)


def pods_de(d, o, desde):
    """Los pods de una carga, recién arrancados."""
    m, tipo = o["metadata"], o["kind"]
    d["cargas"] = [p for p in d["cargas"] if not (p["kind"] == "Pod" and p["metadata"].get("de") == f"{tipo}/{m['name']}")]
    n = o["spec"].get("replicas", 1)
    dueno = {"kind": "ReplicaSet", "name": m["name"] + "-abc12"} if tipo == "Deployment" else {"kind": tipo, "name": m["name"]}
    for i in range(n):
        estado = {"running": {"startedAt": iso(desde)}} if d["arranca"] else {"waiting": {"reason": "CrashLoopBackOff"}}
        d["cargas"].append({"kind": "Pod", "metadata": {"name": f"{m['name']}-{i}", "namespace": m["namespace"], "de": f"{tipo}/{m['name']}",
                                                        "labels": {"pod-template-hash": "abc12"} if tipo == "Deployment" else {},
                                                        "ownerReferences": [{**dueno, "controller": True}]},
                            "spec": o["spec"]["template"]["spec"], "status": {"phase": "Running", "containerStatuses": [{"ready": d["arranca"], "state": estado}]}})
    listos = n if d["arranca"] else 0
    o["status"] = {"observedGeneration": m["generation"], "replicas": n, "updatedReplicas": n, "availableReplicas": listos,
                   "readyReplicas": listos, "currentRevision": "a", "updateRevision": "a", "desiredNumberScheduled": n,
                   "updatedNumberScheduled": n, "numberAvailable": listos}


def main(a):
    assert a[0] == "--kubeconfig" and a[2].startswith("--request-timeout="), a
    ruta, a = a[1], a[3:]
    with open(ruta + ".ordenes", "a") as f:
        f.write(json.dumps(a) + "\n")
    d = json.load(open(ruta))
    if d.get("error"):
        morir(d["error"])
    if a[:2] == ["get", "--raw"]:
        return print("{}")
    espacio = a[1] if a[0] == "-n" else ""
    a = a[2:] if espacio else a

    def guardar():
        d["rv"] += 1
        json.dump(d, open(ruta, "w"))

    if a[:2] == ["get", "secret"]:
        o = d["secrets"].get(f"{espacio}/{a[2]}")
        if o:
            assert "--show-managed-fields" in a
            print(json.dumps(o))
        return None
    if a[:2] == ["get", "secrets"]:
        espacio = a[a.index("-n") + 1] if "-n" in a else ""
        fuera = re.findall(r"type!=([^,]+)", " ".join(a))
        return print(json.dumps({"items": [o for k, o in d["secrets"].items() if o["type"] not in fuera
                                           and ("--all-namespaces" in a or k.startswith(espacio + "/"))]}))
    if a[:1] == ["get"]:
        return print(json.dumps({"items": [o for o in d["cargas"] if o["metadata"]["namespace"] == espacio]}))
    if a[0] == "create":
        o = json.load(sys.stdin)
        clave = f"{espacio}/{o['metadata']['name']}"
        if clave in d["secrets"]:
            morir("Error from server (AlreadyExists): secrets already exists")
        o["metadata"].update({"resourceVersion": str(d["rv"]), "creationTimestamp": iso(d["reloj"])})
        d["secrets"][clave] = o
        return guardar()
    if a[:2] == ["patch", "secret"]:
        assert a[a.index("--patch-file") + 1] == "/dev/stdin" and "--type=merge" in a
        o, p = d["secrets"][f"{espacio}/{a[2]}"], json.load(sys.stdin)
        if p["metadata"]["resourceVersion"] != o["metadata"]["resourceVersion"]:
            morir("Error from server (Conflict): the object has been modified")
        for k, v in p["data"].items():
            o["data"].pop(k, None) if v is None else o["data"].__setitem__(k, v)
        d["rv"] += 1
        o["metadata"].update({"resourceVersion": str(d["rv"]),
                              "managedFields": [{"time": iso(d["reloj"]), "fieldsV1": {"f:data": {}}}]})
        return guardar()
    if a[:2] == ["rollout", "restart"]:
        for c in a[2:]:
            o = next(o for o in d["cargas"] if f"{o['kind'].lower()}/{o['metadata']['name']}" == c)
            o["metadata"]["generation"] += 1
            d.setdefault("reinicios", []).append(c)
            pods_de(d, o, d["reloj"])
        return guardar()
    raise SystemExit(f"kubectl_doble: no sé hacer {a}")


if __name__ == "__main__":
    main(sys.argv[1:])
