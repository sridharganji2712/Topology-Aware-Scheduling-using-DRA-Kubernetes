"""Phase 1 of the lifecycle: admission. An opted-in pod (annotation topo.lab/class) in the controller's namespace gets

  + spec.schedulingGates:          [{name: topo.lab/placement}]                 -> the scheduler leaves it alone
  + spec.resourceClaims:           [{name: topo, resourceClaimName: <pod>-topo}] -> the claim is created later
  + containers[target].resources.claims: [{name: topo}]                          -> the container gets the devices

mutate() is the pure reference implementation (tests, and a check that the cluster's policy does the same).
policies() returns the in-cluster objects that do it at admission without a webhook server:
  MutatingAdmissionPolicy (CEL, ApplyConfiguration) + binding, and a ValidatingAdmissionPolicy that rejects opted-in
  pods created with generateName (their name, and so the claim name, is not known at admission).
"""
import copy

PREFIX = "topo.lab/"
ANN = {k: PREFIX + k for k in ("class", "gpus", "nic", "locality", "runtime", "container", "policy",
                                "decision", "reason", "ewait", "decided-at", "released-at", "tier")}
CLAIM_REF = "topo"                      # the pod's resourceClaims entry name


def opted_in(pod, cfg):
    meta = pod.get("metadata", {})
    return meta.get("namespace", "default") == cfg["namespace"] and ANN["class"] in (meta.get("annotations") or {})


def target_container(pod):
    ann = pod["metadata"].get("annotations") or {}
    return ann.get(ANN["container"]) or pod["spec"]["containers"][0]["name"]


def claim_name(pod, cfg):
    return pod["metadata"]["name"] + cfg["claim_suffix"]


def mutate(pod, cfg):
    """-> the admitted pod (a copy). Pods that are not opted in are returned unchanged."""
    if not opted_in(pod, cfg):
        return pod
    if not pod["metadata"].get("name"):
        raise ValueError("topo.lab: pods with generateName are not supported; set metadata.name")
    out = copy.deepcopy(pod)
    spec = out["spec"]
    gates = spec.setdefault("schedulingGates", [])
    if not any(g["name"] == cfg["gate"] for g in gates):
        gates.append({"name": cfg["gate"]})
    rcs = spec.setdefault("resourceClaims", [])
    if not any(r["name"] == CLAIM_REF for r in rcs):
        rcs.append({"name": CLAIM_REF, "resourceClaimName": claim_name(out, cfg)})
    tgt = target_container(out)
    for c in spec["containers"]:
        if c["name"] == tgt:
            claims = c.setdefault("resources", {}).setdefault("claims", [])
            if not any(x["name"] == CLAIM_REF for x in claims):
                claims.append({"name": CLAIM_REF})
    return out


def policies(cfg):
    """MutatingAdmissionPolicy (+ binding) doing mutate() at admission, and the generateName guard."""
    ns, gate, suffix = cfg["namespace"], cfg["gate"], cfg["claim_suffix"]
    has_class = f"has(object.metadata.annotations) && '{ANN['class']}' in object.metadata.annotations"
    named = "has(object.metadata.name) && object.metadata.name != ''"      # generateName pods have no name yet
    target = (f"has(object.metadata.annotations) && '{ANN['container']}' in object.metadata.annotations ? "
              f"object.metadata.annotations['{ANN['container']}'] : object.spec.containers[0].name")
    apply_cfg = (
        "Object{spec: Object.spec{"
        f"schedulingGates: [Object.spec.schedulingGates{{name: '{gate}'}}], "
        f"resourceClaims: [Object.spec.resourceClaims{{name: '{CLAIM_REF}', "
        f"resourceClaimName: object.metadata.name + '{suffix}'}}], "
        "containers: object.spec.containers.filter(c, c.name == variables.target).map(c, "
        "Object.spec.containers{name: c.name, resources: Object.spec.containers.resources{"
        f"claims: [Object.spec.containers.resources.claims{{name: '{CLAIM_REF}'}}]}}}})"
        "}}")
    rules = [{"apiGroups": [""], "apiVersions": ["v1"], "operations": ["CREATE"], "resources": ["pods"]}]
    ns_sel = {"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": ns}}}
    return [
        {"apiVersion": "admissionregistration.k8s.io/v1", "kind": "MutatingAdmissionPolicy",
         "metadata": {"name": "topo-placement"},
         "spec": {"matchConstraints": {"resourceRules": rules},
                  "matchConditions": [{"name": "opted-in", "expression": has_class},
                                      {"name": "has-name", "expression": named}],
                  "variables": [{"name": "target", "expression": target}],
                  "failurePolicy": "Fail", "reinvocationPolicy": "Never",
                  "mutations": [{"patchType": "ApplyConfiguration", "applyConfiguration": {"expression": apply_cfg}}]}},
        {"apiVersion": "admissionregistration.k8s.io/v1", "kind": "MutatingAdmissionPolicyBinding",
         "metadata": {"name": "topo-placement"},
         "spec": {"policyName": "topo-placement", "matchResources": ns_sel}},
        {"apiVersion": "admissionregistration.k8s.io/v1", "kind": "ValidatingAdmissionPolicy",
         "metadata": {"name": "topo-placement-named"},
         "spec": {"matchConstraints": {"resourceRules": rules}, "failurePolicy": "Fail",
                  "matchConditions": [{"name": "opted-in", "expression": has_class}],
                  # The name is generated AFTER mutating and BEFORE validating admission, so a generateName pod was
                  # skipped by the mutating policy (no name yet) but has a name here. Check the gate instead: every
                  # opted-in pod being created must have been gated by the mutating policy.
                  "validations": [{"expression": f"has(object.spec.schedulingGates) && "
                                                 f"object.spec.schedulingGates.exists(g, g.name == '{gate}')",
                                   "message": "topo.lab: pods with generateName are not supported; set metadata.name"}]}},
        {"apiVersion": "admissionregistration.k8s.io/v1", "kind": "ValidatingAdmissionPolicyBinding",
         "metadata": {"name": "topo-placement-named"},
         "spec": {"policyName": "topo-placement-named", "validationActions": ["Deny"], "matchResources": ns_sel}},
    ]
