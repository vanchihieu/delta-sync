"""HTML-to-Markdown normalizer tailored for Zendesk Help Center articles."""

from __future__ import annotations

import hashlib
import re
from urllib.parse import urlparse

from bs4 import BeautifulSoup, Comment, Tag
from markdownify import ATX, MarkdownConverter

# Selectors for navigation, ads, widgets, and non-article chrome
CHROME_SELECTORS = (
    "nav",
    "header",
    "footer",
    "aside",
    "script",
    "style",
    "noscript",
    "form",
    "button",
    "svg",
    ".breadcrumbs",
    ".article-votes",
    ".article-footer",
    ".article-relatives",
    ".related-articles",
    ".article-sidebar",
    ".share",
    ".ads",
    ".ad-banner",
    ".advertisement",
    "[class*='cookie']",
    "[class*='promo-banner']",
)

NAV_PARAGRAPH_PREFIXES = (
    "previous article -",
    "previous article:",
    "next article -",
    "next article:",
)


def slugify(text: str, fallback: str = "article") -> str:
    """Convert an article URL or title into a clean lowercase filename slug."""
    cleaned = text.strip().lower()
    cleaned = re.sub(r"[^\w\s-]", "", cleaned)
    cleaned = re.sub(r"[\s_]+", "-", cleaned).strip("-")
    return cleaned or fallback


def extract_slug_from_url(html_url: str, title: str, article_id: int | str) -> str:
    """Derive a clean `<slug>` from a Zendesk article URL or fallback to title."""
    path = urlparse(html_url).path.rstrip("/")
    last_segment = path.split("/")[-1] if path else ""
    # Zendesk URLs look like `/hc/en-us/articles/360051014713-How-to-Use-YouTube-with-OptiSigns`
    without_id = re.sub(r"^\d+-?", "", last_segment)
    if without_id:
        return slugify(without_id, fallback=f"article-{article_id}")
    return slugify(title, fallback=f"article-{article_id}")


def _detect_code_language(pre_tag: Tag) -> str:
    """Extract language identifier from `<pre>` or child `<code>` attributes."""
    candidates: list[Tag] = [pre_tag]
    code_child = pre_tag.find("code")
    if isinstance(code_child, Tag):
        candidates.insert(0, code_child)

    for node in candidates:
        data_lang = (node.get("data-language") or "").strip()
        if data_lang:
            return data_lang.lower()
        classes = node.get("class") or []
        if isinstance(classes, str):
            classes = classes.split()
        for cls in classes:
            match = re.match(r"^(?:language|lang)-([a-zA-Z0-9_+-]+)$", cls)
            if match:
                return match.group(1).lower()
    return ""


class _ZendeskMarkdownConverter(MarkdownConverter):
    """Custom Markdownify converter preserving fenced code blocks."""

    def convert_pre(self, el: Tag, text: str, parent_tags: set[str]) -> str:
        lang = _detect_code_language(el)
        # Extract raw text with `<br>` already normalized to `\n`
        raw_code = el.get_text().replace("\xa0", " ").strip("\r\n")
        fence = "````" if "```" in raw_code else "```"
        return f"\n\n{fence}{lang}\n{raw_code}\n{fence}\n\n"


def _preprocess_dom(soup: BeautifulSoup, base_domain: str = "support.optisigns.com") -> None:
    """Clean DOM in-place: remove nav/ads, unwrap noisy spans, preserve relative links & code."""
    # 1. Remove HTML comments
    for comment in soup.find_all(string=lambda t: isinstance(t, Comment)):
        comment.extract()

    # 2. Remove navigation, ads, scripts, and boilerplate widgets
    for selector in CHROME_SELECTORS:
        for node in soup.select(selector):
            node.decompose()

    # 3. Convert embedded video iframes to clean Markdown-friendly links; drop ad/tracker iframes
    for iframe in list(soup.find_all("iframe")):
        src = (iframe.get("src") or "").strip()
        if src.startswith("//"):
            src = f"https:{src}"
        if any(host in src for host in ("youtube.com", "youtu.be", "vimeo.com", "loom.com")):
            link = soup.new_tag("a", href=src)
            link.string = "Embedded Video Tutorial"
            wrapper = soup.new_tag("p")
            wrapper.append(link)
            iframe.replace_with(wrapper)
        else:
            iframe.decompose()

    # 4. Pre-clean `<pre>` blocks: convert `<br>` to `\n` and unwrap syntax-highlighting spans
    for pre in soup.find_all("pre"):
        for br in pre.find_all("br"):
            br.replace_with("\n")
        for span in pre.find_all("span"):
            span.unwrap()

    # 5. Remove empty jump-target anchors (`<a name="Section"></a>`) while preserving real links
    for anchor in list(soup.find_all("a")):
        href = (anchor.get("href") or "").strip()
        label = anchor.get_text(strip=True)
        if not href and not label and not anchor.find("img"):
            anchor.decompose()
            continue

        # Unwrap decorative `<u>` tags inside links so Markdown links stay clean
        for u_tag in anchor.find_all("u"):
            u_tag.unwrap()

        # Preserve relative links (`/hc/...`, `#anchor`, `../...`) intact!
        # Only strip tracking query param `?ref=related` on internal links if present.
        if href and "?ref=related" in href:
            anchor["href"] = href.replace("?ref=related", "")

    # 6. Remove trailing "Related Articles" section and Prev/Next article navigation paragraphs
    for heading in list(soup.find_all(re.compile(r"^h[1-6]$"))):
        if heading.get_text(strip=True).lower() == "related articles":
            # Remove preceding `<hr>` if adjacent, the heading itself, and its following `<ul>`
            prev_sib = heading.find_previous_sibling()
            if isinstance(prev_sib, Tag) and prev_sib.name == "hr":
                prev_sib.decompose()
            next_sib = heading.find_next_sibling()
            if isinstance(next_sib, Tag) and next_sib.name in ("ul", "ol", "div"):
                next_sib.decompose()
            heading.decompose()

    for p_tag in list(soup.find_all("p")):
        text_lower = p_tag.get_text(" ", strip=True).lower()
        if any(text_lower.startswith(prefix) for prefix in NAV_PARAGRAPH_PREFIXES):
            p_tag.decompose()

    # 7. Convert single-column Zendesk callout tables (1x1 or 2x1 boxes used for Notes/Tips) into `<blockquote>`
    for table in list(soup.find_all("table")):
        rows = table.find_all("tr")
        if rows and all(len(r.find_all(["td", "th"])) == 1 for r in rows):
            blockquote = soup.new_tag("blockquote")
            for idx, row in enumerate(rows):
                cell = row.find(["td", "th"])
                if isinstance(cell, Tag):
                    if idx > 0:
                        blockquote.append(soup.new_tag("br"))
                    for child in list(cell.contents):
                        blockquote.append(child.extract())
            wrapper = table.find_parent("figure")
            target = wrapper if isinstance(wrapper, Tag) else table
            target.replace_with(blockquote)

    # 8. Unwrap redundant `<strong>`/`<b>` inside headings and presentational spans/underlines outside `<pre>`
    for heading in soup.find_all(re.compile(r"^h[1-6]$")):
        for bold in list(heading.find_all(["strong", "b"])):
            bold.unwrap()

    for tag_name in ("span", "u", "font"):
        for node in list(soup.find_all(tag_name)):
            node.unwrap()


def html_to_clean_markdown(
    html_body: str,
    *,
    title: str | None = None,
    article_url: str | None = None,
    base_domain: str = "support.optisigns.com",
) -> str:
    """Convert raw article HTML into normalized, clean Markdown."""
    soup = BeautifulSoup(html_body or "", "html.parser")
    _preprocess_dom(soup, base_domain=base_domain)

    converter = _ZendeskMarkdownConverter(
        heading_style=ATX,
        bullets="-",
        escape_asterisks=False,
        escape_underscores=False,
    )
    markdown_body = converter.convert_soup(soup)

    # Normalize non-breaking spaces, trailing spaces, and excessive blank lines
    markdown_body = markdown_body.replace("\xa0", " ")
    lines = [line.rstrip() for line in markdown_body.splitlines()]
    markdown_body = "\n".join(lines)
    markdown_body = re.sub(r"\n{3,}", "\n\n", markdown_body).strip()
    markdown_body = re.sub(r"(?:\n\n---)+\s*$", "", markdown_body).strip()

    header_parts: list[str] = []
    if title:
        header_parts.append(f"# {title.strip()}")
    if article_url:
        header_parts.append(f"Article URL: {article_url.strip()}")

    if header_parts:
        header_block = "\n\n".join(header_parts)
        return f"{header_block}\n\n---\n\n{markdown_body}\n"

    return f"{markdown_body}\n"


def compute_content_hash(markdown_text: str) -> str:
    """Return deterministic SHA-256 hex digest of normalized Markdown content."""
    normalized = markdown_text.replace("\r\n", "\n").strip()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()
