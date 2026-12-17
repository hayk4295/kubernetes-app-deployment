import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
EXAMPLE = HERE / "manifest.example.json"


class DeploymentPreflightCLI(unittest.TestCase):
    def invoke(self, path, *options):
        return subprocess.run([sys.executable, str(HERE / "preflight.py"), str(path), *options],
                              text=True, capture_output=True, timeout=8)

    def changed(self, edit):
        value = json.loads(EXAMPLE.read_text())
        edit(*value["items"])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "manifest.json"
            source = json.dumps(value)
            path.write_text(source)
            result = self.invoke(path, "--json")
            self.assertEqual(path.read_text(), source)
        return result

    def findings(self, result):
        self.assertEqual(result.returncode, 1, result.stderr)
        return {f["check"] for f in json.loads(result.stdout)["findings"]}

    def test_example_maps_named_target(self):
        result = self.invoke(EXAMPLE)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("portfolio-lab/catalog (2 replicas): passes-local-checks", result.stdout)
        self.assertIn("catalog 80/TCP -> web:8080", result.stdout)

    def test_reports_both_selector_errors(self):
        def edit(deploy, svc):
            deploy["spec"]["selector"]["matchLabels"]["app"] = "different"
            svc["spec"]["selector"]["track"] = "preview"
        self.assertEqual(self.findings(self.changed(edit)), {"deployment-selector", "service-selector"})

    def test_numeric_target_matches_the_same_port(self):
        result = self.changed(lambda _d, s: s["spec"]["ports"][0].update(targetPort=8080))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["connections"][0]["container_port"], 8080)

    def test_omitted_target_defaults_to_exposed_port(self):
        result = self.changed(lambda _d, s: s["spec"]["ports"][0].pop("targetPort"))
        self.assertEqual(self.findings(result), {"target-port"})

    def test_namespace_and_zero_replicas_reported(self):
        def edit(d, s):
            d["spec"]["replicas"] = 0
            s["metadata"]["namespace"] = "elsewhere"
        self.assertEqual(self.findings(self.changed(edit)), {"namespace", "replicas"})

    def test_service_cannot_target_a_different_probe_port(self):
        def edit(d, _s):
            web = d["spec"]["template"]["spec"]["containers"][0]
            web["ports"].append({"name": "probe", "containerPort": 8081})
            web["readinessProbe"]["httpGet"]["port"] = "probe"
        self.assertEqual(self.findings(self.changed(edit)), {"target-readiness"})

    def test_ambiguous_target_cannot_resolve(self):
        def edit(d, _s):
            import copy
            containers = d["spec"]["template"]["spec"]["containers"]
            other = copy.deepcopy(containers[0])
            other["name"] = "other"
            containers.append(other)
        self.assertEqual(self.findings(self.changed(edit)), {"target-port"})

    def test_boolean_port_rejected(self):
        result = self.changed(lambda _d, s: s["spec"]["ports"][0].update(targetPort=True))
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("Input error", result.stderr)

    def test_missing_service_selector_and_external_type(self):
        def edit(_d, s):
            s["spec"].pop("selector")
            s["spec"]["type"] = "LoadBalancer"
        self.assertEqual(self.findings(self.changed(edit)), {"service-selector", "service-type"})

    def test_duplicate_json_key_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.json"
            path.write_text('{"kind":"List","kind":"Service"}')
            result = self.invoke(path)
        self.assertEqual(result.returncode, 2)
        self.assertIn("duplicate JSON key", result.stderr)


if __name__ == "__main__":
    unittest.main()
