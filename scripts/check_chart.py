#!/usr/bin/env python3
"""Check the custom service contracts against a pinned, locally rendered demo chart."""
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from ruamel.yaml import YAML

CHART = "opentelemetry-demo"
CHART_VERSION = "0.42.6"
CHART_REPO = "https://open-telemetry.github.io/opentelemetry-helm-charts"
MEMORY_LIMITS = {"ad": "300Mi", "product-catalog": "32Mi", "recommendation": "500Mi"}
COMPONENT = "app.kubernetes.io/component"


def expect(service, field, expected, actual):
    if actual != expected:
        raise AssertionError(f"{service}: {field}: expected {expected!r}, got {actual!r}")


def select(service, field, items, key, value):
    matches = [item for item in items if item.get(key) == value]
    if len(matches) != 1:
        found = [item.get(key) for item in items]
        raise AssertionError(f"{service}: {field}: expected one {value!r}, got {found!r}")
    return matches[0]


def workload(docs, service):
    deployments = [d for d in docs if d["kind"] == "Deployment"
                   and d["metadata"].get("labels", {}).get(COMPONENT) == service]
    expect(service, "Deployment count for component label", 1, len(deployments))
    template = deployments[0]["spec"]["template"]
    expect(service, "pod component label", service,
           template["metadata"]["labels"].get(COMPONENT))
    pod = template["spec"]
    return pod, select(service, "container name", pod.get("containers", []), "name", service)


def service_port(docs, owner, name, port):
    services = [d for d in docs if d["kind"] == "Service" and d["metadata"]["name"] == name]
    expect(owner, f"Service {name} count", 1, len(services))
    entry = select(owner, f"Service {name} port", services[0]["spec"].get("ports", []), "port", port)
    expect(owner, f"Service {name}:{port} targetPort", port, entry.get("targetPort", port))


def mounted_config(docs, owner, pod, container, path):
    mount = select(owner, "mount path", container.get("volumeMounts", []), "mountPath", path)
    volume = select(owner, f"volume for {path}", pod.get("volumes", []), "name", mount["name"])
    name = volume.get("configMap", {}).get("name")
    maps = [d for d in docs if d["kind"] == "ConfigMap" and d["metadata"]["name"] == name]
    expect(owner, f"ConfigMap count for {path} (volume {mount['name']})", 1, len(maps))
    return mount, maps[0].get("data", {})


def check_catalog(docs, pod, container, env):
    service = "product-catalog"
    try:
        db = urlsplit(env.get("DB_CONNECTION_STRING") or "")
        address = (db.scheme, db.hostname, db.port if db.port is not None else 5432, db.path)
    except ValueError as error:
        raise AssertionError(f"{service}: DB_CONNECTION_STRING: expected a PostgreSQL URI, "
                             f"got malformed address ({error})") from error
    expect(service, "DSN scheme, host, port and database",
           ("postgres", "astronomy-db", 5432, "/astronomy_db"), address)
    service_port(docs, service, "astronomy-db", 5432)
    wait = select(service, "database readiness init container", pod.get("initContainers", []),
                  "name", "wait-for-astronomy-db")
    command = " ".join(wait.get("command", []))
    if "nc " not in command or "astronomy-db 5432" not in command:
        raise AssertionError(f"{service}: readiness: expected TCP check of astronomy-db 5432, "
                             f"got {command!r}")

    db_pod, db_container = workload(docs, "astronomy-db")
    _, seed = mounted_config(docs, service, db_pod, db_container, "/docker-entrypoint-initdb.d")
    sql = seed.get("init.sql", "")
    for statement in (r"\connect astronomy_db", "CREATE TABLE catalog.products", "INSERT INTO catalog.products"):
        if statement not in sql:
            raise AssertionError(f"{service}: init.sql: expected {statement!r}, got zero matches "
                                 f"in mounted keys {list(seed)!r}")

    path = "/otel-config.yml"
    expect(service, "OTEL_CONFIG_FILE", path, env.get("OTEL_CONFIG_FILE"))
    mount, data = mounted_config(docs, service, pod, container, path)
    key = path.lstrip("/")
    expect(service, "telemetry mount subPath", key, mount.get("subPath"))
    config = YAML(typ="safe").load(data.get(key, "")) or {}
    for provider, group, mode in (("logger_provider", "processors", "batch"),
                                  ("tracer_provider", "processors", "batch"),
                                  ("meter_provider", "readers", "periodic")):
        endpoints = [item.get(mode, {}).get("exporter", {}).get("otlp_grpc", {}).get("endpoint")
                     for item in config.get(provider, {}).get(group, [])]
        expect(service, f"{key} {provider} OTLP/gRPC endpoints",
               ["${OTEL_EXPORTER_OTLP_ENDPOINT}"], endpoints)
    service_port(docs, service, "opamp-server", 4320)


def check_contract(docs, images):
    docs = [d for d in docs if d]
    for service, memory in MEMORY_LIMITS.items():
        pod, container = workload(docs, service)
        expect(service, "image", images[service], container.get("image"))
        limits = container.get("resources", {}).get("limits", {})
        expect(service, "memory limit", memory, limits.get("memory"))
        for port in ([8080, 9465] if service == "ad" else [8080]):
            select(service, "container port", container.get("ports", []), "containerPort", port)
            service_port(docs, service, service, port)

        entries = {entry["name"]: entry for entry in container.get("env", [])}
        env = {name: entry.get("value") for name, entry in entries.items()}
        field_ref = entries.get("OTEL_SERVICE_NAME", {}).get("valueFrom", {}).get("fieldRef", {})
        expect(service, "OTEL_SERVICE_NAME fieldRef",
               f"metadata.labels['{COMPONENT}']", field_ref.get("fieldPath"))
        otlp = 4318 if service == "ad" else 4317
        service_port(docs, service, "otel-collector", otlp)
        service_port(docs, service, "flagd", 8013)
        expected = {
            service.upper().replace("-", "_") + "_PORT": "8080",
            "OTEL_COLLECTOR_NAME": "otel-collector",
            "OTEL_EXPORTER_OTLP_ENDPOINT": f"http://$(OTEL_COLLECTOR_NAME):{otlp}",
            "FLAGD_HOST": "flagd",
            "FLAGD_PORT": "8013",
        }
        if service == "ad":
            expected.update(AD_PROMETHEUS_PORT="9465", OTEL_LOGS_EXPORTER="otlp")
        elif service == "recommendation":
            expected.update(PRODUCT_CATALOG_ADDR="product-catalog:8080", OTEL_PYTHON_LOG_CORRELATION="true",
                            PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION="python")
        else:
            expected.update(GOMEMLIMIT="16MiB", OPAMP_SERVER_ENDPOINT="ws://opamp-server:4320/v1/opamp")
            check_catalog(docs, pod, container, env)
        for name, value in expected.items():
            expect(service, name, value, env.get(name))


def main():
    yaml = YAML(typ="safe")
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["helm", "pull", CHART, "--repo", CHART_REPO, "--version", CHART_VERSION,
                        "--untar", "--untardir", tmp], check=True)
        chart = Path(tmp) / CHART
        metadata = yaml.load((chart / "Chart.yaml").read_text())
        expect(CHART, "downloaded chart version", CHART_VERSION, metadata.get("version"))
        args = ["helm", "template", "otel-demo", str(chart)]
        images = {}
        for index, service in enumerate(MEMORY_LIMITS, start=1):
            repo = f"example.invalid/{service}"
            tag = f"{index:040x}"
            images[service] = f"{repo}:{tag}"
            override = f"components.{service}.imageOverride"
            args.extend(["--set-string", f"{override}.repository={repo}",
                         "--set-string", f"{override}.tag={tag}"])
        check_contract(yaml.load_all(subprocess.check_output(args)), images)
    print(f"Chart {CHART_VERSION}: verified deployment contracts for {', '.join(images)}")


if __name__ == "__main__":
    main()
