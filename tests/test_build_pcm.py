"""The archive must match KiCad's PCM layout exactly."""
import json
import os
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "kicad"))

import build_pcm  # noqa: E402

REPO = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                     ".."))


class BuildTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.out = tempfile.TemporaryDirectory()
        cls.archive, cls.submission = build_pcm.build(REPO, cls.out.name)
        with zipfile.ZipFile(cls.archive) as zf:
            cls.names = set(zf.namelist())
            cls.packed = json.loads(zf.read("metadata.json"))

    @classmethod
    def tearDownClass(cls):
        cls.out.cleanup()

    def test_metadata_sits_at_the_archive_root(self):
        self.assertIn("metadata.json", self.names)

    def test_plugin_code_is_under_plugins(self):
        for expected in ("plugins/plugin.json", "plugins/requirements.txt",
                         "plugins/action.py", "plugins/staging.py", "plugins/runner.py",
                         "plugins/summary.py"):
            self.assertIn(expected, self.names)

    def test_the_gate_package_travels_with_the_plugin(self):
        """The plugin imports gate/ — shipping without it installs a plugin
        that cannot run."""
        self.assertTrue(any(n.startswith("plugins/gate/") for n in self.names))
        self.assertIn("plugins/prefab_gate.py", self.names)

    def test_both_icons_are_present(self):
        self.assertIn("resources/icon.png", self.names)
        self.assertIn("plugins/icon24.png", self.names)

    def test_archive_metadata_omits_download_fields(self):
        """The spec forbids them inside the package."""
        for banned in ("download_sha256", "download_url", "download_size",
                       "install_size"):
            self.assertNotIn(banned, self.packed["versions"][0])

    def test_submission_metadata_carries_the_download_fields(self):
        version = self.submission["versions"][0]
        self.assertEqual(64, len(version["download_sha256"]))
        self.assertGreater(version["download_size"], 0)
        self.assertGreater(version["install_size"], 0)

    def test_the_sha256_actually_describes_the_archive(self):
        """A hash maintained beside the artifact rather than from it is the
        thing that drifts."""
        import hashlib
        with open(self.archive, "rb") as handle:
            actual = hashlib.sha256(handle.read()).hexdigest()
        self.assertEqual(actual,
                         self.submission["versions"][0]["download_sha256"])

    def test_version_has_no_prerelease_suffix(self):
        """The v2 schema rejects them; intent belongs in status."""
        self.assertRegex(self.submission["versions"][0]["version"],
                         r"^\d{1,4}(\.\d{1,4}(\.\d{1,6})?)?$")

    def test_identifier_matches_the_schema(self):
        self.assertRegex(self.submission["identifier"],
                         r"^[a-zA-Z][-a-zA-Z0-9.]{0,98}[a-zA-Z0-9]$")

    def test_required_top_level_fields_are_present(self):
        """resources is required by the v2 schema, though the prose docs read
        as though it were optional."""
        for field in ("name", "description", "description_full", "identifier",
                      "type", "author", "license", "resources", "versions"):
            self.assertIn(field, self.packed)

    def test_schema_bounded_fields_are_within_limits(self):
        self.assertLessEqual(len(self.packed["name"]), 200)
        self.assertLessEqual(len(self.packed["description"]), 500)
        self.assertLessEqual(len(self.packed["description_full"]), 5000)

    def test_tags_match_the_schema_pattern(self):
        for tag in self.packed.get("tags", []):
            self.assertRegex(tag, r"^[a-z][-a-z0-9]{0,48}[a-z0-9]$")

    def test_install_size_matches_kicads_rule(self):
        """KiCad recomputes install_size from the archive as the sum of every
        entry's uncompressed size, metadata.json included, and allows 1024
        bytes of deviation. Accumulating payload lengths during the build
        omitted metadata.json and failed their validator by 1786 bytes."""
        with zipfile.ZipFile(self.archive) as zf:
            expected = sum(e.file_size for e in zf.infolist() if not e.is_dir())
        self.assertEqual(expected,
                         self.submission["versions"][0]["install_size"])

    def test_every_entry_carries_a_pinned_timestamp(self):
        """writestr() stamps the build time and write() copies each file's
        mtime, so without pinning, the same source tree hashes differently on
        every build."""
        with zipfile.ZipFile(self.archive) as zf:
            stamps = {i.date_time for i in zf.infolist()}
        self.assertEqual({build_pcm.ZIP_EPOCH}, stamps)

    def test_the_archive_is_byte_reproducible(self):
        """Two builds of one source tree must hash identically, or the
        published sha256 cannot be checked by rebuilding and any stray rebuild
        between hashing and uploading silently invalidates the metadata.

        Perturbing an mtime rather than sleeping keeps this deterministic:
        zip timestamps have two-second resolution, so back-to-back builds hid
        the drift this guards against."""
        victim = os.path.join(REPO, "kicad", "plugin", "action.py")
        before = os.stat(victim)
        try:
            os.utime(victim, (before.st_atime - 86400, before.st_mtime - 86400))
            with tempfile.TemporaryDirectory() as again:
                second, _ = build_pcm.build(REPO, again)
                with open(self.archive, "rb") as a, open(second, "rb") as b:
                    self.assertEqual(a.read(), b.read())
        finally:
            os.utime(victim, (before.st_atime, before.st_mtime))

    def test_swig_versions_stop_before_kicad_11(self):
        """KiCad 11 removes the SWIG bindings the toolbar button is built on.
        A SWIG version without kicad_version_max is offered to KiCad 11 users
        and installs a button that cannot load. PCM assumes swig when runtime
        is absent."""
        for packed in (self.packed, self.submission):
            for entry in packed["versions"]:
                if entry.get("runtime", "swig") != "swig":
                    continue
                with self.subTest(version=entry["version"]):
                    self.assertIn("kicad_version_max", entry)
                    major = int(entry["kicad_version_max"].split(".")[0])
                    self.assertLess(major, 11)

    def test_plugin_json_names_files_that_ship(self):
        """KiCad drops an action whose entrypoint or icon is missing, and the
        only symptom is a button that never appears."""
        with zipfile.ZipFile(self.archive) as zf:
            plugin = json.loads(zf.read("plugins/plugin.json"))
        self.assertEqual(self.packed["identifier"], plugin["identifier"])
        self.assertEqual("python", plugin["runtime"]["type"])
        self.assertTrue(plugin["actions"])
        for action in plugin["actions"]:
            for name in ([action["entrypoint"]] + action["icons-light"]
                         + action["icons-dark"]):
                self.assertIn(f"plugins/{name}", self.names)

    def test_the_package_is_an_ipc_plugin(self):
        """PCM assumes swig when runtime is absent, and KiCad 11 has no swig."""
        self.assertEqual("ipc", self.packed["versions"][0]["runtime"])

    def test_nothing_shipped_imports_pcbnew(self):
        with zipfile.ZipFile(self.archive) as zf:
            for name in self.names:
                if name.endswith(".py"):
                    with self.subTest(name=name):
                        self.assertNotRegex(zf.read(name).decode(),
                                            r"(?m)^\s*(import|from) pcbnew")

    def test_no_pycache_is_shipped(self):
        self.assertFalse([n for n in self.names if "__pycache__" in n])
        self.assertFalse([n for n in self.names if n.endswith(".pyc")])


if __name__ == "__main__":
    unittest.main()
