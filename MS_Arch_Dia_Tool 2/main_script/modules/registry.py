"""Connector registry + small lookup tables (all plain text files in /property).

connectors_verified.txt   element | kind | system | id_attrs | status
    kind   : outbound (call to another system) | source (starts a flow) | flowref (calls another flow) | ignore
    status : verified | pending (auto-added, needs a human look)
    element: 'prefix:operation' or 'prefix:*' (every operation of that prefix)
Lookup order for a prefix:  verified file -> non-connector list -> live list -> unknown.
"""
import os
import shutil
from pathlib import Path


def _lines(path):
    p = Path(path)
    if not p.is_file():
        return []
    out = []
    for raw in p.read_text(encoding="utf-8-sig").splitlines():
        s = raw.strip()
        if s and not s.startswith("#"):
            out.append([x.strip() for x in s.split("|")])
    return out


class Registry:
    def __init__(self, prop_dir, auto_register=True, log=None):
        self.dir = Path(prop_dir)
        self.auto = auto_register
        self.log = log
        self.verified_path = self.dir / "connectors_verified.txt"
        self.entries = {}
        for f in _lines(self.verified_path):
            if len(f) >= 3:
                self.entries[f[0].lower()] = {
                    "kind": f[1].lower(), "system": f[2].upper(),
                    "id_attrs": [a for a in (f[3].split(",") if len(f) > 3 else []) if a.strip()],
                    "status": (f[4].lower() if len(f) > 4 else "verified")}
        self.non_connectors = {f[0].lower() for f in _lines(self.dir / "non_connector_prefixes.txt")}
        self.live = {f[0].lower(): (f[1] if len(f) > 1 else f[0])
                     for f in _lines(self.dir / "connectors_mulesoft_live.txt")}
        self.aliases = {}
        for f in _lines(self.dir / "system_aliases.txt"):
            if len(f) >= 2:
                for a in f[1].split(","):
                    self.aliases[a.strip().lower()] = f[0]
        self.dest_hosts = [(f[0].lower(), f[1]) for f in _lines(self.dir / "destination_hosts.txt") if len(f) >= 2]
        self.app_map = [(f[0].lower(), f[1] if len(f) > 1 else "", f[2] if len(f) > 2 else "")
                        for f in _lines(self.dir / "client_app_mapping.txt")]
        self.repo_map = {f[0].lower(): f[1] for f in _lines(self.dir / "repo_map.txt") if len(f) >= 2}
        self.mq_map = {f[0].lower(): f[1] for f in _lines(self.dir / "mq_map.txt") if len(f) >= 2}
        self.registered_now = []

    # -- connectors ----------------------------------------------------------
    def lookup(self, prefix, local):
        key = ("%s:%s" % (prefix, local)).lower() if prefix else local.lower()
        return self.entries.get(key) or (self.entries.get(prefix.lower() + ":*") if prefix else None)

    def prefix_class(self, prefix):
        p = (prefix or "").lower()
        if not p:
            return "core"
        if any(k.startswith(p + ":") for k in self.entries):
            return "verified"
        if p in self.non_connectors:
            return "non_connector"
        if p in self.live:
            return "live_only"
        return "unknown"

    def register_pending(self, prefix):
        """Found in the live list but not in ours: add as pending (backup first, append only)."""
        key = prefix.lower() + ":*"
        if key in self.entries:
            return self.entries[key]
        ent = {"kind": "outbound", "system": prefix.upper(), "id_attrs": [], "status": "pending"}
        self.entries[key] = ent
        self.registered_now.append(prefix)
        if self.auto:
            try:
                if self.verified_path.is_file():
                    shutil.copy2(self.verified_path, str(self.verified_path) + ".bak")
                with open(self.verified_path, "a", encoding="utf-8") as f:
                    f.write("%s | outbound | %s | | pending\n" % (key, prefix.upper()))
            except OSError as e:
                if self.log:
                    self.log.warning("could not update connector list: %s", e)
        return ent

    # -- names ---------------------------------------------------------------
    def canonical_system(self, name):
        return self.aliases.get(str(name or "").strip().lower(), str(name or "").strip())

    def system_for_host(self, host):
        h = (host or "").lower()
        for sub, system in self.dest_hosts:
            if sub in h:
                return system
        return ""

    def mapped_app(self, app_name):
        a = (app_name or "").lower()
        for key, source, business in self.app_map:
            if key and key in a:
                return source, business
        return "", ""
