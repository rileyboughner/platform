#!/usr/bin/env python3
"""List containers with image updates available, via What's Up Docker API.
Reads WUD credentials from its .env; never prints them."""
import json, os, subprocess, sys, urllib.request, base64

env = {}
with open(os.path.expanduser("~/.platform/homelab/services/docker/whats-up-docker/.env")) as f:
    for line in f:
        if "=" in line:
            k, v = line.strip().split("=", 1)
            env[k] = v
auth = base64.b64encode(f"{env['WUD_AUTH_ADMIN_USER']}:{env['WUD_AUTH_ADMIN_PASSWORD']}".encode()).decode()
req = urllib.request.Request("http://localhost:3003/api/containers", headers={"Authorization": f"Basic {auth}"})
containers = json.load(urllib.request.urlopen(req, timeout=30))
updates = [c for c in containers if c.get("updateAvailable")]
if "--json" in sys.argv:
    print(json.dumps([{"name": c["name"], "image": c["image"]["name"] + ":" + c["image"]["tag"]["value"],
                       "stack": c.get("stack")} for c in updates]))
else:
    print(f"{len(updates)} of {len(containers)} containers have updates:")
    for c in sorted(updates, key=lambda x: x["name"]):
        print(f"  {c['name']}  ({c['image']['name']}:{c['image']['tag']['value']})")
