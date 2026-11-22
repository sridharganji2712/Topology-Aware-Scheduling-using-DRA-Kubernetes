#!/usr/bin/env python3
"""Feasibility check (H2): why can (or can't) a ResourceClaim be allocated?  Per node, per request, per stage.

The scheduler almost always answers "cannot allocate all claims". This module narrows the candidate devices of
every request step by step, in the order the DRA allocator filters them, and reports the first stage that leaves
too few devices:

    deviceclass -> class_cel -> selector -> count -> allocated -> capacity -> taint -> constraint (joint search)

  deviceclass  the request's DeviceClass does not exist (cluster-wide)
  class_cel    the DeviceClass CEL selects no device on this node
  selector     the request's own CEL selectors select no device
  count        fewer matching devices than `count` exist on the node (or several requests need more distinct devices)
  allocated    enough match, but too many are already allocated (exclusive devices, shared counters of partitions);
               for allocationMode All: any matching device allocated
  capacity     consumable capacity left on shareable devices is less than requested
  taint        the free devices carry a NoSchedule/NoExecute taint the request does not tolerate
  constraint   every request has candidates, but no combination satisfies matchAttribute / distinctAttribute

firstAvailable requests are evaluated per alternative, in priority order (the first alternative that fits on a node
is that node's answer). A constraint that names an unchosen subrequest is ignored for that alternative, as the
real allocator does (verified live: G3, G6).

The device model is built from ResourceSlice-shaped data: offline from topology.yaml (offline_slices) or live from
the cluster (live_inventory). Both go through one parser. Only the CEL patterns this lab emits are supported (class
Cel below); anything else is reported as "unsupported expression" instead of being guessed.

Allocation order inside a node is first fit in published device order (the lab verified the real allocator does
the same), so the placement returned for a feasible node is the one DRA would pick on that node.
"""
import copy
import itertools
import json
import re

import topo

STAGES = ("admission", "deviceclass", "class_cel", "selector", "count", "allocated", "capacity", "taint", "constraint")
MISSING = object()

# ---------------------------------------------------------------------------------------------- quantities
_SUFFIX = {"": 1.0, "m": 1e-3, "k": 1e3, "M": 1e6, "G": 1e9, "T": 1e12, "P": 1e15,
           "Ki": 2.0**10, "Mi": 2.0**20, "Gi": 2.0**30, "Ti": 2.0**40, "Pi": 2.0**50}


def qty(s):
    """Kubernetes quantity string -> float (bytes / units)."""
    if isinstance(s, (int, float)):
        return float(s)
    m = re.fullmatch(r"\s*([0-9]+(?:\.[0-9]+)?)(Ki|Mi|Gi|Ti|Pi|m|k|M|G|T|P)?\s*", str(s))
    if not m:
        raise ValueError(f"bad quantity {s!r}")
    return float(m.group(1)) * _SUFFIX[m.group(2) or ""]


def fmt(v, like="1"):
    """Format v with the unit suffix of the quantity string `like` (48Gi -> '32Gi')."""
    suf = re.fullmatch(r"[0-9.]+(\D*)", str(like)).group(1) if re.fullmatch(r"[0-9.]+\D*", str(like)) else ""
    x = v / _SUFFIX.get(suf, 1.0)
    return f"{x:g}{suf}"


# ---------------------------------------------------------------------------------------------- CEL subset
class Unsupported(Exception):
    """The expression uses CEL this evaluator does not implement: report it, never guess."""


class CelError(Exception):
    """A CEL runtime error (for example a missing attribute key)."""


_TOK = re.compile(r"""\s*(?:(?P<str>"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')|(?P<num>\d+(?:\.\d+)?)"""
                  r"""|(?P<op>&&|\|\||==|!=|>=|<=|[<>!()\[\].,])|(?P<id>[A-Za-z_][A-Za-z0-9_]*))""")


def _tokenize(s):
    out, i, s = [], 0, s.strip()
    while i < len(s):
        m = _TOK.match(s, i)
        if not m or m.end() == i:
            raise Unsupported(f"cannot read {s[i:i + 25]!r}")
        kind = m.lastgroup
        val = m.group(kind)
        if kind == "str":
            val = val[1:-1]
        out.append((kind, val))
        i = m.end()
    return out


class _Parser:
    """Recursive descent over: || && ! comparisons (== != >= <= > < in) member/index/call, literals, lists."""

    def __init__(self, toks):
        self.t, self.i = toks, 0

    def peek(self):
        return self.t[self.i] if self.i < len(self.t) else (None, None)

    def take(self, val=None):
        tok = self.peek()
        if tok[0] is None or (val is not None and tok[1] != val):
            raise Unsupported(f"expected {val!r}, found {tok[1]!r}")
        self.i += 1
        return tok

    def parse(self):
        e = self.or_()
        if self.i != len(self.t):
            raise Unsupported(f"unexpected {self.peek()[1]!r}")
        return e

    def or_(self):
        e = self.and_()
        while self.peek() == ("op", "||"):
            self.take()
            e = ("or", e, self.and_())
        return e

    def and_(self):
        e = self.unary()
        while self.peek() == ("op", "&&"):
            self.take()
            e = ("and", e, self.unary())
        return e

    def unary(self):
        if self.peek() == ("op", "!"):
            self.take()
            return ("not", self.unary())
        return self.rel()

    def rel(self):
        e = self.postfix()
        k, v = self.peek()
        if (k == "op" and v in ("==", "!=", ">=", "<=", ">", "<")) or (k == "id" and v == "in"):
            self.take()
            return ("cmp", v, e, self.postfix())
        return e

    def postfix(self):
        e = self.primary()
        while True:
            if self.peek() == ("op", "."):
                self.take()
                k, name = self.take()
                if k != "id":
                    raise Unsupported(f"member name expected, found {name!r}")
                if self.peek() == ("op", "("):
                    e = ("call", e, name, self.args())
                else:
                    e = ("member", e, name)
            elif self.peek() == ("op", "["):
                self.take()
                idx = self.or_()
                self.take("]")
                e = ("index", e, idx)
            else:
                return e

    def args(self):
        self.take("(")
        out = []
        if self.peek() != ("op", ")"):
            out.append(self.or_())
            while self.peek() == ("op", ","):
                self.take()
                out.append(self.or_())
        self.take(")")
        return out

    def primary(self):
        k, v = self.peek()
        if (k, v) == ("op", "("):
            self.take()
            e = self.or_()
            self.take(")")
            return e
        if (k, v) == ("op", "["):
            self.take()
            items = []
            if self.peek() != ("op", "]"):
                items.append(self.or_())
                while self.peek() == ("op", ","):
                    self.take()
                    items.append(self.or_())
            self.take("]")
            return ("list", items)
        if k == "str":
            self.take()
            return ("lit", v)
        if k == "num":
            self.take()
            return ("lit", float(v) if "." in v else int(v))
        if k == "id":
            self.take()
            if v in ("true", "false"):
                return ("lit", v == "true")
            if v == "device":
                return ("device",)
            if v == "quantity" and self.peek() == ("op", "("):
                return ("quantity", self.args())
            raise Unsupported(f"identifier {v!r}")
        raise Unsupported(f"unexpected {v!r}")


def _validate(n):
    """Static check: only the device fields and methods DRA CEL exposes and this evaluator implements."""
    t = n[0]
    if t == "member":
        base = n[1]
        if base == ("device",):
            if n[2] != "driver":                     # device.name / device.pool are not available in DRA CEL
                raise Unsupported(f"device.{n[2]}")
        elif base[0] != "index":
            raise Unsupported(f"member .{n[2]}")
    if t == "index":
        if not (n[1][0] == "member" and n[1][1] == ("device",) and n[1][2] in ("attributes", "capacity")
                and n[2][0] == "lit" and isinstance(n[2][1], str)):
            raise Unsupported("indexing other than device.attributes[\"domain\"] / device.capacity[\"domain\"]")
        return
    if t == "call":
        if n[2] != "compareTo" or len(n[3]) != 1:
            raise Unsupported(f"method {n[2]}()")
    if t == "quantity" and (len(n[1]) != 1 or n[1][0][0] != "lit" or not isinstance(n[1][0][1], str)):
        raise Unsupported("quantity() needs one string literal")
    for c in n[1:]:
        if isinstance(c, tuple):
            _validate(c)
        elif isinstance(c, list):
            for x in c:
                _validate(x)


class _Qty(float):
    pass


class Cel:
    """Compiled CEL expression (lab subset). Cel(expr).match(dev) -> bool; raises Unsupported at compile time."""

    _cache = {}

    def __init__(self, expr):
        self.expr = expr
        self.ast = _Parser(_tokenize(expr)).parse()
        _validate(self.ast)

    @classmethod
    def get(cls, expr):
        if expr not in cls._cache:
            try:
                cls._cache[expr] = cls(expr)
            except Unsupported as e:
                cls._cache[expr] = e
        c = cls._cache[expr]
        if isinstance(c, Unsupported):
            raise c
        return c

    def match(self, dev):
        """True / False. A CEL runtime error (missing attribute) counts as no match, like an unmatched device."""
        try:
            v = self._ev(self.ast, dev)
        except CelError:
            return False
        if not isinstance(v, bool):
            raise Unsupported(f"expression does not return a bool: {self.expr}")
        return v

    def _ev(self, n, dev):
        t = n[0]
        if t == "lit":
            return n[1]
        if t == "list":
            return [self._ev(x, dev) for x in n[1]]
        if t == "device":
            return dev
        if t == "quantity":
            return _Qty(qty(n[1][0][1]))
        if t == "member":
            if n[1] == ("device",):
                return dev.driver
            kind, dom = self._ev(n[1], dev)
            return dev.lookup(kind, dom, n[2])
        if t == "index":
            return (n[1][2], n[2][1])                # ("attributes"|"capacity", domain)
        if t == "call":
            a, b = self._ev(n[1], dev), self._ev(n[3][0], dev)
            if not isinstance(a, _Qty) or not isinstance(b, _Qty):
                raise CelError("compareTo on non-quantity")
            return (a > b) - (a < b)
        if t == "not":
            v = self._ev(n[1], dev)
            if not isinstance(v, bool):
                raise CelError("! on non-bool")
            return not v
        if t in ("and", "or"):                       # CEL: commutative, an error is absorbed by the deciding value
            decide, err = (t == "or"), None
            for sub in (n[1], n[2]):
                try:
                    v = self._ev(sub, dev)
                except CelError as e:
                    err = e
                    continue
                if not isinstance(v, bool):
                    raise CelError(f"{t} on non-bool")
                if v == decide:
                    return decide
            if err:
                raise err
            return not decide
        if t == "cmp":
            op, a, b = n[1], self._ev(n[2], dev), self._ev(n[3], dev)
            if op == "in":
                if not isinstance(b, list):
                    raise CelError("'in' needs a list")
                return a in b
            if op == "==":
                return a == b
            if op == "!=":
                return a != b
            num = (int, float)
            if not (isinstance(a, num) and isinstance(b, num)) or isinstance(a, bool) or isinstance(b, bool):
                raise CelError("ordering on non-numbers")
            return {">=": a >= b, "<=": a <= b, ">": a > b, "<": a < b}[op]
        raise Unsupported(f"node {t}")


# ---------------------------------------------------------------------------------------------- device model
class Dev:
    __slots__ = ("node", "driver", "name", "attrs", "caps", "caps_raw", "shareable", "policy", "counters", "taints", "order")

    def __init__(self, node, driver, name, attrs, caps, caps_raw, shareable, policy, counters, taints, order):
        self.node, self.driver, self.name = node, driver, name
        self.attrs, self.caps, self.caps_raw = attrs, caps, caps_raw
        self.shareable, self.policy, self.counters, self.taints, self.order = shareable, policy, counters, taints, order

    @property
    def key(self):
        return (self.driver, self.name)

    def lookup(self, kind, dom, name):
        """device.attributes["dom"].name / device.capacity["dom"].name (driver-domain keys are unqualified)."""
        table = self.attrs if kind == "attributes" else self.caps
        keys = [f"{dom}/{name}"] + ([name] if dom == self.driver else [])
        for k in keys:
            if k in table:
                v = table[k]
                return _Qty(v) if kind == "capacity" else v
        raise CelError(f"no such key: {dom}/{name}")

    def qattr(self, qname):
        """Attribute by fully qualified name (matchAttribute / distinctAttribute)."""
        if qname in self.attrs:
            return self.attrs[qname]
        dom, _, name = qname.rpartition("/")
        if dom == self.driver and name in self.attrs:
            return self.attrs[name]
        return MISSING

    def __repr__(self):
        return f"{self.node}:{self.name}"


def _attr_value(v):
    for k in ("int", "string", "bool", "version"):
        if k in v:
            return v[k]
    raise ValueError(f"unknown attribute value {v}")


def parse_slices(slices, node_of):
    """ResourceSlice dicts -> (devices in published order, shared counter sets). node_of: driver -> lab node id."""
    devs, counters = [], {}
    for s in slices:
        sp = s["spec"]
        drv = sp["driver"]
        node = node_of.get(drv)
        if node is None:
            continue
        for cs in sp.get("sharedCounters") or []:
            counters[(drv, cs["name"])] = {k: qty(v["value"]) for k, v in cs["counters"].items()}
        for d in sp.get("devices") or []:
            attrs = {k: _attr_value(v) for k, v in (d.get("attributes") or {}).items()}
            caps, raw, policy = {}, {}, {}
            for k, v in (d.get("capacity") or {}).items():
                caps[k], raw[k] = qty(v["value"]), str(v["value"])
                if (v.get("requestPolicy") or {}).get("default") is not None:
                    policy[k] = qty(v["requestPolicy"]["default"])
            ctr = [((drv, c["counterSet"]), {k: qty(x["value"]) for k, x in c["counters"].items()})
                   for c in d.get("consumesCounters") or []]
            devs.append(Dev(node, drv, d["name"], attrs, caps, raw, bool(d.get("allowMultipleAllocations")),
                            policy, ctr, list(d.get("taints") or []), len(devs)))
    return devs, counters


def offline_slices(topo_nodes):
    """ResourceSlices the unpatched driver publishes for topology.yaml, with the fields explain needs
    (allowMultipleAllocations, request-policy defaults, shared counters of partitions). Mirrors the driver's
    gpu/net profiles: a shareable GPU's default request is its full value; a NIC's default is 1 VF and 1G."""
    out = []
    for n in topo_nodes.values():
        devs, sets = [], []
        for dev, root, mem, kind in n.gpus():
            i = int(dev.split("-")[1])
            comp = topo.GPU_COMPUTE * mem // topo.GPU_MEM_GI
            attrs = {"index": {"int": i}, "model": {"string": topo.GPU_MODEL}, "driverVersion": {"version": "1.0.0"},
                     topo.PCIE: {"string": root}}
            cap = {"memory": {"value": f"{mem}Gi"}, "compute": {"value": str(comp)}}
            d = {"name": dev, "attributes": attrs, "capacity": cap}
            if kind in ("partition", "full"):
                cs = f"gpu-{i}-counters"
                if not any(x["name"] == cs for x in sets):
                    sets.append({"name": cs, "counters": {"memory": {"value": f"{topo.GPU_MEM_GI}Gi"},
                                                          "compute": {"value": str(topo.GPU_COMPUTE)}}})
                attrs["partitionable"] = {"bool": True}
                if kind == "partition":
                    attrs["partition"] = {"int": int(dev.rsplit("-", 1)[1])}
                else:
                    attrs["full"] = {"bool": True}
                d["consumesCounters"] = [{"counterSet": cs, "counters": {"memory": {"value": f"{mem}Gi"},
                                                                         "compute": {"value": str(comp)}}}]
            if kind == "shared":
                d["allowMultipleAllocations"] = True
                for c in cap.values():
                    c["requestPolicy"] = {"default": c["value"]}
            devs.append(d)
        if sets:
            out.append({"spec": {"driver": n.gpu_driver, "pool": {"name": n.id}, "sharedCounters": sets}})
        out.append({"spec": {"driver": n.gpu_driver, "pool": {"name": n.id}, "devices": devs}})
        if n.n_nic:
            bw = f"{topo.NIC_GBPS}G"
            out.append({"spec": {"driver": n.nic_driver, "pool": {"name": n.id}, "devices": [
                {"name": dev, "allowMultipleAllocations": True,
                 "attributes": {"index": {"int": i}, "model": {"string": "LATEST-NET-MODEL"},
                                "driverVersion": {"version": "1.0.0"}, topo.PCIE: {"string": root}},
                 "capacity": {"vfs": {"value": "100", "requestPolicy": {"default": "1"}},
                              "ingressBandwidth": {"value": bw, "requestPolicy": {"default": "1G"}},
                              "egressBandwidth": {"value": bw, "requestPolicy": {"default": "1G"}}}}
                for i, (dev, root) in enumerate(n.nics())]}})
    return out


class Inventory:
    """Devices + DeviceClasses + taint rules + current allocations."""

    def __init__(self, devices, classes, counters, node_order, rules=(), allocs=()):
        self.devices, self.classes, self.counters = devices, classes, counters
        self.nodes = list(node_order)
        self.rules, self.allocs = list(rules), list(allocs)
        self.by_key = {d.key: d for d in devices}

    def copy(self):
        c = copy.copy(self)
        c.rules, c.allocs = list(self.rules), [dict(a) for a in self.allocs]
        return c

    def on_node(self, node):
        return [d for d in self.devices if d.node == node]

    def _allocs_on(self, d):
        return [a for a in self.allocs if (a["driver"], a["device"]) == d.key and not a["admin"]]

    def counter_left(self, set_key):
        left = dict(self.counters.get(set_key, {}))
        for a in self.allocs:
            if a["admin"]:
                continue
            for k, need in self.by_key[(a["driver"], a["device"])].counters:
                if k == set_key:
                    for c, v in need.items():
                        left[c] = left.get(c, 0) - v
        return left

    def available(self, d):
        if not d.shareable and self._allocs_on(d):
            return False
        for k, need in d.counters:
            left = self.counter_left(k)
            if any(left.get(c, 0) < v for c, v in need.items()):
                return False
        return True

    def consumed(self, d):
        out = {}
        for a in self._allocs_on(d):
            for c, v in (a.get("consumed") or {}).items():
                out[c] = out.get(c, 0) + v
        return out

    def taints(self, d):
        out = list(d.taints)
        for r in self.rules:
            sel = r["spec"].get("deviceSelector") or {}
            if sel.get("driver") not in (None, d.driver) or sel.get("device") not in (None, d.name):
                continue
            if sel.get("pool") not in (None, d.node):
                continue
            out.append(r["spec"]["taint"])
        return out

    def add(self, node, placement, admin_by_req):
        for p in placement:
            self.allocs.append({"driver": p["driver"], "device": p["device"], "consumed": p.get("consumed") or {},
                                "admin": admin_by_req.get(p["request"], False), "node": node})


def offline_inventory(topo_nodes):
    node_of = {}
    for n in topo_nodes.values():
        node_of[n.gpu_driver] = n.id
        node_of[n.nic_driver] = n.id
    devs, counters = parse_slices(offline_slices(topo_nodes), node_of)
    classes = {dc["metadata"]["name"]: [s["cel"]["expression"] for s in dc["spec"].get("selectors", []) if "cel" in s]
               for dc in topo.device_classes(topo_nodes)}
    return Inventory(devs, classes, counters, list(topo_nodes))


def live_inventory(topo_nodes):
    """From the cluster: ResourceSlices, DeviceClasses, DeviceTaintRules and every allocated ResourceClaim."""
    node_of = {}
    for n in topo_nodes.values():
        node_of[n.gpu_driver] = n.id
        node_of[n.nic_driver] = n.id
    devs, counters = parse_slices(topo.kjson("get", "resourceslices")["items"], node_of)
    classes = {dc["metadata"]["name"]: [s["cel"]["expression"] for s in dc["spec"].get("selectors", []) if "cel" in s]
               for dc in topo.kjson("get", "deviceclasses")["items"]}
    rules = json.loads(topo.kc("get", "devicetaintrules", "-o", "json", check=False) or '{"items": []}')["items"]
    inv = Inventory(devs, classes, counters, list(topo_nodes), rules)
    for c in topo.kjson("get", "resourceclaims", "-A")["items"]:
        al = (c.get("status") or {}).get("allocation") or {}
        for r in al.get("devices", {}).get("results", []):
            d = inv.by_key.get((r["driver"], r["device"]))
            if d is None:
                continue
            inv.allocs.append({"driver": r["driver"], "device": r["device"], "admin": bool(r.get("adminAccess")),
                               "consumed": {k: qty(v) for k, v in (r.get("consumedCapacity") or {}).items()},
                               "node": d.node})
    return inv


# ---------------------------------------------------------------------------------------------- requests
class Req:
    """One concrete request or chosen firstAvailable subrequest."""

    def __init__(self, name, parent, spec):
        self.name, self.parent = name, parent
        self.cls = spec.get("deviceClassName")
        self.selectors = [s["cel"]["expression"] for s in spec.get("selectors") or [] if "cel" in s]
        self.all = spec.get("allocationMode") == "All"
        self.count = int(spec.get("count", 1))
        creq = (spec.get("capacity") or {}).get("requests") or {}
        self.capacity = {k: qty(v) for k, v in creq.items()}
        self.capacity_raw = {k: str(v) for k, v in creq.items()}
        self.tolerations = spec.get("tolerations") or []
        self.admin = bool(spec.get("adminAccess"))

    def need(self, d):
        """Capacity this request consumes on device d: requested value, else the request-policy default,
        else the full capacity (a capacity without a policy is consumed entirely)."""
        return {c: self.capacity.get(c, d.policy.get(c, total)) for c, total in d.caps.items()}


def _options(requests):
    out = []
    for r in requests:
        if "exactly" in r:
            out.append([Req(r["name"], r["name"], r["exactly"])])
        elif "firstAvailable" in r:
            out.append([Req(f"{r['name']}/{s['name']}", r["name"], s) for s in r["firstAvailable"]])
        else:
            raise Unsupported(f"request {r.get('name')}: neither exactly nor firstAvailable")
    return out


class Constraint:
    def __init__(self, raw, chosen):
        names = raw.get("requests") or []
        self.members = [q for q in chosen if not names or any(e in (q.name, q.parent) for e in names)]
        if "matchAttribute" in raw:
            self.kind, self.attr = "match", raw["matchAttribute"]
        elif "distinctAttribute" in raw:
            self.kind, self.attr = "distinct", raw["distinctAttribute"]
        else:
            raise Unsupported(f"constraint {raw}")

    def label(self):
        return f"{'matchAttribute' if self.kind == 'match' else 'distinctAttribute'} {self.attr} over " \
               f"[{', '.join(q.name for q in self.members)}]"


def _tolerated(taint, tols):
    for t in tols:
        if t.get("key") and t["key"] != taint.get("key"):
            continue
        if not t.get("key") and t.get("operator") != "Exists":
            continue
        if t.get("operator", "Equal") == "Equal" and t.get("value") != taint.get("value"):
            continue
        if t.get("effect") and t["effect"] != taint.get("effect"):
            continue
        return True
    return False


def _fail(q, stage, reason):
    return {"feasible": False, "request": q.name if q else None, "stage": stage, "reason": reason}


def _filter(q, node, inv):
    """Candidates of request q on node, stage by stage. -> (candidates, None) or (None, failure)."""
    devs = inv.on_node(node)
    try:
        cls = [Cel.get(e) for e in inv.classes[q.cls]]
        m = [d for d in devs if all(c.match(d) for c in cls)]
    except Unsupported as e:
        return None, _fail(q, "class_cel", f"unsupported expression in DeviceClass {q.cls}: {e}")
    if not m:
        return None, _fail(q, "class_cel", f"DeviceClass {q.cls} matches 0 of {len(devs)} devices on this node")
    try:
        sels = [Cel.get(e) for e in q.selectors]
        s = [d for d in m if all(c.match(d) for c in sels)]
    except Unsupported as e:
        return None, _fail(q, "selector", f"unsupported expression: {e}")
    if not s:
        return None, _fail(q, "selector", f"selector matches 0 of {len(m)} {q.cls} devices")
    need = len(s) if q.all else q.count
    if not q.all and len(s) < q.count:
        return None, _fail(q, "count", f"only {len(s)} matching device(s) on this node, request needs {q.count}")
    free = s
    if not q.admin:                                   # admin access may use devices that are in use
        free = [d for d in s if inv.available(d)]
        if q.all and len(free) < len(s):
            return None, _fail(q, "allocated", f"allocationMode All: {len(s) - len(free)} of {len(s)} matching devices "
                                               f"already allocated")
        if len(free) < need:
            return None, _fail(q, "allocated", f"{len(s) - len(free)} of {len(s)} matching devices already allocated; "
                                               f"{len(free)} free, request needs {need}")
        fits, worst = [], None
        for d in free:
            left = {c: total - inv.consumed(d).get(c, 0) for c, total in d.caps.items()}
            short = [(c, left[c], v) for c, v in q.need(d).items() if v > left[c] + 1e-9]
            if not short:
                fits.append(d)
            elif worst is None or len(short) < len(worst[1]):
                worst = (d, short)
        if (q.all and len(fits) < len(free)) or len(fits) < need:
            d, short = worst
            c, left, want = short[0]
            like = q.capacity_raw.get(c) or d.caps_raw.get(c, "1")
            return None, _fail(q, "capacity", f"capacity: {fmt(max(left, 0), like)} {c} left on {d.name}, less than "
                                              f"{fmt(want, like)} requested")
        free = fits
    ok = [d for d in free if all(_tolerated(t, q.tolerations) for t in inv.taints(d)
                                 if t.get("effect") in ("NoSchedule", "NoExecute"))]
    if (q.all and len(ok) < len(free)) or len(ok) < need:
        bad = next(d for d in free if d not in ok)
        t = next(t for t in inv.taints(bad) if not _tolerated(t, q.tolerations))
        return None, _fail(q, "taint", f"{len(free) - len(ok)} of {len(free)} free devices carry the untolerated taint "
                                       f"{t.get('key')}={t.get('value')}:{t.get('effect')}")
    return ok, None


def _constraint_detail(con, qs, cands):
    mem = [(q, cands[i]) for i, q in enumerate(qs) if q in con.members]
    vals, missing = [], 0
    for _, c in mem:
        for d in c:
            v = d.qattr(con.attr)
            if v is MISSING:
                missing += 1
            elif v not in vals:
                vals.append(v)
    if not vals:
        return f"{con.label()}: no candidate device publishes the attribute"
    if con.kind == "distinct":
        return f"{con.label()}: not enough distinct values ({len(vals)}) for the requested devices"

    def needed(q, c):
        return len(c) if q.all else q.count

    def score(v):
        return sum(min(sum(d.qattr(con.attr) == v for d in c), needed(q, c)) / needed(q, c) for q, c in mem)
    best = max(vals, key=score)                       # max() keeps the first value (device order) on ties
    parts = ", ".join(f"{q.name} {sum(d.qattr(con.attr) == best for d in c)}/{needed(q, c)}" for q, c in mem)
    extra = f"; {missing} candidate(s) lack the attribute" if missing else ""
    return f"{con.label()}: no single value has enough devices for every request; best {best}: {parts}{extra}"


def _joint(qs, cands, cons, inv):
    """First-fit backtracking over the requests (device order), distinct exclusive devices, shared capacity summed,
    constraints checked incrementally. -> placement list or None."""
    chosen = []

    def constraints_ok():
        for con in cons:
            vals = []
            for q, ds in chosen:
                if q not in con.members:
                    continue
                for d in ds:
                    v = d.qattr(con.attr)
                    if v is MISSING:
                        return False
                    vals.append(v)
            if con.kind == "match" and len(set(vals)) > 1:
                return False
            if con.kind == "distinct" and len(set(vals)) != len(vals):
                return False
        return True

    def capacity_ok(q, ds):
        for d in ds:
            if not d.shareable:
                continue
            use = dict(inv.consumed(d))
            for q2, ds2 in chosen + [(q, ())]:
                if d in ds2:
                    for c, v in q2.need(d).items():
                        use[c] = use.get(c, 0) + v
            for c, v in q.need(d).items():
                if use.get(c, 0) + v > d.caps[c] + 1e-9:
                    return False
        return True

    def rec(i, used):
        if i == len(qs):
            return True
        q, c = qs[i], cands[i]
        k = len(c) if q.all else q.count
        for combo in itertools.combinations(c, k):
            if any(d.key in used for d in combo if not d.shareable):
                continue
            if not q.admin and not capacity_ok(q, combo):
                continue
            chosen.append((q, combo))
            if constraints_ok() and rec(i + 1, used | {d.key for d in combo if not d.shareable}):
                return True
            chosen.pop()
        return False

    if not rec(0, frozenset()):
        return None
    out = []
    for q, ds in chosen:
        for d in ds:
            out.append({"request": q.name, "driver": d.driver, "device": d.name, "root": d.attrs.get(topo.PCIE),
                        "consumed": q.need(d) if (d.shareable and not q.admin) else {}})
    return out


def _eval_combo(combo, raw_cons, node, inv):
    for q in combo:
        if q.cls not in inv.classes:
            return _fail(q, "deviceclass", f"DeviceClass {q.cls} does not exist")
    try:
        cons = [Constraint(c, combo) for c in raw_cons]
    except Unsupported as e:
        return _fail(None, "constraint", f"unsupported constraint: {e}")
    cands = []
    for q in combo:
        c, err = _filter(q, node, inv)
        if err:
            return err
        cands.append(c)
    placement = _joint(list(combo), cands, cons, inv)
    if placement is not None:
        return {"feasible": True, "placement": placement}
    applicable = [c for c in cons if c.members]
    for con in applicable:                           # a constraint that fails on its own is the reason
        sub = [i for i, q in enumerate(combo) if q in con.members]
        if _joint([combo[i] for i in sub], [cands[i] for i in sub], [con], inv) is None:
            return _fail(None, "constraint", _constraint_detail(con, list(combo), cands))
    total = sum(len(c) if q.all else q.count for q, c in zip(combo, cands))
    distinct = len({d.key for c in cands for d in c})
    stage = "constraint" if applicable else "count"
    return _fail(None, stage, f"requests together need {total} devices; only {distinct} distinct candidates "
                              f"on this node satisfy them jointly")


def _alt_label(combo):
    return ", ".join(q.name for q in combo if q.name != q.parent) or None


def explain(claim, inv, nodes=None, ns_labels=None):
    """-> report dict:
       {claim, feasible, nodes: {node: {feasible, stage, request, reason | placement, alternative}},
        alternatives: [{alternative, nodes: {...}}]  (only for firstAvailable), summary}"""
    meta = claim.get("metadata", {})
    devices = claim["spec"]["devices"]
    name = meta.get("name", "claim")
    nodes = list(nodes or inv.nodes)
    rep = {"claim": name, "feasible": False, "nodes": {}, "alternatives": []}
    try:
        combos = list(itertools.product(*_options(devices["requests"])))
    except Unsupported as e:
        for n in nodes:
            rep["nodes"][n] = _fail(None, "selector", f"unsupported request: {e}")
        rep["summary"] = rep["nodes"][nodes[0]]["reason"]
        return rep
    # admission: adminAccess needs the namespace label (checked only when the namespace is known)
    ns = meta.get("namespace")
    admin = any(q.admin for combo in combos for q in combo)
    if admin and ns_labels is not None and ns in ns_labels and \
            ns_labels[ns].get("resource.kubernetes.io/admin-access") != "true":
        for n in nodes:
            rep["nodes"][n] = _fail(None, "admission", f"adminAccess requires the label resource.kubernetes.io/"
                                                       f"admin-access=true on namespace {ns}")
        rep["summary"] = rep["nodes"][nodes[0]]["reason"]
        return rep
    multi = len(combos) > 1
    if multi:
        rep["alternatives"] = [{"alternative": _alt_label(c), "nodes": {}} for c in combos]
    for n in nodes:
        res = None
        for i, combo in enumerate(combos):
            r = _eval_combo(combo, devices.get("constraints") or [], n, inv)
            r["alternative"] = _alt_label(combo)
            if multi:
                rep["alternatives"][i]["nodes"][n] = r
            if r["feasible"]:
                res = r
                break
        if res is None:
            res = r                                   # the loosest alternative's failure
        rep["nodes"][n] = res
    rep["feasible"] = any(r["feasible"] for r in rep["nodes"].values())
    rep["admin"] = {q.name: q.admin for combo in combos for q in combo}
    if rep["feasible"]:
        rep["summary"] = "feasible on " + ", ".join(n for n, r in rep["nodes"].items() if r["feasible"])
    else:
        by = {}
        for n, r in rep["nodes"].items():
            by.setdefault(r["stage"], []).append(n)
        rep["summary"] = "not feasible: " + "; ".join(f"{s} on {', '.join(ns_)}" for s, ns_ in
                                                       sorted(by.items(), key=lambda kv: STAGES.index(kv[0])))
    return rep


def allocate(claim, inv, nodes=None, ns_labels=None):
    """Explain, then commit the first feasible node's placement into inv. -> (node, report) or (None, report)."""
    rep = explain(claim, inv, nodes, ns_labels)
    for n, r in rep["nodes"].items():
        if r["feasible"]:
            inv.add(n, r["placement"], rep.get("admin", {}))
            return n, rep
    return None, rep


# ---------------------------------------------------------------------------------------------- scenarios
def claims_in(docs):
    """ResourceClaims (and ResourceClaimTemplates, as claims) from a list of manifests."""
    out = []
    for d in docs:
        if d.get("kind") == "ResourceClaim":
            out.append(d)
        elif d.get("kind") == "ResourceClaimTemplate":
            out.append({"kind": "ResourceClaim", "metadata": dict(d["metadata"]), "spec": d["spec"]["spec"]})
    return out


def scenario_steps(sc, topo_nodes):
    """Objects of a scenario in apply order (stage 'pre' first). -> (steps, namespace labels).
    step: {"kind": "claim", "name", "obj", "node" (pod nodeSelector), "stage", "keys"} or {"kind": "rule", ...}.
    Templates are expanded into one claim per pod (named <pod>-<ref>)."""
    k = sc["kind"]
    if k == "fragmentation":
        objs = []
        dom, attr = topo.PCIE.rsplit("/", 1)
        for i, item in enumerate(sc["occupy"]):
            drv = topo_nodes[item["node"]].gpu_driver
            expr = f'device.driver == "{drv}" && device.attributes["{dom}"].{attr} == "{item["root"]}"'
            name = f"{sc['id'].lower()}-hold-{i}"
            objs += topo.staged([topo.claim_obj(name, [{"name": "gpus", "exactly": {
                "deviceClassName": "topo-gpu", "count": item["gpus"], "selectors": [{"cel": {"expression": expr}}]}}])])
        tgt = topo.build_claims(sc, topo_nodes)[0]
        pod = topo.pod_obj("p-" + tgt["metadata"]["name"], tgt["metadata"]["name"])
        if sc.get("target_node"):
            pod["spec"]["nodeSelector"] = {"lab-node": sc["target_node"]}
        objs += [tgt, pod]
    elif k in topo.CORE_KINDS:
        objs = topo.build_core(sc, topo_nodes)
    else:
        objs = topo.build_claims(sc, topo_nodes)
    stage = lambda o: o["metadata"].get("labels", {}).get("lab-stage", "main")
    ordered = [o for o in objs if stage(o) == "pre"] + [o for o in objs if stage(o) != "pre"]
    ns_labels = {o["metadata"]["name"]: o["metadata"].get("labels") or {} for o in objs if o["kind"] == "Namespace"}
    templates = {o["metadata"]["name"]: o for o in objs if o["kind"] == "ResourceClaimTemplate"}
    steps, by_name = [], {}
    prefix = sc["id"].lower() + "-"
    for o in ordered:
        if o["kind"] == "ResourceClaim":
            n = o["metadata"]["name"]
            st = {"kind": "claim", "name": n, "obj": o, "node": None, "stage": stage(o),
                  "keys": {n, n[len(prefix):] if n.startswith(prefix) else n}}
            by_name[n] = st
            steps.append(st)
        elif o["kind"] == "DeviceTaintRule":
            steps.append({"kind": "rule", "obj": o, "stage": stage(o)})
        elif o["kind"] == "Pod":
            pin = (o["spec"].get("nodeSelector") or {}).get("lab-node")
            pn = o["metadata"]["name"]
            for ref in o["spec"].get("resourceClaims", []):
                if ref.get("resourceClaimTemplateName"):
                    t = templates[ref["resourceClaimTemplateName"]]
                    n = f"{pn}-{ref['name']}"
                    c = {"kind": "ResourceClaim", "metadata": {"name": n, "labels": {"lab": "test"}}, "spec": t["spec"]["spec"]}
                    st = {"kind": "claim", "name": n, "obj": c, "node": pin, "stage": stage(o), "keys": {n, pn}}
                    by_name[n] = st
                    steps.append(st)
                elif ref.get("resourceClaimName") in by_name:
                    st = by_name[ref["resourceClaimName"]]
                    st["keys"].add(pn)
                    st["node"] = st["node"] or pin
    return steps, ns_labels


def explain_scenario(sc, topo_nodes, inv=None):
    """Replay a scenario offline: every claim is explained in order and, if feasible, allocated (first feasible node,
    honouring a pod's lab-node nodeSelector) before the next one. -> list of reports (one per claim)."""
    inv = inv or offline_inventory(topo_nodes)
    steps, ns_labels = scenario_steps(sc, topo_nodes)
    out = []
    for st in steps:
        if st["kind"] == "rule":
            inv.rules.append(st["obj"])
            continue
        node, rep = allocate(st["obj"], inv, [st["node"]] if st["node"] else None, ns_labels)
        rep["scenario"], rep["allocated_on"] = sc["id"], node
        out.append(rep)
    return out


# ---------------------------------------------------------------------------------------------- positive control
_ROW = re.compile(r"^([\w-]+)(?: \([^)]*\))?: Running on (n\d+)(?: \(claim [\w-]+\))?: (.*)$")
_PENDING = re.compile(r"^([\w-]+)(?: \([^)]*\))?: Pending\b")
_DEV = re.compile(r"(?:^|[\s,=])((?:gpu|nic)-\d+(?:-partition-\d+|-full)?)")


def live_placements(result):
    """({row key: (node, [device names])}, {row keys that stayed Pending}) from one scenario of a results-*.json."""
    placed, pending = {}, set()
    for row in result.get("rows", []):
        m = _ROW.match(row)
        if m:
            placed[m.group(1)] = (m.group(2), _DEV.findall(m.group(3)))
        elif _PENDING.match(row):
            pending.add(_PENDING.match(row).group(1))
    return placed, pending


def positive_control(results, scenarios, topo_nodes):
    """Live cross-check, both directions, with the scenario's OTHER live allocations (and the taint rules applied up
    to the claim's stage) in place:
      positive: every claim the live run allocated must be feasible on the node it ran on;
      negative: every claim that stayed Pending must be infeasible on every node its pod may use.
    -> list of check dicts {scenario, claim, kind: positive|negative, node(s), ok, detail}."""
    base = offline_inventory(topo_nodes)
    by_id = {r["id"]: r for r in results}
    checks = []
    for sc in scenarios:
        if sc["id"] not in by_id:
            continue
        steps, ns_labels = scenario_steps(sc, topo_nodes)
        claims = [s for s in steps if s["kind"] == "claim"]
        rows, pending_rows = live_placements(by_id[sc["id"]])
        placed, pending = {}, []                      # claim name -> (node, devices); claims that stayed Pending
        for st in claims:
            hit = next((rows[k] for k in st["keys"] if k in rows), None)
            if hit and hit[1]:
                placed[st["name"]] = hit
            elif any(k in pending_rows for k in st["keys"]):
                pending.append(st)

        def state_for(st):
            inv = base.copy()
            pre_only = st["stage"] == "pre"
            inv.rules = [s["obj"] for s in steps if s["kind"] == "rule" and (s["stage"] == "pre" or not pre_only)]
            for other in claims:
                if other["name"] != st["name"] and other["name"] in placed:
                    onode, devs = placed[other["name"]]
                    _add_live(inv, other["obj"], onode, devs)
            return inv

        for st in claims:
            if st["name"] in placed:
                node, _ = placed[st["name"]]
                r = explain(st["obj"], state_for(st), [node], ns_labels)["nodes"][node]
                checks.append({"scenario": sc["id"], "claim": st["name"], "kind": "positive", "node": node,
                               "ok": r["feasible"], "detail": "feasible" if r["feasible"] else f"{r['stage']}: {r['reason']}"})
        for st in pending:
            rep = explain(st["obj"], state_for(st), [st["node"]] if st["node"] else None, ns_labels)
            checks.append({"scenario": sc["id"], "claim": st["name"], "kind": "negative", "node": st["node"] or "any",
                           "ok": not rep["feasible"], "detail": rep["summary"]})
    return checks


def _add_live(inv, claim, node, devs):
    """Record another claim's live allocation (device names on node) in inv, with the consumption its request implies."""
    combos = list(itertools.product(*_options(claim["spec"]["devices"]["requests"])))
    reqs = [q for combo in combos for q in combo]
    for name in devs:
        d = next((x for x in inv.on_node(node) if x.name == name), None)
        if d is None:
            continue
        q = next((q for q in reqs if q.cls in inv.classes and all(Cel.get(e).match(d) for e in inv.classes[q.cls])), None)
        admin = bool(q and q.admin)
        inv.allocs.append({"driver": d.driver, "device": d.name, "node": node, "admin": admin,
                           "consumed": q.need(d) if (q and d.shareable and not admin) else {}})


# ---------------------------------------------------------------------------------------------- output
def render(rep):
    lines = [f"{rep['claim']}: {'FEASIBLE' if rep['feasible'] else 'NOT FEASIBLE'}  ({rep['summary']})"]
    for n, r in rep["nodes"].items():
        alt = f" [{r['alternative']}]" if r.get("alternative") else ""
        if r["feasible"]:
            by = {}
            for p in r["placement"]:
                by.setdefault(p["request"], []).append(p["device"] + (f"@{p['root']}" if p.get("root") else ""))
            lines.append(f"  {n:<3} feasible{alt}  " + "; ".join(f"{k}={', '.join(v)}" for k, v in by.items()))
        else:
            req = f" {r['request']}:" if r.get("request") else ""
            lines.append(f"  {n:<3} {r['stage']:<10}{alt}{req} {r['reason']}")
    for a in rep.get("alternatives") or []:
        lines.append(f"  alternative {a['alternative']}:")
        for n, r in a["nodes"].items():
            lines.append(f"    {n:<3} " + ("feasible" if r["feasible"] else f"{r['stage']:<10} {r['reason']}"))
    return "\n".join(lines)


def strip(rep):
    """JSON-friendly copy (sets/objects removed)."""
    return json.loads(json.dumps(rep, default=str))
