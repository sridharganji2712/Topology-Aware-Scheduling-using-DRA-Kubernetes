"""Topology-aware placement controller (plan 09, Phase 5).

Lifecycle of an opted-in pod (annotation topo.lab/class, namespace topo-demo):

  1. ADMITTED   a MutatingAdmissionPolicy adds the scheduling gate topo.lab/placement, a pod resourceClaims entry
                pointing to "<pod>-topo" (that claim does not exist yet) and the container's claim reference
  2. GATED      the stock scheduler ignores the pod while the gate is present
  3. DECIDED    the controller builds the task from the annotations, the tier ladder (claimgen / strictness),
                explains every infeasible tier (explain.py) and asks the strictness policy: Place(tier k) | Wait(until)
                WAIT  -> reason annotated + Event; re-decided on the next pass, at a policy timer, or when GPUs free up
  4. CLAIMED    frag_aware ranks the placements of tier k; enforce builds the claim with the top picks pinned (uuid)
                + the generator ladder from tier k down; the claim is created with an ownerReference to the pod
  5. RELEASED   the gate is removed; the stock kube-scheduler allocates the claim and binds the pod
  6. RUNNING    kubelet -> driver -> CDI env in the container; the controller tracks the pod for E[wait] estimates
  7. DONE       when the pod has finished, its runtime goes into the history (estimates) and its claim is deleted,
                so the devices are free for the waiting pods

Nothing in the scheduler is modified. Decisions use the same functions as the simulator (strictness/, scoring/).
"""
