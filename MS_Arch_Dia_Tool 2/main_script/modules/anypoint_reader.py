"""Anypoint Platform (read only): client applications / contracts for an API, optional analytics.

VERIFIED against MuleSoft documentation:
  token endpoint (US)  POST https://anypoint.mulesoft.com/accounts/api/v2/oauth2/token
  list API instances   GET  /apimanager/api/v1/organizations/{org}/environments/{env}/apis
  list client apps     GET  /apiplatform/repository/v2/organizations/{org}/applications
  app contracts        GET  /apiplatform/repository/v2/organizations/{org}/applications/{id}/contracts
NOT VERIFIED (kept configurable, off by default): per-API contracts URL, analytics URL.
Only application NAMES are kept. Client IDs and secrets are never stored or written.
"""
import json
import re
import urllib.parse

from .http_client import HttpError
from .util import norm


class AnypointReader:
    def __init__(self, cfg, http, creds, log):
        a = cfg.get("anypoint", {}) or {}
        self.base = str(a.get("base_url", "https://anypoint.mulesoft.com")).rstrip("/")
        self.token_path = a.get("token_path", "/accounts/api/v2/oauth2/token")
        self.contracts_tpl = a.get("contracts_url_template") or ""
        self.analytics_tpl = a.get("analytics_url_template") or ""
        self.scheduler_tpl = a.get("scheduler_url_template") or ""
        self.http, self.creds, self.log = http, creds, log
        self.org = creds.get("anypoint_org_id")
        self._token = None
        self._instances = {}
        self._apps = {}
        self._sched_skip_logged = False
        self.problems = []

    def available(self):
        c = self.creds
        return bool(c.get("anypoint_client_id") and c.get("anypoint_client_secret") and self.org)

    def _auth(self):
        if self._token:
            return {"Authorization": "Bearer " + self._token}
        body = urllib.parse.urlencode({
            "grant_type": "client_credentials",
            "client_id": self.creds["anypoint_client_id"],
            "client_secret": self.creds["anypoint_client_secret"]})
        _, raw = self.http.request("POST", self.base + self.token_path,
                                   {"Content-Type": "application/x-www-form-urlencoded"}, body)
        self._token = json.loads(raw.decode("utf-8", "replace")).get("access_token")
        if not self._token:
            raise HttpError(0, "no access_token in response")
        return {"Authorization": "Bearer " + self._token}

    def _get(self, path):
        return self.http.get_json(self.base + path, self._auth())

    def _instances_for(self, env):
        env_id = self.creds["env_ids"].get(env)
        if not env_id:
            raise HttpError(0, "no Environment ID configured for '%s'" % env)
        if env not in self._instances:
            items, offset = [], 0
            while True:
                j = self._get("/apimanager/api/v1/organizations/%s/environments/%s/apis?limit=100&offset=%d"
                              % (self.org, env_id, offset))
                assets = j.get("assets") if isinstance(j, dict) else None
                got = 0
                for a in assets or []:
                    for api in a.get("apis", []) or []:
                        items.append({"id": api.get("id"), "assetId": a.get("assetId") or api.get("assetId"),
                                      "label": api.get("instanceLabel") or ""})
                        got += 1
                if got < 100 or not assets:
                    break
                offset += 100
            self._instances[env] = items
        return self._instances[env]

    def find_instance(self, api_name, env, known_ids=()):
        items = self._instances_for(env)
        for it in items:                       # autodiscovery id found in the repo's config
            if str(it["id"]) in known_ids:
                return it
        n = norm(api_name)
        exact = [i for i in items if norm(i["assetId"]) == n or norm(i["label"]) == n]
        if len(exact) == 1:
            return exact[0]
        loose = [i for i in items if n and (n in norm(i["assetId"]) or n in norm(i["label"]))]
        return loose[0] if len(loose) == 1 else None

    def consumers(self, api_name, env, known_ids=()):
        """-> (list of application names, note)"""
        try:
            inst = self.find_instance(api_name, env, known_ids)
            if not inst:
                return [], "API instance for '%s' not found in Anypoint (%s)" % (api_name, env)
            names = set()
            if self.contracts_tpl:
                url = self.contracts_tpl.format(org=self.org, env=self.creds["env_ids"][env], api=inst["id"])
                j = self._get(url if url.startswith("/") else "/" + url)
                for c in (j.get("contracts") if isinstance(j, dict) else j) or []:
                    app = c.get("application") or {}
                    nm = app.get("name") or c.get("applicationName")
                    if nm:
                        names.add(nm)
            if not names:                      # verified fallback path
                names = self._via_applications(inst["id"])
            return sorted(names), ""
        except Exception as e:                 # never stop the run because of Anypoint
            self.problems.append("%s: %s" % (api_name, e))
            return [], "Anypoint lookup failed: %s" % e

    def _via_applications(self, api_id):
        if "apps" not in self._apps:
            j = self._get("/apiplatform/repository/v2/organizations/%s/applications"
                          "?includeContractsForApiVersion=0&limit=200" % self.org)
            self._apps["apps"] = j.get("applications", []) if isinstance(j, dict) else []
        out = set()
        for app in self._apps["apps"]:
            try:
                j = self._get("/apiplatform/repository/v2/organizations/%s/applications/%s/contracts"
                              % (self.org, app.get("id")))
            except HttpError:
                continue
            for c in (j if isinstance(j, list) else j.get("contracts", [])):
                if str(c.get("apiId")) == str(api_id) and app.get("name"):
                    out.add(app["name"])
        return out

    def analytics(self, api_name, env, lookback_days):
        """-> list of dicts {app, verb, path}. Needs analytics_url_template (unverified, off by default)."""
        if not self.analytics_tpl:
            return [], "analytics skipped: analytics_url_template is empty"
        try:
            inst = self.find_instance(api_name, env)
            if not inst:
                return [], "analytics skipped: API instance not found"
            url = self.analytics_tpl.format(org=self.org, env=self.creds["env_ids"][env], api=inst["id"],
                                            days=int(lookback_days))
            j = self._get(url if url.startswith("/") else "/" + url)
            rows = j.get("events", j) if isinstance(j, dict) else j
            out = []
            for r in rows or []:
                out.append({"app": r.get("applicationName") or r.get("application") or "",
                            "verb": (r.get("verb") or "").upper(),
                            "path": r.get("resourcePath") or r.get("path") or ""})
            return out, ""
        except Exception as e:
            self.problems.append("analytics %s: %s" % (api_name, e))
            return [], "analytics failed: %s" % e

    def scheduler_check(self, api_name, env, code_schedule):
        """Compare code schedule with Anypoint deployed schedule (read-only cross-check). -> Review Flag or ''."""
        if not self.scheduler_tpl:
            if not self._sched_skip_logged:
                self.log.info("Anypoint scheduler check skipped: scheduler_url_template is empty")
                self._sched_skip_logged = True
            return ""
        if not self.available():
            return ""
        try:
            env_id = (self.creds.get("env_ids") or {}).get(env, "")
            if not env_id:
                return ""
            url = self.scheduler_tpl.format(org=self.org, env=env_id, app=api_name)
            j = self._get(url if url.startswith("/") else "/" + url)
            items = j if isinstance(j, list) else (j.get("schedules") or j.get("data") or ([j] if isinstance(j, dict) else []))
            remote = ""
            for it in items:
                if isinstance(it, dict):
                    remote = str(it.get("cronExpression") or it.get("expression") or it.get("schedule") or it.get("frequency") or "").strip()
                    if remote:
                        break
            if remote and code_schedule and remote != str(code_schedule).strip():
                return "schedule differs: code %s, Anypoint %s" % (code_schedule, remote)
            return ""
        except Exception as e:
            self.log.info("Anypoint scheduler check skipped for %s: %s", api_name, e)
            return ""
