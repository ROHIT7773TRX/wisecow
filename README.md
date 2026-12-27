# Wisecow — Containerization, Kubernetes Deployment, TLS & CI/CD

Containerized deployment of the [Wisecow](https://github.com/nyrahul/wisecow) web application on Kubernetes with automated GitHub Actions CI/CD (GHCR + optional CD rollout) and HTTPS/TLS termination via NGINX Ingress.

## Architecture

```mermaid
flowchart LR
    Dev["Developer Push (main)"] --> GHA["GitHub Actions CI/CD"]
    GHA -->|"Build & Smoke Test"| GHCR["GHCR (ghcr.io/rohit7773trx/wisecow)"]
    GHA -->|"Optional CD (KUBE_CONFIG secret)"| K8s["Kubernetes Cluster"]
    Client["Client (HTTPS :443)"] --> Ingress["NGINX Ingress (TLS Termination)"]
    Secret["TLS Secret (wisecow-tls)"] -.-> Ingress
    Ingress --> Svc["Service: wisecow-service (80 -> 4499)"]
    Svc --> Pods["Deployment: wisecow-deployment (2 Replicas)"]
```

## Repository Structure

```text
wisecow/
├── .github/workflows/ci-cd.yml   # CI/CD: validate K8s, build, smoke-test, push to GHCR, optional CD deploy
├── k8s/
│   ├── namespace.yaml            # Dedicated 'wisecow' namespace
│   ├── deployment.yaml           # 2-replica non-root Deployment with probes & resource limits
│   ├── service.yaml              # ClusterIP Service exposing port 80 -> 4499
│   ├── ingress.yaml              # NGINX Ingress with TLS & forced SSL redirect
│   ├── cert-manager-issuer.yaml  # Optional cert-manager self-signed & Let's Encrypt issuers
│   └── kustomization.yaml        # Kustomize entrypoint (`kubectl apply -k k8s/`)
├── scripts/
│   └── generate-tls-secret.sh    # Helper to generate self-signed TLS cert & K8s secret
├── Dockerfile                    # Ubuntu 22.04 image running as non-root user 'wisecow'
├── wisecow.sh                    # Wisecow bash HTTP server (port 4499)
├── .dockerignore
├── .gitattributes                # Enforces LF line endings for scripts/manifests
├── .gitignore
├── LICENSE
└── README.md
```

## Key Implementation Details

- **Non-root Container Security**: Runs as UID/GID `1000` (`wisecow`) with `allowPrivilegeEscalation: false` and dropped Linux capabilities.
- **Linux Compatibility**: Uses `netcat-openbsd` (required for `nc -lN`), adds `/usr/games` to `PATH` for `fortune` and `cowsay`, enforces LF line endings via `.gitattributes` and `sed` during image build, and returns proper `HTTP/1.1 200 OK` + `Content-Type: text/html; charset=utf-8` + `Connection: close` headers.
- **Safe Kubernetes Probes**: Uses `exec` probes (`test -p /app/response`) rather than raw TCP socket probes so health checks never deadlock the FIFO-based `nc -lN` server loop.
- **Automated CI Smoke Test**: GitHub Actions validates rendered Kustomize manifests, builds the container image, starts it, verifies `curl` receives `<pre>` output, and then pushes tagged images (`latest`, `sha-<short>`, semver) to GHCR.

---

## 1. Run Locally with Docker

```bash
# Build image
docker build -t wisecow:local .

# Run container
docker run --rm -p 4499:4499 wisecow:local

# Verify (in another terminal)
curl http://localhost:4499
```

Or pull the published image from GitHub Container Registry:

```bash
docker run --rm -p 4499:4499 ghcr.io/rohit7773trx/wisecow:latest
```

---

## 2. Deploy to Kubernetes (with TLS)

### Prerequisites
- A Kubernetes cluster (e.g., Minikube, kind, k3s, EKS, GKE, or AKS)
- `kubectl` configured for your cluster
- NGINX Ingress Controller installed (on Minikube: `minikube addons enable ingress`)
- `openssl` (for Option A below) or `cert-manager` (for Option B below)

### Option A: Quick Self-Signed TLS Secret (Local / Minikube)

```bash
# 1. Generate self-signed cert & create the 'wisecow-tls' secret
chmod +x scripts/generate-tls-secret.sh
./scripts/generate-tls-secret.sh

# 2. Deploy namespace, Deployment, Service, and TLS Ingress
kubectl apply -k k8s/

# 3. Wait for pods to be ready
kubectl rollout status deployment/wisecow-deployment -n wisecow
kubectl get pods,svc,ingress -n wisecow
```

### Option B: Automated TLS with `cert-manager`

```bash
# 1. Ensure cert-manager is installed in your cluster
# 2. Apply the ClusterIssuer and Certificate
kubectl apply -f k8s/cert-manager-issuer.yaml

# 3. Uncomment the cert-manager annotation in k8s/ingress.yaml, then apply:
kubectl apply -k k8s/
```

For a public domain with real trusted HTTPS certificates, update the commented `letsencrypt-prod` `ClusterIssuer` in [k8s/cert-manager-issuer.yaml](k8s/cert-manager-issuer.yaml) and replace `wisecow.local` in [k8s/ingress.yaml](k8s/ingress.yaml) with your domain.

### Verify Access

1. Map `wisecow.local` to your Ingress IP (e.g., `minikube ip` or LoadBalancer IP):
   ```text
   <INGRESS_IP> wisecow.local
   ```
2. Test HTTPS and HTTP -> HTTPS redirect:
   ```bash
   # Verify TLS endpoint (use -k for self-signed cert)
   curl -k https://wisecow.local

   # Verify HTTP redirects to HTTPS (308 Permanent Redirect)
   curl -I http://wisecow.local
   ```
3. Or access the Kubernetes Service directly without Ingress:
   ```bash
   kubectl port-forward -n wisecow svc/wisecow-service 8080:80
   curl http://localhost:8080
   ```

---

## 3. CI/CD Pipeline (GitHub Actions)

The workflow in [.github/workflows/ci-cd.yml](.github/workflows/ci-cd.yml) runs automatically on every push to `main`, version tag (`v*`), pull request, or manual dispatch:

1. **Validate K8s Manifests**: Runs `kubectl kustomize k8s/`.
2. **Build & Smoke Test**: Builds the Docker image with Buildx + GitHub Actions cache, starts the container, and checks `http://127.0.0.1:4499` returns `<pre>` ASCII art output.
3. **Push to GHCR**: Pushes `ghcr.io/rohit7773trx/wisecow:latest` and `sha-<short>` using the built-in `GITHUB_TOKEN` (no extra secrets required).
4. **Continuous Deployment (Optional Challenge Goal)**: Automatically deploys the new commit SHA image to Kubernetes if the `KUBE_CONFIG` repository secret is configured.

### Enabling Automatic CD Deployment

1. Base64-encode your kubeconfig:
   - Linux/macOS: `base64 -w0 ~/.kube/config`
   - PowerShell: `[Convert]::ToBase64String([IO.File]::ReadAllBytes("$HOME\.kube\config"))`
2. Go to **GitHub Repo → Settings → Secrets and variables → Actions → New repository secret**.
3. Create a secret named `KUBE_CONFIG` with the base64-encoded value.
4. Push to `main` — the `deploy` job will run `kubectl apply -k k8s/`, update the image tag, and verify rollout status.

*(If `KUBE_CONFIG` is not set yet, the CI build/test/push pipeline still passes cleanly and logs a notice to skip deployment.)*

---

## Upstream Attribution

Based on the original Wisecow application from [nyrahul/wisecow](https://github.com/nyrahul/wisecow) (Apache-2.0 License).
