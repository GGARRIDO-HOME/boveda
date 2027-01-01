# Servicios en Kubernetes (k3s)

Desde la 0.15.0. Para la bóveda, **un `Secret` es el `.env` de un servicio**: se importa, se le ponen y quitan claves, se rota y se
retira igual que un `.env` de un contenedor. No importa cómo despliegues: a mano, con Helm o desde git.

La bóveda entra por SSH en la máquina que tiene `kubectl` (en k3s, el servidor), con su clave y el receptor de siempre. No entra en
los contenedores: Kubernetes los borra y los crea de nuevo, y lo escrito dentro se pierde. Cambia el `Secret` y reinicia lo que lo usa.

## Conectar el servidor

En la web, **Destinos → Añadir un destino**, en modo restringido, y en «Kubernetes» los espacios de nombres de tus servicios
(`tienda, blog`) o `todos`. Las carpetas pueden quedar vacías. La línea que da la bóveda se pega en el servidor, como root.

- Coge el kubeconfig de k3s, RKE2 o kubeadm. Si está en otro sitio, dilo en su campo.
- El alta comprueba que el clúster contesta. Si no, no instala nada.
- Los espacios del sistema (`kube-…`) no se pueden dar, ni con `todos`.
- Otra alta **suma** espacios. Para quitar uno, edita `/etc/boveda/orden-forzada-limites.json` en el servidor.

Con varios servidores de k3s, da de alta uno: los `Secret` son del clúster. Si ese cae, da de alta otro **con el mismo nombre**.

## Importar lo que ya hay

En la página de la máquina, **Añadir servicio › Buscar en la máquina** enseña los `Secret` de esos espacios, con los nombres de sus claves y sin ningún valor.
**Importar** los guarda cifrados. Todas las claves vienen marcadas como secreto. No cambia nada en el clúster: al acabar enseña lo que
escribiría una entrega, que tiene que salir sin cambios.

Para uno nuevo, **Nuevo servicio** con el fichero `/kubernetes/ESPACIO/SECRET`. Si no existe, se crea al entregar.

En el registro:

```yaml
despliegues:
  api: {ct: k3s1, env: /kubernetes/tienda/api-env, reinicio: kubernetes}
services:
  api_db:
    rotacion: interna
    destinos:
    - {ct: k3s1, servicio: api, var: DB_PASSWORD}
    - {ct: k3s1, servicio: api, var: DATABASE_URL, plantilla: "postgres://api:{}@db/api"}
```

`k3s1` es el nombre de la máquina en «Destinos». La plantilla del servicio es la de siempre:

```sh
DB_PASSWORD=${SECRET:api_db}
DATABASE_URL=postgres://api:${SECRET:api_db}@db/api
```

## Qué pasa al entregar o rotar

1. Se compara con lo que hay. **Lo que no cambia ni se escribe ni se reinicia**, aunque el clúster tenga más servicios.
2. Se guarda una copia de lo anterior en el servidor (solo root, las dos últimas) y se cambian las claves que cambian.
3. Se reinician los Deployment, StatefulSet y DaemonSet de ese espacio que usan el `Secret`: por `envFrom`, por una variable o
   montado como fichero. Con `reinicio: ninguno`, no.
4. Se espera hasta 3 minutos a que arranquen con el valor nuevo. Si uno no arranca, dice cuál y por qué (`CrashLoopBackOff`…), y da
   la orden para volver atrás.

Si alguien cambió el `Secret` mientras tanto, no se escribe nada.

## Lo que no toca

| Qué | Qué hace |
|---|---|
| Un `Secret` que crea otro recurso (External Secrets, Sealed Secrets…) o inmutable | Se niega y dice de quién es |
| Uno que puso Helm, Argo CD, Flux o `kubectl apply` | Lo cambia, y avisa: **si esa herramienta aún tiene el valor viejo, lo repondrá al desplegar** |
| Una clave que no cabe en un `.env` (un binario, o un nombre que empieza por cifra) | La deja como está y la nombra |
| Una clave que un pod necesita para arrancar | No la quita, y dice qué servicio la pide, hasta que deje de pedirla |
| Un servicio que ya estaba caído | Lo dice al simular y al aplicar. No frena la entrega de los demás |
| Pods sueltos, despliegues en pausa y otros tipos de recurso | Avisa de que los reinicies tú |

**Si despliegas con Helm o desde git,** los valores tienen que vivir en un solo sitio. Lo más sencillo: que el chart use un `Secret` que
ya existe (`existingSecret` en muchos) y que ese lo lleve la bóveda.

## Qué puede hacer quien robe la clave de la bóveda

En ese servidor, desde la IP de la bóveda: leer los `Secret` de los espacios dados, escribir los que dice la configuración firmada y reiniciar lo
que los usa. Ni una shell, ni otros espacios, ni crear pods. El valor va siempre por la entrada estándar de `kubectl`, nunca en la
orden ni en el registro. El detalle, en [`ORDEN-FORZADA.md`](ORDEN-FORZADA.md).

## Lo que falta

- La contraseña de una base de datos que corre **dentro** del clúster: cambia el `Secret`, no el rol. Si la base está en una máquina o
  en un CT, los modos `postgres` y `mysql` funcionan como siempre.
- Kubernetes detrás de un nodo de Proxmox, sin SSH: da de alta la VM como destino.
- Los agentes no proponen servicios de Kubernetes.
