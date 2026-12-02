"""Tiny, SAFE reader for the simple YAML used in Mule config files and our own property files.

Supports: nested maps, lists, inline lists [a, b], quoted/unquoted scalars, comments.
Refuses (raises YamlMiniError): tabs, anchors/aliases, tags, block scalars (| >), flow maps {}.
Nothing here ever executes or imports anything from the file.
"""
import re


class YamlMiniError(ValueError):
    pass


_KEY = re.compile(r"""^(?P<k>"(?:[^"\\]|\\.)*"|'[^']*'|[^:]+?)\s*:(?:\s+(?P<v>.*))?$""")


def _strip_comment(line):
    q = None
    for i, ch in enumerate(line):
        if q:
            if ch == q:
                q = None
        elif ch in ('"', "'"):
            q = ch
        elif ch == "#" and (i == 0 or line[i - 1] in " \t"):
            return line[:i].rstrip()
    return line.rstrip()


def _split_commas(s):
    out, cur, q = [], [], None
    for ch in s:
        if q:
            cur.append(ch)
            if ch == q:
                q = None
        elif ch in ('"', "'"):
            q = ch
            cur.append(ch)
        elif ch == ",":
            out.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    out.append("".join(cur))
    return out


def _scalar(tok):
    t = tok.strip()
    if t == "" or t in ("~", "null", "Null", "NULL"):
        return None
    if t[0] in "\"'":
        if len(t) < 2 or t[-1] != t[0]:
            raise YamlMiniError("unterminated quote: " + t[:40])
        s = t[1:-1]
        return s.replace('\\"', '"').replace("\\\\", "\\") if t[0] == '"' else s
    if t.lower() in ("true", "false"):
        return t.lower() == "true"
    if re.fullmatch(r"-?\d+", t):
        return int(t)
    if re.fullmatch(r"-?\d+\.\d+", t):
        return float(t)
    if t[0] in "&*!|>{%@`":
        raise YamlMiniError("unsupported YAML construct: " + t[:40])
    if t.startswith("["):
        if not t.endswith("]"):
            raise YamlMiniError("unterminated list: " + t[:40])
        inner = t[1:-1].strip()
        return [] if not inner else [_scalar(x) for x in _split_commas(inner)]
    return t


def _key(k):
    k = k.strip()
    if k and k[0] in "\"'" and k[-1] == k[0] and len(k) > 1:
        return k[1:-1]
    return k


def _is_dash(txt):
    return txt == "-" or txt.startswith("- ")


def _block(lines, pos, indent):
    if pos >= len(lines):
        return None, pos
    return _list(lines, pos, indent) if _is_dash(lines[pos][1]) else _map(lines, pos, indent)


def _map(lines, pos, indent):
    out = {}
    while pos < len(lines):
        ind, txt = lines[pos]
        if ind < indent:
            break
        if ind > indent:
            raise YamlMiniError("bad indentation near: " + txt[:60])
        if _is_dash(txt):
            break
        m = _KEY.match(txt)
        if not m:
            raise YamlMiniError("cannot parse line: " + txt[:60])
        key, val = _key(m.group("k")), m.group("v")
        pos += 1
        if val is None or val.strip() == "":
            if pos < len(lines) and (lines[pos][0] > indent or
                                     (lines[pos][0] == indent and _is_dash(lines[pos][1]))):
                out[key], pos = _block(lines, pos, lines[pos][0])
            else:
                out[key] = None
        else:
            out[key] = _scalar(val)
    return out, pos


def _list(lines, pos, indent):
    out = []
    while pos < len(lines):
        ind, txt = lines[pos]
        if ind != indent or not _is_dash(txt):
            break
        rest = txt[1:].strip()
        if rest == "":
            pos += 1
            if pos < len(lines) and lines[pos][0] > indent:
                child, pos = _block(lines, pos, lines[pos][0])
                out.append(child)
            else:
                out.append(None)
        elif _KEY.match(rest) and rest[0] not in "\"'[":
            lines[pos] = (indent + 2, rest)
            child, pos = _map(lines, pos, indent + 2)
            out.append(child)
        else:
            out.append(_scalar(rest))
            pos += 1
    return out, pos


def loads(text):
    lines = []
    for raw in str(text).splitlines():
        s = _strip_comment(raw)
        if not s.strip() or s.strip() in ("---", "..."):
            continue
        lead = s[: len(s) - len(s.lstrip())]
        if "\t" in lead:
            raise YamlMiniError("tabs are not allowed for indentation")
        lines.append((len(lead), s.strip()))
    if not lines:
        return {}
    node, pos = _block(lines, 0, lines[0][0])
    if pos < len(lines):
        raise YamlMiniError("unexpected content near: " + lines[pos][1][:60])
    return node if node is not None else {}


def flatten(node, prefix=""):
    out = {}
    if isinstance(node, dict):
        for k, v in node.items():
            out.update(flatten(v, "%s.%s" % (prefix, k) if prefix else str(k)))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            out.update(flatten(v, "%s[%d]" % (prefix, i)))
    else:
        out[prefix] = node
    return out


def parse_properties(text):
    """Plain .properties files: key=value or key: value, # and ! comments."""
    out, cont = {}, None
    for raw in str(text).splitlines():
        line = raw.strip()
        if cont is not None:
            line = cont + line
            cont = None
        if not line or line[0] in "#!":
            continue
        if line.endswith("\\"):
            cont = line[:-1]
            continue
        m = re.match(r"^([^=:\s]+)\s*[=:]?\s*(.*)$", line)
        if m:
            out[m.group(1)] = m.group(2)
    return out
