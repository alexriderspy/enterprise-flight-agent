#!/bin/sh
# builds the image, creates the secrets and rolls everything out
set -e
cd "$(dirname "$0")"
[ -f keys/private.pem ] || sh make_keys.sh
docker build -t flight-agent:1.0.0 .
kubectl apply -f k8s/00-config.yaml

secret() { kubectl -n flights create "$@" --dry-run=client -o yaml | kubectl apply -f -; }
if ! kubectl -n flights get secret database >/dev/null 2>&1; then
  PASSWORD=$(openssl rand -hex 16)
  secret secret generic database --from-literal=password="$PASSWORD" \
    --from-literal=url="postgresql://agent:$PASSWORD@db:5432/flights"
fi
secret secret generic private-key --from-file=keys/private.pem
secret secret generic public-key --from-file=keys/public.pem
secret configmap schema --from-file=db/

kubectl apply -f k8s/
kubectl -n flights rollout status statefulset/db --timeout=180s
for name in flights bookings rules payments api; do
  kubectl -n flights rollout status "deployment/$name" --timeout=180s
done
