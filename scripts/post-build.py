import glob
import html
import json
import os
import re
import shutil

# Utility pages: reachable, but not search results.
SITEMAP_SKIP = {"/404/", "/offline/"}

CANONICAL_RE = re.compile(r'<link rel="canonical" href="([^"]+)"')


def canonical_urls(output_dir, base_url):
    """Return the canonical URL of every indexable page, sorted.

    The URL is the page's own <link rel="canonical">, so the sitemap lists
    exactly what each page declares (https://dttlib.com/about/, never
    /about/index.html). Pages with no canonical, on another host, marked
    noindex, or in SITEMAP_SKIP are left out.
    """
    urls = set()
    for html_file in glob.glob(f"{output_dir}/**/*.html", recursive=True):
        with open(html_file, "r", encoding="utf-8") as f:
            content = f.read()
        match = CANONICAL_RE.search(content)
        if not match or 'content="noindex' in content:
            continue
        url = match.group(1)
        path = url[len(base_url):] if url.startswith(base_url + "/") else None
        if path is not None and path not in SITEMAP_SKIP:
            urls.add(url)
    return sorted(urls)


def write_sitemap(output_dir, targets, base_url):
    """Write sitemap.xml to each target directory; return its URLs."""
    urls = canonical_urls(output_dir, base_url)
    body = "".join(f"  <url>\n    <loc>{html.escape(u)}</loc>\n  </url>\n" for u in urls)
    sitemap_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{body}</urlset>\n"
    )
    for d in targets:
        with open(os.path.join(d, "sitemap.xml"), "w", encoding="utf-8") as f:
            f.write(sitemap_xml)
    return urls


def mirror_output(output_dir, docs_dir):
    """Copy the ssg output into docs/, replacing what was there."""
    os.makedirs(docs_dir, exist_ok=True)
    for item in os.listdir(output_dir):
        s = os.path.join(output_dir, item)
        d = os.path.join(docs_dir, item)
        if os.path.isdir(s):
            if os.path.exists(d):
                shutil.rmtree(d)
            shutil.copytree(s, d)
        else:
            shutil.copy2(s, d)


def write_text(targets, name, text):
    for d in targets:
        with open(os.path.join(d, name), "w", encoding="utf-8") as f:
            f.write(text)


def llms_txt(base_url):
    return f"""# DTT Lib
> Deterministic date, time, and timezone manipulation library for Rust with zero heap allocations, sub-nanosecond precision, and full ISO 8601/RFC 3339 compliance.

## Core Documentation & Resources
- Homepage: {base_url}/
- Getting Started: {base_url}/getting-started/
- Formats & ISO: {base_url}/formats/
- Features: {base_url}/features/
- API Reference: {base_url}/documentation/
- Examples: {base_url}/examples/
- Benchmarks: {base_url}/benchmarks/
- Architecture: {base_url}/architecture/
- Security: {base_url}/security/
- About Sebastien Rousseau: {base_url}/about/
"""


RAW_HTML_MARKERS = ('<div', '<section', '<details', '<table')
CODE_BLOCK_RES = (
    r'<pre><code><span class="text plain">(.*?)</span></code></pre>',
    r'<pre><code class="language-html">(.*?)</code></pre>',
    r'<pre><code>(.*?)</code></pre>',
)
ESCAPED_TAG_RE = r'&lt;/?(section|div|details|summary|table|thead|tbody|tr|th|td|form|label|input|textarea|button|svg|circle|line|path|polyline|kbd|span class|h2|h3|h4|p class|a class|img class).*?&gt;'


def unwrap_raw_html(match):
    """Unwrap a code block that holds layout HTML rather than code."""
    inner = match.group(1)
    return inner if any(m in inner for m in RAW_HTML_MARKERS) else match.group(0)


def fix_html_tags(match):
    tag = match.group(0)
    for ent, val in [("&lt;", "<"), ("&gt;", ">"), ("&quot;", '"'), ("&#39;", "'"), ("&#x27;", "'")]:
        tag = tag.replace(ent, val)
    return tag


def clean_html(content, base_url):
    content = content.replace("http://127.0.0.1:8000", base_url)
    content = content.replace("http://localhost:8000", base_url)
    for pattern in CODE_BLOCK_RES:
        content = re.sub(pattern, unwrap_raw_html, content, flags=re.DOTALL)
    return re.sub(ESCAPED_TAG_RE, fix_html_tags, content, flags=re.DOTALL)


def clean_html_files(targets, base_url):
    for base_path in targets:
        for html_file in glob.glob(f"{base_path}/**/*.html", recursive=True):
            with open(html_file, "r", encoding="utf-8") as f:
                content = f.read()
            with open(html_file, "w", encoding="utf-8") as f:
                f.write(clean_html(content, base_url))


ROBOTS_META_RE = re.compile(r'<meta name="robots" content="[^"]*"\s*/?>')
NOT_FOUND = "/404/"
# Build-only files ssg leaves in its output: wrangler does not upload them.
ASSETSIGNORE = (".assetsignore", ".meta", ".ssg", ".ssg-cache", ".ssg-plugin-cache.json")
FEED_BLOCKS = {
    "rss.xml": r"\s*<item>.*?</item>",
    "atom.xml": r"\s*<entry>.*?</entry>",
    "news-sitemap.xml": r"\s*<url>.*?</url>",
}


def publish_not_found(d, base_url):
    """Publish the not-found page as a noindex /404.html.

    ssg writes it to /404/index.html, a URL that answers 200 (a soft 404 to
    a crawler). Workers static assets serve /404.html for every missing path
    (not_found_handling: 404-page in worker/wrangler.jsonc), and
    worker/not-found.js gives /404 itself a 404 status.
    """
    page = os.path.join(d, "404", "index.html")
    with open(page, "r", encoding="utf-8") as f:
        text = f.read().replace(base_url + NOT_FOUND, base_url + "/404.html")
    text, count = ROBOTS_META_RE.subn('<meta name="robots" content="noindex, follow">', text, count=1)
    if count != 1:
        raise SystemExit(f"post-build: no robots meta in {page}")
    with open(os.path.join(d, "404.html"), "w", encoding="utf-8") as f:
        f.write(text)
    shutil.rmtree(os.path.dirname(page))


def prune_feeds(d, url):
    """Drop the not-found page from the RSS, Atom and JSON feeds and the news sitemap."""
    for name, block in FEED_BLOCKS.items():
        path = os.path.join(d, name)
        if not os.path.isfile(path):
            continue
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
        text = re.sub(block, lambda m: "" if url in m.group(0) else m.group(0), text, flags=re.DOTALL)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
    path = os.path.join(d, "feed.json")
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as f:
            feed = json.load(f)
        feed["items"] = [i for i in feed.get("items", []) if url not in (i.get("url"), i.get("id"))]
        with open(path, "w", encoding="utf-8") as f:
            f.write(json.dumps(feed, indent=2, ensure_ascii=False) + "\n")


def publish_security_txt(targets):
    """Publish the RFC 9116 security.txt at /.well-known/ and the root.

    ssg writes an empty /security.txt; the source is .well-known/security.txt.
    """
    with open(os.path.join(".well-known", "security.txt"), "r", encoding="utf-8") as f:
        text = f.read()
    if "Contact:" not in text or "Expires:" not in text:
        raise SystemExit("post-build: .well-known/security.txt lacks Contact or Expires")
    for d in targets:
        os.makedirs(os.path.join(d, ".well-known"), exist_ok=True)
        write_text([d, os.path.join(d, ".well-known")], "security.txt", text)


# ssg writes these beside every page too; pages link only the root copies,
# and crawlers read only the root robots.txt, which names /sitemap.xml.
PER_DIRECTORY = ("manifest.json", "news-sitemap.xml", "robots.txt", "rss.xml", "sitemap.xml")


def remove_per_directory_copies(d):
    """Delete the copies ssg writes below the root (with malformed URLs)."""
    for name in PER_DIRECTORY:
        for path in glob.glob(os.path.join(d, "*", "**", name), recursive=True):
            if not os.path.relpath(path, d).startswith(".well-known"):
                os.remove(path)


def prepare_for_workers(targets, base_url):
    """Publish the 404 page, write .assetsignore and drop the Pages CNAME."""
    publish_security_txt(targets)
    for d in targets:
        remove_per_directory_copies(d)
        # The layouts link /favicon.ico; the file is the dtt favicon from
        # cloudcdn.pro (clients/dtt/v1/favicon.ico).
        shutil.copy2(os.path.join("static", "favicon.ico"), os.path.join(d, "favicon.ico"))
        publish_not_found(d, base_url)
        prune_feeds(d, base_url + NOT_FOUND)
        write_text([d], ".assetsignore", "\n".join(ASSETSIGNORE) + "\n")
        cname = os.path.join(d, "CNAME")
        if os.path.exists(cname):
            os.remove(cname)


def post_build():
    output_dir = "public"
    docs_dir = "docs"
    base_url = "https://dttlib.com"
    targets = [output_dir, docs_dir]

    mirror_output(output_dir, docs_dir)
    write_text(targets, "llms.txt", llms_txt(base_url))
    clean_html_files(targets, base_url)
    prepare_for_workers(targets, base_url)
    # After cleaning, so each URL is the canonical the page finally carries.
    all_pages = write_sitemap(output_dir, targets, base_url)

    print(f"Post-build optimization complete ({len(all_pages)} URLs).")


if __name__ == "__main__":
    post_build()
