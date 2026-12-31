# Icebrewer in Docker

[Korean](docker.ko.md)

Each release publishes an amd64 and arm64 image as `ghcr.io/de-dobby/icebrewer`,
tagged with the version and `latest`. Use that name in place of `icebrewer:local`
below, or build the image yourself from a clean checkout with BuildKit. The image installs the wheel with
PostgreSQL, MySQL, S3, Avro, PDF and vector support. The base install includes psutil for memory
monitoring and keyring for OS secret storage. The embedding model is separate.
Build for your machine or add `--platform linux/arm64` or `--platform linux/amd64`.

```sh
docker build -t icebrewer:local .
mkdir my-project && cd my-project
cd -P .
ib() {
  docker run --rm -i --memory 3g --user "$(id -u):$(id -g)" \
    -v "$PWD:$PWD" -w "$PWD" icebrewer:local "$@"
}
ib init
ib verify shop_sales.yaml
ib run shop_sales.yaml
ib apply shop_sales.yaml
ib list
ib logs shop_sales
ib history demo.order_lines
ib lineage shop_sales.yaml
```

The entry point is `icebrewer`. Put Docker flags before the image and CLI
arguments after it. Add `-e ICEBREWER_LANG=ko` or use `ib --lang ko list`.
Run `ib run shop_sales.yaml` again. The example upserts `demo.order_lines` by `order_id` and checks for unique IDs. Use `ib apply shop_sales.yaml` to register the job for `list`.
The container exits with the CLI status. Use Ctrl+C in the foreground
or `docker stop` with the container name.

## Memory

Start with a **3 GiB container** for the examples and small local jobs.
Docker's `--memory 3g` before the image gives Icebrewer an automatic
budget of 2.1 GiB, which all jobs of the container share, one at a time.
Without a container limit on Docker Desktop or Colima, the budget starts at
25% of the Linux VM's RAM. `ib memory` and **Memory limit** in the editor show
the detected total and change the choice.

Every container has a line of its own. Containers which run jobs on one machine
share it when they mount the same folder and set
[`ICEBREWER_SHARED`](guide.md#waiting-for-a-turn) to it. Each then still has
its own Docker limit.

To set a lower process budget for a run, use `ib run shop_sales.yaml --memory 2GiB`.
This CLI option takes precedence over `ICEBREWER_MEMORY`, then the saved
project setting. With Docker, pass `-e ICEBREWER_MEMORY=2GiB`
before the image. Values above the detected total are rejected.

Icebrewer samples process memory. A large native allocation may cause a
kernel kill before the next check. Leave headroom, especially for vectors
and large joins. Check the peak in `ib logs shop_sales` and increase the
container size if needed. See [memory limits](guide.md#memory-limit).

## Change history

The image holds Git, so saving keeps the [change history](changes.md) with any
`--user`, also one without a name or a home folder. Records are made under the
name Icebrewer, since the container has none of your Git settings, unless the
repository itself names an author.

A mounted project folder often belongs to another user than the one of the
container. The image therefore tells Git to trust every repository it can read
(`safe.directory`). Mount only projects you trust.

The image has no SSH program and none of your sign-ins, so it cannot send to or
receive from an SSH address. Run `icebrewer changes send` on your computer, or
use Git there.

## Sharing a project

**Keep the same physical absolute path on both sides.** The SQLite catalog
points to absolute Iceberg paths. In a new shell, return to the project
with `cd -P` and define the function again. Share the directory with the
Docker VM. Mount additional input folders at their original paths too.
Mounting at `/work` or moving the folder can break existing tables or
leave them pointing to the original files. Restore the original mount
before retrying. Keep the whole project including `.icebrewer` together.

On Rocky Linux with SELinux enforcing, use `-v "$PWD:$PWD:Z"` only for a dedicated project directory private to one container. For a project directory shared by several containers, use `:z`. Both options change labels on the host. Never use either on your home directory or a system directory.

The default UID is 10001. On Linux and macOS use the numeric user and
group above to write as yourself. Check directory ownership and permissions
if the mount is unwritable. For read-only verification use
`-v "${PWD}:${PWD}:ro"`. Runs and job edits need write access.

If a shared folder keeps showing both stale file contents and stale metadata through every check, Icebrewer cannot detect the change, so wait for host edits to appear in the container before loading or resuming.

**Avoid simultaneous host and VM access.** In a macOS Colima test the two
kernels granted the same advisory lock. This version also creates an
exclusive `.icebrewer/locks/JOB.owner` marker, blocking the same job across
macOS and Linux. Use this version on both sides. It assumes a single Linux
kernel and one local filesystem with atomic hard link creation. Older
versions, multiple VMs, network drives and different jobs accessing the
same tables are unsafe. SQLite locks may also be independent.

After a kill, run `ib logs shop_sales` on the same side first. It can reclaim
the marker and mark a running record interrupted. If a foreign
marker remains, stop all users of the project, verify the job has ended
on both sides and remove only its stale `.owner` file. Check table history
before retrying. A commit may already have succeeded.

## Editor

```sh
docker run --rm -it --memory 3g --user "$(id -u):$(id -g)" \
  -v "$PWD:$PWD" -w "$PWD" -p 127.0.0.1:18990:8765 \
  icebrewer:local ui shop_sales.yaml --publish-port 18990
```

Open [the editor](http://127.0.0.1:18990/). Use the numeric address.
`--publish-port` takes the browser port and binds all container IPv4
interfaces. The inner `--port` defaults to 8765. Without the option the
server still binds only container loopback.

**Choose…** on a File step lists folders the container account can read. Of
your computer it shows only the folders you mounted, along with the image's own
files. Mount a data folder at its original path to choose from it.

**Sign-in is on.** Sign in as `admin` with `icebrewer-admin` and choose a
password of your own; see [sign-in and permissions](sign-in.md). Keep
`127.0.0.1` in the publish rule: without it anyone on the network can reach the
editor, and the documented password opens a new project. To run without
sign-in, add `--no-sign-in` after `ui`; then whoever reaches the port can read
data and run jobs with your credentials.

This container has no crontab, so it does not start
[schedules](schedule.md#in-a-container) by itself. Run a second one beside it,
from the same project folder, and share `/tmp` so that the editor sees and stops
a scheduled run:

```sh
docker run -d --name icebrewer-scheduler --restart unless-stopped --memory 3g \
  --user "$(id -u):$(id -g)" -v "$PWD:$PWD" -w "$PWD" -v icebrewer-line:/tmp \
  -e XDG_CONFIG_HOME="$PWD/.icebrewer/config" \
  icebrewer:local schedule run
```

Add `-v icebrewer-line:/tmp -e XDG_CONFIG_HOME="$PWD/.icebrewer/config"` to the
editor's command too. Settings and secrets which runs need, such as connection
variables, go to both. `docker stop icebrewer-scheduler` ends it, and stops a
run which is going; the next start runs it again.

To open the editor to others, use [`--url`](sign-in.md#the-first-password-on-a-server)
with `--host 0.0.0.0` behind a proxy with HTTPS, instead of `--publish-port`.

## Cache, credentials and connections

Create a dedicated writable cache and mount it when embedding or searching.
The first run downloads the pinned model unless already cached. See
[vector search](vectors.md) for the example table.

```sh
mkdir -p "$HOME/.cache/icebrewer"
docker run --rm --memory 3g --user "$(id -u):$(id -g)" \
  -v "$PWD:$PWD" -w "$PWD" \
  -v "$HOME/.cache/icebrewer:/home/icebrewer/.cache/icebrewer" \
  icebrewer:local search help.documents "return policy"
```

A container normally has no unlocked OS secret store. [Connections](connections.md)
can still list and test environment connections. Do not mount the host keychain.

Set secrets outside the checkout and image. Pass exported variables by
name, for example `-e ICEBREWER_CONNECTION_SHOP_DB` before the image
and `test-connection shop_db` after it. Docker administrators can inspect
the environment. For a [REST catalog](catalog.md), pass
`-e ICEBREWER_CATALOG -e PYICEBERG_HOME=/home/icebrewer` and mount an
existing restricted profile with
`-v "$HOME/.pyiceberg.yaml:/home/icebrewer/.pyiceberg.yaml:ro"`.
Pass any required PyIceberg variables by name too. Avoid mounting your
entire home, the Docker socket or unrelated credentials.

Use `host.docker.internal` to reach the host on Colima or Docker Desktop.
On native Linux add `--add-host=host.docker.internal:host-gateway` if needed.
The database must accept the container's source address. A Linux host
service bound only to loopback may be unreachable. For a sibling service
join its private network with `--network NAME` and use its service name
and internal port. The client and catalog must both reach object storage.
Use [verified TLS](database.md) and least-privilege accounts.

## Compose and external schedules

From the project, set `GUIDES` to the checkout's docs directory. Use
[the editor with its schedules](compose.editor.yaml) or have cron or another scheduler
invoke the [one-shot job](compose.run.yaml) with the same environment
as above. It runs `shop_sales.yaml`, which is safe to repeat; put your own
repeatable job in its `command`. The examples cap Docker memory at 3 GiB
and pass through `ICEBREWER_MEMORY` if set.

```sh
export PROJECT="$(pwd -P)" RUN_AS="$(id -u):$(id -g)"
export GUIDES=/absolute/path/to/icebrewer/docs
docker compose -f "$GUIDES/compose.editor.yaml" up
# In the scheduler
docker compose -f "$GUIDES/compose.run.yaml" run --rm -T daily
```

### Airflow DockerOperator (untested)

Use a trusted Docker daemon with the same local image and project path.
Replace the numeric IDs with the project owner's IDs.

```python
from airflow.providers.docker.operators.docker import DockerOperator
from docker.types import Mount

project = "/srv/shop"
shop_sales = DockerOperator(
    task_id="shop_sales",
    image="icebrewer:local",
    command=["run", "shop_sales.yaml"],
    user="1000:1000",
    mem_limit="3g",
    environment={
        "ICEBREWER_MEMORY": "2GiB",
        # For Python steps in the project, see operations.md
        "ICEBREWER_PYTHON": "trust",
    },
    working_dir=project,
    mount_tmp_dir=False,
    mounts=[Mount(source=project, target=project, type="bind")],
)
```

## Kubernetes

[kubernetes.yaml](kubernetes.yaml) runs **one** editor with sign-in: a
Deployment with one pod, a volume for the project, the first password as a file
from a Secret, HTTPS at the Ingress and `/healthz` as the probe. Do not add
replicas: the accounts, jobs and local tables are files of one project folder.

The file sets `XDG_CONFIG_HOME` to a folder on the volume, so that the memory
choice outlives the pod. `/tmp` is an `emptyDir`: a job which needs more than its
memory writes there, so the root filesystem can be read-only.

The pod has a second container, `scheduler`, which runs `icebrewer schedule run`:
it starts the [schedules](schedule.md#in-a-container) saved in the editor. Both
containers have the same image, volume, settings and `/tmp`, so the editor sees
and stops a scheduled run. Each has a limit of 3 GiB, and runs still wait for one
another.

Before you apply it, push the image to a registry which your cluster reads and
put its name in the file, set your host name in place of `ice.example.com` (also
in `--url`), and set `--trusted-proxy` to the address range your Ingress
controller connects from. You need an Ingress controller and a certificate.

```sh
docker build -t icebrewer:local .
kubectl create secret generic icebrewer \
  --from-literal=first-password="$(python3 -c 'import secrets; print(secrets.token_urlsafe(18))')"
kubectl create secret tls icebrewer-tls --cert=tls.crt --key=tls.key
kubectl apply -f docs/kubernetes.yaml
kubectl rollout status deployment/icebrewer
kubectl get secret icebrewer -o jsonpath='{.data.first-password}' | base64 -d
kubectl exec deployment/icebrewer -- icebrewer users list
```

The last line but one prints the first password of `admin`. The last one works
once the accounts exist, which is as soon as the editor has started. A new pod
finds the same project on the volume. While a new pod starts, the address
answers `503` for a few seconds.

Keep the Secret `icebrewer`. The password in it is used only for a new project,
but the pod does not start without the Secret and its key `first-password`. If
the pod does not become ready, `kubectl describe pod -l app=icebrewer` names a
Secret or volume which is missing, and `kubectl logs deployment/icebrewer` says
why the editor stopped.

The Ingress controller has to pass on the address of the person. Where its
Service has `externalTrafficPolicy: Cluster`, the usual setting, k3s and others
put an address of the cluster in its place. Then the record shows that address
for everybody, and twenty wrong passwords from anywhere make everybody wait,
`admin` too. Set `externalTrafficPolicy: Local` on the Service of the
controller, in the way its own settings are kept.

We tried this file on a local k3s cluster (k3d) with its Traefik and a
self-signed certificate, also with a read-only root filesystem. We have not tried it on a managed cloud cluster, with
another Ingress controller, with a network drive as the volume, or with company
sign-in inside the cluster.
