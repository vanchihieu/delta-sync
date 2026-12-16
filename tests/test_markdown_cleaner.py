"""Unit tests for HTML-to-Markdown normalization and slug extraction."""

from __future__ import annotations

from src.markdown_cleaner import (
    compute_content_hash,
    extract_slug_from_url,
    html_to_clean_markdown,
)


def test_preserves_relative_links_headings_and_fenced_code_blocks() -> None:
    raw_html = """
    <nav class="breadcrumbs"><a href="/hc/en-us">Home</a></nav>
    <div class="ads">Sponsored Banner</div>
    <h2 id="intro"><span style="color:#333"><strong>Setup Guide</strong></span></h2>
    <p><a name="JumpTarget"></a></p>
    <p>Jump to <a href="#api-sample">API Sample</a> or read <a href="/hc/en-us/articles/360016374813">Screen Setup</a>.</p>
    <h3 id="api-sample"><strong>API Sample</strong></h3>
    <pre><code class="language-json" data-language="json">query<span class="token punctuation">{</span><br>  devices <span class="token punctuation">{</span><br>    _id<br>  <span class="token punctuation">}</span><br><span class="token punctuation">}</span></code></pre>
    <p><strong>Previous Article - <a href="/hc/en-us/articles/111">Old Doc</a></strong></p>
    <hr><h2>Related Articles</h2><ul><li><a href="/hc/en-us/articles/222?ref=related">Other</a></li></ul>
    <footer>Copyright Footer</footer>
    """

    md = html_to_clean_markdown(
        raw_html,
        title="How to Configure Devices",
        article_url="https://support.optisigns.com/hc/en-us/articles/999-How-to-Configure-Devices",
    )

    # Header & citation URL present
    assert "# How to Configure Devices" in md
    assert "Article URL: https://support.optisigns.com/hc/en-us/articles/999-How-to-Configure-Devices" in md

    # Headings preserved without noisy inline bold/span markup
    assert "## Setup Guide" in md
    assert "### API Sample" in md

    # Relative and fragment links preserved intact
    assert "[API Sample](#api-sample)" in md
    assert "[Screen Setup](/hc/en-us/articles/360016374813)" in md

    # Fenced code block preserved with language tag and newlines
    assert "```json\nquery{\n  devices {\n    _id\n  }\n}\n```" in md

    # Nav, ads, footer, and related-articles boilerplate stripped
    assert "Sponsored Banner" not in md
    assert "Copyright Footer" not in md
    assert "Previous Article" not in md
    assert "Related Articles" not in md


def test_converts_single_column_callout_tables_to_blockquotes_and_keeps_data_tables() -> None:
    raw_html = """
    <figure class="wysiwyg-table">
      <table><tbody>
        <tr><td><strong>TIP</strong></td></tr>
        <tr><td>Paste a YouTube Shorts link directly into the URL field.</td></tr>
      </tbody></table>
    </figure>
    <table>
      <thead><tr><th>Plan</th><th>Screens</th></tr></thead>
      <tbody><tr><td>Standard</td><td>Unlimited</td></tr></tbody>
    </table>
    """

    md = html_to_clean_markdown(raw_html)
    assert "> **TIP**" in md
    assert "Paste a YouTube Shorts link directly into the URL field." in md
    assert "| Plan | Screens |" in md
    assert "| Standard | Unlimited |" in md


def test_extract_slug_and_content_hash_determinism() -> None:
    slug = extract_slug_from_url(
        "https://support.optisigns.com/hc/en-us/articles/360051014713-How-to-Use-YouTube-with-OptiSigns",
        "How to Use YouTube with OptiSigns",
        360051014713,
    )
    assert slug == "how-to-use-youtube-with-optisigns"

    h1 = compute_content_hash("# Title\n\nBody line\n")
    h2 = compute_content_hash("# Title\r\n\r\nBody line\r\n  ")
    assert h1 == h2
