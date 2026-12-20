"""Legado 3.0 规则求值引擎与书源体检模块。

支持双引擎 HTML 解析（bs4 优先 + 标准库 html.parser 零依赖兜底）、
JSONPath、XPath 子集、CSS 选择器、Default 隐式语法、AllInOne 正则、
JS 混合脚本、模板插值、组合运算符（&& / || / %%）、倒序与正则替换。
"""

from __future__ import annotations

import html as html_lib
import json
import re
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin

try:
    from bs4 import BeautifulSoup, NavigableString, Tag  # type: ignore

    HAS_BS4 = True
except Exception:  # pragma: no cover - fallback exercised when bs4 missing
    BeautifulSoup = None  # type: ignore
    NavigableString = None  # type: ignore
    Tag = None  # type: ignore
    HAS_BS4 = False

from core.legado_js_runtime import JsRuntimeError, JsSandboxViolation, LegadoJsRuntime

_VOID_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)


# ---------------------------------------------------------------------------
# Zero-dependency fallback HTML DOM (_LiteNode)
# ---------------------------------------------------------------------------


class _LiteNode:
    """轻量 HTML 节点，用于无 bs4 环境下提供 CSS/属性/文本提取能力。"""

    def __init__(
        self,
        tag: str,
        attrs: Optional[Dict[str, str]] = None,
        parent: Optional["_LiteNode"] = None,
        text: Optional[str] = None,
    ) -> None:
        self.tag = tag.lower()
        self.attrs: Dict[str, str] = {k.lower(): (v if v is not None else "") for k, v in (attrs or {}).items()}
        self.parent = parent
        self.children: List["_LiteNode"] = []
        self._text = text

    @property
    def is_text(self) -> bool:
        return self.tag == "#text"

    def get_attr(self, name: str, default: str = "") -> str:
        return self.attrs.get(name.lower(), default)

    def text_content(self) -> str:
        if self.is_text:
            return self._text or ""
        parts: List[str] = []
        for child in self.children:
            if child.tag in ("script", "style"):
                continue
            parts.append(child.text_content())
        return "".join(parts)

    def own_text(self) -> str:
        if self.is_text:
            return (self._text or "").strip()
        parts = [c._text.strip() for c in self.children if c.is_text and c._text and c._text.strip()]
        return " ".join(parts)

    def text_nodes(self) -> List[str]:
        if self.is_text:
            t = (self._text or "").strip()
            return [t] if t else []
        out: List[str] = []
        for c in self.children:
            if c.is_text and c._text:
                t = c._text.strip()
                if t:
                    out.append(t)
        return out

    def inner_html(self) -> str:
        if self.is_text:
            return html_lib.escape(self._text or "")
        return "".join(c.outer_html() for c in self.children)

    def outer_html(self) -> str:
        if self.is_text:
            return html_lib.escape(self._text or "")
        if self.tag == "#root":
            return self.inner_html()
        attrs_s = "".join(f' {k}="{html_lib.escape(v, quote=True)}"' for k, v in self.attrs.items())
        if self.tag in _VOID_TAGS:
            return f"<{self.tag}{attrs_s}/>"
        return f"<{self.tag}{attrs_s}>{self.inner_html()}</{self.tag}>"

    def iter_elements(self) -> List["_LiteNode"]:
        out: List["_LiteNode"] = []
        for c in self.children:
            if not c.is_text:
                out.append(c)
                out.extend(c.iter_elements())
        return out

    def matches_simple(self, selector: str) -> bool:
        if self.is_text or self.tag == "#root":
            return False
        sel = selector.strip()
        if not sel:
            return False
        # Parse attribute selectors [attr], [attr=val], [attr*=val], [attr^=val], [attr$=val]
        attr_checks: List[Tuple[str, str, str]] = []

        def _attr_sub(m: re.Match[str]) -> str:
            attr_name = m.group(1).lower()
            op = m.group(2) or ""
            val = (m.group(3) or "").strip().strip("'\"")
            attr_checks.append((attr_name, op, val))
            return ""

        sel = re.sub(r"\[([a-zA-Z0-9_:\-]+)(?:([*^$]?=)\s*([^\]]*))?\]", _attr_sub, sel)

        # Strip pseudo-classes like :first-child if present (best-effort)
        sel = re.sub(r":[a-zA-Z\-]+(?:\([^)]*\))?", "", sel).strip()

        ids = re.findall(r"#([a-zA-Z0-9_\-]+)", sel)
        classes = re.findall(r"\.([a-zA-Z0-9_\-]+)", sel)
        tag_part = re.split(r"[#\.]", sel, maxsplit=1)[0].strip().lower()

        if tag_part and tag_part != "*" and self.tag != tag_part:
            return False
        if ids:
            el_id = self.attrs.get("id", "")
            if any(el_id != i for i in ids):
                return False
        if classes:
            el_classes = set(self.attrs.get("class", "").split())
            if any(c not in el_classes for c in classes):
                return False
        for attr_name, op, val in attr_checks:
            if attr_name not in self.attrs:
                return False
            actual = self.attrs[attr_name]
            if op == "=" and actual != val:
                return False
            if op == "*=" and val not in actual:
                return False
            if op == "^=" and not actual.startswith(val):
                return False
            if op == "$=" and not actual.endswith(val):
                return False
        return True

    def select(self, selector: str) -> List["_LiteNode"]:
        results: List[_LiteNode] = []
        seen: set[int] = set()
        for group in _split_top_level(selector, ","):
            group = group.strip()
            if not group:
                continue
            tokens = _tokenize_css(group)
            if not tokens:
                continue
            current = [self]
            combinator = " "
            for tok in tokens:
                if tok in (">", " "):
                    combinator = tok
                    continue
                next_nodes: List[_LiteNode] = []
                for node in current:
                    candidates = (
                        [c for c in node.children if not c.is_text]
                        if combinator == ">"
                        else node.iter_elements()
                    )
                    for cand in candidates:
                        if cand.matches_simple(tok):
                            next_nodes.append(cand)
                current = next_nodes
                combinator = " "
            for n in current:
                nid = id(n)
                if nid not in seen:
                    seen.add(nid)
                    results.append(n)
        return results


class _LiteHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _LiteNode("#root")
        self._stack: List[_LiteNode] = [self.root]

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        node = _LiteNode(tag, dict(attrs), parent=self._stack[-1])
        self._stack[-1].children.append(node)
        if tag.lower() not in _VOID_TAGS:
            self._stack.append(node)

    def handle_startendtag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        node = _LiteNode(tag, dict(attrs), parent=self._stack[-1])
        self._stack[-1].children.append(node)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        for idx in range(len(self._stack) - 1, 0, -1):
            if self._stack[idx].tag == t:
                del self._stack[idx:]
                break

    def handle_data(self, data: str) -> None:
        if data:
            self._stack[-1].children.append(_LiteNode("#text", parent=self._stack[-1], text=data))


def _tokenize_css(selector: str) -> List[str]:
    tokens: List[str] = []
    i = 0
    n = len(selector)
    buf: List[str] = []
    in_bracket = 0
    in_quote: Optional[str] = None
    while i < n:
        ch = selector[i]
        if in_quote:
            buf.append(ch)
            if ch == in_quote:
                in_quote = None
        elif ch in ("'", '"'):
            in_quote = ch
            buf.append(ch)
        elif ch == "[":
            in_bracket += 1
            buf.append(ch)
        elif ch == "]":
            in_bracket = max(0, in_bracket - 1)
            buf.append(ch)
        elif in_bracket == 0 and ch == ">":
            if buf:
                tokens.append("".join(buf).strip())
                buf = []
            tokens.append(">")
        elif in_bracket == 0 and ch.isspace():
            if buf:
                tokens.append("".join(buf).strip())
                buf = []
        else:
            buf.append(ch)
        i += 1
    if buf:
        t = "".join(buf).strip()
        if t:
            tokens.append(t)
    return [t for t in tokens if t]


def _parse_html(text: str) -> Any:
    if HAS_BS4 and BeautifulSoup is not None:
        return BeautifulSoup(text, "html.parser")
    parser = _LiteHTMLParser()
    parser.feed(text)
    parser.close()
    return parser.root


def _is_dom_node(obj: Any) -> bool:
    if isinstance(obj, _LiteNode):
        return True
    if HAS_BS4 and Tag is not None and BeautifulSoup is not None:
        return isinstance(obj, (Tag, BeautifulSoup))
    return False


def _css_select(node: Any, selector: str) -> List[Any]:
    if not _is_dom_node(node):
        if isinstance(node, str):
            node = _parse_html(node)
        else:
            return []
    if isinstance(node, _LiteNode):
        return node.select(selector)
    if HAS_BS4:
        try:
            return list(node.select(selector))
        except Exception:
            return []
    return []


def _node_text(node: Any) -> str:
    if isinstance(node, _LiteNode):
        return node.text_content().strip()
    if HAS_BS4 and Tag is not None and isinstance(node, (Tag, BeautifulSoup)):
        return node.get_text(" ", strip=True)
    return str(node).strip() if node is not None else ""


def _node_own_text(node: Any) -> str:
    if isinstance(node, _LiteNode):
        return node.own_text()
    if HAS_BS4 and Tag is not None and NavigableString is not None and isinstance(node, (Tag, BeautifulSoup)):
        parts = [str(c).strip() for c in node.children if isinstance(c, NavigableString) and str(c).strip()]
        return " ".join(parts)
    return _node_text(node)


def _node_text_nodes(node: Any) -> List[str]:
    if isinstance(node, _LiteNode):
        return node.text_nodes()
    if HAS_BS4 and Tag is not None and NavigableString is not None and isinstance(node, (Tag, BeautifulSoup)):
        return [str(c).strip() for c in node.children if isinstance(c, NavigableString) and str(c).strip()]
    t = _node_text(node)
    return [t] if t else []


def _node_html(node: Any) -> str:
    if isinstance(node, _LiteNode):
        return node.inner_html()
    if HAS_BS4 and Tag is not None and isinstance(node, (Tag, BeautifulSoup)):
        return node.decode_contents()
    return str(node) if node is not None else ""


def _node_outer_html(node: Any) -> str:
    if isinstance(node, _LiteNode):
        return node.outer_html()
    if HAS_BS4 and Tag is not None and isinstance(node, (Tag, BeautifulSoup)):
        return str(node)
    return str(node) if node is not None else ""


def _node_attr(node: Any, attr: str) -> str:
    if isinstance(node, _LiteNode):
        return node.get_attr(attr, "")
    if HAS_BS4 and Tag is not None and isinstance(node, Tag):
        val = node.get(attr, "")
        if isinstance(val, list):
            return " ".join(str(x) for x in val)
        return str(val) if val is not None else ""
    return ""


def _node_children(node: Any) -> List[Any]:
    if isinstance(node, _LiteNode):
        return [c for c in node.children if not c.is_text]
    if HAS_BS4 and Tag is not None and isinstance(node, (Tag, BeautifulSoup)):
        return [c for c in node.children if isinstance(c, Tag)]
    return []


# ---------------------------------------------------------------------------
# Helpers: top-level splitting, JSONPath, XPath subset, regex replace
# ---------------------------------------------------------------------------


def _split_top_level(text: str, sep: str) -> List[str]:
    parts: List[str] = []
    buf: List[str] = []
    i = 0
    n = len(text)
    sep_len = len(sep)
    in_quote: Optional[str] = None
    depth_paren = 0
    depth_bracket = 0
    depth_brace = 0
    while i < n:
        ch = text[i]
        if in_quote:
            buf.append(ch)
            if ch == "\\" and i + 1 < n:
                i += 1
                buf.append(text[i])
            elif ch == in_quote:
                in_quote = None
            i += 1
            continue
        if ch in ("'", '"'):
            in_quote = ch
            buf.append(ch)
            i += 1
            continue
        if ch == "(":
            depth_paren += 1
        elif ch == ")":
            depth_paren = max(0, depth_paren - 1)
        elif ch == "[":
            depth_bracket += 1
        elif ch == "]":
            depth_bracket = max(0, depth_bracket - 1)
        elif ch == "{":
            depth_brace += 1
        elif ch == "}":
            depth_brace = max(0, depth_brace - 1)
        if depth_paren == 0 and depth_bracket == 0 and depth_brace == 0 and text.startswith(sep, i):
            parts.append("".join(buf))
            buf = []
            i += sep_len
            continue
        buf.append(ch)
        i += 1
    parts.append("".join(buf))
    return parts


def _split_regex_replace(rule: str) -> Tuple[str, Optional[str], str, bool]:
    """拆分尾部 ##regex##replacement[###]。"""
    parts = rule.split("##")
    if len(parts) < 3:
        return rule, None, "", False
    # Check trailing ### (first-only replace)
    first_only = rule.endswith("###")
    core_rule = parts[0]
    pattern = parts[1]
    replacement = parts[2]
    if first_only and replacement.endswith("#"):
        replacement = replacement[:-1]
    return core_rule, pattern, replacement, first_only


def _apply_regex_replace(value: str, pattern: Optional[str], replacement: str, first_only: bool) -> str:
    if not pattern:
        return value
    py_repl = re.sub(r"\$(\d+)", r"\\g<\1>", replacement)
    try:
        return re.sub(pattern, py_repl, value, count=1 if first_only else 0)
    except re.error:
        return value


def _try_parse_json(content: Any) -> Any:
    if isinstance(content, (dict, list)):
        return content
    if isinstance(content, str):
        s = content.strip()
        if (s.startswith("{") and s.endswith("}")) or (s.startswith("[") and s.endswith("]")):
            try:
                return json.loads(s)
            except Exception:
                return content
    return content


def _eval_jsonpath(data: Any, path: str) -> List[Any]:
    """内置健壮 JSONPath 子集求值器。"""
    p = path.strip()
    if p.startswith("@json:"):
        p = p[6:].strip()
    if p == "$" or not p:
        return [data]
    if p.startswith("$"):
        p = p[1:]
    # Tokenize segments: ..key, .key, [*], [0], [0:3], [?(@.k==v)]
    tokens: List[Tuple[str, str]] = []
    i = 0
    n = len(p)
    while i < n:
        if p.startswith("..", i):
            i += 2
            m = re.match(r"([a-zA-Z0-9_\-\*]+)", p[i:])
            if m:
                tokens.append(("desc", m.group(1)))
                i += m.end()
            continue
        if p[i] == ".":
            i += 1
            m = re.match(r"([a-zA-Z0-9_\-\*]+)", p[i:])
            if m:
                tokens.append(("key", m.group(1)))
                i += m.end()
            continue
        if p[i] == "[":
            end = p.find("]", i + 1)
            if end == -1:
                break
            inner = p[i + 1 : end].strip()
            tokens.append(("bracket", inner))
            i = end + 1
            continue
        m = re.match(r"([a-zA-Z0-9_\-]+)", p[i:])
        if m:
            tokens.append(("key", m.group(1)))
            i += m.end()
        else:
            i += 1

    current: List[Any] = [data]
    for kind, val in tokens:
        next_items: List[Any] = []
        if kind == "key":
            for item in current:
                if val == "*":
                    if isinstance(item, dict):
                        next_items.extend(item.values())
                    elif isinstance(item, list):
                        next_items.extend(item)
                elif isinstance(item, dict) and val in item:
                    next_items.append(item[val])
        elif kind == "desc":
            def _collect(obj: Any) -> None:
                if isinstance(obj, dict):
                    for k, v in obj.items():
                        if val == "*" or k == val:
                            next_items.append(v)
                        _collect(v)
                elif isinstance(obj, list):
                    for elem in obj:
                        _collect(elem)

            for item in current:
                _collect(item)
        elif kind == "bracket":
            if val == "*":
                for item in current:
                    if isinstance(item, list):
                        next_items.extend(item)
                    elif isinstance(item, dict):
                        next_items.extend(item.values())
            elif val.startswith("?(") and val.endswith(")"):
                expr = val[2:-1].strip()
                m_f = re.match(r"@\.([a-zA-Z0-9_\-]+)\s*(==|!=)\s*(.+)", expr)
                if m_f:
                    fk, op, fv = m_f.group(1), m_f.group(2), m_f.group(3).strip().strip("'\"")
                    for item in current:
                        seq = item if isinstance(item, list) else [item]
                        for el in seq:
                            if isinstance(el, dict) and fk in el:
                                actual = str(el[fk])
                                if (op == "==" and actual == fv) or (op == "!=" and actual != fv):
                                    next_items.append(el)
            elif re.match(r"^-?\d+:-?\d*$", val) or re.match(r"^:-?\d+$", val):
                parts = val.split(":")
                start = int(parts[0]) if parts[0] else None
                stop = int(parts[1]) if parts[1] else None
                for item in current:
                    if isinstance(item, list):
                        next_items.extend(item[start:stop])
            elif re.match(r"^-?\d+$", val):
                idx = int(val)
                for item in current:
                    if isinstance(item, list) and -len(item) <= idx < len(item):
                        next_items.append(item[idx])
            else:
                k = val.strip("'\"")
                for item in current:
                    if isinstance(item, dict) and k in item:
                        next_items.append(item[k])
        current = next_items
    return current


def _eval_xpath_subset(node: Any, xpath: str) -> List[Any]:
    """高频 XPath 子集求值器（基于双引擎 DOM）。"""
    xp = xpath.strip()
    if xp.startswith("@XPath:"):
        xp = xp[7:].strip()
    elif xp.startswith("@xpath:"):
        xp = xp[7:].strip()
    if not _is_dom_node(node):
        node = _parse_html(str(node))

    # Split by / keeping track of // vs /
    raw = xp
    if raw.startswith("./"):
        raw = raw[1:]
    steps: List[Tuple[str, str]] = []
    i = 0
    n = len(raw)
    while i < n:
        if raw.startswith("//", i):
            axis = "desc"
            i += 2
        elif raw[i] == "/":
            axis = "child"
            i += 1
        else:
            axis = "desc"
        start = i
        bracket = 0
        while i < n:
            if raw[i] == "[":
                bracket += 1
            elif raw[i] == "]":
                bracket = max(0, bracket - 1)
            elif raw[i] == "/" and bracket == 0:
                break
            i += 1
        seg = raw[start:i].strip()
        if seg:
            steps.append((axis, seg))

    current: List[Any] = [node]
    for axis, seg in steps:
        if seg == "text()":
            out: List[Any] = []
            for item in current:
                if _is_dom_node(item):
                    out.append(_node_text(item))
            return out
        if seg.startswith("@"):
            attr_name = seg[1:]
            return [_node_attr(item, attr_name) for item in current if _is_dom_node(item)]

        # Parse tag and predicates [...]
        m_tag = re.match(r"^([a-zA-Z0-9_\-\*]+)", seg)
        tag = m_tag.group(1) if m_tag else "*"
        preds = re.findall(r"\[([^\]]+)\]", seg)

        css_parts: List[str] = [tag]
        idx_filter: Optional[int] = None
        last_flag = False
        for pr in preds:
            pr_s = pr.strip()
            if pr_s == "last()":
                last_flag = True
            elif re.match(r"^\d+$", pr_s):
                idx_filter = int(pr_s) - 1  # XPath is 1-based
            else:
                m_eq = re.match(r"@([a-zA-Z0-9_\-]+)\s*=\s*['\"]([^'\"]*)['\"]", pr_s)
                if m_eq:
                    css_parts.append(f'[{m_eq.group(1)}="{m_eq.group(2)}"]')
                    continue
                m_cont = re.match(r"contains\(\s*@([a-zA-Z0-9_\-]+)\s*,\s*['\"]([^'\"]*)['\"]\s*\)", pr_s)
                if m_cont:
                    css_parts.append(f'[{m_cont.group(1)}*="{m_cont.group(2)}"]')
                    continue
                m_has = re.match(r"@([a-zA-Z0-9_\-]+)$", pr_s)
                if m_has:
                    css_parts.append(f"[{m_has.group(1)}]")

        css_sel = "".join(css_parts)
        matched: List[Any] = []
        for item in current:
            if not _is_dom_node(item):
                continue
            if axis == "child":
                children = _node_children(item)
                for ch in children:
                    if isinstance(ch, _LiteNode):
                        if ch.matches_simple(css_sel):
                            matched.append(ch)
                    elif HAS_BS4 and Tag is not None and isinstance(ch, Tag):
                        if tag == "*" or ch.name == tag:
                            if all(
                                ch in _css_select(item, css_sel) for _ in (0,)
                            ):
                                matched.append(ch)
            else:
                matched.extend(_css_select(item, css_sel))
        if last_flag:
            matched = [matched[-1]] if matched else []
        elif idx_filter is not None:
            matched = [matched[idx_filter]] if 0 <= idx_filter < len(matched) else []
        current = matched
    return current


def _apply_index_or_slice(items: List[Any], token: str) -> List[Any]:
    """处理 Legado 的正负索引 (.0 / .-1)、排除索引 (!0 / !-1 / !0:2)、切片 ([0:3] / .0:3)。"""
    t = token.strip()
    if not t:
        return items
    if t.startswith("!"):
        spec = t[1:].strip()
        excluded: set[int] = set()
        n = len(items)
        for part in spec.split(":"):
            pass
        if ":" in spec:
            s_parts = spec.split(":")
            start = int(s_parts[0]) if s_parts[0] else 0
            stop = int(s_parts[1]) if s_parts[1] else n
            if start < 0:
                start = max(0, n + start)
            if stop < 0:
                stop = max(0, n + stop)
            excluded.update(range(start, stop))
        else:
            idx = int(spec)
            if idx < 0:
                idx = n + idx
            excluded.add(idx)
        return [x for i, x in enumerate(items) if i not in excluded]
    if ":" in t:
        s_parts = t.split(":")
        start = int(s_parts[0]) if s_parts[0] else None
        stop = int(s_parts[1]) if s_parts[1] else None
        return items[start:stop]
    idx = int(t)
    if -len(items) <= idx < len(items):
        return [items[idx]]
    return []


# ---------------------------------------------------------------------------
# AnalyzeRule
# ---------------------------------------------------------------------------


class AnalyzeRule:
    """Legado 3.0 规则求值引擎。"""

    def __init__(
        self,
        content: Any,
        base_url: str = "",
        *,
        variables: Optional[Dict[str, str]] = None,
        js_runtime: Optional[LegadoJsRuntime] = None,
        source_ctx: Optional[Dict[str, Any]] = None,
        book_ctx: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.content = content
        self.base_url = base_url or ""
        self.variables: Dict[str, str] = variables if variables is not None else {}
        self.js_runtime = js_runtime or LegadoJsRuntime()
        self.source_ctx = source_ctx or {}
        self.book_ctx = book_ctx or {}

    def _extract_put_rules(self, rule: str) -> str:
        """提取 @put:{k: rule, ...} 并存入 self.variables。"""
        pattern = re.compile(r"@put:\{([^}]*)\}")
        for m in pattern.finditer(rule):
            body = m.group(1)
            for pair in _split_top_level(body, ","):
                if ":" in pair:
                    k, v = pair.split(":", 1)
                    key = k.strip().strip("'\"")
                    val_rule = v.strip()
                    if key:
                        self.variables[key] = self.get_string(val_rule)
        return pattern.sub("", rule).strip()

    def _interpolate_templates(self, rule: str) -> str:
        """替换 @get:{k} 与 {{...}} 模板插值。"""
        rule = re.sub(
            r"@get:\{([^}]+)\}",
            lambda m: str(self.variables.get(m.group(1).strip(), "")),
            rule,
        )

        def _repl_brace(m: re.Match[str]) -> str:
            expr = m.group(1).strip()
            if expr in self.variables:
                return str(self.variables[expr])
            if expr.startswith("$.") or expr.startswith("@") or expr.startswith("//"):
                return self.get_string(expr)
            try:
                res = self.js_runtime.eval_js(
                    expr,
                    result=self.content,
                    base_url=self.base_url,
                    source_ctx=self.source_ctx,
                    book_ctx=self.book_ctx,
                    variables=self.variables,
                )
                return "" if res is None else str(res)
            except (JsRuntimeError, JsSandboxViolation):
                return ""

        return re.sub(r"\{\{(.+?)\}\}", _repl_brace, rule)

    def _eval_js_segments(self, rule: str, current: Any) -> Tuple[Any, str]:
        """支持规则尾部或内联 <js>...</js> 与 @js:...。"""
        js_blocks: List[str] = []

        def _grab_js_tag(m: re.Match[str]) -> str:
            js_blocks.append(m.group(1))
            return ""

        # Handle @js: trailing block first
        at_js_idx = rule.find("@js:")
        prefix = rule
        trailing_js: Optional[str] = None
        if at_js_idx != -1:
            prefix = rule[:at_js_idx].strip()
            trailing_js = rule[at_js_idx + 4 :].strip()

        prefix = re.sub(r"<js>(.*?)</js>", _grab_js_tag, prefix, flags=re.DOTALL | re.IGNORECASE).strip()

        if prefix:
            res = self._eval_single(prefix, current)
        else:
            res = current

        for code in js_blocks:
            res = self.js_runtime.eval_js(
                code,
                result=res,
                base_url=self.base_url,
                source_ctx=self.source_ctx,
                book_ctx=self.book_ctx,
                variables=self.variables,
            )
        if trailing_js is not None:
            res = self.js_runtime.eval_js(
                trailing_js,
                result=res,
                base_url=self.base_url,
                source_ctx=self.source_ctx,
                book_ctx=self.book_ctx,
                variables=self.variables,
            )
        return res, ""

    def _eval_default_step(self, step: str, items: List[Any]) -> List[Any]:
        s = step.strip()
        if not s:
            return items

        # Check trailing index/slice/exclude e.g. tag.a.0 or class.item!0:2 or tag.li[0:3]
        slice_spec: Optional[str] = None
        m_br = re.match(r"^(.*?)\[(-?\d*:-?\d*|-?\d+)\]$", s)
        if m_br and not s.startswith("["):
            s = m_br.group(1).strip()
            slice_spec = m_br.group(2)
        else:
            m_excl = re.match(r"^(.*?)(!-?\d+(?::-?\d+)?)$", s)
            if m_excl:
                s = m_excl.group(1).strip()
                slice_spec = m_excl.group(2)

        out: List[Any] = []
        # Check dot index suffix on tag/class/id e.g. tag.a.0 or class.foo.-1
        dot_idx: Optional[str] = None
        if re.match(r"^(tag|class|id)\.[^.]+\.-?\d+$", s):
            base, dot_idx = s.rsplit(".", 1)
            s = base

        for item in items:
            if s == "children":
                out.extend(_node_children(item))
            elif s == "text":
                out.append(_node_text(item))
            elif s == "ownText":
                out.append(_node_own_text(item))
            elif s == "textNodes":
                out.extend(_node_text_nodes(item))
            elif s == "html":
                out.append(_node_html(item))
            elif s == "all":
                out.append(_node_outer_html(item))
            elif s.startswith("id."):
                out.extend(_css_select(item, f"#{s[3:].strip()}"))
            elif s.startswith("class."):
                want_classes = s[6:].strip().split()
                cls_names = ".".join(want_classes)
                if _is_dom_node(item) and want_classes:
                    own_cls = set(_node_attr(item, "class").split())
                    if all(c in own_cls for c in want_classes):
                        out.append(item)
                out.extend(_css_select(item, f".{cls_names}"))
            elif s.startswith("tag."):
                out.extend(_css_select(item, s[4:].strip()))
            elif re.match(r"^[a-zA-Z][a-zA-Z0-9_\-]*$", s):
                # Attribute lookup if element, else tag fallback
                if _is_dom_node(item):
                    attr_val = _node_attr(item, s)
                    if attr_val:
                        out.append(attr_val)
                    else:
                        out.extend(_css_select(item, s))
                elif isinstance(item, dict) and s in item:
                    out.append(item[s])
            else:
                out.extend(_css_select(item, s))

        if dot_idx is not None:
            out = _apply_index_or_slice(out, dot_idx)
        if slice_spec is not None:
            out = _apply_index_or_slice(out, slice_spec)
        return out

    def _eval_css_rule(self, rule: str, current: Any) -> List[Any]:
        body = rule[5:].strip() if rule.lower().startswith("@css:") else rule.strip()
        parts = body.split("@")
        selector = parts[0].strip()
        tail = parts[1].strip() if len(parts) > 1 else ""
        nodes = _css_select(current, selector)
        if not tail:
            return nodes
        out: List[Any] = []
        for n in nodes:
            if tail == "text":
                out.append(_node_text(n))
            elif tail == "ownText":
                out.append(_node_own_text(n))
            elif tail == "textNodes":
                out.extend(_node_text_nodes(n))
            elif tail == "html":
                out.append(_node_html(n))
            elif tail == "all":
                out.append(_node_outer_html(n))
            else:
                out.append(_node_attr(n, tail))
        return out

    def _eval_single(self, rule: str, current: Any) -> Any:
        r = rule.strip()
        if not r:
            return []

        # Reverse prefix
        reverse = False
        if r.startswith("-") and not r.startswith("->"):
            reverse = True
            r = r[1:].strip()

        # Dispatch by rule prefix
        if r.startswith("@js:") or re.search(r"<js>.*?</js>", r, flags=re.DOTALL | re.IGNORECASE):
            res, _ = self._eval_js_segments(r, current)
        elif r.lower().startswith("@json:") or r.startswith("$.") or r.startswith("$["):
            data = _try_parse_json(current)
            res = _eval_jsonpath(data, r)
        elif r.lower().startswith("@css:"):
            res = self._eval_css_rule(r, current)
        elif r.lower().startswith("@xpath:") or r.startswith("//") or r.startswith("./"):
            res = _eval_xpath_subset(current, r)
        elif r.startswith(":"):
            # AllInOne regex grouping
            pattern = r[1:]
            text = str(current) if not isinstance(current, str) else current
            matches = list(re.finditer(pattern, text, flags=re.DOTALL))
            out: List[str] = []
            for m in matches:
                if m.groups():
                    out.append(m.group(1) or "")
                else:
                    out.append(m.group(0))
            res = out
        else:
            # Default implicit syntax with @ chaining
            steps = [s.strip() for s in r.split("@") if s.strip()]
            items: List[Any] = [current] if not isinstance(current, list) else list(current)
            for st in steps:
                items = self._eval_default_step(st, items)
            res = items

        if reverse and isinstance(res, list):
            res = list(reversed(res))
        return res

    def _eval_combinators(self, rule: str, current: Any) -> List[Any]:
        # || short-circuit
        or_parts = _split_top_level(rule, "||")
        if len(or_parts) > 1:
            for p in or_parts:
                res = self._eval_combinators(p.strip(), current)
                if res and any(str(x).strip() for x in res if x is not None):
                    return res
            return []

        # && concatenate all
        and_parts = _split_top_level(rule, "&&")
        if len(and_parts) > 1:
            combined: List[Any] = []
            for p in and_parts:
                res = self._eval_combinators(p.strip(), current)
                combined.extend(res)
            return combined

        # %% interleave (zip round-robin)
        pct_parts = _split_top_level(rule, "%%")
        if len(pct_parts) > 1:
            lists = [self._eval_combinators(p.strip(), current) for p in pct_parts]
            max_len = max((len(lst) for lst in lists), default=0)
            zipped: List[Any] = []
            for idx in range(max_len):
                for lst in lists:
                    if idx < len(lst):
                        zipped.append(lst[idx])
            return zipped

        raw = self._eval_single(rule, current)
        if raw is None:
            return []
        if isinstance(raw, list):
            return raw
        return [raw]

    def get_elements(self, rule: str) -> List[Any]:
        if not rule or not rule.strip():
            return []
        r = self._extract_put_rules(rule.strip())
        r = self._interpolate_templates(r)
        core, _pat, _rep, _first = _split_regex_replace(r)
        return self._eval_combinators(core, self.content)

    def get_string_list(self, rule: str, *, is_url: bool = False) -> List[str]:
        if not rule or not rule.strip():
            return []
        r = self._extract_put_rules(rule.strip())
        # Pure @get:{k} (with optional ##regex##rep) resolves directly to the stored variable value
        m_pure_get = re.match(r"^@get:\{([^}]+)\}(##[\s\S]*)?$", r)
        if m_pure_get:
            val = str(self.variables.get(m_pure_get.group(1).strip(), ""))
            tail = m_pure_get.group(2) or ""
            _, pat, rep, first_only = _split_regex_replace("_" + tail) if tail else ("", "", "", False)
            val = _apply_regex_replace(val, pat, rep, first_only).strip()
            if not val:
                return []
            if is_url and self.base_url:
                val = urljoin(self.base_url, val)
            return [val]
        r = self._interpolate_templates(r)
        core, pat, rep, first_only = _split_regex_replace(r)
        items = self._eval_combinators(core, self.content)
        out: List[str] = []
        for item in items:
            if item is None:
                continue
            s = _node_text(item) if _is_dom_node(item) else str(item).strip()
            s = _apply_regex_replace(s, pat, rep, first_only).strip()
            if not s:
                continue
            if is_url and self.base_url:
                s = urljoin(self.base_url, s)
            out.append(s)
        return out

    def get_string(self, rule: str, *, is_url: bool = False) -> str:
        items = self.get_string_list(rule, is_url=is_url)
        if not items:
            return ""
        if is_url:
            return items[0]
        return "\n".join(items)


def apply_init_rule(raw_content: Any, init_rule: str, base_url: str = "", **kwargs: Any) -> Any:
    """执行 ruleSearch / ruleBookInfo / ruleToc / ruleContent 的 init 预处理规则。"""
    if not init_rule or not init_rule.strip():
        return raw_content
    ar = AnalyzeRule(raw_content, base_url, **kwargs)
    res = ar.get_elements(init_rule)
    if not res:
        return raw_content
    return res[0] if len(res) == 1 else res


# ---------------------------------------------------------------------------
# Book Source Health Check (Red / Yellow / Green)
# ---------------------------------------------------------------------------


_RED_JS_PATTERNS = (
    r"\bPackages\.",
    r"\bJavaImporter\b",
    r"\bandroid\.",
    r"\bjava\.io\.File\b",
)

_RED_XPATH_PATTERNS = (
    r"preceding-sibling::",
    r"following-sibling::",
    r"ancestor::",
)


def inspect_book_source(source: Dict[str, Any]) -> Dict[str, Any]:
    """对 Legado 书源进行红黄绿导入体检。"""
    reasons: List[str] = []
    features: List[str] = []
    level = "green"

    source_type = source.get("bookSourceType", 0)
    if source_type != 0:
        level = "red"
        reasons.append(f"非文本书源 (bookSourceType={source_type})，当前仅支持小说文本源")
        features.append("non-text-type")

    blob = json.dumps(source, ensure_ascii=False)

    for pat in _RED_JS_PATTERNS:
        if re.search(pat, blob):
            level = "red"
            reasons.append(f"脚本包含不支持的 Android/Java 反射调用: {pat}")
            features.append("java-reflection")
            break

    for pat in _RED_XPATH_PATTERNS:
        if re.search(pat, blob):
            level = "red"
            reasons.append(f"包含暂不支持的偏门 XPath 轴: {pat}")
            features.append("unsupported-xpath-axis")
            break

    if re.search(r"<js>|@js:", blob, flags=re.IGNORECASE):
        features.append("js-rule")

    if re.search(r"\$\.", blob):
        features.append("jsonpath")

    if re.search(r"@css:", blob, flags=re.IGNORECASE):
        features.append("css-rule")

    if level != "red":
        if source.get("webView") or re.search(
            r'(?:(?:\\?["\'])?webView(?:\\?["\'])?\s*:\s*true|(?:\\?["\'])?webJs(?:\\?["\'])?\s*:\s*\\?["\'][^"\']+)',
            blob,
            flags=re.IGNORECASE,
        ):
            level = "yellow"
            reasons.append("依赖 WebView 动态过盾或 webJs 渲染")
            features.append("webview")
        if source.get("loginUrl") or source.get("loginUi"):
            level = "yellow"
            reasons.append("包含 loginUrl / loginUi，可能需要登录态 Cookie")
            features.append("login-required")

    return {
        "level": level,
        "enabled_recommended": level != "red",
        "reasons": reasons,
        "features": features,
    }
