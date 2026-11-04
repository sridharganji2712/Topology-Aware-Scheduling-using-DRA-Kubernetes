#!/bin/bash
# Create a busybox pod that uses an existing ResourceClaim and prints its environment.
#   manual/mkpod.sh <claim-name>      -> pod p-<claim-name>, label lab=manual
set -e
C="$1"
[ -n "$C" ] || { echo "usage: $0 <claim-name>"; exit 1; }
cat <<EOF | kubectl --context kind-dra-lab apply -f -
apiVersion: v1
kind: Pod
metadata:
  name: p-$C
  labels: {lab: manual}
spec:
  terminationGracePeriodSeconds: 0
  containers:
  - name: c
    image: busybox:1.36
    command: ["sh", "-c", "env; sleep 9999"]
    resources:
      claims: [{name: g}]
  resourceClaims:
  - {name: g, resourceClaimName: $C}
EOF
