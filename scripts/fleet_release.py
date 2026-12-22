#!/usr/bin/env python3
"""Publish an opt-in fleet manifest only for CI-green master revisions."""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import urllib.error
import urllib.request
from urllib.parse import urlencode

REPOSITORY = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*/(?!\.{1,2}$)[A-Za-z0-9_.-]+")
COMMIT = re.compile(r"[0-9a-f]{40}")
RELEASE_BRANCH = "fleet-release"
RELEASE_FILE = "fleet-release.json"


def validate_manifest(data):
    if not isinstance(data, dict) or type(data.get("schema")) is not int or data["schema"] != 1:
        raise ValueError("unsupported fleet manifest")
    for component in ("cockpit", "telemetry"):
        row = data.get(component)
        if (not isinstance(row, dict)
                or not isinstance(row.get("repository"), str)
                or not REPOSITORY.fullmatch(row["repository"])
                or not isinstance(row.get("commit"), str)
                or not COMMIT.fullmatch(row["commit"])
                or type(row.get("ci_run_id")) is not int
                or row["ci_run_id"] <= 0):
            raise ValueError(f"invalid fleet {component}")
    return data


def api(path, method="GET", data=None, missing_ok=False):
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "orrery-fleet-release",
               "X-GitHub-Api-Version": "2022-11-28"}
    if token := os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = "Bearer " + token
    body = None if data is None else json.dumps(data).encode()
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request("https://api.github.com/" + path, data=body,
                                     headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code == 404 and missing_ok:
            return None
        raise


def master(repo, request=api):
    sha = request(f"repos/{repo}/commits/master")["sha"]
    if not isinstance(sha, str) or not COMMIT.fullmatch(sha):
        raise ValueError("invalid master revision")
    return sha


def green_revision(repo, sha, request=api):
    query = urlencode({"head_sha": sha, "branch": "master", "event": "push", "per_page": 20})
    runs = request(f"repos/{repo}/actions/workflows/tests.yml/runs?{query}")["workflow_runs"]
    matches = [run for run in runs
               if run.get("head_sha") == sha and run.get("head_branch") == "master"
               and run.get("event") == "push"
               and (run.get("head_repository") or {}).get("full_name", "").lower() == repo.lower()]
    if not matches:
        return None
    newest = max(matches, key=lambda run: (run["created_at"], run["id"]))
    if newest.get("status") != "completed" or newest.get("conclusion") != "success":
        return None
    return {"repository": repo, "commit": sha, "ci_run_id": newest["id"]}


def select_release(cockpit, telemetry, request=api):
    if not all(REPOSITORY.fullmatch(repo) for repo in (cockpit, telemetry)):
        raise ValueError("invalid GitHub repository name")
    repos = {"cockpit": cockpit, "telemetry": telemetry}
    heads = {name: master(repo, request) for name, repo in repos.items()}
    rows = {name: green_revision(repo, heads[name], request) for name, repo in repos.items()}
    if not all(rows.values()):
        return None
    # Do not publish a stale snapshot if master moved during the checks.
    if any(master(repo, request) != heads[name] for name, repo in repos.items()):
        return None
    return validate_manifest({"schema": 1, **rows})


def publish(manifest, request=api):
    manifest = validate_manifest(manifest)
    repo = manifest["cockpit"]["repository"]
    ref = f"repos/{repo}/git/ref/heads/{RELEASE_BRANCH}"
    if request(ref, missing_ok=True) is None:
        request(f"repos/{repo}/git/refs", method="POST",
                data={"ref": f"refs/heads/{RELEASE_BRANCH}", "sha": manifest["cockpit"]["commit"]})
    path = f"repos/{repo}/contents/{RELEASE_FILE}"
    old = request(f"{path}?ref={RELEASE_BRANCH}", missing_ok=True)
    if old is not None:
        previous = json.loads(base64.b64decode(old["content"]))
        if previous == manifest:
            return False
        # Do not republish a rolled-back or diverged revision after a branch rewrite.
        previous = validate_manifest(previous)
        for key in ("cockpit", "telemetry"):
            before, after = previous[key], manifest[key]
            if before["repository"].lower() != after["repository"].lower():
                raise ValueError("fleet repository changed; review the release branch manually")
            if before["commit"] != after["commit"]:
                comparison = request(f"repos/{after['repository']}/compare/{before['commit']}...{after['commit']}")
                if comparison.get("status") != "ahead":
                    raise ValueError(f"{key} would roll back or diverge; publication refused")
    data = {"branch": RELEASE_BRANCH,
            "message": "Publish CI-verified fleet revision pair",
            "content": base64.b64encode((json.dumps(manifest, sort_keys=True, indent=2) + "\n").encode()).decode()}
    if old is not None:
        data["sha"] = old["sha"]
    request(path, method="PUT", data=data)
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cockpit", required=True)
    parser.add_argument("--telemetry", required=True)
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    manifest = select_release(args.cockpit, args.telemetry)
    if manifest is None:
        print("Fleet release deferred: both current master commits must have successful push CI.")
        return
    print(json.dumps(manifest, indent=2))
    if args.publish:
        print("Published." if publish(manifest) else "Already published.")


if __name__ == "__main__":
    main()
