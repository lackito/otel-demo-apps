# Build and release

Ad, Product Catalog, and Recommendation are built from this repository and
run with OpenTelemetry Demo Helm chart **0.42.6**. See [branching](docs/BRANCHING.md)
for the feature → kind → main workflow.

## Build and test locally

Use Docker, Go, Helm, and Python 3.12. Run from the repository root:

```bash
python3.12 -m venv .venv-smoke
. .venv-smoke/bin/activate
python -m pip install --only-binary=:all: ruamel.yaml==0.18.16 grpcio==1.78.0 grpcio-tools==1.78.0
python -m unittest discover -s tests -v
(cd apps/product-catalog && go test -race ./...)
python scripts/check_chart.py

docker build -f apps/ad/Dockerfile -t ad:test .
docker build -f apps/product-catalog/Dockerfile -t catalog:test .
docker build -t recommendation:test apps/recommendation
python scripts/smoke.py ad ad:test
python apps/product-catalog/smoke.py catalog:test
python apps/recommendation/smoke.py recommendation:test
```

The chart check renders isolated candidate images for all three services with
Helm (CI uses v3.17.3). It checks ports, memory limits, telemetry and service
dependencies. Product Catalog reads PostgreSQL and mounts its telemetry config.
Its smoke test seeds a database and verifies that a row update is visible over gRPC.

The smoke tests check requests, gRPC health, and OTLP traces, metrics, and logs
at a local test receiver. Recommendation also checks flagd-v1 evaluation under
concurrent requests for 120 seconds. Containers use the chart's service memory
budgets. These tests do not verify a cluster's telemetry storage.

Python 3.12 matches CI and has wheels for the pinned test dependencies. Docker
must be able to reach the test host through `host.docker.internal`. CI runs
native ARM64 and AMD64 checks; kind publishing builds ARM64 images.

## Release a service

| Target | Branch | Workflow file | Registry |
| --- | --- | --- | --- |
| kind | `kind` | `<service>-kind-release.yml` | GHCR `otel-demo-kind-<service>` |
| AWS | `main` | `<service>-aws-release.yml` | ECR `<service>` |

Replace `<service>` with `ad`, `product-catalog`, or `recommendation`.
A matching source change starts its release, or you can dispatch the workflow
manually from its target branch. Changes to `scripts/promote.py` can start all
three releases. The Ad and Product Catalog path filters also include `pb/**`,
including documentation. The chart checker and this guide alone trigger CI on
pull requests and pushes to `kind` or `main`.
Each image is tagged with its full source commit SHA.

KIND publishing needs public GHCR packages and `KIND_GITOPS_REPOSITORY_TOKEN`
with write access to kind GitOps. Cluster validation needs a running platform. Publication
uses the automatic `GITHUB_TOKEN`. Each KIND workflow builds and smoke-tests its
ARM64 image before pushing. Ad and Product Catalog then pull anonymously and
repeat their smoke tests. Recommendation checks anonymous manifest access.
If the first anonymous access check fails because a new package is private,
make it public and rerun the workflow.

AWS needs infrastructure layers 02, 03, and 04, the shared GitHub OIDC provider,
`AWS_GITOPS_REPOSITORY_TOKEN`, and `AWS_RELEASES_ENABLED=true`. Each service uses
OIDC to assume its own ECR publisher role without static AWS keys. The branch
and variable gate also apply to manual dispatch. Each job reuses the run's full
SHA tag if present in ECR. Otherwise it builds and pushes the image. It pulls
and smoke-tests that tag before promotion.

The AWS OIDC audience is `sts.amazonaws.com` and the trusted subject is:

```text
repo:lackito@6595109/otel-demo-apps@1305341394:ref:refs/heads/main
```

Release checks must pass before promotion. `scripts/promote.py --target kind|aws`
updates only the chosen service's image override, preserving other settings and
retrying concurrent Git pushes. When the edit produces no diff, promotion
succeeds without creating a commit. A failed smoke test or promotion can leave
an image in ECR, so inspect the failed step before rerunning.

## Verify deployment

1. Confirm the service's release job succeeded.
2. Match the repository and SHA tag in GitOps with the release. Confirm Argo CD
   is synced to the revision containing that override, including after a no-op promotion.
3. Run `make application-validate` from the target environment's infrastructure repository.
4. Match the deployed image reference to that override. Resolve the tag in the
   target registry for this build. For a single manifest, compare its digest
   with the digest in the pod image ID. For an OCI index, check both the index
   and the child manifest for the node's OS and architecture. Record which matches.
5. Exercise the storefront and inspect traces, metrics, and logs.

Kind stores application logs in OpenSearch. AWS OpenSearch is disabled and its
Collector still has an OpenSearch logs exporter; AWS log storage needs separate
configuration. Healthy rollouts alone do not verify downstream telemetry.

After layer 04 recreates empty ECR repositories, compare apps `main` with all
three GitOps image SHAs before dispatching. If they match, run **all three**
AWS release workflows from that revision of `main`. Pods retry their pulls
as the tags become available. Rebuilding the same Git SHA can produce a new
OCI digest, as observed on the second EKS 1.37 deployment. If `main` has
advanced, dispatching will publish and promote the newer SHA. The workflows
have no historical-SHA input.

## Rollback

Revert only the affected service's image override to a verified image that still
exists. Preserve unrelated releases. Argo CD applies the GitOps change. Removing
an override restores that service's pinned upstream chart image.

## Service details

- [Ad](apps/ad/README.md): contextual ads, Java agent, and custom metrics.
- [Product Catalog](apps/product-catalog/README.md): PostgreSQL-backed products and live queries.
- [Recommendation](apps/recommendation/README.md): catalog-backed recommendations and flagd compatibility.
- [Protocol provenance](pb/README.md): upstream sources and licenses.

