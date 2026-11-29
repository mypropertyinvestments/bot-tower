#!/usr/bin/env python3
"""create_repo.py — create the public bot-tower repo via GitHub API using stored git credentials.
Never prints the token."""
import re, json, urllib.request, subprocess

line = open('/home/hermes/.git-credentials').read().strip().splitlines()[0]
m = re.match(r'https://([^:@]+):([^@]+)@github\.com', line)
user, token = m.group(1), m.group(2)

H = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
     "User-Agent": "bot-tower"}

# create repo under the authenticated user
body = json.dumps({
    "name": "bot-tower",
    "description": "315 trading bots on 12 shared engines — self-hosted Bot Tower (paper-only by design). Rebuild of the hft.md Grok bot tower that runs on YOUR server with YOUR keys.",
    "private": False,
    "has_issues": True, "has_wiki": False, "auto_init": False
}).encode()
req = urllib.request.Request("https://api.github.com/user/repos", data=body, headers=H, method="POST")
try:
    with urllib.request.urlopen(req, timeout=30) as r:
        d = json.loads(r.read().decode())
        print("created:", d.get("full_name"), "| url:", d.get("html_url"))
except urllib.error.HTTPError as e:
    err = json.loads(e.read().decode())
    if e.code == 422:
        print("repo already exists — continuing")
    else:
        print("CREATE FAILED:", e.code, err.get('message'))
        raise SystemExit(1)

# add remote + push
remote = f"https://github.com/{user}/bot-tower.git"
subprocess.run(["git", "remote", "remove", "origin"], capture_output=True)
subprocess.run(["git", "remote", "add", "origin", remote], check=True)
# embed credentials for this push only via url
auth_remote = f"https://{user}:{token}@github.com/{user}/bot-tower.git"
r = subprocess.run(["git", "push", "-u", auth_remote, "main"], capture_output=True, text=True, timeout=300)
out = (r.stdout + r.stderr).strip()
# sanitize token from output
out = out.replace(token, "***")
print(out[-600:])
print("PUSH EXIT:", r.returncode)
