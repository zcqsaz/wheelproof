import unittest
from unittest.mock import patch

import httpx

from resolver import plan, verify


WINDOWS = {"python": "3.8.18", "platform": "win_amd64"}
LINUX = {"python": "3.11.9", "platform": "manylinux_2_17_x86_64"}
DIGEST = "a" * 64
INDEX_URL = "https://pypi.org/simple/example-package/"
INDEX_MEDIA = "application/vnd.pypi.simple.v1+json"
RELEASE_URL = "https://pypi.org/pypi/example-package/1.2/json"


def wheel(name, *, requires_python=None, yanked=False, digest=DIGEST):
    filename = f"example_package-{name}.whl"
    return {
        "filename": filename, "requires-python": requires_python, "yanked": yanked,
        "hashes": {"sha256": digest}, "url": f"https://files.pythonhosted.org/packages/{filename}",
    }


def response(url, **body):
    return httpx.Response(200, json=body, request=httpx.Request("GET", url))


class ResolverTests(unittest.TestCase):
    @patch("resolver.httpx.get")
    def test_latest_common_version_uses_python_patch_and_preferred_wheel_tags(self, get):
        windows_wheel = wheel("1.2-cp38-cp38-win_amd64", requires_python=">=3.8.18")
        older_linux_wheel = wheel("1.2-cp38-abi3-manylinux2010_x86_64")
        preferred_linux_wheel = wheel("1.2-cp311-cp311-manylinux2014_x86_64")
        get.return_value = response(INDEX_URL, files=[
            windows_wheel,
            older_linux_wheel,
            preferred_linux_wheel,
            wheel("1.2-cp311-cp311-manylinux_2_28_x86_64"),
            wheel("1.2-py3-none-any"),
            wheel("1.3-py3-none-any", requires_python=">=3.8.19"),
            wheel("1.4-py3-none-any", yanked="Invalid upload"),
            wheel("1.5-py3-none-any", yanked=True),
            wheel("1.5rc1-py3-none-any"),
            wheel("1.6.dev1-py3-none-any"),
            wheel("2.0-py3-none-any"),
            {"filename": "example_package-1.9.tar.gz"},
        ])

        result = plan("Example_Package", ">=1,<2", [WINDOWS, LINUX])

        get.assert_called_once_with(INDEX_URL, headers={"Accept": INDEX_MEDIA}, timeout=15.0)
        self.assertEqual(result["project"], "example-package")
        self.assertEqual(result["status"], "candidate")
        self.assertEqual(result["version"], "1.2")
        self.assertEqual([file["filename"] for file in result["artifacts"]], [
            windows_wheel["filename"], preferred_linux_wheel["filename"],
        ])
        self.assertEqual(result["coverage"], [
            {**WINDOWS, "latest": "1.2", "count": 1},
            {**LINUX, "latest": "1.3", "count": 2},
        ])
        self.assertIsNone(result["requirement"])

    @patch("resolver.httpx.get")
    def test_windows_and_older_linux_abi3_wheels_can_have_disjoint_versions(self, get):
        get.return_value = response(INDEX_URL, files=[
            wheel("1.2-cp38-cp38-win_amd64"),
            wheel("1.3-cp38-abi3-manylinux2010_x86_64"),
            wheel("1.4-cp38-abi3-manylinux_2_28_x86_64"),
            wheel("1.5-cp38-abi3-linux_x86_64"),
        ])

        result = plan("example-package", "", [WINDOWS, LINUX])

        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["coverage"], [
            {**WINDOWS, "latest": "1.2", "count": 1},
            {**LINUX, "latest": "1.3", "count": 1},
        ])
        self.assertEqual(result["artifacts"], [])
        self.assertIsNone(result["version"])
        self.assertIsNone(result["requirement"])

    @patch("resolver.httpx.get")
    def test_verify_uses_fixed_release_endpoint_and_deduplicates_shared_wheel(self, get):
        shared = wheel("1.2-py2.py3-none-any")
        get.side_effect = [
            response(INDEX_URL, files=[shared]),
            response(RELEASE_URL, urls=[{
                "filename": shared["filename"], "url": shared["url"],
                "digests": {"sha256": DIGEST}, "requires_python": ">=3.8",
            }]),
        ]

        candidate = plan("example-package", "==1.2", [WINDOWS, LINUX])
        result = verify(candidate)

        self.assertEqual(candidate["status"], "candidate")
        self.assertIsNone(candidate["requirement"])
        self.assertEqual(result["status"], "verified")
        self.assertEqual(result["requirement"].split(), [
            "example-package==1.2", "\\", f"--hash=sha256:{DIGEST}",
        ])
        self.assertEqual(result["artifacts"], candidate["artifacts"])
        get.assert_called_with(RELEASE_URL, headers={"Accept": "application/json"}, timeout=15.0)

    @patch("resolver.httpx.get")
    def test_verify_rejects_missing_changed_or_yanked_wheels(self, get):
        selected = wheel("1.2-py3-none-any")
        get.return_value = response(INDEX_URL, files=[selected])
        candidate = plan("example-package", "==1.2", [WINDOWS])
        release_file = {
            "filename": selected["filename"], "url": selected["url"], "digests": {"sha256": DIGEST},
        }
        for label, files in {
            "missing": [],
            "digest changed": [{**release_file, "digests": {"sha256": "b" * 64}}],
            "URL changed": [{**release_file, "url": "https://files.pythonhosted.org/other.whl"}],
            "yanked": [{**release_file, "yanked": True}],
            "Python requirement changed": [{**release_file, "requires_python": ">=3.9"}],
        }.items():
            with self.subTest(label=label):
                get.return_value = response(RELEASE_URL, urls=files)
                with self.assertRaisesRegex(RuntimeError, "no longer matches"):
                    verify(candidate)

    @patch("resolver.httpx.get")
    def test_invalid_input_never_queries_pypi(self, get):
        for project, spec, targets in [
            ("../../requests", ">=1", [WINDOWS]),
            ("example-package", "1.2", [WINDOWS]),
            ("example-package", ">=1", []),
            ("example-package", ">=1", [WINDOWS] * 5),
            ("example-package", ">=1", [{**WINDOWS, "python": "3.8"}]),
            ("example-package", ">=1", [{**WINDOWS, "python": "3.15.0"}]),
            ("example-package", ">=1", [{**WINDOWS, "platform": "linux_x86_64"}]),
        ]:
            with self.subTest(project=project, spec=spec, targets=targets):
                with self.assertRaises(ValueError):
                    plan(project, spec, targets)
        get.assert_not_called()

    @patch("resolver.httpx.get")
    def test_upstream_failure_raises_instead_of_returning_blocked(self, get):
        get.side_effect = httpx.ReadTimeout("upstream timed out")
        with self.assertRaisesRegex(RuntimeError, "Could not read PyPI"):
            plan("example-package", "", [WINDOWS])

    @patch("resolver.httpx.get")
    def test_invalid_wheel_hash_cannot_be_a_candidate(self, get):
        get.return_value = response(INDEX_URL, files=[wheel("1.2-py3-none-any", digest="invalid")])
        with self.assertRaisesRegex(RuntimeError, "valid SHA-256"):
            plan("example-package", "", [WINDOWS])


if __name__ == "__main__":
    unittest.main()
