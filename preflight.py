"""Verify the wiring of one declared Deployment and one internal Service, offline."""
import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import sys


class InvalidManifest(ValueError):
    """Input cannot be evaluated within this lab's model."""


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InvalidManifest(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def reject_constant(value):
    raise InvalidManifest(f"unsupported JSON value {value}")


def object_at(record, key):
    value = record.get(key)
    if not isinstance(value, dict):
        raise InvalidManifest(f"{key} must be an object")
    return value


def named(record, key):
    value = record.get(key)
    if not isinstance(value, str) or not value.strip():
        raise InvalidManifest(f"{key} must be a nonempty string")
    return value


def labels(value, context):
    if not value or any(
        not isinstance(k, str) or not k
        or not isinstance(v, str) for k, v in value.items()
    ):
        raise InvalidManifest(f"{context} must be a nonempty string map")
    return value


def port_value(value, allow_name=True):
    if type(value) is int and 1 <= value <= 65535:
        return value
    if allow_name and isinstance(value, str) and value.strip():
        return value
    raise InvalidManifest("expected a port number from 1 to 65535 or a valid name")


def protocol(record):
    pname = record.get("protocol", "TCP")
    if pname not in ("TCP", "UDP", "SCTP"):
        raise InvalidManifest("unsupported port protocol")
    return pname


def objects(record, key, optional=False):
    value = record.get(key, []) if optional else record.get(key)
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise InvalidManifest(f"{key} must be an array of objects")
    if not optional and not value:
        raise InvalidManifest(f"{key} may not be empty")
    return value


def selected_by(selector, pod_labels):
    return all(pod_labels.get(key) == value for key, value in selector.items())


@dataclass(frozen=True)
class Container:
    name: str
    readiness_port: int | None


def review(manifest):
    if not isinstance(manifest, dict) or manifest.get("kind") != "List":
        raise InvalidManifest("expected a Kubernetes kind: List object")
    by_kind = {}
    for item in objects(manifest, "items"):
        kind = item.get("kind")
        if kind not in ("Deployment", "Service") or kind in by_kind:
            raise InvalidManifest("expected exactly one Deployment and one Service")
        by_kind[kind] = item
    if len(by_kind) != 2:
        raise InvalidManifest("expected exactly one Deployment and one Service")
    deploy, service = by_kind["Deployment"], by_kind["Service"]
    if deploy.get("apiVersion") != "apps/v1" or service.get("apiVersion") != "v1":
        raise InvalidManifest("expected apps/v1 Deployment and v1 Service")
    deploy_meta, service_meta = object_at(deploy, "metadata"), object_at(service, "metadata")
    namespace = named(deploy_meta, "namespace") if "namespace" in deploy_meta else "default"
    service_ns = named(service_meta, "namespace") if "namespace" in service_meta else "default"
    deploy_name, service_name = named(deploy_meta, "name"), named(service_meta, "name")
    spec, svc = object_at(deploy, "spec"), object_at(service, "spec")
    findings = []

    def flag(check, message):
        findings.append({"check": check, "message": message})

    if namespace != service_ns:
        flag("namespace", f"Deployment namespace {namespace!r} differs from Service namespace {service_ns!r}.")

    replicas = spec.get("replicas", 1)
    if type(replicas) is not int or replicas < 0:
        raise InvalidManifest("replicas must be a nonnegative integer")
    if replicas == 0:
        flag("replicas", "Deployment declares zero replicas.")

    selector = object_at(spec, "selector")
    if selector.get("matchExpressions"):
        raise InvalidManifest("matchExpressions is outside this lab's scope")
    deployment_labels = labels(object_at(selector, "matchLabels"), "Deployment matchLabels")
    template = object_at(spec, "template")
    pod_labels = labels(object_at(object_at(template, "metadata"), "labels"), "pod labels")
    if not selected_by(deployment_labels, pod_labels):
        flag("deployment-selector", "Deployment matchLabels do not match the pod template.")
    svc_labels = svc.get("selector", {})
    if not isinstance(svc_labels, dict):
        raise InvalidManifest("Service selector must be an object")
    if not svc_labels:
        flag("service-selector", "Service has no selector; this lab expects pod selection.")
    elif not selected_by(labels(svc_labels, "Service selector"), pod_labels):
        flag("service-selector", "Service selector does not match the pod template.")
    if svc.get("type", "ClusterIP") != "ClusterIP" or svc.get("clusterIP") == "None":
        flag("service-type", "Expected a non-headless internal ClusterIP Service.")

    names, endpoints = set(), []
    for container in objects(object_at(template, "spec"), "containers"):
        name = named(container, "name")
        named(container, "image")
        if name in names:
            raise InvalidManifest(f"duplicate container {name!r}")
        names.add(name)
        declared = []
        for port in objects(container, "ports", optional=True):
            number = port_value(port.get("containerPort"), allow_name=False)
            port_name = named(port, "name") if "name" in port else None
            proto = protocol(port)
            declared.append((number, port_name, proto))
        probe = container.get("readinessProbe")
        readiness_port = None
        if isinstance(probe, dict) and isinstance(probe.get("httpGet"), dict):
            http_get = probe["httpGet"]
            dest = port_value(http_get.get("port"))
            path = http_get.get("path", "/")
            if not isinstance(path, str) or not path.startswith("/"):
                raise InvalidManifest("HTTP readiness path must begin with /")
            matches = [n for n, alias, proto in declared if proto == "TCP" and dest in (n, alias)]
            if len(matches) == 1:
                readiness_port = matches[0]
        if readiness_port is None:
            flag("readiness", f"{name}: expected HTTP readiness on one declared TCP port.")
        entry = Container(name, readiness_port)
        endpoints.extend((n, alias, proto, entry) for n, alias, proto in declared)
    connections = []
    seen_ports = set()
    for port in objects(svc, "ports"):
        exposed = port_value(port.get("port"), allow_name=False)
        target = port_value(port.get("targetPort", exposed))
        proto = protocol(port)
        if (exposed, proto) in seen_ports:
            raise InvalidManifest("duplicate Service port/protocol")
        seen_ports.add((exposed, proto))
        hits = [(n, c) for n, alias, p, c in endpoints if p == proto and target in (n, alias)]
        if len(hits) != 1:
            flag("target-port", f"{exposed}/{proto} target {target!r} has {len(hits)} declared matches; expected one.")
            continue
        number, container = hits[0]
        connections.append({"service_port": exposed, "protocol": proto,
                            "container": container.name, "container_port": number})
        if proto == "TCP" and container.readiness_port != number:
            flag("target-readiness", f"{exposed}/TCP target does not match the HTTP readiness port on {container.name}.")

    return {"deployment": deploy_name, "service": service_name, "namespace": namespace,
            "replicas": replicas, "connections": connections, "findings": findings,
            "status": "needs-review" if findings else "passes-local-checks"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--json", action="store_true", help="emit a machine-readable report")
    args = parser.parse_args()
    try:
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"),
                              object_pairs_hook=unique_keys, parse_constant=reject_constant)
        result = review(manifest)
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"Input error: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"{result['namespace']}/{result['deployment']} ({result['replicas']} replicas): {result['status']}")
        for c in result["connections"]:
            print(f"  {result['service']} {c['service_port']}/{c['protocol']} -> {c['container']}:{c['container_port']}")
        for finding in result["findings"]:
            print(f"  [{finding['check']}] {finding['message']}")
    return int(bool(result["findings"]))


if __name__ == "__main__":
    raise SystemExit(main())
