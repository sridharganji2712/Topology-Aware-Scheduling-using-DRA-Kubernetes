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
