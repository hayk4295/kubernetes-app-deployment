# Kubernetes App Deployment

Check the wiring between a Deployment and a Service before asking anyone to deploy. This lab uses a Kubernetes-shaped JSON manifest for a fictional catalog app. It checks whether the selectors reach the intended pod template, maps Service port 80 to the container's named port 8080, and checks that the container declares HTTP readiness on that TCP port.

## Run it

Python 3.10+; no packages, Docker, Kubernetes, credentials or network required.

```sh
python preflight.py manifest.example.json
python preflight.py manifest.example.json --json
python -m unittest -v
```

The happy path ends in `passes-local-checks` and prints `catalog 80/TCP -> web:8080`. Exit 0 means these checks passed; 1 means at least one configuration issue was found; 2 means input could not be evaluated. JSON output reports each finding by check name.

## Practice

1. Copy the fixture to a new JSON file. Change only the Service selector's `track` from `stable` to `preview`. Run the checker again. The port mapping still exists on paper, but the selector finding explains why the Service would not choose this pod template.
2. Restore the selector. Change Service `targetPort` to numeric `8081`; note the unresolved target. Change it to numeric `8080`, which is equivalent here to the name `http`.
3. As a separate exercise, add another TCP port to the container and direct its HTTP readiness at that port. The tool distinguishes an existing HTTP probe from one aligned with the Service target. A production app may intentionally separate readiness and serving ports; this training policy keeps them aligned.

## Scope

This lab models one `apps/v1` Deployment and one `v1` internal ClusterIP Service in a JSON List, using exact label matches and declared ports. It does not read YAML, infer other matching workloads, handle expression selectors, perform Kubernetes API/admission validation, pull images or check real rollout health or probe responses. In real Kubernetes, a numeric target may work without a matching declared container port; this lab requires one to make the contract explicit. The example image registry is deliberately non-resolving. Do not apply the fixture to a real cluster.
