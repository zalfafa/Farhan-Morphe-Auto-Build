import unittest
from unittest.mock import patch

from tools.resolve_version import (
    collect_target_versions,
    normalize_patch_repository,
    parse_version_tuple,
    patch_file_url,
    pick_supported_version,
    resolve,
)


class ResolveVersionTests(unittest.TestCase):
    def test_parse_version(self):
        self.assertEqual(parse_version_tuple("1.95.104"), (1, 95, 104))
        self.assertEqual(parse_version_tuple("7.92.0.977185651"), (7, 92, 0, 977185651))

    def test_normalize_github_shorthand(self):
        self.assertEqual(
            normalize_patch_repository("owner/repo"),
            ("github.com", "owner/repo"),
        )

    def test_normalize_codeberg_url(self):
        self.assertEqual(
            normalize_patch_repository(
                "kveld9/kveld-morphe-patches",
                "https://codeberg.org/kveld9/kveld-morphe-patches",
            ),
            ("codeberg.org", "kveld9/kveld-morphe-patches"),
        )

    def test_codeberg_raw_urls(self):
        repo = "kveld9/kveld-morphe-patches"
        self.assertEqual(
            patch_file_url("codeberg.org", repo, "main", "patches-bundle.json"),
            "https://codeberg.org/kveld9/kveld-morphe-patches/raw/branch/main/patches-bundle.json",
        )
        self.assertEqual(
            patch_file_url("codeberg.org", repo, "v2.13.0", "patches-list.json"),
            "https://codeberg.org/kveld9/kveld-morphe-patches/raw/tag/v2.13.0/patches-list.json",
        )

    def test_github_raw_url(self):
        self.assertEqual(
            patch_file_url("github.com", "owner/repo", "main", "patches-bundle.json"),
            "https://raw.githubusercontent.com/owner/repo/main/patches-bundle.json",
        )

    def test_collect_targets(self):
        data = {
            "patches": [{
                "compatiblePackages": [{
                    "packageName": "com.example.app",
                    "targets": [
                        {"version": "1.0.0"},
                        {"version": "2.0.0", "isExperimental": True},
                    ],
                }]
            }]
        }
        self.assertEqual(
            collect_target_versions(data, "com.example.app"),
            [("1.0.0", False), ("2.0.0", True)],
        )

    def test_collect_targets_hushgram_layout(self):
        data = {
            "patches": [{
                "compatiblePackages": {"com.example.app": ["3.0.0"]},
                "compatibility": [{
                    "packageName": "com.example.app",
                    "targets": [
                        {"version": "3.0.0", "experimental": False},
                        {"version": "4.0.0", "experimental": True},
                    ],
                }],
            }]
        }
        self.assertEqual(
            collect_target_versions(data, "com.example.app"),
            [("3.0.0", False), ("4.0.0", True)],
        )

    def test_experimental_flag_from_any_entry_wins(self):
        data = {
            "patches": [{
                "compatiblePackages": {"com.example.app": ["5.0.0"]},
                "compatibility": [{
                    "packageName": "com.example.app",
                    "targets": [{"version": "5.0.0", "experimental": True}],
                }],
            }]
        }
        targets = collect_target_versions(data, "com.example.app")
        self.assertEqual(targets, [("5.0.0", True)])
        self.assertEqual(pick_supported_version(targets), ("5.0.0", True))

    def test_prefers_highest_stable(self):
        self.assertEqual(
            pick_supported_version([("1.0.0", False), ("2.0.0", True), ("1.5.0", False)]),
            ("1.5.0", False),
        )

    def test_allows_experimental(self):
        self.assertEqual(
            pick_supported_version([("1.0.0", False), ("2.0.0", True)], allow_experimental=True),
            ("2.0.0", True),
        )

    def test_resolve_codeberg_uses_codeberg_urls(self):
        bundle = {
            "version": "2.13.0",
            "download_url": "https://codeberg.org/kveld9/kveld-morphe-patches/releases/download/v2.13.0/patches-2.13.0.mpp",
        }
        patch_list = {"patches": [{
            "compatiblePackages": [{
                "packageName": "com.brave.browser",
                "targets": [{"version": "1.100.62", "isExperimental": False}],
            }]
        }]}
        with patch("tools.resolve_version.fetch_json", side_effect=[bundle, patch_list]) as fetch:
            result = resolve(
                "kveld9/kveld-morphe-patches",
                "com.brave.browser",
                patch_repo_url="https://codeberg.org/kveld9/kveld-morphe-patches",
            )
        self.assertEqual(result["patch_repo_host"], "codeberg.org")
        self.assertEqual(result["apk_version"], "1.100.62")
        self.assertTrue(fetch.call_args_list[0].args[0].startswith("https://codeberg.org/"))
        self.assertTrue(fetch.call_args_list[1].args[0].startswith("https://codeberg.org/"))


if __name__ == "__main__":
    unittest.main()
