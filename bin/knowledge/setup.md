# Lab setup: everything needed to build the virtual DRA topology lab

*One file with the complete setup of the lab: environment, one-time bootstrap, the topology input, what `topo.py up`
generates (kind config, Helm values per node, DeviceClasses), the upstream driver it runs, and the commands. Every
config below is copied verbatim from `~/dra-lab` on 2026-11-24.*

## 1. Environment

| Item | Value |
|---|---|
| Machine | Windows 11 laptop, 16 GB RAM |
| Linux | WSL2 Ubuntu (user `sridhar`); `.wslconfig`: 10 GB RAM, 8 CPUs, 4 GB swap |
| Containers | Docker Desktop with WSL integration |
| Tools (pinned by `bootstrap.sh`) | kind v0.33.0, kubectl v1.37.0, helm v3.18.6, python3 + pyyaml (pytest in a git-ignored `.venv`, because Ubuntu 24.04 blocks system pip, PEP 668) |
| Cluster | kind `dra-lab`: 1 control plane + 5 workers, image `kindest/node:v1.37.0` (digest pinned in `topo.py`) |
| Feature gates | None set: DRA is GA in v1.37. Read live from apiserver metrics: ON = AdminAccess, PrioritizedList, DeviceTaints/TaintRules, ExtendedResource, ResourceClaimDeviceStatus, PartitionableDevices, ConsumableCapacity, DeviceBindingConditions, ResourceHealthStatus. OFF = DRAWorkloadResourceClaims, GenericWorkload, DRANodeAllocatableResources, DRAListTypeAttributes, DRAFractionalCapacityRange, DRADerivedAttributes |
| Driver | `kubernetes-sigs/dra-example-driver`, **unmodified**, commit ffdb2a372e3e913109e2b5b4b174f44992650779 (Mon Nov 2 16:47:53 2026 +0000), built locally as `local/dra-example-driver:lab` |

## 2. One-time bootstrap (tools + driver image)

Run once inside WSL with Docker running. Ends with `bootstrap complete`; the slow part is building the driver image.

`bootstrap.sh`

````bash
#!/usr/bin/env bash
# One-time prep (idempotent). Run inside WSL2 Ubuntu with Docker Desktop running.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
BIN="$HOME/.local/bin"; mkdir -p "$BIN"; export PATH="$BIN:$PATH"
need() { command -v "$1" >/dev/null 2>&1; }

docker info >/dev/null 2>&1 || { echo "Docker is not running. Start Docker Desktop first."; exit 1; }

# base packages
python3 -c 'import yaml' 2>/dev/null || sudo apt-get install -y python3-yaml
need git  || sudo apt-get install -y git
need make || sudo apt-get install -y make

# pinned tools: kind v0.33.0 ships the kindest/node:v1.37.0 image used by topo.py
need kind    || { curl -fsSLo "$BIN/kind" https://github.com/kubernetes-sigs/kind/releases/download/v0.33.0/kind-linux-amd64; chmod +x "$BIN/kind"; }
need kubectl || { curl -fsSLo "$BIN/kubectl" https://dl.k8s.io/release/v1.37.0/bin/linux/amd64/kubectl; chmod +x "$BIN/kubectl"; }
need helm    || { curl -fsSL https://get.helm.sh/helm-v3.18.6-linux-amd64.tar.gz | tar -xz -C /tmp linux-amd64/helm && mv /tmp/linux-amd64/helm "$BIN/helm"; }
kind version; kubectl version --client; helm version --short

# driver source (has the gpuPublishPCIeRoot / netPublishPCIeRoot / pcieRoots chart options)
[ -d "$HERE/dra-example-driver" ] || git clone --depth 1 https://github.com/kubernetes-sigs/dra-example-driver.git "$HERE/dra-example-driver"
( cd "$HERE/dra-example-driver"
  git log -1 --format='driver source: %h %ad'
  make -f deployments/container/Makefile build VERSION=lab IMAGE_NAME=local/dra-example-driver CONTAINER_TOOL=docker )
docker image inspect local/dra-example-driver:lab >/dev/null && echo "driver image OK: local/dra-example-driver:lab"

case ":$PATH:" in *":$BIN:"*) ;; *) echo 'Add to ~/.bashrc:  export PATH="$HOME/.local/bin:$PATH"';; esac
echo "bootstrap complete -> next: python3 topo.py plan"
````

## 3. The topology: the one file you edit

Each node gets two Helm releases of the real driver (`gpu-<node>` with the gpu profile, `nic-<node>` with the net
profile), each with its own driver name, so every node can have a different topology without patching the driver.

`topology.yaml`

````yaml
# THE FILE YOU EDIT.  Workflow:
#   python3 topo.py plan     offline preview: devices + what each scenario SHOULD give
#   python3 topo.py apply    push GPU/NIC changes into the running cluster (Helm upgrade)
#   python3 topo.py test     run the scenarios and compare against the preview
# Adding or removing NODES needs a new cluster:  python3 topo.py up --recreate
#
# gpus.count       number of mock GPUs on the node
# gpus.pcieRoots   round-robin: gpu-i sits on pcieRoots[i % len(pcieRoots)]
# gpus.partitions  N>0: every GPU is also published as N equal partitions plus a "full" device
# gpus.shareable   true: GPUs accept consumable-capacity requests (many claims share a GPU)
#                  (partitions and shareable cannot be combined in this lab)
# nics.count / nics.pcieRoots   mock NICs: a second device type that also publishes pcieRoot
#
# Fixed by the unpatched driver: every GPU is 80Gi / compute 100, model LATEST-GPU-MODEL,
# no NUMA or NVLink attribute (those need the driver patch - scenarios 1 and 4 are parked).
nodes:
  n1:   # training box: 8 GPUs over 2 roots (even GPUs on :00, odd on :80), NIC on :00
    gpus: {count: 8, pcieRoots: ["pci0000:00", "pci0000:80"]}
    nics: {count: 1, pcieRoots: ["pci0000:00"]}
  n2:   # dense box: 4 GPUs and a NIC all under one root
    gpus: {count: 4, pcieRoots: ["pci0000:00"]}
    nics: {count: 1, pcieRoots: ["pci0000:00"]}
  n3:   # spread box: 4 GPUs on 4 roots; 2 NICs sitting on roots :80 and :90
    gpus: {count: 4, pcieRoots: ["pci0000:00", "pci0000:10", "pci0000:80", "pci0000:90"]}
    nics: {count: 2, pcieRoots: ["pci0000:80", "pci0000:90"]}
  n4:   # inference box: 2 GPUs, each split into 4 x 20Gi partitions
    gpus: {count: 2, pcieRoots: ["pci0000:00"], partitions: 4}
  n5:   # shared box: ONE 80Gi GPU that many small claims can share
    gpus: {count: 1, pcieRoots: ["pci0000:00"], shareable: true}
````

| Node | Mode | Devices | Why it exists |
|---|---|---|---|
| n1 | plain | 8 GPUs: even on :00, odd on :80; NIC on :00 | Two roots: first fit splits jobs across them |
| n2 | plain | 4 GPUs + NIC, all on :00 | Ideal co-location box |
| n3 | plain | One GPU per root (:00 :10 :80 :90); NICs on :80, :90 | Worst case for multi-GPU locality |
| n4 | partitioned | 2 GPUs x 4 x 20Gi partitions (+ `gpu-i-full`) | Right-sized slices (KEP-4815) |
| n5 | shareable | 1 GPU, 80Gi / compute 100, consumable | GPU sharing (KEP-5075) |

**Totals:** 31 published devices; 8 driver pods (5 GPU releases + 3 NIC releases; n4 and n5 have no NIC).
**Fixed by the unpatched driver:** every GPU is 80Gi / compute 100, model `LATEST-GPU-MODEL`; the only topology
attribute is `resource.kubernetes.io/pcieRoot`.

## 4. What `python3 topo.py up` does and generates

1. Writes `build/kind.yaml` and creates the cluster (`kind create cluster --name dra-lab --image <pinned> --wait 5m`).
2. Labels the workers `lab-node=n1..n5` (in name order).
3. Loads `local/dra-example-driver:lab` and `busybox:1.36` into kind; checks that `resource.k8s.io/v1` is served.
4. `topo.py apply`: writes one Helm values file per release (below) and runs
   `helm upgrade -i <release> dra-example-driver/deployments/helm/dra-example-driver -n dra-example-driver --create-namespace -f <values> --wait --timeout 4m`
   (4 in parallel); removes releases no longer in `topology.yaml`.
5. Creates the four DeviceClasses (section 4.3).
6. Polls until the live ResourceSlices match what `topology.yaml` predicts, then prints
   `OK: 31 devices published and match topology.yaml`.

### 4.1 Generated kind config

`build/kind.yaml`

````yaml
apiVersion: kind.x-k8s.io/v1alpha4
kind: Cluster
nodes:
- role: control-plane
- &id001
  role: worker
- *id001
- *id001
- *id001
- *id001
````

### 4.2 Generated Helm values (one file per driver release)

`build/values-gpu-n1.yaml`

````yaml
deviceProfile: gpu
driverName: gpu-n1.example.com
gpuAllowMultipleAllocations: false
gpuPublishPCIeRoot: true
image:
  pullPolicy: IfNotPresent
  repository: local/dra-example-driver
  tag: lab
kubeletPlugin:
  deviceHealth: false
  gpuPartitions: 0
  nodeSelector:
    lab-node: n1
  numDevices: 8
pcieRoots: pci0000:00,pci0000:80
````

`build/values-gpu-n2.yaml`

````yaml
deviceProfile: gpu
driverName: gpu-n2.example.com
gpuAllowMultipleAllocations: false
gpuPublishPCIeRoot: true
image:
  pullPolicy: IfNotPresent
  repository: local/dra-example-driver
  tag: lab
kubeletPlugin:
  deviceHealth: false
  gpuPartitions: 0
  nodeSelector:
    lab-node: n2
  numDevices: 4
pcieRoots: pci0000:00
````

`build/values-gpu-n3.yaml`

````yaml
deviceProfile: gpu
driverName: gpu-n3.example.com
gpuAllowMultipleAllocations: false
gpuPublishPCIeRoot: true
image:
  pullPolicy: IfNotPresent
  repository: local/dra-example-driver
  tag: lab
kubeletPlugin:
  deviceHealth: false
  gpuPartitions: 0
  nodeSelector:
    lab-node: n3
  numDevices: 4
pcieRoots: pci0000:00,pci0000:10,pci0000:80,pci0000:90
````

`build/values-gpu-n4.yaml`

````yaml
deviceProfile: gpu
driverName: gpu-n4.example.com
gpuAllowMultipleAllocations: false
gpuPublishPCIeRoot: true
image:
  pullPolicy: IfNotPresent
  repository: local/dra-example-driver
  tag: lab
kubeletPlugin:
  deviceHealth: false
  gpuPartitions: 4
  nodeSelector:
    lab-node: n4
  numDevices: 2
pcieRoots: pci0000:00
````

`build/values-gpu-n5.yaml`

````yaml
deviceProfile: gpu
driverName: gpu-n5.example.com
gpuAllowMultipleAllocations: true
gpuPublishPCIeRoot: true
image:
  pullPolicy: IfNotPresent
  repository: local/dra-example-driver
  tag: lab
kubeletPlugin:
  deviceHealth: false
  gpuPartitions: 0
  nodeSelector:
    lab-node: n5
  numDevices: 1
pcieRoots: pci0000:00
````

`build/values-nic-n1.yaml`

````yaml
deviceProfile: net
driverName: nic-n1.example.com
image:
  pullPolicy: IfNotPresent
  repository: local/dra-example-driver
  tag: lab
kubeletPlugin:
  deviceHealth: false
  nodeSelector:
    lab-node: n1
  numDevices: 1
netPublishPCIeRoot: true
pcieRoots: pci0000:00
````

`build/values-nic-n2.yaml`

````yaml
deviceProfile: net
driverName: nic-n2.example.com
image:
  pullPolicy: IfNotPresent
  repository: local/dra-example-driver
  tag: lab
kubeletPlugin:
  deviceHealth: false
  nodeSelector:
    lab-node: n2
  numDevices: 1
netPublishPCIeRoot: true
pcieRoots: pci0000:00
````

`build/values-nic-n3.yaml`

````yaml
deviceProfile: net
driverName: nic-n3.example.com
image:
  pullPolicy: IfNotPresent
  repository: local/dra-example-driver
  tag: lab
kubeletPlugin:
  deviceHealth: false
  nodeSelector:
    lab-node: n3
  numDevices: 2
netPublishPCIeRoot: true
pcieRoots: pci0000:80,pci0000:90
````

### 4.3 DeviceClasses created by `topo.py` (device kinds = groups of drivers)

````yaml
apiVersion: resource.k8s.io/v1
kind: DeviceClass
metadata: {name: topo-gpu}            # whole GPUs on the plain nodes
spec:
  selectors:
  - cel: {expression: "device.driver in ['gpu-n1.example.com', 'gpu-n2.example.com', 'gpu-n3.example.com']"}
---
apiVersion: resource.k8s.io/v1
kind: DeviceClass
metadata: {name: topo-nic}            # NICs
spec:
  selectors:
  - cel: {expression: "device.driver in ['nic-n1.example.com', 'nic-n2.example.com', 'nic-n3.example.com']"}
---
apiVersion: resource.k8s.io/v1
kind: DeviceClass
metadata: {name: topo-part}           # partitioned GPUs (n4)
spec:
  selectors:
  - cel: {expression: "device.driver in ['gpu-n4.example.com']"}
---
apiVersion: resource.k8s.io/v1
kind: DeviceClass
metadata: {name: topo-share}          # consumable-capacity GPU (n5)
spec:
  selectors:
  - cel: {expression: "device.driver in ['gpu-n5.example.com']"}
````

## 5. The upstream driver: how topology and device injection work

**Topology path:** Helm `pcieRoots: "pci0000:00,pci0000:80"` -> env `PCIE_ROOTS` -> flag `--pcie-roots` ->
`helpers.TopologyAttributesForDeviceIndex(index, roots)` gives device i the root `roots[i % len(roots)]` as the
standard attribute `resource.kubernetes.io/pcieRoot`. Partitions and `-full` devices inherit their GPU's root. The
standard name is what lets `matchAttribute` compare a GPU from one driver with a NIC from another.

{fence("dra-example-driver/internal/profiles/helpers/pcie_topology.go", "go")}
**Device injection** (what every test checks inside the container): each allocated GPU becomes `GPU_DEVICE_<id>=gpu-<id>`
plus sharing / memory / compute variables:

{lines(gpu, g0, g0 + 60)}
The CDI handler adds `<CLASS>_DEVICE_<NAME>_RESOURCE_CLAIM=<claim uid>` and `DRA_ADMIN_ACCESS=true|false`:

{lines(cdi, c0, c0 + 30)}
**Chart options** (the ones the lab sets: `deviceProfile`, `driverName`, `gpuPublishPCIeRoot`, `netPublishPCIeRoot`,
`pcieRoots`, `gpuAllowMultipleAllocations`, `kubeletPlugin.numDevices`, `kubeletPlugin.gpuPartitions`,
`kubeletPlugin.deviceHealth`, `kubeletPlugin.nodeSelector`, `image`):

{fence("dra-example-driver/deployments/helm/dra-example-driver/values.yaml", "yaml")}
## 6. Commands

````bash
# inside WSL
cd ~/dra-lab
./bootstrap.sh                      # once: tools + driver image (needs network)
python3 topo.py selftest            # offline sanity -> "selftest: all good"
python3 topo.py plan                # topology + expected result of every scenario
python3 topo.py up                  # cluster + 8 driver releases + DeviceClasses -> "OK: 31 devices published ..."
python3 topo.py status              # nodes, 8 driver pods Running, "ResourceSlices vs topology.yaml: MATCH"
python3 topo.py apply               # after editing GPUs/NICs in topology.yaml (Helm upgrade, no rebuild)
python3 topo.py up --recreate       # after adding or removing nodes
python3 topo.py down                # delete the cluster
````

## 7. Repository ignore rules

{fence(".gitignore")}
## 8. Troubleshooting

| Symptom | Fix |
|---|---|
| `Docker is not running` / `connection refused` | Start Docker Desktop, enable WSL integration, wait a minute, `python3 topo.py status` |
| Driver pod `ImagePullBackOff` | `kind load docker-image local/dra-example-driver:lab --name dra-lab` |
| Slices do not match | `kubectl -n dra-example-driver logs ds/gpu-n1-dra-example-driver --all-containers`; then `python3 topo.py apply` |
| `bootstrap.sh` / pulls fail (DNS) | WSL DNS timed out on 2026-11-22 (proxy.golang.org via 1.1.1.1): fix `/etc/resolv.conf` / `/etc/wsl.conf` first |
| Scripts fail with `\r` or permission denied | Run git inside WSL; `sed -i 's/\r$//' <file>`; `chmod +x` (Windows git over `\\wsl.localhost` shows false mode changes) |
| Out of memory | Remove nodes from `topology.yaml` and `python3 topo.py up --recreate`, or raise `.wslconfig` memory |
