#!/usr/bin/env python3
"""Whether a revision passed its push CI on master, as reported by GitHub."""
from __future__ import annotations

import json
import os
import re
import urllib.request
from urllib.parse import urlencode

REPOSITORY = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*/(?!\.{1,2}$)[A-Za-z0-9_.-]+")
COMMIT = re.compile(r"[0-9a-f]{40}")


def api(path):
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "orrery-fleet-sync",
               "X-GitHub-Api-Version": "2022-11-28"}
    if token := os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = "Bearer " + token
    request = urllib.request.Request("https://api.github.com/" + path, headers=headers)
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.load(response)


def green_revision(repo, sha, request=api):
    query = urlencode({"head_sha": sha, "branch": "master", "event": "push", "per_page": 20})
    runs = request(f"repos/{repo}/actions/workflows/tests.yml/runs?{query}")["workflow_runs"]
    matches = [run for run in runs
               if run.get("head_sha") == sha and run.get("head_branch") == "master"
               and run.get("event") == "push"
               and (run.get("head_repository") or {}).get("full_name", "").lower() == repo.lower()]
    if not matches:
        return False
    newest = max(matches, key=lambda run: (run["created_at"], run["id"]))
    return newest.get("status") == "completed" and newest.get("conclusion") == "success"
