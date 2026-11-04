# Manual testing guide: DRA ResourceClaims on the virtual topology lab

*Written for: you, running every step yourself, taking screenshots for the progress-review deck, with Claude chat helping if something differs. Every "You should see" below is real output from a dry run on 2026-11-04. Device names and node choices can differ slightly between runs; the notes say which differences are fine.*

## How to use this guide with Claude chat
1. Do the steps in order. Each step lists: **Run**, **You should see**, **Look at**, and 📸 **Screenshot**.
2. If your output differs, paste into Claude chat: the step number, the command, your full output, and the "You should see" block. Ask "why does this differ, and what should I check?"
3. Claude chat should also read `CLAUDE.md` (lab design, troubleshooting) and `docs/02-scoring-comparison.md` (scoring background).

**Screenshot tips:** use the Windows Snipping Tool (`Win + Shift + S`). Widen the terminal to at least 160 columns so table rows don't wrap. Name files by step, e.g. `05-s5b-allocation.png`.

---

## Part 0: Open the lab
**Run** (Windows Terminal, Ubuntu tab):
```bash
cd ~/dra-lab
kubectl config current-context
```
**You should see:** `kind-dra-lab`. Every `kubectl` command below then talks to the lab cluster.

> If the cluster is not running (e.g. after a reboot), start Docker Desktop, wait one minute, then run `python3 topo.py status`. If the nodes are missing, run `python3 topo.py up` (about 5 min).

---

## Part 1: Offline checks (no cluster needed)

### Step 1: Self-test
**Run:** `python3 topo.py selftest`

**You should see:** a list of `[ok] ...` lines, one per scenario: S5*, F*, A*, C*, B*, G* (generator, with `(golden = S5b)` on G1), SC* (scorer). The last line is **`selftest: all good`**.

**Look at:** the self-test computes the expected result of every scenario from `topology.yaml`. Nothing is hard-coded.

📸 **Screenshot 1:** the end of the output, showing the G* lines and `selftest: all good`.

### Step 2: The plan (topology + expected results)
**Run:** `python3 topo.py plan`

**You should see:**
```
VIRTUAL TOPOLOGY (what the unpatched driver will publish)
  n1: 8 GPU  [plain]
       pci0000:00: gpu-0 gpu-2 gpu-4 gpu-6
       pci0000:80: gpu-1 gpu-3 gpu-5 gpu-7
       pci0000:00: nic-0 (NIC)
  n2: 4 GPU  [plain] ...
EXPECTED RESULTS (an ideal allocator on an empty cluster)
  S5a  1 GPU + NIC on the same PCIe root
       -> 1/1 claims allocated, on n1/n2/n3 ...
```
📸 **Screenshot 2:** the VIRTUAL TOPOLOGY block (n1 to n5).

---

## Part 2: The cluster and what the driver publishes

### Step 3: Nodes and driver pods
**Run:**
```bash
python3 topo.py status
```
**You should see:**
- 6 nodes `Ready`. The workers are labelled `n1` to `n5` in the `LAB-NODE` column.
- **8** driver pods `Running`: `gpu-n1` to `gpu-n5` and `nic-n1` to `nic-n3`.
- The line **`ResourceSlices vs topology.yaml: MATCH`**.
- The DeviceClasses, including `topo-gpu`, `topo-nic`, `topo-part` and `topo-share`.

📸 **Screenshot 3:** the whole status output (it proves the virtual topology is live).

### Step 4: Look inside the ResourceSlices (the devices DRA sees)
**Run:**
```bash
kubectl get resourceslices -o custom-columns='DRIVER:.spec.driver,NODE:.spec.nodeName,DEVICES:.spec.devices[*].name'
kubectl get resourceslices -o jsonpath='{range .items[?(@.spec.driver=="gpu-n1.example.com")].spec.devices[*]}{.name}{"\t"}{.attributes.resource\.kubernetes\.io/pcieRoot.string}{"\t"}{.capacity.memory.value}{"\n"}{end}'
kubectl get deviceclass topo-gpu -o jsonpath='{.spec.selectors[0].cel.expression}{"\n"}'
```
**You should see:**
```
DRIVER               NODE              DEVICES
gpu-n1.example.com   dra-lab-worker    gpu-0,gpu-1,gpu-2,gpu-3,gpu-4,gpu-5,gpu-6,gpu-7
...
gpu-0   pci0000:00   80Gi
gpu-1   pci0000:80   80Gi
gpu-2   pci0000:00   80Gi      (even GPUs on :00, odd GPUs on :80)
...
device.driver in ['gpu-n1.example.com', 'gpu-n2.example.com', 'gpu-n3.example.com']
```
**Look at:** each GPU publishes its **PCIe root**. That attribute is all the topology-aware claims use.

📸 **Screenshot 4:** the n1 device/root/memory table.

---

## Part 3: Manual ResourceClaims (one at a time)
The YAML files are in `manual/`; regenerate them with `python3 manual/make_manual.py` if you change `topology.yaml`. Each file holds one claim plus one pod. The pod runs `env` so you can see what the driver injected.

**Before each step, clean up:** `kubectl delete pod,resourceclaim -l lab=manual`

Two helper commands used below:
```bash
# which devices a claim got
alloc() { kubectl get resourceclaim "$1" -o jsonpath='{range .status.allocation.devices.results[*]}{.request}{"  "}{.driver}{"  "}{.device}{"  "}{.consumedCapacity}{"\n"}{end}'; }
# the devices the container actually received
devenv() { kubectl logs "$1" | grep _DEVICE_ | sort; }
```
(Paste both lines once per terminal session.)

### Step 5: Topology-aware claim, 2 GPUs + NIC on the same PCIe root (S5b, slide scenarios 2 and 5)
**Run:**
```bash
cat manual/01-s5b-gpu-nic-same-root.yaml          # read the claim first
kubectl apply -f manual/01-s5b-gpu-nic-same-root.yaml
kubectl wait --for=condition=Ready pod/p-m-s5b-0 --timeout=120s
kubectl get pod p-m-s5b-0 -o wide
kubectl get resourceclaim m-s5b-0
alloc m-s5b-0
devenv p-m-s5b-0
kubectl get resourceclaim m-s5b-0 -o yaml | sed -n '/^status:/,$p'
```
**You should see:**
```
p-m-s5b-0   1/1   Running   ...   dra-lab-worker2          (worker = n1 or n2 is fine)
m-s5b-0     allocated,reserved
gpus  gpu-n2.example.com  gpu-0
gpus  gpu-n2.example.com  gpu-1
nic   nic-n2.example.com  nic-0  {"egressBandwidth":"1G","ingressBandwidth":"1G","vfs":"1"}
GPU_DEVICE_0=gpu-0
GPU_DEVICE_1=gpu-1
NET_DEVICE_NIC_0_RESOURCE_CLAIM=...
```
**Look at:**
- In the YAML: `constraints: matchAttribute: resource.kubernetes.io/pcieRoot` over `gpus` and `nic`.
- In the result: both GPUs and the NIC are on one node and one root. On n2 everything is on :00; on n1 you'd get the even GPUs plus nic-0, all on :00.
- `status.allocation.nodeSelector` pins the pod to that node, and `reservedFor` lists the pod.
- The env lines prove **the driver really prepared exactly these devices**.

📸 **Screenshot 5a:** the claim YAML with the `constraints` block. 📸 **5b:** the `alloc` output plus `devenv`. 📸 **5c:** the `status:` section of the claim.

### Step 6: The same claim WITHOUT the constraint (S5x, the baseline)
**Run:**
```bash
kubectl delete pod,resourceclaim -l lab=manual
kubectl apply -f manual/02-s5x-plain-no-constraint.yaml
kubectl wait --for=condition=Ready pod/p-m-s5x-0 --timeout=120s
kubectl get pod p-m-s5x-0 -o wide
alloc m-s5x-0
```
**You should see:** it is allocated, but **where** varies:
- **n2** (dra-lab-worker2): gpu-0, gpu-1 + nic-0, all on :00, co-located *by luck*.
- **n1** (dra-lab-worker): gpu-0 (:00) + **gpu-1 (:80)**, split across roots.
- **n3**: devices on 3 different roots.

Across 6 automated runs it split roots 4 times. Repeat this step 2–3 times to catch a split.

📸 **Screenshot 6:** a run where the GPUs land on different roots (check the roots against Step 4), next to Step 5's co-located result. This is the "plain DRA ignores topology" evidence.

### Step 7: An impossible claim (S5d: 5 GPUs + NIC on one root)
**Run:**
```bash
kubectl delete pod,resourceclaim -l lab=manual
kubectl apply -f manual/03-s5d-impossible.yaml
sleep 15
kubectl get pod p-m-s5d-0
kubectl get resourceclaim m-s5d-0
kubectl describe pod p-m-s5d-0 | tail -4
```
**You should see:** pod `Pending`, claim `pending`, and the event
`FailedScheduling ... 0/6 nodes are available: 1 node(s) had untolerated taint(s), 5 cannot allocate all claims.`

**Look at:** the scheduler does **not** say which part failed (5 GPUs on one root). This motivates the generator's own feasibility check.

📸 **Screenshot 7:** the Pending pod plus the FailedScheduling event.

### Step 8: GPU partition, a right-sized slice (S3a, slide scenario 3)
**Run:**
```bash
kubectl delete pod,resourceclaim -l lab=manual
kubectl apply -f manual/04-s3a-partition.yaml
kubectl wait --for=condition=Ready pod/p-m-s3a-0 --timeout=120s
alloc m-s3a-0
```
**You should see:** `slice  gpu-n4.example.com  gpu-0-partition-0`

**Look at:** the claim's CEL asks for memory between 8 and 24Gi, so it got a **20Gi partition**, not a whole 80Gi GPU.

📸 **Screenshot 8:** the claim's CEL selector (`cat manual/04-s3a-partition.yaml`) plus the `alloc` output.

### Step 9: Two jobs sharing one GPU by capacity (S3d)
**Run:**
```bash
kubectl delete pod,resourceclaim -l lab=manual
kubectl apply -f manual/05-s3d-shared-gpu.yaml
kubectl wait --for=condition=Ready pod/p-m-s3d-0 pod/p-m-s3d-1 --timeout=120s
alloc m-s3d-0; alloc m-s3d-1
kubectl logs p-m-s3d-0 | grep GPU_DEVICE_0 | sort
```
**You should see:**
```
share  gpu-n5.example.com  gpu-0  {"compute":"20","memory":"16Gi"}
share  gpu-n5.example.com  gpu-0  {"compute":"20","memory":"16Gi"}
GPU_DEVICE_0=gpu-0
GPU_DEVICE_0_COMPUTE=20
GPU_DEVICE_0_MEMORY=16Gi
```
**Look at:** **the same physical GPU** serves both claims, and each consumes 16Gi and 20 compute out of 80Gi and 100.

📸 **Screenshot 9:** both `alloc` lines plus the env.

### Step 10: Prioritized alternatives (B1c: "5 GPUs on one root, else 2")
**Run:**
```bash
kubectl delete pod,resourceclaim -l lab=manual
cat manual/06-b1c-first-available.yaml
kubectl apply -f manual/06-b1c-first-available.yaml
kubectl wait --for=condition=Ready pod/p-m-b1c-0 --timeout=120s
alloc m-b1c-0
```
**You should see:** `gpus/two ... gpu-0`, `gpus/two ... gpu-1`, plus the NIC, on one root.

**Look at:** the request name `gpus/two` shows the scheduler **skipped the impossible first choice** (`five`) and took the fallback.

📸 **Screenshot 10:** the `firstAvailable` block in the YAML plus `gpus/two` in the output.

### Step 11: A claim nothing can satisfy (C2: model == H100)
**Run:**
```bash
kubectl delete pod,resourceclaim -l lab=manual
kubectl apply -f manual/07-c2-no-matching-device.yaml
sleep 15
kubectl get pod p-m-c2-0
kubectl get events --field-selector involvedObject.name=p-m-c2-0
```
**You should see:** `Pending`, and the same generic message as Step 7.

📸 **Screenshot 11** (optional): next to Step 7, to show that different failures give the same message.

**Clean up:** `kubectl delete pod,resourceclaim -l lab=manual`

---

## Part 4: Automated run of every scenario

### Step 12: Full suite
**Run:** `python3 topo.py test` (about 8 minutes; or a subset, e.g. `python3 topo.py test S5b S3c B1c G3 SC2`)

**You should see:** one `[PASS]` block per scenario, ending in **`52/52 scenarios passed`** and `saved results/results-<time>.md and .json`.

**Look at:** open the saved `.md` in VS Code (`code results/`) and use Markdown Preview (`Ctrl+Shift+V`). The top is a PASS/FAIL table; below it, the placements for every scenario.

📸 **Screenshot 12a:** the terminal ending with `52/52 scenarios passed`. 📸 **12b:** the results table in Markdown Preview.

---

## Part 5: The claim generator (Gap 1)

### Step 13: Task spec → claim
**Run:**
```bash
cat tasks/train-4gpu.yaml
python3 topo.py gen tasks/train-4gpu.yaml
```
**You should see:**
- The report line: `"alternatives": ["root", "node"]` and `"dropped": [... "no GPU driver publishes topology.lab.example.com/nvlinkDomain", "step": "nvlink"]`.
- A claim whose `firstAvailable` holds `root` and `node`, with `constraints: requests [gpus/root], matchAttribute: ...pcieRoot`.

**Look at:** the generator **read the live cluster**, found no NVLink attribute, dropped that step with a reason, and fell back to the PCIe root.

📸 **Screenshot 13a:** the task file plus the generated claim.

**Then run it:**
```bash
python3 topo.py gen tasks/train-4gpu.yaml > /tmp/train.yaml
kubectl apply -f /tmp/train.yaml
manual/mkpod.sh train-4gpu
kubectl wait --for=condition=Ready pod/p-train-4gpu --timeout=120s
alloc train-4gpu
```
**You should see:** `gpus/root` four times, e.g. gpu-0 to gpu-3 on n2. All 4 GPUs share one root.

📸 **Screenshot 13b:** the `alloc` output.

Also try `python3 topo.py gen tasks/infer-16g.yaml`, which gives a ladder of partition → share → whole GPU.

**Clean up:** `kubectl delete pod,resourceclaim -l lab=test`

---

## Part 6: Scoring (Gap 2): the live demo

**The story:**
1. One GPU on n2 is busy.
2. **job1** (2 GPUs + NIC) arrives.
3. Then a **probe** job arrives that needs 4 GPUs + NIC on one root. Only n1 :00 can hold it.

If job1 lands on n1 :00, the probe is stuck.

### Step 14: Default DRA (no scorer)
**Run:**
```bash
kubectl delete pod,resourceclaim -l lab=manual; kubectl delete pod,resourceclaim -l lab=test
kubectl apply -f manual/08-hold-1-gpu-on-n2.yaml
kubectl wait --for=condition=Ready pod/p-m-hold-n2 --timeout=120s
python3 topo.py gen tasks/demo-job1.yaml > /tmp/job1.yaml
kubectl apply -f /tmp/job1.yaml && manual/mkpod.sh demo-job1
kubectl wait --for=condition=Ready pod/p-demo-job1 --timeout=120s
alloc demo-job1
python3 topo.py gen tasks/demo-probe.yaml > /tmp/probe.yaml
kubectl apply -f /tmp/probe.yaml && manual/mkpod.sh demo-probe
sleep 20; kubectl get pod p-demo-probe
```
**You should see:**
```
gpus/root  gpu-n1.example.com  gpu-0
gpus/root  gpu-n1.example.com  gpu-2
nic        nic-n1.example.com  nic-0 ...
p-demo-probe   0/1   Pending
```
Default DRA put job1 on n1 :00, so the probe has nowhere to go. This happened in 7 of 7 runs.

📸 **Screenshot 14:** `alloc demo-job1` plus the Pending probe.

### Step 15: The same with the fragmentation-aware scorer
**Run:**
```bash
kubectl delete pod,resourceclaim -l lab=manual; kubectl delete pod,resourceclaim -l lab=test
kubectl apply -f manual/08-hold-1-gpu-on-n2.yaml
kubectl wait --for=condition=Ready pod/p-m-hold-n2 --timeout=120s
python3 topo.py score tasks/demo-job1.yaml --scorer frag_aware
```
**You should see** the ranking first:
```
# scorer frag_aware: 16 ranked placements (1 GPUs in use)
#  1. quality=1.00 frag_penalty=0.077  n2: gpu-1@pci0000:00, gpu-2@pci0000:00 + nic-0@pci0000:00
#  2. quality=1.00 frag_penalty=0.538  n1: gpu-0@pci0000:00, gpu-2@pci0000:00 + nic-0@pci0000:00
#  3. quality=0.40 frag_penalty=0.000  n3: ...
```
Then a claim whose `firstAvailable` starts with `pick1`, which has the CEL `device.driver == "gpu-n2.example.com" && device.attributes["gpu-n2.example.com"].uuid in [...]`.

**Look at:** both top picks have perfect topology (quality 1.00), but taking n1 :00 would destroy 54% of the remaining useful capacity, against 8% for n2.

📸 **Screenshot 15a:** the ranking plus the `pick1` alternative.

**Then run it:**
```bash
python3 topo.py score tasks/demo-job1.yaml --scorer frag_aware > /tmp/job1.yaml
kubectl apply -f /tmp/job1.yaml && manual/mkpod.sh demo-job1
kubectl wait --for=condition=Ready pod/p-demo-job1 --timeout=120s
alloc demo-job1
python3 topo.py gen tasks/demo-probe.yaml > /tmp/probe.yaml
kubectl apply -f /tmp/probe.yaml && manual/mkpod.sh demo-probe
kubectl wait --for=condition=Ready pod/p-demo-probe --timeout=120s
alloc demo-probe
```
**You should see:**
```
gpus/pick1  gpu-n2.example.com  gpu-1
gpus/pick1  gpu-n2.example.com  gpu-2
nic         nic-n2.example.com  nic-0 ...
gpus  gpu-n1.example.com  gpu-0
gpus  gpu-n1.example.com  gpu-2
gpus  gpu-n1.example.com  gpu-4
gpus  gpu-n1.example.com  gpu-6
nic   nic-n1.example.com  nic-0 ...
```
**Look at:**
- `gpus/pick1`: the **unmodified Kubernetes scheduler allocated exactly the scorer's choice**.
- The probe now **runs** on n1 :00.

📸 **Screenshot 15b:** both `alloc` outputs. Put 14 and 15b side by side on one slide.

**Clean up:** `kubectl delete pod,resourceclaim -l lab=manual; kubectl delete pod,resourceclaim -l lab=test`

### Step 16: The same demo, automated (all three arms)
**Run:** `python3 topo.py test SC1 SC2 SC3`

**You should see:**
- SC1 (default): `job1 on n1; probe Pending`.
- SC2 (frag_aware): `job1 on n2; probe Running`, and `pinned pick honoured by the stock scheduler: YES`.
- SC3 (topology_first): `job1 on n1; probe Pending`, also `YES`.

📸 **Screenshot 16:** the three result blocks.

---

## Part 7: Scorer comparison (simulation)

### Step 17: Run the comparison
**Run:** `python3 simulate.py` (about 10 seconds)

**You should see:** two tables (medium and high load) with 6 arms, each followed by a "Paired difference vs dra_default" table, then a λ sweep, ending in `saved results/scoring-<time>.md and .json`.

**Look at** (medium load, paired table; `*` means significant):
- `plain_first_fit`: Δ on 1 root about **−38 points** (what the generator buys you).
- `frag_aware`: Δ mean wait about **−3.4**, Δ free capacity about **+0.65**, Δ on 1 root about **+4.9** (what the scorer buys you).
- `topology_first`: Δ p95 wait about **+63** (greedy topology hurts).

The numbers should match `docs/02-scoring-comparison.md` exactly. The simulation is seeded, so a rerun gives identical results.

📸 **Screenshot 17:** the medium-load paired table, opened from `results/scoring-*.md` in Markdown Preview.

---

## Part 8: Wrap-up
- Remove manual objects: `kubectl delete pod,resourceclaim -l lab=manual; kubectl delete pod,resourceclaim -l lab=test`
- Check the cluster is clean: `kubectl get pods,resourceclaims -A -l 'lab in (manual,test)'` should print `No resources found`.
- Stop the cluster if you need the RAM back: `python3 topo.py down`. Rebuilding later takes about 5 minutes with `python3 topo.py up`.

## Part 9: Where the evidence is
| What | File |
|---|---|
| Every automated run | `results/results-*.md` (latest full run: `results-20261104-153254.md`, 52/52) |
| Scorer simulation | `results/scoring-20261104-151349.md` |
| Scoring design and results | `docs/02-scoring-comparison.md` |
| Raw data for slides | `docs/03-slides-raw-data.md` |
| Lab design and decisions | `CLAUDE.md` |
| History of every change | `git log --oneline` |

## Troubleshooting (quick)
| Symptom | Fix |
|---|---|
| `kubectl` says connection refused | Start Docker Desktop, wait one minute, run `python3 topo.py status` |
| Pod stuck in `ContainerCreating` | `kubectl describe pod <name>`. Check that the driver pods are Running (Step 3) |
| A step's pod is Pending when it should run | Something from an earlier step still holds GPUs. Run both clean-up commands, then retry |
| `alloc: command not found` | Paste the two helper lines from Part 3 again (they last one terminal session) |
| Status shows slices not matching | `python3 topo.py apply` |
