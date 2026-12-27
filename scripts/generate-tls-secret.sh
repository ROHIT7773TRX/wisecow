#!/usr/bin/env bash
set -euo pipefail

NAMESPACE="${NAMESPACE:-wisecow}"
SECRET_NAME="${SECRET_NAME:-wisecow-tls}"
HOST="${HOST:-wisecow.local}"
DAYS="${DAYS:-365}"

TMPDIR=$(mktemp -d)
trap 'rm -rf "$TMPDIR"' EXIT

echo "Generating self-signed TLS certificate for ${HOST} (${DAYS} days)..."
openssl req -x509 -nodes -days "$DAYS" -newkey rsa:2048 \
  -keyout "$TMPDIR/tls.key" \
  -out "$TMPDIR/tls.crt" \
  -subj "/CN=${HOST}/O=wisecow" \
  -addext "subjectAltName=DNS:${HOST}"

echo "Ensuring namespace '${NAMESPACE}' exists..."
kubectl create namespace "$NAMESPACE" --dry-run=client -o yaml | kubectl apply -f -

echo "Creating/updating TLS secret '${SECRET_NAME}' in namespace '${NAMESPACE}'..."
kubectl create secret tls "$SECRET_NAME" \
  --cert="$TMPDIR/tls.crt" \
  --key="$TMPDIR/tls.key" \
  --namespace="$NAMESPACE" \
  --dry-run=client -o yaml | kubectl apply -f -

echo "Done! TLS secret '${SECRET_NAME}' is ready in namespace '${NAMESPACE}'."
