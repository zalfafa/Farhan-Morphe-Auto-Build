#!/usr/bin/env python3
"""Resolve the APK version and prebuilt .mpp URL from a patch repository.

Supported sources are GitHub and Codeberg. Existing owner/repo shorthand
continues to mean GitHub; set patch_repo_url in an app config to select Codeberg.
"""
import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request


def normalize_patch_repository(patch_repo, patch_repo_url=None):
    """Return (host, owner/repo) for GitHub or Codeberg repositories."""
    value = (patch_repo_url or patch_repo or "").strip()
    if not value:
        raise ValueError("patch repository is empty")

    if "://" not in value:
        host, path = "github.com", value
    else:
        parsed = urllib.parse.urlparse(value)
        host, path = (parsed.hostname or "").lower(), parsed.path.strip("/")

    if host not in ("github.com", "codeberg.org"):
        raise ValueError(
            f"Unsupported patch repository host: {host or value}. "
            "Supported hosts: github.com, codeberg.org"
        )

    path = path.removesuffix(".git").strip("/")
    parts = path.split("/")
    if len(parts) != 2 or not all(parts):
        raise ValueError("patch repository must be owner/repo or a repository URL")
    return host, "/".join(parts)


def patch_file_url(host, repository, ref, path):
    """Build a raw-file URL using the host's native URL layout."""
    if host == "codeberg.org":
        ref_kind = "tag" if ref.startswith("v") else "branch"
        return f"https://codeberg.org/{repository}/raw/{ref_kind}/{ref}/{path}"
    return f"https://raw.githubusercontent.com/{repository}/{ref}/{path}"


def fetch_json(url, token=None):
    headers = {"User-Agent": "morphe-auto-build", "Accept": "application/json"}
    req = urllib.request.Request(url, headers=headers)
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read(512).decode("utf-8", errors="replace").strip()
        suffix = f": {detail}" if detail else ""
        raise RuntimeError(f"GET {url} returned HTTP {exc.code}{suffix}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Unable to fetch {url}: {exc.reason}") from exc


def parse_version_tuple(ver):
    parts = re.findall(r"\d+", ver or "")
    return tuple(int(p) for p in parts) if parts else (0,)


def _target_experimental(target):
    return bool(target.get("isExperimental", target.get("experimental", False)))


def collect_target_versions(patches_list, package):
    """Return (version, is_experimental) pairs for one package."""
    found = {}

    def add(version, experimental=False):
        if version:
            key = str(version)
            found[key] = found.get(key, False) or bool(experimental)

    for patch in patches_list.get("patches") or []:
        if not isinstance(patch, dict):
            continue
        compatible = patch.get("compatiblePackages")
        if isinstance(compatible, dict):
            for version in compatible.get(package) or []:
                add(version)
        elif isinstance(compatible, list):
            for pkg in compatible:
                if not isinstance(pkg, dict) or pkg.get("packageName") != package:
                    continue
                for target in pkg.get("targets") or []:
                    if isinstance(target, dict):
                        add(target.get("version"), _target_experimental(target))
        for compat in patch.get("compatibility") or []:
            if not isinstance(compat, dict) or compat.get("packageName") != package:
                continue
            for target in compat.get("targets") or []:
                if isinstance(target, dict):
                    add(target.get("version"), _target_experimental(target))
    return list(found.items())


def pick_supported_version(targets, allow_experimental=False):
    if not targets:
        raise ValueError("No target versions for this package in patches-list.json")
    stable = [(v, e) for v, e in targets if not e]
    pool = targets if (allow_experimental or not stable) else stable
    uniq = {}
    for ver, exp in pool:
        uniq[ver] = uniq.get(ver, exp) or exp
    best = sorted(uniq.keys(), key=parse_version_tuple, reverse=True)[0]
    return best, uniq[best]


def resolve(patch_repo, package, allow_experimental=False, token=None,
            patch_repo_url=None):
    host, repository = normalize_patch_repository(patch_repo, patch_repo_url)
    source_token = token if host == "github.com" else None

    bundle_url = patch_file_url(host, repository, "main", "patches-bundle.json")
    bundle = fetch_json(bundle_url, source_token)
    mpp_version = str(bundle["version"])
    mpp_url = bundle["download_url"]

    tag = mpp_version if mpp_version.startswith("v") else f"v{mpp_version}"
    list_data, last_err = None, None
    for ref in (tag, "main"):
        url = patch_file_url(host, repository, ref, "patches-list.json")
        try:
            list_data = fetch_json(url, source_token)
            break
        except Exception as exc:  # noqa: BLE001 - fall back to default branch
            last_err = exc
    if list_data is None:
        raise RuntimeError(f"Failed to fetch patches-list.json from {host}: {last_err}")

    targets = collect_target_versions(list_data, package)
    apk_version, is_experimental = pick_supported_version(targets, allow_experimental)
    return {
        "patch_repo": repository,
        "patch_repo_host": host,
        "package": package,
        "mpp_version": mpp_version,
        "mpp_url": mpp_url,
        "apk_version": apk_version,
        "apk_experimental": is_experimental,
    }


def main():
    parser = argparse.ArgumentParser(
        description="Resolve the APK version supported by a patch bundle"
    )
    parser.add_argument("--config", help="Path to apps/<id>.json")
    parser.add_argument("--patch-repo", help="GitHub/Codeberg owner/repo")
    parser.add_argument("--patch-repo-url", help="Full GitHub/Codeberg repository URL")
    parser.add_argument("--package", help="Android package name")
    parser.add_argument("--allow-experimental", action="store_true")
    parser.add_argument("--json-out", help="Write the result JSON to a file (optional)")
    args = parser.parse_args()

    if args.config:
        with open(args.config, encoding="utf-8") as fh:
            cfg = json.load(fh)
        patch_repo = args.patch_repo or cfg["patch_repo"]
        patch_repo_url = args.patch_repo_url or cfg.get("patch_repo_url")
        package = args.package or cfg["package"]
        allow_exp = cfg.get("allow_experimental", False) or args.allow_experimental
    else:
        patch_repo, patch_repo_url, package = (
            args.patch_repo, args.patch_repo_url, args.package
        )
        allow_exp = args.allow_experimental
        if (not patch_repo and not patch_repo_url) or not package:
            parser.error("--config or (--patch-repo/--patch-repo-url + --package) is required")

    token = os.environ.get("GITHUB_TOKEN")
    try:
        result = resolve(
            patch_repo, package, allow_exp, token, patch_repo_url=patch_repo_url
        )
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)

    print(json.dumps(result, indent=2))
    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as fh:
            json.dump(result, fh, indent=2)
    if "GITHUB_OUTPUT" in os.environ:
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as fh:
            fh.write(f"mpp_version={result['mpp_version']}\n")
            fh.write(f"mpp_url={result['mpp_url']}\n")
            fh.write(f"apk_version={result['apk_version']}\n")


if __name__ == "__main__":
    main()
