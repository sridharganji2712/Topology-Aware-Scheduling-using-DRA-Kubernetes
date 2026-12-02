"""kubectl transport for the controller.

  context  kubectl --context kind-dra-lab ...                       (normal)
  docker   docker exec -i <control-plane> kubectl --kubeconfig ...  (works while Docker Desktop's port forwarding
                                                                     from WSL to the kind API server is broken)
"""
import datetime
import json
import subprocess


class KubeError(RuntimeError):
    pass


class Kube:
    def __init__(self, transport="context", context="kind-dra-lab", docker_node="dra-lab-control-plane"):
        if transport == "docker":
            self.prefix = ["docker", "exec", "-i", docker_node, "kubectl", "--kubeconfig", "/etc/kubernetes/admin.conf"]
        elif transport == "context":
            self.prefix = ["kubectl", "--context", context]
        else:
            raise ValueError(f"transport must be docker or context, not {transport!r}")

    @classmethod
    def from_config(cls, cfg):
        return cls(cfg.get("transport", "context"), cfg.get("context", "kind-dra-lab"),
                   cfg.get("docker_node", "dra-lab-control-plane"))

    def run(self, *args, stdin=None, check=True, timeout=60):
        r = subprocess.run(self.prefix + list(args), input=stdin, capture_output=True, text=True, timeout=timeout)
        if check and r.returncode:
            raise KubeError(f"kubectl {' '.join(args[:4])} ...: {r.stderr.strip() or r.stdout.strip()}")
        return r

    def json(self, *args):
        return json.loads(self.run(*args, "-o", "json").stdout)

    def items(self, *args):
        return self.json("get", *args)["items"]

    def apply(self, objs):
        doc = {"apiVersion": "v1", "kind": "List", "items": objs if isinstance(objs, list) else [objs]}
        return self.run("apply", "-f", "-", stdin=json.dumps(doc)).stdout

    def create(self, obj):
        return self.run("create", "-f", "-", stdin=json.dumps(obj)).stdout

    def delete(self, kind, name, namespace, wait=False):
        return self.run("delete", kind, name, "-n", namespace, "--ignore-not-found", f"--wait={str(wait).lower()}",
                        check=False).stdout

    def patch_json(self, kind, name, namespace, ops):
        return self.run("patch", kind, name, "-n", namespace, "--type=json", "-p", json.dumps(ops)).stdout

    def annotate(self, kind, name, namespace, annotations):
        args = [f"{k}={v}" for k, v in annotations.items()]
        return self.run("annotate", kind, name, "-n", namespace, "--overwrite", *args, check=False).stdout

    def event(self, pod, reason, message, kind="Normal"):
        """A core/v1 Event on the pod (visible in `kubectl describe pod`)."""
        now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        meta = pod["metadata"]
        ev = {"apiVersion": "v1", "kind": "Event",
              "metadata": {"generateName": f"{meta['name']}.topo-", "namespace": meta["namespace"]},
              "involvedObject": {"apiVersion": "v1", "kind": "Pod", "name": meta["name"], "namespace": meta["namespace"],
                                 "uid": meta["uid"]},
              "reason": reason, "message": message[:1000], "type": kind,
              "source": {"component": "topo-placement-controller"},
              "firstTimestamp": now[:19] + "Z", "lastTimestamp": now[:19] + "Z", "count": 1}
        return self.run("create", "-f", "-", stdin=json.dumps(ev), check=False).stdout
