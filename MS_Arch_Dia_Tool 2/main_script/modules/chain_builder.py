"""Follow the calls from the first API, endpoint by endpoint, down to the destination system.

Only the path that starts at the chosen endpoint is followed. Other endpoints of the same API are
not part of that journey (they are still counted for the per-API function summary).
"""
import copy
import re
from dataclasses import dataclass, field

from .code_parser import norm_path, parse_repo
from .repo_reader import fetch_snapshot
from .util import timed_input


@dataclass
class Node:
    api: str
    fkey: str
    flabel: str
    conn_in: str = ""
    notifs: list = field(default_factory=list)


@dataclass
class Path:
    nodes: list
    leaf: dict = None
    status: str = "ACTIVE_NOT_LIVE"      # LIVE | ACTIVE_NOT_LIVE | DISABLED
    flags: list = field(default_factory=list)


def host_label(host, prefixes=()):
    h = (host or "").lower().split(".")[0].replace("*", "").strip("-")
    for p in prefixes:
        if p and h.startswith(p.lower()):
            h = h[len(p):]
    h = re.sub(r"(-(xapi|papi|sapi)(?:-v\d+)?)-[a-z0-9]{6}$", r"\1", h)
    return re.sub(r"-v\d+$", "", h).strip("-")


class ChainBuilder:
    def __init__(self, cfg, reader, registry, log, env, interactive=True):
        self.cfg, self.reader, self.reg, self.log, self.env = cfg, reader, registry, log, env
        self.interactive = interactive
        self.slugs = reader.list_repos()
        self.default_branch = str(cfg.get("default_branch", "main"))
        self.prefer_release = bool(cfg.get("prefer_latest_release", False))
        self.branches = {}
        self.branch_notes = {}
        self.parsed, self.failed, self.memo, self.decisions = {}, {}, {}, {}
        self.autosel = []
        self.max_depth = int(cfg.get("limits.max_chain_depth", 6))
        self.max_repos = int(cfg.get("limits.max_repos_per_run", 40))
        self.prefixes = list(cfg.get("repo_matching.host_strip_prefixes", ["rehlko-"]) or [])
        self.wait = int(cfg.get("confirm_wait_seconds", 60))
        self.ignore = [re.compile(p, re.I) for p in (cfg.get("ignore_call_patterns", ["logger"]) or [])]
        self.include_err = bool(cfg.get("include_error_handler_calls", False))
        self.mq_scan = bool(cfg.get("mq_scan_project", False))

    # -- repositories --------------------------------------------------------
    def get(self, slug, branch=None):
        if slug in self.parsed:
            return self.parsed[slug]
        if slug in self.failed:
            return None
        if len(self.parsed) >= self.max_repos:
            self.failed[slug] = "max_repos_per_run (%d) reached" % self.max_repos
            return None
        br = branch or self.branches.get(slug) or self.default_branch
        orig_br = br
        try:
            if not branch and slug not in self.branches and self.prefer_release:
                rel = self.reader.fallback_branch(slug, br)
                if rel and rel.startswith("release/"):
                    br = rel
                    self.branches[slug] = br
                    if br != orig_br:
                        self.branch_notes[slug] = "branch '%s' used instead of '%s'" % (br, orig_br)
            snap = fetch_snapshot(self.reader, slug, br, self.cfg, self.log)
            if not snap["files"] and not branch and slug not in self.branches:
                alt = self.reader.fallback_branch(slug, br)
                if alt:
                    br = alt
                    self.branches[slug] = br
                    if br != orig_br:
                        self.branch_notes[slug] = "branch '%s' used instead of '%s'" % (br, orig_br)
                    snap = fetch_snapshot(self.reader, slug, br, self.cfg, self.log)
            self.parsed[slug] = parse_repo(slug, br, self.env, snap, self.reg, self.cfg, self.log)
        except Exception as e:
            self.failed[slug] = str(e)
            self.log.warning("Repository %s could not be analysed: %s", slug, e)
            return None
        return self.parsed[slug]

    def match_repo(self, call):
        label = host_label(call.host, self.prefixes)
        learned = self.reg.repo_map.get(label)
        if learned in self.slugs:
            return learned, "learned earlier", [learned]
        exact = [s for s in self.slugs if s.lower() == label]
        if exact:
            return exact[0], "host name equals repository name", exact
        cands = []
        if len(label) >= 5:
            cands += [s for s in self.slugs if s.lower() in label or label in s.lower()]
        cands += [s for s in self.slugs if len(s) >= 5 and s.lower() in (call.config or "").lower()]
        cands = list(dict.fromkeys(cands))
        if len(cands) == 1:
            return cands[0], "partial name match (host or connector name)", cands
        return None, "", cands

    def decide_repo(self, call, from_api):
        label = host_label(call.host, self.prefixes) or call.config
        if label in self.decisions:
            return self.decisions[label]
        slug, why, cands = self.match_repo(call)
        how, chosen = "auto", slug
        if self.interactive:
            if slug:
                ans = timed_input("[%s] call %s -> use repository '%s' (%s)? Enter/y = yes, n = no, "
                                  "or type another name (%ds, then auto-accept): "
                                  % (from_api, call.label, slug, why, self.wait), self.wait)
                if ans is None:
                    how = "auto (no answer)"
                elif ans.lower() in ("", "y", "yes"):
                    how = "confirmed"
                elif ans.lower() in ("n", "no"):
                    chosen, how = None, "rejected"
                elif ans in self.slugs:
                    chosen, how = ans, "typed"
                else:
                    chosen, how = None, "unknown name typed"
            else:
                ans = timed_input("[%s] call %s -> no repository found for '%s'. Candidates: %s. Type the "
                                  "repository name or press Enter to skip (%ds): "
                                  % (from_api, call.label, call.host or call.config, cands or "none", self.wait),
                                  self.wait)
                if ans and ans in self.slugs:
                    chosen, how = ans, "typed"
        if chosen:
            self.autosel.append({"from_api": from_api, "call": call.label, "host": call.host or call.config,
                                 "chosen": chosen, "reason": why or "typed by user", "how": how})
            if how in ("typed", "confirmed") and label and self.cfg.get("learn_repo_choices", True):
                self._learn(label, chosen)
        self.decisions[label] = chosen
        return chosen

    def _learn(self, label, slug):
        if self.reg.repo_map.get(label) == slug:
            return
        self.reg.repo_map[label] = slug
        try:
            with open(self.reg.dir / "repo_map.txt", "a", encoding="utf-8") as f:
                f.write("%s | %s\n" % (label, slug))
        except OSError:
            pass

    # -- matching inside the target ------------------------------------------
    def find_function(self, target, call):
        cp = norm_path(call.path)
        tries = [cp]
        if target.listener_base and cp.startswith(norm_path(target.listener_base) + "/"):
            tries.append(cp[len(norm_path(target.listener_base)):] or "/")
        found = []
        for fn in target.functions:
            if fn.kind != "http":
                continue
            if fn.method not in ("ANY", call.method) and not call.dynamic:
                continue
            if norm_path(fn.path) in tries:
                found.append(fn)
        if not found:
            alts = {
                re.sub(r"^/api(?=/|$)", "", cp) or "/",
                re.sub(r"^/(?:api(?:/v\d+)?|v\d+)(?=/|$)", "", cp) or "/",
            } - {cp}
            for fn in target.functions:
                if fn.kind == "http" and (fn.method in ("ANY", call.method) or call.dynamic) \
                        and norm_path(fn.path) in alts:
                    found.append(fn)
        return found

    def find_consumer(self, queue):
        q = (queue or "").lower()
        if not q:
            return None
        if self.mq_scan:
            for s in self.slugs:
                self.get(s)
        elif not any(fn.kind == "mq" and fn.queue.lower() == q for pr in self.parsed.values() for fn in pr.functions):
            # read only repositories whose name words all appear in the queue name (e.g. sappwr-orders-sapi)
            for s in self.slugs:
                words = [w for w in re.split(r"[-_]", s.lower()) if len(w) >= 4 and w not in ("xapi", "papi", "sapi")]
                if s not in self.parsed and words and all(w in q for w in words):
                    self.get(s)
        for slug, pr in self.parsed.items():
            for fn in pr.functions:
                if fn.kind == "mq" and fn.queue.lower() == q:
                    return slug, fn
        return None

    # -- leaf names ----------------------------------------------------------
    def leaf_system(self, c):
        by_host = self.reg.system_for_host(c.host)
        if c.system == "HTTP":
            name = by_host or host_label(c.host, self.prefixes) or c.host or "External HTTP"
        elif c.system == "MQ":
            name = "Anypoint MQ" if c.element.startswith("anypoint-mq") else "MQ"
        else:
            name = by_host or {"SAP": "SAP", "SALESFORCE": "Salesforce", "DB": "Database", "SFTP": "SFTP",
                               "FTP": "FTP", "SOAP": c.host or "SOAP service", "EMAIL": "Email"}.get(
                c.system, c.system.title())
        return self.reg.canonical_system(name)

    def _leaf_path(self, node, c, extra_flags=()):
        flags = list(extra_flags)
        live = not c.dynamic and "UNRESOLVED" not in c.label and not any("${" in x for x in (c.host, c.path))
        if c.heuristic:
            flags.append("SAP operation name inferred (attribute names not confirmed)")
        if c.pending:
            flags.append("connector '%s' is pending review" % c.element)
        if not live:
            flags.append("target not fully resolved: " + c.label)
        return Path([node], {"system": self.leaf_system(c), "conn": c.label, "kind": c.system},
                    "LIVE" if live else "ACTIVE_NOT_LIVE", flags)

    # -- walking -------------------------------------------------------------
    def walk(self, api, func, depth=0, stack=()):
        key = (api, func.key)
        if key in self.memo:
            return copy.deepcopy(self.memo[key])
        node = Node(api, func.key, func.pattern)
        if key in stack:
            return [Path([node], None, "ACTIVE_NOT_LIVE", ["loop detected"])]
        if depth > self.max_depth:
            return [Path([node], None, "ACTIVE_NOT_LIVE", ["maximum chain depth reached"])]
        pr = self.get(api)
        if pr is None:
            return [Path([node], None, "ACTIVE_NOT_LIVE", ["repository not available: %s" % self.failed.get(api, "?")])]
        if pr.function_commented(func):
            return [Path([node], None, "DISABLED", ["flow is commented out"])]
        calls, notifs = pr.calls_in(func)
        calls = [c for c in calls if (self.include_err or not c.in_error)
                 and not any(p.search(" ".join([c.flow, c.queue, c.path])) for p in self.ignore)]
        node.notifs = list(dict.fromkeys(self._notif_name(n) for n in notifs if n.status == "ACTIVE"))
        paths = []
        if not calls:
            paths.append(Path([node], None, "ACTIVE_NOT_LIVE", ["no outbound call in active code"]))
        for c in calls:
            if c.status == "COMMENTED_OUT":
                p = Path([copy.deepcopy(node)], {"system": self.leaf_system(c), "conn": c.label, "kind": c.system},
                         "DISABLED", ["outbound call is commented out: " + c.label])
                paths.append(p)
            else:
                paths += self._follow(c, node, pr, depth, stack + (key,))
        seen, uniq = set(), []
        bnote = self.branch_notes.get(api)
        for p in paths:
            if bnote and bnote not in p.flags:
                p.flags.append(bnote)
            sig = (tuple((n.api, n.fkey, n.conn_in) for n in p.nodes), str(p.leaf), p.status)
            if sig not in seen:
                seen.add(sig)
                uniq.append(p)
        if not any("loop detected" in f for p in uniq for f in p.flags):
            self.memo[key] = copy.deepcopy(uniq)
        return uniq

    def _notif_name(self, c):
        slug, _, _ = self.match_repo(c)
        return slug or c.config or "Notification API"

    def _join(self, node, call, subs):
        out = []
        for p in subs:
            q = copy.deepcopy(p)
            q.nodes[0].conn_in = call.label
            q.nodes.insert(0, copy.deepcopy(node))
            out.append(q)
        return out

    def _follow(self, c, node, pr, depth, stack):
        if c.system == "HTTP":
            slug = self.decide_repo(c, pr.name)
            if slug and slug != pr.name:
                tgt = self.get(slug)
                if tgt is None:
                    n2 = Node(slug, "", "?", c.label)
                    return [Path([node, n2], None, "ACTIVE_NOT_LIVE",
                                 ["repository %s not available: %s" % (slug, self.failed.get(slug, "?"))])]
                fns = self.find_function(tgt, c)
                if not fns:
                    n2 = Node(slug, "", "endpoint not found", c.label)
                    return [Path([node, n2], None, "ACTIVE_NOT_LIVE",
                                 ["endpoint %s not found in %s" % (c.label, slug)])]
                out = []
                for fn in fns:
                    out += self._join(node, c, self.walk(slug, fn, depth + 1, stack))
                if len(fns) > 1:
                    for p in out:
                        p.flags.append("several endpoints in %s match %s" % (slug, c.label))
                return out
            return [self._leaf_path(node, c)]
        if c.system == "MQ" and c.element.endswith("publish"):
            hit = self.find_consumer(c.queue)
            if hit:
                slug, fn = hit
                return self._join(node, c, self.walk(slug, fn, depth + 1, stack))
            mapped = self.reg.mq_map.get((c.queue or "").lower())
            if mapped and mapped != pr.name:
                tgt = self.get(mapped)
                if tgt is not None:
                    fn = next((f for f in tgt.functions if f.kind == "mq" and f.queue.lower() == (c.queue or "").lower()), None)
                    if fn:
                        return self._join(node, c, self.walk(mapped, fn, depth + 1, stack))
                    n2 = Node(mapped, "mq:" + c.queue, "subscribe: " + c.queue, c.label)
                    return [Path([node, n2], None, "ACTIVE_NOT_LIVE",
                                 ["mapped via mq_map.txt; subscriber for '%s' not found in %s" % (c.queue, mapped)])]
            p = self._leaf_path(node, c, ["no consumer of queue '%s' found among analysed repositories" % c.queue])
            p.status = "ACTIVE_NOT_LIVE"
            return [p]
        return [self._leaf_path(node, c)]

    def function_status(self, api, func):
        paths = self.walk(api, func)
        if any(p.status == "LIVE" for p in paths):
            return "LIVE"
        if paths and all(p.status == "DISABLED" for p in paths):
            return "DISABLED"
        return "ACTIVE_NOT_LIVE"


def assign_layers(apis):
    """Box stays in the column of its layer (xapi/ea-=1, papi/pa-=2, sapi/sa-=3); arrows may skip a column."""
    def layer(n):
        n = n.lower()
        if "xapi" in n or n.startswith("ea-"):
            return 1
        if "papi" in n or n.startswith("pa-"):
            return 2
        if "sapi" in n or n.startswith("sa-"):
            return 3
        return 0
    k = len(apis)
    if k > 3:
        return {i: i + 1 for i in range(3)}, apis[3:]
    ls = [layer(a) for a in apis]
    if all(ls) and len(set(ls)) == k and (all(ls[i] < ls[i + 1] for i in range(k - 1)) or ls[0] == 2):
        return {i: ls[i] for i in range(k)}, []
    return {i: i + 1 for i in range(k)}, []
