"""Allow-list HTML cleaner for user/AI written content (Content Editor docs).

Keeps simple formatting tags and safe links; drops scripts, event handlers, styles, forms and every
attribute that isn't on the list. Uses only the standard library.
"""
from html import escape
from html.parser import HTMLParser

ALLOWED = {"h1", "h2", "h3", "h4", "h5", "h6", "p", "br", "hr", "b", "strong", "i", "em", "u", "s", "sub", "sup",
           "ul", "ol", "li", "blockquote", "pre", "code", "a", "table", "thead", "tbody", "tr", "th", "td",
           "span", "div", "img", "figure", "figcaption"}
VOID = {"br", "hr", "img"}
DROP_CONTENT = {"script", "style", "iframe", "object", "embed", "template", "noscript", "textarea", "select", "svg", "math"}
ATTRS = {"a": {"href", "title"}, "img": {"src", "alt", "title", "width", "height"}, "th": {"colspan", "rowspan"},
         "td": {"colspan", "rowspan"}, "ol": {"start"}}
URL_ATTRS = {"href", "src"}


def safe_url(v: str, img: bool = False) -> str | None:
    s = "".join(ch for ch in (v or "") if ch > " " and ch != "\x7f").lower()  # browsers ignore spaces/control chars
    if s.startswith(("https://", "http://")) or (not img and s.startswith("mailto:")):
        return v.strip()
    if s.startswith(("/", "#")) and not s.startswith("//"):
        return v.strip()
    return None


class _Cleaner(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.skip = 0  # depth inside a dropped element

    def handle_starttag(self, tag, attrs):
        if tag in DROP_CONTENT:
            self.skip += 1
            return
        if self.skip or tag not in ALLOWED:
            return
        keep = []
        for k, v in attrs:
            if k not in ATTRS.get(tag, ()):
                continue
            if k in URL_ATTRS:
                v = safe_url(v or "", img=(tag == "img"))
                if v is None:
                    continue
            keep.append(f' {k}="{escape(v or "", quote=True)}"')
        if tag == "a":
            keep.append(' rel="noopener nofollow"')
        self.out.append(f"<{tag}{''.join(keep)}>")

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag in DROP_CONTENT and self.skip:
            self.skip -= 1

    def handle_endtag(self, tag):
        if tag in DROP_CONTENT:
            self.skip = max(0, self.skip - 1)
            return
        if not self.skip and tag in ALLOWED and tag not in VOID:
            self.out.append(f"</{tag}>")

    def handle_data(self, data):
        if not self.skip:
            self.out.append(escape(data, quote=False))


def clean(html: str | None) -> str:
    if not html:
        return ""
    p = _Cleaner()
    p.feed(html)
    p.close()
    return "".join(p.out)
