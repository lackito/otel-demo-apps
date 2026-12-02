# Protocol provenance

`demo.proto`, the root Apache-2.0 LICENSE, and Product Catalog's adapted
`otel-config.yaml` originate from open-telemetry/opentelemetry-demo commit
`2c4be61741536937f1486ecaf74f44dbfd15d707` (2026-10-21).
Copyright and license headers are retained. Ad uses Java agent 2.31.1,
the version pinned in that commit's `.env`. The smoke tests use these protocol
definitions to call Ad's GetAds and Product Catalog's list, get, and search RPCs.
Build both Dockerfiles with this repository root as context.

The catalog test fixture is copied without modification from the published
OpenTelemetry Demo Helm chart 0.38.4 (`products/products.json`). The current
Product Catalog smoke test uses it for expected product fields, seeds PostgreSQL
from `apps/product-catalog/test-catalog.sql`, and checks live database updates.
The chart compatibility test checks the database wiring and mounted OTLP config.
