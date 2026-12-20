"""Reads repositories. Providers: bitbucket (Cloud), local (folder of repos), github (planned)."""
import base64
import os
import re
import urllib.parse
from collections import deque

from .config_loader import ConfigError
from .http_client import HttpError

SKIP_NAME = re.compile(r"(?i)secure|secret|keystore|truststore|cert|\.jks$|\.p12$|\.pem$")
TEXT_EXT = (".xml", ".yaml", ".yml", ".properties", ".json", ".raml")


class RepoReader:
    def list_repos(self):
        raise NotImplementedError

    def list_tree(self, repo, branch, path=""):
        """One directory level -> [(path, 'dir'|'file')]"""
        raise NotImplementedError

    def read_text(self, repo, branch, path, max_bytes):
        raise NotImplementedError

    def fallback_branch(self, repo, tried_branch):
        return None

    def walk_files(self, repo, branch, start, exts, max_files, skip_secrets=True):
        out, q = [], deque([start])
        while q and len(out) < max_files:
            d = q.popleft()
            for p, kind in self.list_tree(repo, branch, d):
                if kind == "dir":
                    q.append(p)
                elif p.lower().endswith(exts) and (not skip_secrets or not SKIP_NAME.search(os.path.basename(p))):
                    out.append(p)
                    if len(out) >= max_files:
                        break
        return out


class BitbucketCloudReader(RepoReader):
    def __init__(self, cfg, http, creds, log):
        bb = cfg.get("bitbucket", {}) or {}
        self.base = str(bb.get("api_base", "https://api.bitbucket.org/2.0")).rstrip("/")
        self.ws = bb.get("workspace")
        self.project = bb.get("project_key")
        self.mode = str(bb.get("token_mode", "project_token"))
        self.http, self.creds, self.log = http, creds, log
        self._repos = None
        self._refs = {}

    def _ref(self, repo, branch):
        """Branch names with a slash (release/1.7.x) do not work in the /src/ URL; use the commit hash instead."""
        if re.fullmatch(r"[0-9a-f]{40}", branch or ""):
            return branch
        key = (repo, branch)
        if key not in self._refs:
            ref = branch
            for safe in ("/", ""):
                url = "%s/repositories/%s/%s/refs/branches/%s" % (
                    self.base, self._q(self.ws), self._q(repo), urllib.parse.quote(branch, safe=safe))
                try:
                    h = (self.http.get_json(url, self._headers(repo)).get("target") or {}).get("hash")
                except HttpError as e:
                    if e.status in (401, 403):
                        raise
                    continue
                if h:
                    ref = h
                    break
            if ref == branch:
                self.log.warning("Branch '%s' of %s could not be resolved to a commit; using the name as it is.", branch, repo)
            else:
                self.log.info("Branch '%s' of %s -> commit %s", branch, repo, ref[:8])
            self._refs[key] = ref
        return self._refs[key]

    def fallback_branch(self, repo, tried_branch):
        """When default_branch has 0 files, pick the latest release/* branch (or develop/master/latest)."""
        vals = []
        for qs in ("?sort=-target.date&pagelen=25", "?pagelen=25"):
            url = "%s/repositories/%s/%s/refs/branches%s" % (self.base, self._q(self.ws), self._q(repo), qs)
            try:
                vals = self.http.get_json(url, self._headers(repo)).get("values", [])
                break
            except HttpError as e:
                if e.status in (401, 403):
                    raise
        cands = [(v.get("name", ""), (v.get("target") or {}).get("hash", ""))
                 for v in vals if v.get("name") and v.get("name") != tried_branch]
        if not cands:
            return None
        chosen, h = next(((n, h) for n, h in cands if n.startswith("release/")), None) or \
            next(((n, h) for n, h in cands if n in ("develop", "master")), cands[0])
        if h:
            self._refs[(repo, chosen)] = h
        self.log.info("Branch '%s' of %s had 0 files; falling back to '%s'%s",
                      tried_branch, repo, chosen, (" -> commit " + h[:8]) if h else "")
        return chosen

    def _headers(self, repo=None):
        c = self.creds
        if self.mode == "repo_tokens":
            tok = c["repo_tokens"].get(repo) or c.get("bitbucket_token")
        else:
            tok = c.get("bitbucket_token")
        if not tok:
            raise ConfigError("Bitbucket token is missing (set BITBUCKET_TOKEN or the credentials file).")
        if self.mode == "api_token":
            if not c.get("bitbucket_email"):
                raise ConfigError("token_mode api_token needs BITBUCKET_EMAIL.")
            raw = ("%s:%s" % (c["bitbucket_email"], tok)).encode()
            return {"Authorization": "Basic " + base64.b64encode(raw).decode()}
        return {"Authorization": "Bearer " + tok}

    def _q(self, s, safe="/"):
        return urllib.parse.quote(str(s).strip("/"), safe=safe)

    def list_repos(self):
        if self._repos is None:
            q = urllib.parse.quote('project.key="%s"' % self.project, safe="")
            url = "%s/repositories/%s?q=%s&pagelen=100" % (self.base, self._q(self.ws), q)
            names = []
            while url:
                j = self.http.get_json(url, self._headers())
                names += [v.get("slug") for v in j.get("values", []) if v.get("slug")]
                url = j.get("next")
            self._repos = names
            self.log.info("Bitbucket project %s has %d repositories.", self.project, len(names))
        return self._repos

    def list_tree(self, repo, branch, path=""):
        url = "%s/repositories/%s/%s/src/%s/%s" % (self.base, self._q(self.ws), self._q(repo),
                                                    self._q(self._ref(repo, branch), ""), self._q(path))
        url = url.rstrip("/") + "/?pagelen=100"
        out = []
        try:
            while url:
                j = self.http.get_json(url, self._headers(repo))
                for v in j.get("values", []):
                    out.append((v.get("path", ""), "dir" if v.get("type") == "commit_directory" else "file"))
                url = j.get("next")
        except HttpError as e:
            if e.status == 404:
                return []
            raise
        return out

    def read_text(self, repo, branch, path, max_bytes):
        url = "%s/repositories/%s/%s/src/%s/%s" % (self.base, self._q(self.ws), self._q(repo),
                                                    self._q(self._ref(repo, branch), ""), self._q(path))
        try:
            text = self.http.get_text(url, self._headers(repo))
        except HttpError as e:
            if e.status == 404:
                return None
            raise
        return text if len(text) <= max_bytes else None


class LocalFolderReader(RepoReader):
    """Reads <root>/<repo>/... from disk. Useful for tests and for repos you cloned yourself."""

    def __init__(self, root, log):
        self.root = os.path.realpath(root)
        self.log = log

    def _safe(self, *parts):
        p = os.path.realpath(os.path.join(self.root, *[x for x in parts if x]))
        if p != self.root and not p.startswith(self.root + os.sep):
            raise ConfigError("path escapes the repository folder")
        return p

    def list_repos(self):
        return sorted(d for d in os.listdir(self.root) if os.path.isdir(os.path.join(self.root, d)))

    def list_tree(self, repo, branch, path=""):
        d = self._safe(repo, path)
        if not os.path.isdir(d):
            return []
        out = []
        for n in sorted(os.listdir(d)):
            rel = (path.strip("/") + "/" + n).lstrip("/")
            out.append((rel, "dir" if os.path.isdir(os.path.join(d, n)) else "file"))
        return out

    def read_text(self, repo, branch, path, max_bytes):
        p = self._safe(repo, path)
        if not os.path.isfile(p) or os.path.getsize(p) > max_bytes:
            return None
        with open(p, encoding="utf-8", errors="replace") as f:
            return f.read()


class GitHubReader(RepoReader):
    def __init__(self, *a, **k):
        raise ConfigError("The GitHub module is planned but not built yet. "
                          "Set repository_provider: bitbucket in main_config.yml.")


def make_reader(cfg, http, creds, log):
    prov = str(cfg.get("repository_provider", "bitbucket")).lower()
    if prov == "bitbucket":
        return BitbucketCloudReader(cfg, http, creds, log)
    if prov == "local":
        return LocalFolderReader(cfg.path("local_repos_folder", "tests/sample_repos"), log)
    if prov == "github":
        return GitHubReader()
    raise ConfigError("Unknown repository_provider '%s' (bitbucket | github | local)" % prov)


def fetch_snapshot(reader, repo, branch, cfg, log):
    """Download only what analysis needs. Returns {'files': {path: text}, 'notes': [...]}"""
    max_bytes = int(cfg.get("limits.max_file_kb", 1500)) * 1024
    max_files = int(cfg.get("limits.max_files_per_repo", 250))
    files, notes = {}, []

    def grab(p):
        t = reader.read_text(repo, branch, p, max_bytes)
        if t is None:
            notes.append("not read (missing or too large): " + p)
        else:
            files[p] = t

    for p in ("pom.xml", "mule-artifact.json"):
        grab(p)
    mule = reader.walk_files(repo, branch, "src/main/mule", (".xml",), max_files, skip_secrets=False)
    res = reader.walk_files(repo, branch, "src/main/resources",
                            (".yaml", ".yml", ".properties", ".raml"), max_files)
    if len(mule) + len(res) >= max_files:
        notes.append("file limit reached; some files were not read")
    for p in mule + res:
        grab(p)
    if not mule:
        notes.append("no Mule XML found under src/main/mule")
    log.info("Snapshot %s@%s: %d files.", repo, branch, len(files))
    return {"files": files, "notes": notes}
