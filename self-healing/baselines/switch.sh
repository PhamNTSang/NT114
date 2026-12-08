#!/usr/bin/env bash
set -euo pipefail
MODE=${1:-}
NS=online-boutique
SVCS="frontend cartservice checkoutservice currencyservice emailservice paymentservice productcatalogservice recommendationservice shippingservice adservice"
PROM=http://prometheus-kube-prometheus-prometheus.monitoring.svc.cluster.local:9090
# 30/11: 100 req/s/pod khong bao gio dat (tai nen ~18, dot bien ~72) -> KEDA = HPA. 25 = muc tai lam 1 pod
# frontend dat 70% CPU request (cung muc voi HPA, do bang request). Phai khop KEDA_RPS_PER_POD trong baselines.py
KEDA_RPS=25


kubectl -n $NS delete scaledobject --all --ignore-not-found 2>/dev/null || true
kubectl -n $NS delete hpa --all --ignore-not-found
kubectl -n selfheal scale deploy selfheal-controller --replicas=0 2>/dev/null || true


for s in $SVCS; do kubectl -n $NS scale deploy $s --replicas=1; done
kubectl -n $NS rollout status deploy --timeout=180s >/dev/null

case $MODE in
  native) echo "Baseline 0: Kubernetes mac dinh (ReplicaSet + liveness probe)";;
  hpa)
    for s in $SVCS; do kubectl -n $NS autoscale deployment $s --cpu-percent=70 --min=1 --max=5; done
    kubectl -n $NS get hpa;;
  keda)
    
    if ! kubectl get crd scaledobjects.keda.sh >/dev/null 2>&1; then
      echo "LOI: chua cai KEDA (helm install keda kedacore/keda -n keda --create-namespace)" >&2; exit 1
    fi
    for s in $SVCS; do
      # 03/12: trigger luong request CHI cho frontend - selfheal:ingress_rps:1m la luong request vao frontend va
      # nguong 25 req/s/pod duoc hieu chinh cho frontend (khop Sim: KEDA chi scale dich vu dich theo RPS). Truoc day
      # moi dich vu cung dung RPS cua ingress -> KB6 tren kind: ca 10 dich vu len 3-5 replica, 11 pod Pending.
      # Cac dich vu khac chi theo CPU (nhu HPA).
      RPS_TRIGGER=""
      if [ "$s" = "frontend" ]; then
        RPS_TRIGGER="
    - type: prometheus
      metadata:
        serverAddress: $PROM
        query: selfheal:ingress_rps:1m
        threshold: \"$KEDA_RPS\""
      fi
      cat <<EOF | kubectl apply -f -
apiVersion: keda.sh/v1alpha1
kind: ScaledObject
metadata: { name: $s, namespace: $NS }
spec:
  scaleTargetRef: { name: $s }
  pollingInterval: 15
  cooldownPeriod: 300
  minReplicaCount: 1
  maxReplicaCount: 5
  triggers:
    - type: cpu
      metricType: Utilization
      metadata: { value: "70" }$RPS_TRIGGER
EOF
    done
    kubectl -n $NS get scaledobject;;
  agent) kubectl -n selfheal scale deploy selfheal-controller --replicas=1;;
  *) echo "usage: $0 native|hpa|keda|agent"; exit 1;;
esac