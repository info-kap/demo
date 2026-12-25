"""Static analysis of one Mule 4 repository snapshot (read only, nothing is executed).

Output: ParsedRepo with flows, outbound calls, entry functions (endpoints / schedulers /
queue subscribers), batch jobs, unknown patterns and warnings.
"""
import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

from . import yamlmini

CORE_NS = "http://www.mulesoft.org/schema/mule/core"
NS_DECL = re.compile(r'xmlns(?::([A-Za-z0-9_.-]+))?\s*=\s*"([^"]+)"')
PH = re.compile(r"\$\{([^}]+)\}")
APIKIT_FLOW = re.compile(r"^(get|post|put|patch|delete|head|options):(\\[^:]*)(?::([^:]+))?:([^:]+)$", re.I)
ERR_TAGS = {"error-handler", "on-error-continue", "on-error-propagate"}
C_FLOW = re.compile(r'<\s*(?:flow|sub-flow)\b[^>]*?\bname\s*=\s*"([^"]+)"')
C_BATCH = re.compile(r'<\s*batch:job\b[^>]*?\b(?:jobName|name)\s*=\s*"([^"]+)"')
C_TAG = re.compile(r"<\s*([A-Za-z][\w.-]*):([A-Za-z][\w.-]*)\b([^<>]*?)/?>")
C_ATTR = re.compile(r'([\w:-]+)\s*=\s*"([^"]*)"')
RFC_NAME = re.compile(r"^[A-Z][A-Z0-9]*_[A-Z0-9_]{3,}$")
IDOC_NAME = re.compile(r"^[A-Z]{3,}\d{2}$")
SKIP_LOCAL_SUFFIX = ("config", "connection")


class ParseProblem(Exception):
    pass


_DOW_NAMES = {
    "0": "Sun", "1": "Mon", "2": "Tue", "3": "Wed", "4": "Thu", "5": "Fri", "6": "Sat", "7": "Sun",
    "SUN": "Sun", "MON": "Mon", "TUE": "Tue", "WED": "Wed", "THU": "Thu", "FRI": "Fri", "SAT": "Sat",
}


def format_cron_plain(expr, tz=""):
    """Convert 5/6/7-field cron expression to plain words. -> (text, unresolved)."""
    s = (expr or "").strip()
    if not s or s == "?" or "${" in s or "<SECURE:" in s:
        return "time not resolved", True
    parts = s.split()
    if len(parts) == 5:
        sec, mn, hr, dom, mon, dow = "0", parts[0], parts[1], parts[2], parts[3], parts[4]
    elif len(parts) in (6, 7):
        sec, mn, hr, dom, mon, dow = parts[0], parts[1], parts[2], parts[3], parts[4], parts[5]
    else:
        return s + (" (%s)" % tz if tz else ""), False

    plain = ""
    if (mn.startswith(("*/", "0/")) and hr == "*" and dom in ("*", "?")):
        plain = "every %s minutes" % mn.split("/", 1)[1]
    elif (hr.startswith(("*/", "0/")) and mn in ("0", "00", "*") and dom in ("*", "?")):
        plain = "every %s hours" % hr.split("/", 1)[1]
    elif (sec.startswith(("*/", "0/")) and mn == "*"):
        plain = "every %s seconds" % sec.split("/", 1)[1]
    elif hr.isdigit() and mn.isdigit():
        hhmm = "%02d:%02d" % (int(hr), int(mn))
        if dom in ("*", "?") and mon == "*" and dow in ("*", "?"):
            plain = "daily %s" % hhmm
        elif dom in ("*", "?") and mon == "*" and dow not in ("*", "?"):
            days = ",".join(_DOW_NAMES.get(d.strip().upper(), d.strip()) for d in dow.split(","))
            plain = "weekly %s %s" % (days, hhmm)
        elif dom.isdigit() and mon == "*" and dow in ("*", "?"):
            plain = "monthly day %s %s" % (dom, hhmm)
    if not plain:
        plain = s
    if tz:
        plain += " (%s)" % tz
    return plain, False


def safe_xml(text, limit=3_000_000):
    if len(text) > limit:
        raise ParseProblem("file too large")
    if re.search(r"<!DOCTYPE|<!ENTITY", text, re.I):
        raise ParseProblem("DOCTYPE/ENTITY is not allowed (refused for safety)")
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
    try:
        return ET.fromstring(text, parser)
    except ET.ParseError as e:
        raise ParseProblem("XML error: %s" % e)


def nsmap_of(text):
    m = {}
    for prefix, uri in NS_DECL.findall(text):
        m.setdefault(uri, prefix or "")
    return m


def qkey(tag, nsmap):
    if not isinstance(tag, str):
        return None, "", ""
    if tag.startswith("{"):
        uri, local = tag[1:].split("}", 1)
        prefix = nsmap.get(uri)
        if prefix is None:
            prefix = "" if uri == CORE_NS else uri.rstrip("/").split("/")[-1]
        return (local if prefix == "" else "%s:%s" % (prefix, local)), prefix, local
    return tag, "", tag


def attrs_of(el):
    return {k: v for k, v in el.attrib.items() if not k.startswith("{")}


def norm_path(p):
    p = str(p or "").split("?")[0].strip().lower()
    p = re.sub(r"\{[^}]*\}|\([^)]*\)|#\[[^\]]*\]|\$\{[^}]*\}", "{}", p)
    p = re.sub(r"/+", "/", p)
    return "/" + p.strip("/") if p.strip("/") else "/"


@dataclass
class OutCall:
    id: str
    flow: str
    file: str
    element: str
    system: str
    status: str = "ACTIVE"            # ACTIVE | COMMENTED_OUT
    config: str = ""
    label: str = ""
    method: str = ""
    path: str = ""
    host: str = ""
    port: str = ""
    protocol: str = ""
    basepath: str = ""
    queue: str = ""
    target: str = ""
    dynamic: bool = False
    in_error: bool = False
    notification: bool = False
    heuristic: bool = False
    pending: bool = False
    unresolved: list = field(default_factory=list)


@dataclass
class Flow:
    name: str
    file: str
    kind: str = "flow"                # flow | sub-flow | batch-job
    sources: list = field(default_factory=list)
    flow_refs: list = field(default_factory=list)
    calls: list = field(default_factory=list)
    commented: bool = False
    apikit: bool = False
    steps: list = field(default_factory=list)
    cls: str = ""


@dataclass
class Function:
    key: str
    kind: str                         # http | scheduler | mq | other
    method: str = ""
    path: str = ""
    flow: str = ""
    schedule: str = ""
    queue: str = ""
    raw_schedule: str = ""
    timezone: str = ""
    schedule_unresolved: bool = False
    batch_job: str = ""
    batch_trigger: str = ""

    @property
    def pattern(self):
        if self.kind == "http":
            return "%s: %s" % (self.method.lower(), self.path)
        if self.kind == "scheduler":
            return "scheduler: %s" % (self.schedule or self.flow)
        if self.kind == "mq":
            return "subscribe: %s" % self.queue
        return "trigger: %s" % self.flow

    @property
    def conn_label(self):
        if self.kind == "http":
            return "HTTP-%s: %s" % (self.method.lower(), self.path)
        if self.kind == "scheduler":
            return "Scheduler: %s" % (self.schedule or self.flow)
        if self.kind == "mq":
            return "MQ-subscriber: %s" % self.queue
        return "Trigger: %s" % self.flow


class Props:
    def __init__(self, flat):
        self.flat = flat

    def resolve(self, s):
        unresolved = []
        s = "" if s is None else str(s)

        def rep(m):
            k = m.group(1).strip()
            if k.startswith("secure::"):
                unresolved.append(k)
                return "<SECURE:%s>" % k[8:]
            dflt = None
            if ":" in k:
                k, dflt = k.split(":", 1)
            v = self.flat.get(k)
            if v is not None:
                return str(v)
            if dflt is not None:
                return dflt
            unresolved.append(k)
            return m.group(0)

        for _ in range(3):
            new = PH.sub(rep, s)
            if new == s:
                break
            s = new
        return s, unresolved


class ParsedRepo:
    def __init__(self, name, branch, env):
        self.name, self.branch, self.env = name, branch, env
        self.flows, self.calls, self.functions = {}, {}, []
        self.globals = {}
        self.warnings, self.unknown, self.batch_jobs, self.deps = [], [], [], []
        self.runtime = {}
        self.raml = []
        self.listener_base = ""
        self.autodiscovery_ids = []
        self.registered_pending = []
        self.default_error_handlers = []
        self._closure = {}

    # -- queries used by the chain builder ----------------------------------
    def closure(self, flow_name):
        if flow_name in self._closure:
            return self._closure[flow_name]
        seen, order, q = set(), [], [flow_name]
        while q:
            n = q.pop(0)
            if n in seen or n not in self.flows:
                continue
            seen.add(n)
            order.append(self.flows[n])
            q += self.flows[n].flow_refs
        self._closure[flow_name] = order
        return order

    def calls_in(self, func):
        out, notifs = [], []
        seen_ids = set()
        for f in self.closure(func.flow):
            for cid in f.calls:
                c = self.calls[cid]
                seen_ids.add(cid)
                (notifs if c.notification else out).append(c)
        if not notifs:
            eh_roots = list(self.default_error_handlers)
            if APIKIT_FLOW.match(func.flow or ""):
                eh_roots += [f.name for f in self.flows.values() if f.apikit]
            eh_roots += [f.name for f in self.flows.values() if f.kind == "error-handler"]
            for er in eh_roots:
                for f in self.closure(er):
                    for cid in f.calls:
                        if cid not in seen_ids:
                            c = self.calls[cid]
                            if c.notification:
                                seen_ids.add(cid)
                                notifs.append(c)
        if not notifs:
            for c in self.calls.values():
                if c.notification and c.status == "ACTIVE":
                    notifs.append(c)
        if not notifs:
            for gname, g in self.globals.items():
                if g.get("key") == "http:request-config":
                    host = str(g.get("resolved_host") or (g.get("attrs") or {}).get("host", ""))
                    if re.search(r"(?i)notif", gname + " " + host):
                        notifs.append(OutCall(
                            "NOTIF_" + gname, "", g.get("file", ""), "http:request", "HTTP",
                            host=host, config=gname, status="ACTIVE", in_error=True, notification=True,
                        ))
        return out, notifs

    def function_commented(self, func):
        f = self.flows.get(func.flow)
        return bool(f and f.commented)


class _Parser:
    def __init__(self, repo, registry, props, log):
        self.r, self.reg, self.props, self.log = repo, registry, props, log
        self.n = 0

    def res(self, s):
        return self.props.resolve(s)

    def new_id(self):
        self.n += 1
        return "OC%03d" % self.n

    # -- globals -------------------------------------------------------------
    def collect_globals(self, root, nsmap, fname):
        for el in root:
            key, prefix, local = qkey(el.tag, nsmap)
            if key == "configuration" and el.attrib.get("defaultErrorHandler-ref"):
                ref = self.res(el.attrib["defaultErrorHandler-ref"])[0]
                if ref and ref not in self.r.default_error_handlers:
                    self.r.default_error_handlers.append(ref)
            if not key or key in ("flow", "sub-flow", "batch:job", "error-handler") or "name" not in el.attrib:
                continue
            merged = dict(attrs_of(el))
            for d in el.iter():
                if d is not el and isinstance(d.tag, str):
                    for k, v in attrs_of(d).items():
                        merged.setdefault(k, v)
            self.r.globals[el.attrib["name"]] = {
                "key": key, "attrs": merged, "file": fname,
                "resolved_host": self.res(merged.get("host", ""))[0],
            }
            if key == "http:listener-config" and not self.r.listener_base:
                self.r.listener_base = self.res(merged.get("basePath", ""))[0]
            for k, v in merged.items():
                if re.search(r"(?i)api.?id|autodiscovery", k) and re.fullmatch(r"\d{4,}", str(v)):
                    self.r.autodiscovery_ids.append(str(v))

    # -- calls ---------------------------------------------------------------
    def make_call(self, key, prefix, local, ent, a, desc_vals, flow, fname, status, in_err):
        res = self.res
        cfgname, unres = res(a.get("config-ref", ""))
        cfg = self.r.globals.get(cfgname, {}).get("attrs", {})
        c = OutCall(self.new_id(), flow, fname, key, ent["system"], status=status, config=cfgname,
                    in_error=in_err, pending=(ent["status"] == "pending"))
        if key == "http:request":
            method, u1 = res(a.get("method", "GET"))
            path, u2 = res(a.get("path", ""))
            url, u3 = res(a.get("url", ""))
            host, u4 = res(cfg.get("host", ""))
            port, _ = res(cfg.get("port", ""))
            proto, _ = res(cfg.get("protocol", "HTTPS"))
            base, _ = res(cfg.get("basePath", ""))
            if url:
                m = re.match(r"^(\w+)://([^/:]+)(?::(\d+))?(/.*)?$", url)
                if m:
                    proto, host, port = m.group(1), m.group(2), m.group(3) or port
                    path, base = (m.group(4) or ""), ""
            c.method, c.path, c.host, c.port, c.protocol, c.basepath = \
                method.upper(), path, host, port, proto.upper(), base
            c.dynamic = any("#[" in a.get(k, "") for k in ("method", "path", "url"))
            c.label = "HTTP-%s: %s" % (c.method.lower(), path or "/")
            c.target = "%s://%s%s%s%s" % (proto.lower(), host, (":" + port) if port else "", base, path)
            unres = unres + u1 + u2 + u3 + u4
        else:
            vals, kind = [], None
            for k in ent["id_attrs"]:
                if a.get(k):
                    vals.append(res(a[k])[0])
            if ent["system"] == "SAP":
                if not vals:                       # attribute names not confirmed -> look for typical names
                    rfc = next((v for v in desc_vals if RFC_NAME.match(v)), None)
                    idoc = next((v for v in desc_vals if IDOC_NAME.match(v)), None)
                    if rfc or idoc:
                        vals, c.heuristic = [rfc or idoc], True
                kind = "IDoc" if (vals and IDOC_NAME.match(vals[0])) or "idoc" in local.lower() else "RFC"
                c.label = "%s: %s" % (kind, " ".join(vals) or "UNRESOLVED")
            elif ent["system"] == "MQ":
                c.queue = vals[0] if vals else ""
                c.label = "MQ-%s: %s" % (local, c.queue or "UNRESOLVED")
            else:
                c.label = "%s-%s%s" % (ent["system"], local, (": " + " ".join(vals)) if vals else "")
            c.dynamic = any("#[" in a.get(k, "") for k in ent["id_attrs"])
            c.host = res(cfg.get("host") or cfg.get("ashost") or cfg.get("url") or "")[0]
            c.path = vals[0] if vals else ""
            if ent["system"] == "SAP" and not vals:
                unres.append("sap operation")
        c.unresolved = [u for u in unres if u]
        c.notification = (ent["system"] == "EMAIL" or
                          bool(re.search(r"(?i)notif", " ".join([cfgname, c.host, c.queue]))))
        self.r.calls[c.id] = c
        return c

    def scan_comment(self, text, flow, fname, in_err):
        names = C_FLOW.findall(text) + C_BATCH.findall(text)
        target = flow
        for nm in names:
            if nm not in self.r.flows:
                self.r.flows[nm] = Flow(nm, fname, commented=True, cls="COMMENTED_OUT")
            target = self.r.flows[nm]
        for prefix, local, attr_str in C_TAG.findall(text):
            ent = self.reg.lookup(prefix, local)
            if not ent or ent["kind"] != "outbound" or local.endswith(SKIP_LOCAL_SUFFIX):
                continue
            a = dict(C_ATTR.findall(attr_str))
            if target is None:
                target = self.r.flows.setdefault("(commented code in %s)" % fname,
                                                 Flow("(commented code in %s)" % fname, fname, commented=True, cls="COMMENTED_OUT"))
            c = self.make_call("%s:%s" % (prefix, local), prefix, local, ent, a, list(a.values()),
                               target.name, fname, "COMMENTED_OUT", in_err)
            target.calls.append(c.id)

    # -- flows ---------------------------------------------------------------
    def walk(self, el, flow, nsmap, fname, in_err):
        for ch in el:
            if not isinstance(ch.tag, str):
                self.scan_comment(ch.text or "", flow, fname, in_err)
                continue
            key, prefix, local = qkey(ch.tag, nsmap)
            err = in_err or key in ERR_TAGS
            if key == "apikit:router":
                flow.apikit = True
            if key in ("flow-ref", "batch:execute"):
                nm = self.res(ch.get("name") or ch.get("jobName") or ch.get("job-ref") or "")[0]
                if nm:
                    flow.flow_refs.append(nm)
                continue
            if key == "error-handler" and ch.get("ref"):
                nm = self.res(ch.get("ref") or "")[0]
                if nm:
                    flow.flow_refs.append(nm)
                continue
            ent = self.reg.lookup(prefix, local)
            if ent is None and prefix:
                cls = self.reg.prefix_class(prefix)
                if cls == "live_only":
                    ent = self.reg.register_pending(prefix)
                    if prefix not in self.r.registered_pending:
                        self.r.registered_pending.append(prefix)
                elif cls == "unknown":
                    k = (prefix, key, fname)
                    if not any((u["prefix"], u["element"], u["file"]) == k for u in self.r.unknown):
                        self.r.unknown.append({"prefix": prefix, "element": key, "file": fname,
                                               "flow": flow.name, "snippet": "<%s %s>" % (
                                                   key, " ".join('%s="%s"' % (a, v[:40]) for a, v in list(attrs_of(ch).items())[:4]))})
            if ent and ent["kind"] == "outbound" and not local.endswith(SKIP_LOCAL_SUFFIX) \
                    and not re.search(r"listener|subscriber|^on-", local):
                desc = [v for d in ch.iter() if isinstance(d.tag, str) for v in attrs_of(d).values()]
                c = self.make_call(key, prefix, local, ent, attrs_of(ch), desc, flow.name, fname, "ACTIVE", err)
                flow.calls.append(c.id)
                continue
            self.walk(ch, flow, nsmap, fname, err)

    def _schedule_info(self, el, nsmap):
        for d in el.iter():
            k, _, local = qkey(d.tag, nsmap)
            a = attrs_of(d) if k else {}
            if local == "fixed-frequency":
                freq, u1 = self.res(a.get("frequency", "?"))
                unit, u2 = self.res(a.get("timeUnit", "MILLISECONDS"))
                tz, _ = self.res(a.get("timeZone", ""))
                raw = "every %s %s" % (freq, unit.lower())
                if u1 or u2 or not freq or freq == "?" or "${" in freq:
                    return "time not resolved", raw, tz, True
                uword = unit.lower()
                if freq == "1" and uword.endswith("s"):
                    uword = uword[:-1]
                plain = "every %s %s%s" % (freq, uword, " (%s)" % tz if tz else "")
                return plain, raw, tz, False
            if local == "cron":
                expr, u1 = self.res(a.get("expression", "?"))
                tz, _ = self.res(a.get("timeZone", ""))
                plain, unres = format_cron_plain(expr, tz)
                if u1 or unres:
                    return "cron: time not resolved", expr, tz, True
                return "cron: " + plain, expr, tz, False
        return "", "", "", False

    def schedule_text(self, el, nsmap):
        return self._schedule_info(el, nsmap)[0]

    def parse_flows(self, root, nsmap, fname):
        for el in root:
            if not isinstance(el.tag, str):
                self.scan_comment(el.text or "", None, fname, False)
                continue
            key, prefix, local = qkey(el.tag, nsmap)
            if key not in ("flow", "sub-flow", "batch:job", "error-handler"):
                continue
            nm = el.get("name") or el.get("jobName") or ""
            if not nm:
                continue
            kind = "batch-job" if key == "batch:job" else key
            f = Flow(nm, fname, kind=kind)
            if key == "batch:job":
                steps = []
                for s in el.iter():
                    sk = qkey(s.tag, nsmap)[0]
                    if sk in ("batch:step", "batch:aggregator"):
                        sn = s.get("name") or s.get("doc:name") or sk.split(":")[-1]
                        steps.append({"kind": "aggregator" if sk == "batch:aggregator" else "step", "name": sn})
                f.steps = steps
            if nm in self.r.flows and not self.r.flows[nm].commented:
                self.r.warnings.append("duplicate flow name '%s' in %s" % (nm, fname))
            self.r.flows[nm] = f
            for ch in el:
                if not isinstance(ch.tag, str):
                    continue
                k2, p2, l2 = qkey(ch.tag, nsmap)
                ent = self.reg.lookup(p2, l2)
                src_like = bool(re.search(r"listener|subscriber|^on-|scheduler", l2))
                if (ent and ent["kind"] == "source") or (ent and ent["status"] == "pending" and src_like):
                    a = attrs_of(ch)
                    cfgname = self.res(a.get("config-ref", ""))[0]
                    sched_info = self._schedule_info(ch, nsmap) if l2 == "scheduler" else ("", "", "", False)
                    s = {"key": k2, "system": ent["system"], "config": cfgname,
                         "path": self.res(a.get("path", ""))[0],
                         "methods": self.res(a.get("allowedMethods", a.get("allowed-methods", "")))[0],
                         "queue": self.res(a.get("destination", ""))[0],
                         "schedule": sched_info[0],
                         "raw_schedule": sched_info[1],
                         "timezone": sched_info[2],
                         "schedule_unresolved": sched_info[3]}
                    f.sources.append(s)
            self.walk(el, f, nsmap, fname, key == "error-handler")


def build_props(files, env, suffix_map):
    tokens_env = set(suffix_map.get(env, []))
    tokens_all = {t for v in suffix_map.values() for t in v}
    common, specific, warns = {}, {}, []
    for path in sorted(files):
        low = path.lower()
        if not low.endswith((".yaml", ".yml", ".properties")) or "/api/" in "/" + low:
            continue
        if not low.startswith("src/main/resources"):
            continue
        stem = low.rsplit("/", 1)[-1].rsplit(".", 1)[0]
        toks = set(re.split(r"[^a-z0-9]+", stem))
        try:
            flat = (yamlmini.flatten(yamlmini.loads(files[path])) if not low.endswith(".properties")
                    else yamlmini.parse_properties(files[path]))
        except yamlmini.YamlMiniError as e:
            warns.append("config file %s could not be read (%s)" % (path, e))
            continue
        if toks & tokens_env:
            specific.update(flat)
        elif toks & tokens_all:
            continue
        else:
            common.update(flat)
    common.update(specific)
    return common, warns


def raml_endpoints(text):
    out, stack = [], []
    for raw in text.splitlines():
        m = re.match(r"^(\s*)(/[^\s:]*)\s*:\s*$", raw)
        if m:
            ind = len(m.group(1))
            while stack and stack[-1][0] >= ind:
                stack.pop()
            stack.append((ind, m.group(2)))
            continue
        m = re.match(r"^(\s+)(get|post|put|patch|delete)\s*:", raw, re.I)
        if m and stack:
            ind = len(m.group(1))
            path = "".join(p for i, p in stack if i < ind)
            out.append((m.group(2).upper(), path))
    return out


def parse_repo(name, branch, env, snapshot, registry, cfg, log):
    files = snapshot["files"]
    repo = ParsedRepo(name, branch, env)
    repo.warnings += list(snapshot.get("notes", []))
    suffix_map = cfg.get("environments.file_suffixes", {"prod": ["prd", "prod"], "qa": ["qa", "int"], "dev": ["dev"]})
    flat, warns = build_props(files, env, suffix_map)
    repo.warnings += warns
    props = Props(flat)
    parser = _Parser(repo, registry, props, log)

    # runtime facts
    try:
        art = json.loads(files.get("mule-artifact.json", "{}") or "{}")
        repo.runtime["min_mule"] = art.get("minMuleVersion", "")
    except ValueError:
        repo.warnings.append("mule-artifact.json is not valid JSON")
    if "pom.xml" in files:
        try:
            pom = safe_xml(files["pom.xml"])
            for el in pom.iter():
                t = el.tag.split("}")[-1] if isinstance(el.tag, str) else ""
                if t in ("app.runtime", "mule.version", "app.runtime.version") and el.text:
                    repo.runtime["runtime"] = el.text.strip()
                if t == "dependency":
                    g = {c.tag.split("}")[-1]: (c.text or "").strip() for c in el if isinstance(c.tag, str)}
                    repo.deps.append("%s:%s:%s" % (g.get("groupId", ""), g.get("artifactId", ""), g.get("version", "")))
        except ParseProblem as e:
            repo.warnings.append("pom.xml: %s" % e)

    # Mule XML: pass A globals, pass B flows
    trees = []
    for path in sorted(files):
        if path.lower().startswith("src/main/mule/") and path.lower().endswith(".xml"):
            try:
                root = safe_xml(files[path])
            except ParseProblem as e:
                repo.warnings.append("%s: %s" % (path, e))
                continue
            nm = nsmap_of(files[path])
            parser.collect_globals(root, nm, path)
            trees.append((root, nm, path))
    for root, nm, path in trees:
        parser.parse_flows(root, nm, path)

    for path in sorted(files):
        if path.lower().endswith(".raml") and "/api/" in "/" + path.lower():
            repo.raml += raml_endpoints(files[path])

    _functions(repo)
    _classify(repo)
    return repo


def _functions(repo):
    router = any(f.apikit for f in repo.flows.values())
    seen_http = set()
    for f in repo.flows.values():
        if f.commented:
            continue
        m = APIKIT_FLOW.match(f.name)
        if m and router:
            method = m.group(1).upper()
            path = re.sub(r"\(([^)]*)\)", r"{\1}", m.group(2).replace("\\", "/"))
            hk = (method, norm_path(path))
            if hk not in seen_http:
                seen_http.add(hk)
                repo.functions.append(Function("%s %s" % (method, path), "http", method, path, f.name))
            continue
        for s in f.sources:
            if s["key"] == "http:listener" and not f.apikit:
                p = s["path"]
                if repo.listener_base and p.startswith(repo.listener_base):
                    p = p[len(repo.listener_base):] or "/"
                method = (s["methods"] or "ANY").split(",")[0].strip().upper() or "ANY"
                hk = (method, norm_path(p))
                if hk not in seen_http:
                    seen_http.add(hk)
                    repo.functions.append(Function("%s %s" % (method, p), "http", method, p, f.name))
            elif s["key"] == "scheduler":
                fn = Function("scheduler:" + f.name, "scheduler", flow=f.name, schedule=s["schedule"],
                              raw_schedule=s.get("raw_schedule", ""), timezone=s.get("timezone", ""),
                              schedule_unresolved=bool(s.get("schedule_unresolved", False)))
                # Check if this scheduler flow triggers a batch:job (directly or via flow-ref)
                for sub in repo.closure(f.name):
                    if sub.kind == "batch-job" and not sub.commented:
                        fn.batch_job = sub.name
                        plain = s["schedule"]
                        if plain.startswith("cron: "):
                            plain = plain[6:]
                        fn.batch_trigger = "batch: %s, %s" % (sub.name, plain or "time not resolved")
                        break
                repo.functions.append(fn)
            elif s["system"] == "MQ":
                repo.functions.append(Function("mq:%s:%s" % (f.name, s["queue"]), "mq", flow=f.name, queue=s["queue"]))
            elif s["key"] != "http:listener":
                repo.functions.append(Function("trigger:" + f.name, "other", flow=f.name))
    if not any(fn.kind == "http" for fn in repo.functions) and repo.raml:
        for method, path in repo.raml:
            repo.functions.append(Function("%s %s" % (method, path), "http", method, path, flow=""))
        repo.warnings.append("endpoints taken from the RAML only; flow behind each endpoint is UNRESOLVED")


def _classify(repo):
    refd = {r for f in repo.flows.values() for r in f.flow_refs}
    roots = {f.name for f in repo.flows.values() if (f.sources or APIKIT_FLOW.match(f.name)) and not f.commented}
    reach, q = set(), list(roots)
    while q:
        n = q.pop()
        if n in reach or n not in repo.flows:
            continue
        reach.add(n)
        q += repo.flows[n].flow_refs
    for f in repo.flows.values():
        if f.commented:
            f.cls = "COMMENTED_OUT"
            continue
        calls = [c for fl in repo.closure(f.name) for c in (repo.calls[i] for i in fl.calls)
                 if c.status == "ACTIVE"]
        if f.name not in reach:
            f.cls = "ACTIVE_UNREACHABLE"
        elif not calls:
            f.cls = "ACTIVE_NO_OUTBOUND"
        elif all(c.notification for c in calls):
            f.cls = "NOTIFICATION_CALL"
        else:
            f.cls = "LIVE_CALLER"
    callers = {}
    for x in repo.flows.values():
        if not x.commented:
            for ref in x.flow_refs:
                callers.setdefault(ref, []).append(x)

    def _trace_scheduler(start_flow_name):
        q = [start_flow_name]
        seen = set()
        while q:
            cur = q.pop(0)
            if cur in seen:
                continue
            seen.add(cur)
            fl = repo.flows.get(cur)
            if fl and not fl.commented:
                for s in fl.sources:
                    if s.get("key") == "scheduler":
                        return fl.name, s
            for parent in callers.get(cur, []):
                q.append(parent.name)
        return None, None

    for f in repo.flows.values():
        if f.kind == "batch-job" and not f.commented:
            referrers = [x for x in repo.flows.values() if not x.commented and f.name in x.flow_refs]
            sched_flow, sched_src = _trace_scheduler(f.name)
            if sched_src:
                plain = sched_src.get("schedule", "")
                if plain.startswith("cron: "):
                    plain = plain[6:]
                raw_cron = sched_src.get("raw_schedule", "")
                tz = sched_src.get("timezone", "")
                unres = bool(sched_src.get("schedule_unresolved", False))
                trig_note = "batch: %s, %s" % (f.name, plain or "time not resolved")
                t_not_found = False
            else:
                plain = "trigger not found"
                raw_cron = ""
                tz = ""
                unres = True
                trig_note = "batch: %s, trigger not found" % f.name
                t_not_found = True
                repo.warnings.append("batch '%s': trigger not found" % f.name)
            repo.batch_jobs.append({
                "job": f.name, "file": f.file, "steps": f.steps,
                "triggers": [x.name for x in referrers] or ([sched_flow] if sched_flow else []),
                "plain_schedule": plain, "raw_cron": raw_cron, "timezone": tz,
                "unresolved": unres, "trigger_not_found": t_not_found,
                "trigger_note": trig_note,
                "calls": [repo.calls[i] for i in f.calls],
                "class": f.cls})
