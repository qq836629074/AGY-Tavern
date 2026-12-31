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

        # Parse Jsoup / CSS3 pseudo-classes: :not(...), :contains(...), :first-child, :last-child, :nth-child(...)
        neg_sels: List[str] = []
        contains_txts: List[str] = []
        need_first_child = False
        need_last_child = False
        nth_child_spec: Optional[str] = None

        def _not_sub(m: re.Match[str]) -> str:
            neg_sels.append(m.group(1).strip())
            return ""

        def _cont_sub(m: re.Match[str]) -> str:
            contains_txts.append(m.group(1).strip().strip("'\""))
            return ""

        def _nth_sub(m: re.Match[str]) -> str:
            nonlocal nth_child_spec
            nth_child_spec = m.group(1).strip().lower()
            return ""

        sel = re.sub(r":not\(([^)]*)\)", _not_sub, sel)
        sel = re.sub(r":(?:-soup-)?contains(?:Own)?\(([^)]*)\)", _cont_sub, sel)
        if ":first-child" in sel:
            need_first_child = True
            sel = sel.replace(":first-child", "")
        if ":last-child" in sel:
            need_last_child = True
            sel = sel.replace(":last-child", "")
        sel = re.sub(r":nth-(?:child|of-type)\(([^)]*)\)", _nth_sub, sel)

        # Strip remaining unsupported pseudo-classes (best-effort)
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
        for neg in neg_sels:
            if neg and self.matches_simple(neg):
                return False
        if contains_txts:
            txt = self.text_content()
            if any(sub not in txt for sub in contains_txts):
                return False
        if need_first_child or need_last_child or nth_child_spec is not None:
            sibs = [c for c in (self.parent.children if self.parent else []) if not c.is_text]
            try:
                pos = sibs.index(self) + 1
            except ValueError:
                return False
            if need_first_child and pos != 1:
                return False
            if need_last_child and pos != len(sibs):
                return False
            if nth_child_spec is not None:
                if nth_child_spec == "odd" and pos % 2 == 0:
                    return False
                elif nth_child_spec == "even" and pos % 2 == 1:
                    return False
                elif nth_child_spec.isdigit() and pos != int(nth_child_spec):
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
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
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
    raw_sel = (selector or "").strip()
    if not raw_sel:
        return []

    # Extract Jsoup positional pseudos :eq(n), :lt(n), :gt(n) at end of selector
    jsoup_op: Optional[Tuple[str, int]] = None
    m_pos = re.search(r":(eq|lt|gt)\((-?\d+)\)\s*$", raw_sel)
    if m_pos:
        jsoup_op = (m_pos.group(1), int(m_pos.group(2)))
        raw_sel = raw_sel[: m_pos.start()].strip() or "*"

    if isinstance(node, _LiteNode):
        res = node.select(raw_sel)
    elif HAS_BS4:
        # Translate Jsoup :contains(...) / :containsOwn(...) -> soupsieve :-soup-contains("...")
        bs_sel = re.sub(
            r":contains(?:Own)?\(\s*([^)]+?)\s*\)",
            lambda m: ':-soup-contains("' + m.group(1).strip().strip("'\"").replace('"', '\\"') + '")',
            raw_sel,
        )
        try:
            res = list(node.select(bs_sel))
        except Exception:
            try:
                res = list(node.select(re.sub(r":[a-zA-Z\-]+(?:\([^)]*\))?", "", raw_sel).strip() or "*"))
            except Exception:
                res = []
    else:
        res = []

    if jsoup_op is not None:
        op, idx = jsoup_op
        if op == "eq":
            return [res[idx]] if -len(res) <= idx < len(res) else []
        if op == "lt":
            return res[: max(0, idx)]
        if op == "gt":
            return res[idx + 1 :] if idx >= 0 else res
    return res


def _find_elements_by_text(node: Any, needle: str) -> List[Any]:
    """Legado `text.<keyword>` selector: find elements whose text contains *needle* (leaf/clickable first)."""
    kw = (needle or "").strip()
    if not kw:
        return []
    if not _is_dom_node(node):
        if isinstance(node, str):
            node = _parse_html(node)
        else:
            return []
    all_els: List[Any] = []
    if isinstance(node, _LiteNode):
        all_els = node.iter_elements()
    elif HAS_BS4 and Tag is not None and isinstance(node, (Tag, BeautifulSoup)):
        all_els = list(node.find_all(True))
    # Prefer direct ownText matches (e.g. <a href="...">下一页</a>), then deepest element containing text
    own_hits: List[Any] = []
    deep_hits: List[Any] = []
    for el in all_els:
        if kw in _node_own_text(el):
            own_hits.append(el)
        elif kw in _node_text(el):
            # Only keep leaf-most containers whose children don't already match
            children = _node_children(el)
            if not any(kw in _node_text(ch) for ch in children):
                deep_hits.append(el)
    return own_hits if own_hits else deep_hits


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


def _node_tag_name(node: Any) -> str:
    if isinstance(node, _LiteNode):
        return (node.tag or "").lower()
    if HAS_BS4 and Tag is not None and isinstance(node, Tag):
        return str(node.name or "").lower()
    return ""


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


def _node_parent(node: Any) -> Any:
    if isinstance(node, _LiteNode):
        return node.parent
    if HAS_BS4 and Tag is not None and isinstance(node, Tag):
        return node.parent
    return None


def _node_following_siblings(node: Any) -> List[Any]:
    if isinstance(node, _LiteNode):
        parent = node.parent
        if parent is None:
            return []
        found = False
        out: List[Any] = []
        for ch in parent.children:
            if ch is node:
                found = True
                continue
            if found and not ch.is_text:
                out.append(ch)
        return out
    if HAS_BS4 and Tag is not None and isinstance(node, Tag):
        return [sib for sib in node.find_next_siblings() if isinstance(sib, Tag)]
    return []


def _node_preceding_siblings(node: Any) -> List[Any]:
    if isinstance(node, _LiteNode):
        parent = node.parent
        if parent is None:
            return []
        out: List[Any] = []
        for ch in parent.children:
            if ch is node:
                break
            if not ch.is_text:
                out.append(ch)
        return out
    if HAS_BS4 and Tag is not None and isinstance(node, Tag):
        return list(reversed([sib for sib in node.find_previous_siblings() if isinstance(sib, Tag)]))
    return []


def _node_ancestors(node: Any) -> List[Any]:
    out: List[Any] = []
    cur = _node_parent(node)
    while cur is not None:
        if isinstance(cur, _LiteNode):
            if cur.tag != "#root":
                out.append(cur)
        elif HAS_BS4 and Tag is not None and isinstance(cur, Tag) and cur.name != "[document]":
            out.append(cur)
        cur = _node_parent(cur)
    return out


def _node_matches_xpath_step(
    node: Any,
    tag: str,
    css_sel: str,
    text_contains: List[str],
    text_equals: List[str],
) -> bool:
    if not _is_dom_node(node):
        return False
    if isinstance(node, _LiteNode):
        if node.is_text or node.tag == "#root":
            return False
        if not node.matches_simple(css_sel):
            return False
    elif HAS_BS4 and Tag is not None and isinstance(node, Tag):
        if tag != "*" and node.name != tag:
            return False
        if css_sel != tag:
            parent = node.parent
            if parent is not None and hasattr(parent, "select"):
                try:
                    if node not in parent.select(css_sel):
                        return False
                except Exception:
                    return False
    else:
        return False
    if text_contains or text_equals:
        txt = _node_text(node)
        for sub in text_contains:
            if sub not in txt:
                return False
        for eq in text_equals:
            if txt != eq:
                return False
    return True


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
    """拆分尾部 ##regex 或 ##regex##replacement[###]（不破坏 <js>...</js> / @js: 内部代码或分支内 ##）。"""
    # Avoid splitting inside JS blocks
    if "@js:" in rule or re.search(r"<js>.*?</js>", rule, flags=re.DOTALL | re.IGNORECASE):
        return rule, None, "", False
    if "##" not in rule:
        return rule, None, "", False
    # If TOP-LEVEL combinators appear AFTER the first ##, let per-branch evaluation handle each branch's ##.
    # Parenthesized regex groups like ##(getBrief||getDetail) are NOT top-level combinators.
    first_hh = rule.find("##")
    tail_after_hh = rule[first_hh + 2 :]
    if any(len(_split_top_level(tail_after_hh, comb)) > 1 for comb in ("||", "&&", "%%")):
        return rule, None, "", False
    parts = rule.split("##")
    if len(parts) < 2:
        return rule, None, "", False
    core_rule = parts[0]
    pattern = parts[1]
    if len(parts) == 2:
        # Legado single `##regex` means delete all matches (replace with empty string)
        return core_rule, pattern, "", False
    first_only = rule.endswith("###")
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
    for step_idx, (axis, seg) in enumerate(steps):
        if seg == ".":
            continue
        if seg == "..":
            parents: List[Any] = []
            seen_p: set[int] = set()
            for item in current:
                p = _node_parent(item)
                if p is not None and id(p) not in seen_p:
                    seen_p.add(id(p))
                    parents.append(p)
            current = parents
            continue
        if seg == "text()":
            out: List[Any] = []
            for item in current:
                if _is_dom_node(item):
                    out.append(_node_text(item))
            return out
        if seg.startswith("@"):
            attr_name = seg[1:]
            return [_node_attr(item, attr_name) for item in current if _is_dom_node(item)]

        # Support explicit XPath axes: following-sibling::, preceding-sibling::, ancestor::, child::, descendant::, self::, parent::
        explicit_axis = ""
        m_ax = re.match(r"^([a-zA-Z\-]+)::(.*)$", seg)
        if m_ax:
            explicit_axis = m_ax.group(1).lower()
            seg = m_ax.group(2).strip()

        # Parse tag and predicates [...]
        m_tag = re.match(r"^([a-zA-Z0-9_\-\*]+)", seg)
        tag = m_tag.group(1) if m_tag else "*"
        preds = re.findall(r"\[([^\]]+)\]", seg)

        css_parts: List[str] = [tag]
        idx_filter: Optional[int] = None
        last_flag = False
        text_contains: List[str] = []
        text_equals: List[str] = []
        for pr in preds:
            pr_s = pr.strip()
            if pr_s == "last()":
                last_flag = True
            elif re.match(r"^\d+$", pr_s):
                idx_filter = int(pr_s) - 1  # XPath is 1-based
            else:
                m_tc = re.match(r"contains\(\s*(?:text\(\)|\.)\s*,\s*['\"]([^'\"]*)['\"]\s*\)", pr_s)
                if m_tc:
                    text_contains.append(m_tc.group(1))
                    continue
                m_te = re.match(r"(?:text\(\)|\.)\s*=\s*['\"]([^'\"]*)['\"]", pr_s)
                if m_te:
                    text_equals.append(m_te.group(1))
                    continue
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
        seen_ids: set[int] = set()

        def _push_unique(cand: Any) -> None:
            cid = id(cand)
            if cid not in seen_ids:
                seen_ids.add(cid)
                matched.append(cand)

        for item in current:
            if not _is_dom_node(item):
                continue
            if explicit_axis == "following-sibling":
                for sib in _node_following_siblings(item):
                    if _node_matches_xpath_step(sib, tag, css_sel, text_contains, text_equals):
                        _push_unique(sib)
            elif explicit_axis == "preceding-sibling":
                for sib in _node_preceding_siblings(item):
                    if _node_matches_xpath_step(sib, tag, css_sel, text_contains, text_equals):
                        _push_unique(sib)
            elif explicit_axis == "ancestor":
                for anc in _node_ancestors(item):
                    if _node_matches_xpath_step(anc, tag, css_sel, text_contains, text_equals):
                        _push_unique(anc)
            elif explicit_axis == "parent":
                p = _node_parent(item)
                if p is not None and _node_matches_xpath_step(p, tag, css_sel, text_contains, text_equals):
                    _push_unique(p)
            elif explicit_axis == "self":
                if _node_matches_xpath_step(item, tag, css_sel, text_contains, text_equals):
                    _push_unique(item)
            elif explicit_axis == "child" or (not explicit_axis and axis == "child"):
                for ch in _node_children(item):
                    if _node_matches_xpath_step(ch, tag, css_sel, text_contains, text_equals):
                        _push_unique(ch)
            else:
                # JsoupXpath/Legado: leading `//tag` evaluated on a list item matches self-or-descendant
                # (e.g. bookList="//ul/li", bookUrl="//li/a[1]/@href").
                if step_idx == 0 and not explicit_axis and _node_matches_xpath_step(
                    item, tag, css_sel, text_contains, text_equals
                ):
                    _push_unique(item)
                for cand in _css_select(item, css_sel):
                    if (not text_contains and not text_equals) or _node_matches_xpath_step(
                        cand, tag, css_sel, text_contains, text_equals
                    ):
                        _push_unique(cand)
        if last_flag:
            matched = [matched[-1]] if matched else []
        elif idx_filter is not None:
            matched = [matched[idx_filter]] if 0 <= idx_filter < len(matched) else []
        current = matched
    return current


def _apply_index_or_slice(items: List[Any], token: str, *, bracketed: bool = False) -> List[Any]:
    """处理 Legado 的正负索引 (.0 / .-1)、排除索引 (!0 / !-1 / !0:1:2... / [!0:12])、切片 ([0:3] / .0:3)。"""
    t = token.strip()
    if not t:
        return items
    n = len(items)
    if t.startswith("!"):
        spec = t[1:].strip()
        if not spec:
            return items
        excluded: set[int] = set()
        if bracketed and ":" in spec and "," not in spec and spec.count(":") == 1:
            # Bracketed range exclusion e.g. [!0:12] or [!:5]
            s_parts = spec.split(":")
            start = int(s_parts[0]) if s_parts[0] else 0
            stop = int(s_parts[1]) if s_parts[1] else n
            if start < 0:
                start = max(0, n + start)
            if stop < 0:
                stop = max(0, n + stop)
            excluded.update(range(start, stop))
        else:
            # Legado discrete exclusion list e.g. !0:1:2:3:4:5:6:7:8:9:10:11 or !0:-1 or !0,1,2
            parts = [p.strip() for p in re.split(r"[:,]", spec) if p.strip()]
            for p in parts:
                try:
                    idx = int(p)
                except ValueError:
                    continue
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
    if -n <= idx < n:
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
        chapter_ctx: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.content = content
        self.base_url = base_url or ""
        self.variables: Dict[str, str] = variables if variables is not None else {}
        self.js_runtime = js_runtime or LegadoJsRuntime()
        self.source_ctx = source_ctx or {}
        self.book_ctx = book_ctx or {}
        self.chapter_ctx = chapter_ctx or {}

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

    def _interpolate_templates(self, rule: str, *, result_override: Any = None, has_result_override: bool = False) -> str:
        """替换 @get:{k} 与 {{...}} 模板插值；若位于 ##regex 模式内则自动转义并在空值时返回 (?! ) 防止误删全文。"""
        rule = re.sub(
            r"@get:\{([^}]+)\}",
            lambda m: str(self.variables.get(m.group(1).strip(), "")),
            rule,
        )
        active_content = result_override if has_result_override else self.content

        def _eval_expr(expr: str) -> str:
            if expr == "result" and has_result_override:
                if isinstance(active_content, list):
                    if len(active_content) == 1:
                        it = active_content[0]
                        return _node_text(it) if _is_dom_node(it) else ("" if it is None else str(it))
                    return "\n".join(
                        _node_text(x) if _is_dom_node(x) else str(x)
                        for x in active_content
                        if x is not None
                    )
                if _is_dom_node(active_content):
                    return _node_text(active_content)
                return "" if active_content is None else str(active_content)
            if expr in self.variables:
                return str(self.variables[expr])
            # Fast-path common book.* and chapter.* template expressions without spawning JS VM
            if expr.startswith("book.") and isinstance(self.book_ctx, dict):
                bkey = expr[5:].strip()
                if bkey and re.match(r"^[a-zA-Z_][a-zA-Z0-9_]*$", bkey):
                    if bkey in self.book_ctx and self.book_ctx[bkey] is not None:
                        return str(self.book_ctx[bkey])
                    snake_key = re.sub(r"([A-Z])", r"_\1", bkey).lower()
                    if snake_key in self.book_ctx and self.book_ctx[snake_key] is not None:
                        return str(self.book_ctx[snake_key])
            if expr.startswith("chapter.") and isinstance(self.chapter_ctx, dict):
                ckey = expr[8:].strip()
                if ckey and re.match(r"^[a-zA-Z_][a-zA-Z0-9_]*$", ckey):
                    if ckey in self.chapter_ctx and self.chapter_ctx[ckey] is not None:
                        return str(self.chapter_ctx[ckey])
                    if ckey == "title" and self.chapter_ctx.get("name"):
                        return str(self.chapter_ctx["name"])
                    if ckey == "name" and self.chapter_ctx.get("title"):
                        return str(self.chapter_ctx["title"])
                    return ""
            if expr.startswith("$.") or expr.startswith("@") or expr.startswith("//"):
                if has_result_override:
                    sub_ar = AnalyzeRule(
                        active_content,
                        self.base_url,
                        variables=self.variables,
                        js_runtime=self.js_runtime,
                        source_ctx=self.source_ctx,
                        book_ctx=self.book_ctx,
                        chapter_ctx=self.chapter_ctx,
                    )
                    return sub_ar.get_string(expr)
                return self.get_string(expr)
            try:
                res = self.js_runtime.eval_js(
                    expr,
                    result=active_content,
                    base_url=self.base_url,
                    source_ctx=self.source_ctx,
                    book_ctx=self.book_ctx,
                    chapter_ctx=self.chapter_ctx,
                    variables=self.variables,
                )
                return "" if res is None else str(res)
            except (JsRuntimeError, JsSandboxViolation):
                return ""

        def _repl_brace(m: re.Match[str]) -> str:
            return _eval_expr(m.group(1).strip())

        def _repl_brace_regex(m: re.Match[str]) -> str:
            val = _eval_expr(m.group(1).strip()).strip()
            # Guard: empty {{chapter.title}} in `##{{chapter.title}}.*|...` would become `.*` and erase the whole chapter!
            return re.escape(val) if val else "(?!)"

        # When rule has trailing `##regex[##rep[###]]`, interpolate regex pattern safely!
        if "##" in rule and "{{" in rule and "}}" in rule:
            core_part, pat_part, rep_part, first_only = _split_regex_replace(rule)
            if pat_part and "{{" in pat_part:
                core_out = re.sub(r"\{\{(.+?)\}\}", _repl_brace, core_part)
                pat_out = re.sub(r"\{\{(.+?)\}\}", _repl_brace_regex, pat_part)
                rep_out = re.sub(r"\{\{(.+?)\}\}", _repl_brace, rep_part) if rep_part else ""
                if rep_out or first_only:
                    rule = f"{core_out}##{pat_out}##{rep_out}{'###' if first_only else ''}"
                else:
                    rule = f"{core_out}##{pat_out}"
            else:
                rule = re.sub(r"\{\{(.+?)\}\}", _repl_brace, rule)
        else:
            rule = re.sub(r"\{\{(.+?)\}\}", _repl_brace, rule)
        # Also support Legado single-brace JSONPath interpolation e.g. {$.bookid}
        if "{$" in rule:
            def _repl_single_json(m: re.Match[str]) -> str:
                sub_rule = m.group(1).strip()
                if has_result_override:
                    sub_ar = AnalyzeRule(
                        active_content,
                        self.base_url,
                        variables=self.variables,
                        js_runtime=self.js_runtime,
                        source_ctx=self.source_ctx,
                        book_ctx=self.book_ctx,
                        chapter_ctx=self.chapter_ctx,
                    )
                    return sub_ar.get_string(sub_rule)
                return self.get_string(sub_rule)

            rule = re.sub(r"\{(\$\.[^}]+)\}", _repl_single_json, rule)
        return rule

    def _eval_js_segments(self, rule: str, current: Any) -> Tuple[Any, str]:
        """按出现顺序管道化执行规则片段、<js>...</js> 块、后续模板/规则片段与尾部 @js:...。"""
        # Split off trailing @js: first (in Legado @js: consumes everything after it as JS)
        at_js_idx = rule.find("@js:")
        main_part = rule
        trailing_js: Optional[str] = None
        if at_js_idx != -1:
            main_part = rule[:at_js_idx]
            trailing_js = rule[at_js_idx + 4 :].strip()

        # Build ordered pipeline of ("rule", text) and ("js", code) segments
        segments: List[Tuple[str, str]] = []
        pos = 0
        for m in re.finditer(r"<js>(.*?)</js>", main_part, flags=re.DOTALL | re.IGNORECASE):
            before = main_part[pos : m.start()].strip()
            if before:
                segments.append(("rule", before))
            segments.append(("js", m.group(1)))
            pos = m.end()
        tail = main_part[pos:].strip()
        if tail:
            segments.append(("rule", tail))
        if trailing_js is not None:
            segments.append(("js", trailing_js))

        def _make_rule_eval(ctx_content: Any):
            holder = {"content": ctx_content}

            def _get_str(sub_rule: str, is_url: bool = False) -> str:
                ar = AnalyzeRule(
                    holder["content"],
                    self.base_url,
                    variables=self.variables,
                    js_runtime=self.js_runtime,
                    source_ctx=self.source_ctx,
                    book_ctx=self.book_ctx,
                    chapter_ctx=self.chapter_ctx,
                )
                return ar.get_string(sub_rule, is_url=is_url)

            def _get_str_list(sub_rule: str, is_url: bool = False) -> List[str]:
                ar = AnalyzeRule(
                    holder["content"],
                    self.base_url,
                    variables=self.variables,
                    js_runtime=self.js_runtime,
                    source_ctx=self.source_ctx,
                    book_ctx=self.book_ctx,
                    chapter_ctx=self.chapter_ctx,
                )
                return ar.get_string_list(sub_rule, is_url=is_url)

            def _get_els(sub_rule: str) -> List[Any]:
                ar = AnalyzeRule(
                    holder["content"],
                    self.base_url,
                    variables=self.variables,
                    js_runtime=self.js_runtime,
                    source_ctx=self.source_ctx,
                    book_ctx=self.book_ctx,
                    chapter_ctx=self.chapter_ctx,
                )
                return ar.get_elements(sub_rule)

            def _set_content(new_c: Any, new_base: str = "") -> None:
                holder["content"] = new_c
                if new_base:
                    self.base_url = new_base

            return _get_str, _get_str_list, _get_els, _set_content

        rule_fn, str_list_fn, els_fn, set_c_fn = _make_rule_eval(current)
        res: Any = current
        has_run_step = False

        for kind, seg in segments:
            if kind == "js":
                res = self.js_runtime.eval_js(
                    seg,
                    result=res,
                    base_url=self.base_url,
                    source_ctx=self.source_ctx,
                    book_ctx=self.book_ctx,
                    chapter_ctx=self.chapter_ctx,
                    variables=self.variables,
                    rule_eval=rule_fn,
                    string_list_eval=str_list_fn,
                    elements_eval=els_fn,
                    content_setter=set_c_fn,
                )
                has_run_step = True
            else:
                had_tpl = ("{{" in seg and "}}" in seg) or ("{$" in seg) or ("@get:{" in seg)
                seg_eval = (
                    self._interpolate_templates(seg, result_override=res, has_result_override=has_run_step)
                    if had_tpl
                    else seg
                )
                is_lit_url = seg_eval.startswith(("http://", "https://")) and not any(
                    tok in seg_eval for tok in ("@css:", "@json:", "@xpath:", "||", "&&", "%%")
                )
                if is_lit_url or (
                    had_tpl
                    and not seg_eval.startswith(("@", "$", "//", "./", ":", "-"))
                    and not any(tok in seg_eval for tok in ("@", "||", "&&", "%%"))
                ):
                    res = seg_eval
                else:
                    out_seg = self._eval_combinators(seg_eval, res)
                    if isinstance(out_seg, list) and len(out_seg) == 1:
                        res = _node_text(out_seg[0]) if _is_dom_node(out_seg[0]) else out_seg[0]
                    else:
                        res = out_seg
                has_run_step = True

        return res, ""

    def _eval_default_step(self, step: str, items: List[Any]) -> List[Any]:
        s = step.strip()
        if not s:
            return items

        # Check trailing index/slice/exclude e.g. tag.a.0 or class.item!0:1:2 or tag.li[!0:3]
        slice_spec: Optional[str] = None
        slice_bracketed = False
        m_br = re.match(r"^(.*?)\[(!?-?\d*(?:[:,-]-?\d*)*)\]$", s)
        if m_br and not s.startswith("["):
            s = m_br.group(1).strip()
            slice_spec = m_br.group(2)
            slice_bracketed = True
        else:
            m_excl = re.match(r"^(.*?)(!-?\d+(?:[:,-]-?\d+)*)$", s)
            if m_excl:
                s = m_excl.group(1).strip()
                slice_spec = m_excl.group(2)

        out: List[Any] = []
        # Check dot index suffix on tag/class/id/text OR shorthand selector e.g. a.0, div.-1, .meta-item.1
        dot_idx: Optional[str] = None
        if re.match(r"^(tag|class|id|text)\.[^.]+\.-?\d+$", s):
            base, dot_idx = s.rsplit(".", 1)
            s = base
        elif re.match(r"^[.#a-zA-Z][a-zA-Z0-9_\-\.\#\[\]\=\'\"]*\.-?\d+$", s):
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
            elif s.startswith("text."):
                out.extend(_find_elements_by_text(item, s[5:].strip()))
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
                want_tag = s[4:].strip().lower()
                if _is_dom_node(item) and want_tag and _node_tag_name(item) == want_tag:
                    out.append(item)
                out.extend(_css_select(item, want_tag))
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
                elif isinstance(item, str):
                    out.extend(_css_select(item, s))
            else:
                out.extend(_css_select(item, s))

        if dot_idx is not None:
            out = _apply_index_or_slice(out, dot_idx)
        if slice_spec is not None:
            out = _apply_index_or_slice(out, slice_spec, bracketed=slice_bracketed)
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

        # Per-branch ##regex##rep support (e.g. inside || / && branches)
        branch_pat: Optional[str] = None
        branch_rep = ""
        branch_first = False
        if "##" in r and "@js:" not in r and not re.search(r"<js>.*?</js>", r, flags=re.DOTALL | re.IGNORECASE):
            r, branch_pat, branch_rep, branch_first = _split_regex_replace(r)
            r = r.strip()
            if not r:
                return []

        # Reverse (-) / explicit ascending (+) prefix
        reverse = False
        if r.startswith("-") and not r.startswith("->"):
            reverse = True
            r = r[1:].strip()
        elif r.startswith("+") and not r.startswith("++"):
            r = r[1:].strip()

        # Dispatch by rule prefix
        if r == "$":
            parsed = _try_parse_json(current)
            res = [parsed] if parsed is not None else [current]
        elif "@js:" in r or re.search(r"<js>.*?</js>", r, flags=re.DOTALL | re.IGNORECASE):
            res, _ = self._eval_js_segments(r, current)
        elif r.startswith(("http://", "https://")) and not any(
            tok in r for tok in ("@css:", "@json:", "@xpath:")
        ):
            res = [r]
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
        if branch_pat:
            seq = res if isinstance(res, list) else [res]
            cleaned_seq: List[Any] = []
            for it in seq:
                if it is None:
                    continue
                sv = _node_text(it) if _is_dom_node(it) else str(it)
                sv = _apply_regex_replace(sv, branch_pat, branch_rep, branch_first).strip()
                if sv:
                    cleaned_seq.append(sv)
            return cleaned_seq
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
        has_js = "@js:" in r or bool(re.search(r"<js>.*?</js>", r, flags=re.DOTALL | re.IGNORECASE))
        if not has_js:
            r = self._interpolate_templates(r)
        core, _pat, _rep, _first = _split_regex_replace(r)
        res = self._eval_combinators(core, self.content)
        # Align with Legado AnalyzeByJSonPath.getList: flatten a single JSON array (e.g. `$.rows` without `[*]`)
        if len(res) == 1 and isinstance(res[0], list):
            return res[0]
        return res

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
        has_js = "@js:" in r or bool(re.search(r"<js>.*?</js>", r, flags=re.DOTALL | re.IGNORECASE))
        had_template = "{{" in r and "}}" in r
        if not has_js:
            r = self._interpolate_templates(r)
        core, pat, rep, first_only = _split_regex_replace(r)
        is_literal_url = core.startswith(("http://", "https://")) and not any(
            tok in core for tok in ("@js:", "<js>", "@css:", "@json:", "@xpath:", "||", "&&", "%%")
        )
        if is_literal_url or (
            had_template
            and not has_js
            and not core.startswith(("@", "$", "//", "./", ":", "-"))
            and not any(tok in core for tok in ("@js:", "<js>", "@", "||", "&&", "%%"))
        ):
            items: List[Any] = [core] if core else []
        else:
            items = self._eval_combinators(core, self.content)
        out: List[str] = []
        for item in items:
            if item is None:
                continue
            if isinstance(item, list):
                s = "\n".join(
                    (_node_text(x) if _is_dom_node(x) else str(x).strip())
                    for x in item
                    if x is not None
                ).strip()
            else:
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
    r"\bandroid\.(?:util|os|net|content|text|webkit|app|graphics|provider|database|view|widget)\.",
    r"\bjava\.io\.File\b",
)

_RED_XPATH_PATTERNS: Tuple[str, ...] = ()

_REAL_LOGIN_URL_RE = re.compile(
    r"(?:login|signin|sign_in|passport|auth|userdetail|usercenter|member|account|oauth|ucenter|register|reg\.php)",
    re.IGNORECASE,
)
_REAL_LOGIN_JS_RE = re.compile(
    r"(?:password|passwd|loginCheck|getLoginInfo|putLoginInfo|setLoginHeader|cookie|token|signin|登录账号|密码)",
    re.IGNORECASE,
)
_INFO_ONLY_DOMAINS = (
    "space.bilibili.com",
    "bilibili.com/video",
    "github.com",
    "gitee.com",
    "t.me/",
    "weibo.com",
    "zhihu.com",
    "mp.weixin.qq.com",
)


def _needs_real_login(source: Dict[str, Any]) -> bool:
    """区分真实登录态需求与仅含作者主页/公告/空占位的 loginUrl/loginUi。"""
    login_check = str(source.get("loginCheckJs") or "").strip()
    if login_check:
        return True
    login_url = str(source.get("loginUrl") or "").strip()
    if not login_url:
        return False
    # Placeholder JSON like {"url": ""} or {"url": "null"}
    if login_url.startswith("{") and login_url.endswith("}"):
        try:
            obj = json.loads(login_url)
            if isinstance(obj, dict):
                inner = str(obj.get("url") or "").strip().lower()
                if inner in ("", "null", "none"):
                    return False
                login_url = str(obj.get("url") or "").strip()
        except Exception:
            pass
    low = login_url.lower()
    if low in ("null", "none", "about:blank"):
        return False
    if any(dom in low for dom in _INFO_ONLY_DOMAINS):
        return False
    if low.startswith(("http://", "https://")):
        # Bare homepage (path is "" or "/" or "/index.*") usually serves as optional browser entry, not a hard login gate
        return bool(_REAL_LOGIN_URL_RE.search(login_url))
    # JS snippet inside loginUrl: only flag if it actually deals with credentials/cookies/tokens
    return bool(_REAL_LOGIN_JS_RE.search(login_url))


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
            reasons.append("需 WebView 动态过盾/渲染（桌面端已自动接通本机浏览器桥接）")
            features.append("webview")
        if _needs_real_login(source):
            level = "yellow"
            reasons.append("可能需要登录态 Cookie（可在书源管理中粘贴 Cookie）")
            features.append("login-required")

    return {
        "level": level,
        "enabled_recommended": level != "red",
        "reasons": reasons,
        "features": features,
    }
