import json
import tempfile
import unittest
from pathlib import Path

import validate_manifests as catalog


def download(name="base.zip"):
    return {
        "download_url": f"https://example.org/{name}",
        "zip_name": name,
        "sha256": "ab" * 32,
        "size_bytes": 123,
    }


class ManifestDownloadTests(unittest.TestCase):
    def validate(self, **fields):
        # Keep the live pack and synchronization rules in the validation path.
        data = json.loads(catalog.MANIFEST_PATHS[0].read_bytes())
        data["mods"].append({"id": "Fixture", **fields})
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "manifest.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            return "\n".join(catalog.validate_manifests([path]))

    def test_misnamed_overlay_fields_identify_mod_part_and_all_missing_keys(self):
        parts = [download(f"part-{i}.zip") for i in range(1, 34)]
        parts.append({"part": 34, "url": "https://example.org/overlay.zip",
                      "sha256": "ab" * 32, "size": 125754509})
        errors = self.validate(requiresJavaLoader=True, download_parts=parts)
        for field in ("download_url", "zip_name", "size_bytes"):
            self.assertRegex(errors, rf"manifest\.json.*Fixture.*download_parts\[34\].*{field}")

    def test_invalid_or_duplicate_parts_are_not_skipped(self):
        for parts in ([], "base.zip", [download(), None], [download(), download("BASE.zip")]):
            with self.subTest(parts=parts):
                self.assertRegex(self.validate(download_parts=parts), r"Fixture.*download_parts")

    def test_direct_and_multipart_downloads_validate_each_field(self):
        for key, value in (("download_url", " "), ("download_url", "ftp://example.org/a"),
                           ("download_url", "https://["), ("zip_name", "bad.jar"),
                           ("zip_name", ""), ("sha256", "g" * 64), ("sha256", None),
                           ("size_bytes", 0), ("size_bytes", True), ("size_bytes", None)):
            entry = {**download("overlay.zip"), key: value}
            for fields in (entry, {"download_parts": [download(), entry]}):
                with self.subTest(key=key, value=value, multipart="download_parts" in fields):
                    errors = self.validate(requiresJavaLoader=True, **fields)
                    self.assertRegex(errors, rf"Fixture.*{key}")

    def test_native_downloads_need_a_url_and_name_even_without_java(self):
        self.assertRegex(self.validate(zip_name="base.zip"), r"Fixture.*download_url")
        self.assertRegex(self.validate(download_parts=[{"download_url": "https://example.org/a"}]),
                         r"Fixture.*zip_name")

    def test_standalone_plugin_cannot_use_zip_parts(self):
        errors = self.validate(requiresJavaLoader=True, javaPluginMode="STANDALONE",
                               download_parts=[download()])
        self.assertRegex(errors, r"Fixture.*download_parts")

    def test_valid_download_shapes(self):
        self.assertEqual(self.validate(download_url="https://example.org/a", zip_name="a.zip"), "")
        self.assertEqual(self.validate(requiresJavaLoader=True, javaPluginMode="STANDALONE",
                                       **download("plugin.jar")), "")
        self.assertEqual(self.validate(requiresJavaLoader=True,
                                       download_parts=[download(), download("overlay.zip")]), "")
