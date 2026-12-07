"""build-image.sh --dry-run: form fields -> BUILD_IMAGE JSON that passes the schema."""
import json
import pathlib
import shutil
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "03.sandbox_deploy" / "build-image.sh"
SCHEMA = ROOT / "03.sandbox_deploy" / "03.1.request" / "image-build.schema.json"


class BuildImageCliTests(unittest.TestCase):
    def setUp(self):
        # Run a copy so .local/ is written outside the repository.
        self.work = pathlib.Path(tempfile.mkdtemp())
        (self.work / "03.sandbox_deploy").mkdir()
        shutil.copy(SCRIPT, self.work / "03.sandbox_deploy" / "build-image.sh")
        (self.work / "03.sandbox_deploy" / "03.1.request").mkdir()
        shutil.copy(SCHEMA, self.work / "03.sandbox_deploy" / "03.1.request" / "image-build.schema.json")
        self.addCleanup(shutil.rmtree, self.work)

    def run_script(self, *args):
        return subprocess.run(
            ["bash", str(self.work / "03.sandbox_deploy" / "build-image.sh"), *args, "--dry-run"],
            capture_output=True, text=True,
        )

    def test_form_fields_become_a_valid_request(self):
        pip_file = self.work / "pip.txt"
        pip_file.write_text("# comment\npandas==2.2.2\n\n  tabulate  \n", encoding="utf-8")
        result = self.run_script("--name", "jupyter-ds", "--tag", "v1", "--pip-file", str(pip_file),
                                 "--pip", "scikit-learn>=1.4", "--apt", "graphviz",
                                 "--index-url", "https://pypi.example.com/simple", "--description", "시험")
        self.assertEqual(result.returncode, 0, result.stderr)
        request = json.loads((self.work / ".local" / "build-image-request.json").read_text(encoding="utf-8"))
        image = request["image"]
        self.assertEqual(image["pip"], ["pandas==2.2.2", "tabulate", "scikit-learn>=1.4"])
        self.assertEqual(image["apt"], ["graphviz"])
        self.assertTrue(image["base"].endswith("@sha256:" + "0" * 64))
        try:
            import jsonschema
        except ImportError:
            self.skipTest("jsonschema not installed")
        jsonschema.validate(request, json.loads(SCHEMA.read_text(encoding="utf-8")))

    def test_sudoers_only_image(self):
        result = self.run_script("--name", "jupyter-r", "--tag", "v1",
                                 "--sudoers", "ALL ALL=(root) NOPASSWD: /opt/conda/lib/R/bin/R")
        self.assertEqual(result.returncode, 0, result.stderr)
        image = json.loads((self.work / ".local" / "build-image-request.json").read_text(encoding="utf-8"))["image"]
        self.assertEqual(image["sudoers"], ["ALL ALL=(root) NOPASSWD: /opt/conda/lib/R/bin/R"])
        self.assertNotIn("pip", image)

    def test_preset_only_image(self):
        result = self.run_script("--name", "vm-compat", "--tag", "v1", "--preset", "gcc11", "--preset", "gcloud-sdk")
        self.assertEqual(result.returncode, 0, result.stderr)
        image = json.loads((self.work / ".local" / "build-image-request.json").read_text(encoding="utf-8"))["image"]
        self.assertEqual(image["presets"], ["gcc11", "gcloud-sdk"])

    def test_bad_input_stops_before_upload(self):
        for args, message in (
            (["--name", "Bad", "--tag", "v1", "--pip", "six"], "이름 형식 오류"),
            (["--name", "ok", "--tag", "v1"], "--pip · --apt · --sudoers · --preset"),
            (["--name", "ok", "--tag", "v1", "--preset", "rm-rf"], "알 수 없는 --preset"),
            (["--name", "ok", "--tag", "v1", "--sudoers", "Defaults env_reset"], "sudoers 줄 형식 오류"),
            (["--name", "ok", "--tag", "v1", "--pip", "six; rm -rf /"], "pip 패키지 형식 오류"),
            (["--name", "ok", "--tag", "v1", "--apt", "Bad_Pkg"], "OS 패키지 형식 오류"),
        ):
            result = self.run_script(*args)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(message, result.stderr)


if __name__ == "__main__":
    unittest.main()
