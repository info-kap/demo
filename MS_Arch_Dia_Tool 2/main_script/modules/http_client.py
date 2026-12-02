"""HTTPS client built on the standard library only.

Security rules: HTTPS only, certificate checking always on (optional company CA bundle),
only hosts from the allow-list, size limit, secrets only in headers, never logged.
"""
import json
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

from .util import redact


class HttpError(Exception):
    def __init__(self, status, message):
        super().__init__("HTTP %s: %s" % (status, message))
        self.status = status


class HttpClient:
    def __init__(self, conn, creds, log):
        self.mode = str(conn.get("mode", "auto")).lower()          # direct | proxy | auto
        self.proxy_url = conn.get("proxy_url")
        self.timeout = int(conn.get("timeout_seconds", 30))
        self.retries = int(conn.get("retries", 3))
        self.max_bytes = int(conn.get("max_response_mb", 5)) * 1024 * 1024
        self.allowed = [str(h).lower() for h in (conn.get("allowed_hosts") or [])]
        self.ca_bundle = conn.get("ca_bundle")
        self.creds = creds
        self.log = log
        self.active = "proxy" if self.mode == "proxy" else "direct"

    # -- safety --------------------------------------------------------------
    def _check(self, url):
        u = urllib.parse.urlparse(url)
        if u.scheme != "https":
            raise HttpError(0, "only https:// is allowed")
        host = (u.hostname or "").lower()
        if not any(host == a or host.endswith("." + a) for a in self.allowed):
            raise HttpError(0, "host '%s' is not in allowed_hosts" % host)

    def _opener(self, via):
        ctx = ssl.create_default_context(cafile=self.ca_bundle) if self.ca_bundle \
            else ssl.create_default_context()
        handlers = [urllib.request.HTTPSHandler(context=ctx)]
        if via == "proxy":
            if not self.proxy_url:
                raise HttpError(0, "proxy mode selected but proxy_url is empty")
            purl = self.proxy_url
            if self.creds.get("proxy_user") and self.creds.get("proxy_password"):
                u = urllib.parse.urlparse(purl)
                auth = "%s:%s@" % (urllib.parse.quote(self.creds["proxy_user"], safe=""),
                                   urllib.parse.quote(self.creds["proxy_password"], safe=""))
                purl = u._replace(netloc=auth + u.netloc).geturl()
            handlers.append(urllib.request.ProxyHandler({"https": purl}))
        else:
            handlers.append(urllib.request.ProxyHandler({}))
        return urllib.request.build_opener(*handlers)

    # -- requests ------------------------------------------------------------
    def request(self, method, url, headers=None, data=None):
        self._check(url)
        hdr = dict(headers or {})
        hdr.setdefault("User-Agent", "mule-arch-tool/1.0")
        body = data.encode("utf-8") if isinstance(data, str) else data
        last = None
        switched = False
        for attempt in range(1, self.retries + 1):
            try:
                req = urllib.request.Request(url, data=body, headers=hdr, method=method)
                with self._opener(self.active).open(req, timeout=self.timeout) as resp:
                    raw = resp.read(self.max_bytes + 1)
                    if len(raw) > self.max_bytes:
                        raise HttpError(0, "response larger than limit")
                    return resp.status, raw
            except urllib.error.HTTPError as e:
                snippet = redact(e.read(300).decode("utf-8", "replace"))
                if e.code in (429, 502, 503, 504) and attempt < self.retries:
                    time.sleep(1.5 * attempt)
                    last = HttpError(e.code, snippet)
                    continue
                raise HttpError(e.code, snippet)
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                last = HttpError(0, redact(str(getattr(e, "reason", e))))
                if self.mode == "auto" and self.active == "direct" and self.proxy_url and not switched:
                    self.log.warning("Direct connection failed; switching to proxy for this run.")
                    self.active, switched = "proxy", True
                    continue
                if attempt < self.retries:
                    time.sleep(1.5 * attempt)
        raise last or HttpError(0, "request failed")

    def get_json(self, url, headers=None):
        status, raw = self.request("GET", url, headers)
        try:
            return json.loads(raw.decode("utf-8", "replace"))
        except ValueError:
            raise HttpError(status, "response is not JSON")

    def get_text(self, url, headers=None):
        _, raw = self.request("GET", url, headers)
        return raw.decode("utf-8", "replace")
