#!/usr/bin/env bash
# Dung lai toan bo stack tren kind 
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

echo "=== 1. Tao cum kind ==="
kind get clusters | grep -q '^selfheal$' || kind create cluster --config "$ROOT/kubernetes/local/kind-config.yaml"
# 04/12: cum kind da co thi 'kind create' khong chay nen context KHONG tu doi -> helm/kubectl ben duoi di vao
# context dang chon (vd kltn-eks: cum da xoa -> "cluster unreachable"; neu EKS con song se cai nham len EKS)
kubectl config use-context kind-selfheal
[ "$(kubectl config current-context)" = "kind-selfheal" ] || { echo "LOI: context khong phai kind-selfheal" >&2; exit 1; }

echo "=== 2. Helm repos ==="
helm repo add ingress-nginx https://kubernetes.github.io/ingress-nginx
helm repo add metrics-server https://kubernetes-sigs.github.io/metrics-server/
helm repo add chaos-mesh https://charts.chaos-mesh.org
helm repo add kedacore https://kedacore.github.io/charts
helm repo update

echo "=== 3. Prometheus stack ==="
PROM_EXTRA_VALUES="$ROOT/kubernetes/local/prometheus-lite-values.yaml" \
  bash "$ROOT/monitoring/prometheus/install.sh"

echo "=== 4. Ingress NGINX ==="
helm upgrade --install ingress-nginx ingress-nginx/ingress-nginx \
  -n ingress-nginx --create-namespace \
  -f "$ROOT/kubernetes/ingress/ingress-nginx-values.yaml" \
  --set controller.service.type=NodePort --wait

echo "=== 5. metrics-server  ==="
helm upgrade --install metrics-server metrics-server/metrics-server -n kube-system \
  --set 'args={--kubelet-insecure-tls}' --wait

echo "=== 6. Online Boutique va Ingress ==="
kubectl create namespace online-boutique --dry-run=client -o yaml | kubectl apply -f -
kubectl apply -k "$ROOT/kubernetes/online-boutique"
kubectl apply -f "$ROOT/kubernetes/ingress/ingress.yaml"
kubectl -n online-boutique wait --for=condition=available deploy --all --timeout=600s

echo "=== 7. Chaos Mesh  ==="
# 2.8.9: ban 2.7.2 khong tiem duoc pod-failure (KB1) vao pod co preStop "sleep" (loi "must specify a handler type")
CHAOS_MESH_VERSION=2.8.9
# cum da cai ban cu: helm upgrade KHONG cap nhat CRD -> ap CRD cua ban moi truoc (cai moi thi helm tu cai CRD)
if helm -n chaos-mesh status chaos-mesh >/dev/null 2>&1; then
  CM_TMP="$(mktemp -d)"
  helm pull chaos-mesh/chaos-mesh --version "$CHAOS_MESH_VERSION" --untar -d "$CM_TMP"
  kubectl apply --server-side --force-conflicts -f "$CM_TMP/chaos-mesh/crds/"
  rm -rf "$CM_TMP"
fi
MSYS_NO_PATHCONV=1 helm upgrade --install chaos-mesh chaos-mesh/chaos-mesh -n chaos-mesh --create-namespace \
  --set chaosDaemon.runtime=containerd \
  --set chaosDaemon.socketPath=/run/containerd/containerd.sock \
  --set controllerManager.replicaCount=1 \
  --set dashboard.create=false \
  --version "$CHAOS_MESH_VERSION" --wait --timeout 20m

echo "=== 8. Recording rules + Locust  ==="
kubectl apply -f "$ROOT/monitoring/prometheus/selfheal-rules.yaml"
kubectl apply -f "$ROOT/chaos-testing/locust/k8s/"
kubectl -n loadtest scale deploy/locust-worker --replicas=1  

echo "Xong. Prometheus: kubectl -n monitoring port-forward svc/prometheus-kube-prometheus-prometheus 9090"
echo "Tam dung cum (nha RAM): docker stop selfheal-control-plane | bat lai: docker start selfheal-control-plane"