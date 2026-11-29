#!/usr/bin/env python3
"""verify_coverage.py — count-based coverage proof for profiles (local)."""
import yaml, glob, json
from collections import Counter
files = glob.glob('profiles/*/*.yaml')
profs = [yaml.safe_load(open(f)) for f in files]
print("files:", len(files), "| unique names:", len(set(p['name'] for p in profs)))
print("per-floor:", dict(sorted(Counter(p['floor'] for p in profs).items())))
nolink = [p['name'] for p in profs if not p.get('origin', {}).get('grok_bot')]
print("missing grok_bot link:", len(nolink))
modes = Counter(p['mode'] for p in profs)
print("modes:", dict(modes))
# html-entity check on titles
ent = [p['title'] for p in profs if '&' in p['title']]
print("titles w/ entities:", len(ent), ent[:3])
