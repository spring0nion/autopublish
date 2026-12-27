"""The site's HTML: post pages, index.html, rss.xml, the archive, month
pages, and the about / imprint / withdrawn pages. Plain Python, no network.

Everything site-specific (name, links, footer) comes from config.yaml's
`site:` block through the Site object. The look is assets/style.css.
"""
import html as html_lib
import re
import logging
from collections import OrderedDict
from datetime import datetime, timezone
from email.utils import format_datetime
from pathlib import Path
from urllib.parse import urlparse

from autopublish.converter import _escape, _format_date

log = logging.getLogger(__name__)


def _attr(text):
    """Escaping for inside a double-quoted attribute."""
    return _escape(text).replace('"', "&quot;")


class Site:
    """What every page needs to know about the site, from config.yaml.

    pages: which optional pages exist ({"about": bool, "imprint": bool}), so
    the masthead and footer only link to pages that are there.
    """

    def __init__(self, cfg, pages=None):
        s = cfg["site"]
        self.name = s["name"]
        self.url = cfg["site_url"]
        # "/blog" when the site isn't at the root of its domain (GitHub Pages
        # project sites, for example), else "".
        self.base = urlparse(self.url).path.rstrip("/")
        self.language = s["language"]
        self.links = s.get("links") or []
        self.footer = s.get("footer") or ""
        self.contact_email = s.get("contact_email") or ""
        self.list_count = int(s.get("list_count") or 10)
        self.pages = pages or {}

    def masthead(self):
        """The site name over the left column; About, Archive and your own
        links where the text column starts (wide screens)."""
        links = []
        if self.pages.get("about"):
            links.append(f'<a href="{self.base}/about.html">About</a>')
        links.append(f'<a href="{self.base}/archive/">Archive</a>')
        for link in self.links:
            links.append(f'<a href="{_attr(str(link["url"]))}">{_escape(str(link["label"]))}</a>')
        nav = "\n".join(links)
        return (f'<header class="masthead">\n<a href="{self.base}/" class="mast-title">{_escape(self.name)}</a>\n'
                f'<nav class="site-nav">\n{nav}\n</nav>\n</header>')

    def footer_html(self):
        """The footer after the content (not fixed), then the page scripts."""
        links = []
        if self.pages.get("imprint"):
            links.append(f'<a href="{self.base}/imprint.html">Imprint</a>')
        if self.contact_email:
            links.append(f'<a href="mailto:{_attr(self.contact_email)}">Contact</a>')
        nav = "<nav>\n" + "\n".join(links) + "\n</nav>\n" if links else ""
        left = f"<span>{_escape(self.footer)}</span>\n" if self.footer else ""
        return (f'<footer class="site-footer">\n{left}{nav}</footer>\n'
                f'{_FOOTNOTE_SCRIPT}\n{_LIST_SCRIPT}')


# The list of entries in the left column. index.html, the archive pages carry
# it in their HTML. Post pages don't (they'd all need re-uploading on every
# publish); they fetch it from index.html instead, which is rebuilt and
# uploaded on every publish and edit. The script marks the open entry.
_LIST_SCRIPT = """\
<script>
(function(){
  var list = document.getElementById('entries');
  if (!list) return;
  var settle = function(){
    var links = list.querySelectorAll('a.entry');
    for (var i = 0; i < links.length; i++) {
      if (links[i].pathname === location.pathname) links[i].classList.add('current');
    }
  };
  if (!list.hasAttribute('data-fetch')) { settle(); return; }
  fetch(list.getAttribute('data-fetch')).then(function(r){ return r.text(); }).then(function(html){
    var doc = new DOMParser().parseFromString(html, 'text/html');
    var src = doc.getElementById('entries');
    if (src) list.innerHTML = src.innerHTML;
    var marked = list.querySelectorAll('.current');
    for (var i = 0; i < marked.length; i++) marked[i].classList.remove('current');
    settle();
  }).catch(function(){});
})();
</script>"""

_FOOTNOTE_SCRIPT = """\
<script>
(function(){
  var PAD = 12;
  var place = function(ref){
    var popup = ref.querySelector('.fn-popup');
    if (!popup) return;
    var post = ref.closest('.post-body');
    if (!post) return;
    popup.style.left = '';
    popup.style.transform = '';
    var refRect = ref.getBoundingClientRect();
    var postRect = post.getBoundingClientRect();
    var w = popup.offsetWidth;
    var refCenter = refRect.left + refRect.width / 2;
    var desired = refCenter - w / 2;
    var minL = postRect.left + PAD;
    var maxL = postRect.right - PAD - w;
    if (maxL < minL) maxL = minL;
    if (desired < minL) desired = minL;
    if (desired > maxL) desired = maxL;
    popup.style.left = (desired - refRect.left) + 'px';
    popup.style.transform = 'none';
  };
  var trigger = function(e){
    var t = e.target;
    if (t && t.classList && t.classList.contains('fn-ref')) place(t);
  };
  document.addEventListener('focusin', trigger);
  document.addEventListener('mouseover', trigger);
  document.addEventListener('touchstart', trigger, {passive: true});
  var dismiss = function(){
    var a = document.activeElement;
    if (a && a.classList && a.classList.contains('fn-ref')) a.blur();
  };
  document.addEventListener('scroll', dismiss, {passive: true, capture: true});
})();
</script>"""

def _render_head(site: Site, title: str, canonical: str, og: str) -> str:
    """The shared doctype + <head> block."""
    return f"""<!doctype html>
<html lang="{_attr(site.language)}">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<link rel="canonical" href="{canonical}">
{og}
<link rel="stylesheet" href="{site.base}/style.css">
<link rel="alternate" type="application/rss+xml" title="{_attr(site.name)}" href="{site.url}/rss.xml">
</head>"""




def post_description(html_body: str) -> str:
    """The first ~200 characters of a post as plain text, for og:description."""
    text = re.sub(r'<sup class="fn-ref".*?</sup>|<div class="footnotes">.*', "", html_body, flags=re.S)
    text = re.sub(r"</?(?:p|h2|ul|li|br|blockquote)\b[^>]*>", " ", text)
    text = html_lib.unescape(re.sub(r"<[^>]+>", "", text))
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= 200:
        return text
    truncated = text[:200]
    last_space = truncated.rfind(" ")
    return truncated[:last_space] if last_space > 0 else truncated


def render_post_page(site: Site, title, slug, date, body_html, revision_dates) -> str:
    """A post's own page. The entries list isn't in its HTML (every post page
    would need re-uploading on each publish); a script fetches it from index.html."""
    esc_title = _escape(title)
    post_url = f"{site.url}/posts/{slug}.html"
    head = _render_head(
        site, f"{esc_title} — {_escape(site.name)}", post_url,
        f'<meta property="og:title" content="{_attr(title)}">\n'
        f'<meta property="og:description" content="{_attr(post_description(body_html))}">\n'
        f'<meta property="og:url" content="{post_url}">\n'
        f'<meta property="og:type" content="article">',
    )
    article = _render_article(site, title, slug, date, body_html, _history_html(revision_dates),
                              link_title=False)
    return _render_frame(site, head, "page-post", [], article, fetch_entries=True)


def _render_article(site, title, slug, date, body_html, history_html, link_title):
    """One post as <article>. The post-body div must stay the last div in the
    article: _extract_post_body() reads it back for the index and the feed."""
    esc_title = _escape(title)
    if link_title:
        esc_title = f'<a href="{site.url}/posts/{slug}.html">{esc_title}</a>'
    return f"""<article class="post">
<header class="post-head">
<h1>{esc_title}</h1>
<p class="post-meta">{_format_date(date)}</p>
</header>
<div class="post-body">
{body_html}
</div>{history_html}
</article>"""


def _history_html(revision_dates) -> str:
    if not revision_dates:
        return ""
    return f'\n<p class="post-history">Last revised {_format_date(max(revision_dates))}</p>'


def render_index(site: Site, posts: list, site_path) -> str:
    """index.html: the entries list, and the newest post to read.

    posts is newest-first. The newest post's body is read back from its
    generated page, so that page must be written first (publisher does this).
    With no posts the reading column is simply empty.
    """
    reading = ""
    if posts:
        newest = posts[0]
        post_file = Path(site_path) / "posts" / f"{newest['slug']}.html"
        body = _extract_post_body(post_file) if post_file.exists() else ""
        reading = _render_article(site, newest["title"], newest["slug"], newest["slug"][:10], body,
                                  _history_html(newest.get("edit_history", [])), link_title=True)
    name = _escape(site.name)
    head = _render_head(site, name, f"{site.url}/",
                        f'<meta property="og:title" content="{_attr(site.name)}">\n'
                        f'<meta property="og:url" content="{site.url}/">')
    return _render_frame(site, head, "page-index", posts, reading,
                         current_slug=posts[0]["slug"] if posts else None)


def render_month_archive(site: Site, year: str, month: str, all_posts: list) -> str:
    """/archive/YYYY-MM.html: that month's titles."""
    prefix = f"{year}-{month}"
    month_posts = sorted((p for p in all_posts if p["slug"].startswith(prefix)),
                         key=lambda p: p["slug"][:10], reverse=True)
    month_title = _escape(datetime.strptime(f"{prefix}-01", "%Y-%m-%d").strftime("%B %Y"))
    page_url = f"{site.url}/archive/{prefix}.html"
    head = _render_head(site, f"{month_title} — {_escape(site.name)}", page_url,
                        f'<meta property="og:title" content="{month_title} — {_attr(site.name)}">\n'
                        f'<meta property="og:url" content="{page_url}">')
    rows = "\n".join(
        f'<a class="row" href="{site.url}/posts/{p["slug"]}.html">\n'
        f'<span class="row-title">{_escape(p["title"])}</span>\n</a>'
        for p in month_posts
    ) or '<p class="loading">Nothing here.</p>'
    reading = f"""<div class="group">
<h1 class="label">{month_title}</h1>
<div class="rows">
{rows}
</div>
</div>"""
    return _render_frame(site, head, "page-month", all_posts, reading)


def render_archive_page(site: Site, all_posts: list) -> str:
    """/archive/: years, and under each its months. Each month is a <details>
    that opens to its titles; they share name="month", so opening one closes
    the others (no JavaScript)."""
    page_url = f"{site.url}/archive/"
    head = _render_head(site, f"Archive — {_escape(site.name)}", page_url,
                        f'<meta property="og:title" content="Archive — {_attr(site.name)}">\n'
                        f'<meta property="og:url" content="{page_url}">')
    by_year = OrderedDict()
    for post in sorted(all_posts, key=lambda p: p["slug"][:10], reverse=True):
        y, m = post["slug"][:4], post["slug"][5:7]
        by_year.setdefault(y, OrderedDict()).setdefault(m, []).append(post)

    blocks = []
    for y in sorted(by_year, reverse=True):
        months = []
        for m in sorted(by_year[y], reverse=True):
            name = datetime.strptime(f"{y}-{m}-01", "%Y-%m-%d").strftime("%B")
            month_posts = by_year[y][m]
            links = "\n".join(
                f'<a href="{site.url}/posts/{p["slug"]}.html">{_escape(p["title"])}</a>'
                for p in month_posts
            )
            months.append(
                f'<details class="month" name="month">\n'
                f'<summary class="row"><span class="row-title">{name}</span>'
                f'<span class="row-meta">({len(month_posts)})</span></summary>\n'
                f'<div class="month-posts">\n{links}\n</div>\n</details>'
            )
        blocks.append(f'<section class="group">\n<h2 class="label">{y}</h2>\n<div class="rows">\n'
                      + "\n".join(months) + "\n</div>\n</section>")
    reading = '<h1 class="sr-only">Archive</h1>\n' + "\n".join(blocks)
    return _render_frame(site, head, "page-archive", all_posts, reading)


def render_page(site: Site, key: str, title: str, body_html: str, all_posts: list) -> str:
    """/about.html or /imprint.html, from a .txt in your drafts folder."""
    page_url = f"{site.url}/{key}.html"
    esc_title = _escape(title)
    head = _render_head(site, f"{esc_title} — {_escape(site.name)}", page_url,
                        f'<meta property="og:title" content="{_attr(title)} — {_attr(site.name)}">\n'
                        f'<meta property="og:url" content="{page_url}">')
    reading = f"""<div class="group {key}">
<h1 class="label">{esc_title}</h1>
<div class="post-body">
{body_html}
</div>
</div>"""
    return _render_frame(site, head, f"page-{key}", all_posts, reading)


def render_withdrawn(site: Site, title: str, slug: str, date: str, body_html: str) -> str:
    """The page left at a withdrawn post's URL: its title and date, then the
    withdrawn text.

    noindex, so search engines drop the old URL. The text div is "post-body
    withdrawn-note": it looks like a post body, but _extract_post_body()
    looks for the exact class "post-body" and never reads it back as a post.
    """
    esc_title = _escape(title)
    page_url = f"{site.url}/posts/{slug}.html"
    head = _render_head(site, f"{esc_title} — {_escape(site.name)}", page_url,
                        f'<meta name="robots" content="noindex">\n'
                        f'<meta property="og:title" content="{_attr(title)}">\n'
                        f'<meta property="og:url" content="{page_url}">')
    reading = f"""<article class="post withdrawn">
<header class="post-head">
<h1>{esc_title}</h1>
<p class="post-meta">{_format_date(date)}</p>
</header>
<div class="post-body withdrawn-note">
{body_html}
</div>
</article>"""
    return _render_frame(site, head, "page-withdrawn", [], reading, fetch_entries=True)


def _render_frame(site, head, body_class, all_posts, reading, current_slug=None, fetch_entries=False):
    """Every page: masthead, the entries list, the reading column, footer.
    fetch_entries: the list is filled in from index.html by _LIST_SCRIPT."""
    if fetch_entries:
        entries = f'<a class="all-entries" href="{site.url}/archive/">All entries</a>'
    else:
        entries = _render_index_entries(site, all_posts, current_slug)
    fetch_attr = f' data-fetch="{site.base}/"' if fetch_entries else ""
    return f"""{head}
<body class="{body_class}">
{site.masthead()}
<div class="frame">
<nav class="entries" id="entries" aria-label="entries"{fetch_attr}>
{entries}
</nav>
<main class="reading" tabindex="-1">
{reading}
</main>
</div>
{site.footer_html()}
</body>
</html>
"""


def render_rss(site: Site, posts: list, site_path) -> str:
    """RSS 2.0 with the 20 newest posts, full text."""
    posts_dir = Path(site_path) / "posts"
    items = []
    for post in posts[:20]:
        slug = post["slug"]
        post_url = _xml_escape(f"{site.url}/posts/{slug}.html")
        post_file = posts_dir / f"{slug}.html"
        body = _extract_post_body(post_file) if post_file.exists() else ""
        items.append(f"""<item>
<title>{_xml_escape(post["title"])}</title>
<link>{post_url}</link>
<guid isPermaLink="true">{post_url}</guid>
<pubDate>{_date_to_rfc2822(slug[:10])}</pubDate>
<description><![CDATA[{body}]]></description>
</item>""")
    url = _xml_escape(site.url)
    name = _xml_escape(site.name)
    items_str = "\n".join(items)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">
<channel>
<title>{name}</title>
<link>{url}</link>
<description>{name}</description>
<lastBuildDate>{format_datetime(datetime.now(timezone.utc))}</lastBuildDate>
<atom:link href="{url}/rss.xml" rel="self" type="application/rss+xml"/>
{items_str}
</channel>
</rss>
"""


def month_pages(posts: list) -> list:
    """(year, month) pairs that have posts, in the order of posts (newest-first)."""
    pairs = OrderedDict()
    for post in posts:
        pairs[(post["slug"][:4], post["slug"][5:7])] = None
    return list(pairs.keys())


def _render_index_entries(site: Site, posts: list, current_slug=None) -> str:
    """The entries list: the newest site.list_count posts (title, then date),
    then "All entries" (the archive)."""
    entries = []
    listed = sorted(posts, key=lambda p: p["slug"][:10], reverse=True)[:site.list_count]
    for post in listed:
        slug = post["slug"]
        cls = "entry current" if slug == current_slug else "entry"
        entries.append(f"""<a class="{cls}" href="{site.url}/posts/{slug}.html">
<span class="entry-title">{_escape(post["title"])}</span>
<span class="entry-date">{_format_date(slug[:10])}</span>
</a>""")
    entries.append(f'<a class="all-entries" href="{site.url}/archive/">All entries</a>')
    return "\n".join(entries)


def _extract_post_body(post_file: Path) -> str:
    """The inside of <div class="post-body"> in a generated post page."""
    html = post_file.read_text(encoding="utf-8")
    start_tag = '<div class="post-body">'
    start = html.find(start_tag)
    end = html.find("</article>")
    if start != -1 and end != -1:
        inner_start = start + len(start_tag)
        closing = html.rfind("</div>", inner_start, end)
        if closing != -1:
            return html[inner_start:closing].strip()
    return ""


def _date_to_rfc2822(date_str: str) -> str:
    try:
        return format_datetime(datetime.strptime(date_str, "%Y-%m-%d"))
    except ValueError:
        return date_str


def _xml_escape(text: str) -> str:
    return (text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;").replace("'", "&apos;"))
