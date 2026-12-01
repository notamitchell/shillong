#!/usr/bin/env python3
"""Turn the scraped Omeka content (_omeka/, files/) into site entries.

Reads the API JSON that tools/scrape_omeka.py saved and writes:

  civic/<slug>.xml          one TEI entry per Omeka item (schema/shillong.odd)
  civic/Collection-*.xml    one entry per Omeka collection, listing its items
  civic/<Page>.xml          site pages from Omeka simple pages (Home, About, ...)
  civic/Featured-pages.xml  the A-Z list of every entry
  civic/Entry-types.xml     entries grouped by Omeka item type
  civic/Collections.xml     list of collections
  data/entries.json         one line per entry, for search and the A-Z
  data/places.json          entries with coordinates, for the map
  _data/omeka_ids.json      Omeka item id -> entry slug (old-link redirects)

Run again after a new scrape: everything it writes is regenerated.
Usage: python3 tools/omeka_to_tei.py [--root .]
"""
import argparse, html, json, os, re, sys, unicodedata
from datetime import date
from html.parser import HTMLParser
from xml.sax.saxutils import escape as xesc

OMEKA = "https://sdad.omeka.net"
# Images and files stay on Omeka for now (metadata-only migration). Set to
# True once tools/scrape_omeka.py --with-files has downloaded them.
MIGRATE_IMAGES = False
SITE_NAME = "Digital Shillong"
TODAY = date.today().isoformat()

# Omeka item types -> entry kinds (person | org | family | place | topic),
# matched as lower-case words in the item type's name. First match wins;
# anything else (letters, photographs, books, articles...) is a topic.
KIND_BY_TYPE = [
    ("biographical", "person"), ("person", "person"),
    ("business", "org"), ("bank", "org"), ("club", "org"), ("school", "org"), ("hotel", "org"), ("shop", "org"),
    ("cinema", "org"), ("factory", "org"), ("government", "org"), ("motor garage", "org"), ("hospital", "org"),
    ("convent", "org"), ("dispensary", "org"), ("post office", "org"), ("telegraph", "org"), ("police station", "org"),
    ("house", "place"), ("mawbynna", "place"), ("gravestone", "place"), ("road", "place"), ("place", "place"),
    ("building", "place"), ("cemetery", "place"), ("waterfall", "place"), ("bridle", "place"), ("church", "place"),
    ("barracks", "place"), ("hall", "place"), ("ground", "place"), ("bridge", "place"), ("garden", "place"),
    ("lines", "place"), ("presbytery", "place"), ("rifle range", "place"), ("lake", "place"), ("river", "place"),
    ("farm", "place"), ("bazaar", "place"), ("orderly room", "place"), ("bungalow", "place"), ("golf", "place"),
    ("sanitarium", "place"), ("band stand", "place"), ("mountain", "place"), ("office", "place"),
]


def attr(s):
    return xesc(str(s), {'"': "&quot;"})


def slugify(text):
    """Exactly slugifyId() in _layouts/entry.html, so civic?id=<title> finds the file."""
    t = re.sub(r"\s+", "-", str(text))
    t = re.sub(r"[^A-Za-z0-9_\-]", "", t)
    return re.sub(r"-{2,}", "-", t)


# ---------------------------------------------------------------- HTML -> TEI
INLINE = {"em": "italic", "i": "italic", "cite": "italic", "strong": "bold", "b": "bold", "u": "underline"}
BLOCK = {"p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "blockquote", "table", "tr",
         "td", "th", "figure", "section", "article", "header", "footer", "center", "pre", "dl", "dt", "dd",
         "tbody", "thead", "figcaption", "hr", "iframe", "address"}
VOID = {"br", "img", "hr", "input", "meta", "link", "source", "wbr", "col", "area", "embed", "param"}


class Node:
    def __init__(self, tag, attrs=None, parent=None):
        self.tag, self.attrs, self.parent, self.children = tag, dict(attrs or []), parent, []


class TreeBuilder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("root")
        self.cur = self.root

    def handle_starttag(self, tag, attrs):
        n = Node(tag, attrs, self.cur)
        self.cur.children.append(n)
        if tag not in VOID:
            self.cur = n

    def handle_startendtag(self, tag, attrs):
        self.cur.children.append(Node(tag, attrs, self.cur))

    def handle_endtag(self, tag):
        n = self.cur
        while n is not None and n.tag != tag:
            n = n.parent
        if n is not None and n.parent is not None:
            self.cur = n.parent

    def handle_data(self, data):
        self.cur.children.append(data)


def parse_html(s):
    b = TreeBuilder()
    b.feed(s or "")
    b.close()
    return b.root


class Converter:
    """HTML fragment -> list of TEI block strings."""

    def __init__(self, resolve_link=None, image_url=None):
        self.resolve_link = resolve_link or (lambda h: h)
        self.image_url = image_url or (lambda s: s)
        self.blocks = []
        self.para = []  # inline TEI pieces of the paragraph being built

    def flush(self):
        text = "".join(self.para)
        if re.sub(r"<[^>]+>", "", text).strip():
            self.blocks.append(f"<p>{text.strip()}</p>")
        self.para = []

    def inline(self, node):
        out = []
        for c in node.children:
            if isinstance(c, str):
                out.append(xesc(re.sub(r"\s+", " ", c)))
                continue
            if c.tag == "br":
                out.append(" ")
                continue
            if c.tag in ("script", "style"):
                continue
            inner = self.inline(c)
            if c.tag in INLINE and inner.strip():
                out.append(f'<hi rend="{INLINE[c.tag]}">{inner}</hi>')
            elif c.tag == "a" and c.attrs.get("href") and inner.strip():
                out.append(f'<ref target="{attr(self.resolve_link(c.attrs["href"]))}">{inner}</ref>')
            else:
                out.append(inner)
        return "".join(out)

    def walk(self, node):
        for c in node.children:
            if isinstance(c, str):
                self.para.append(xesc(re.sub(r"\s+", " ", c)))
                continue
            t = c.tag
            if t in ("script", "style"):
                continue
            if t == "br":
                # a line break starts a new paragraph (the renderer has no <lb/>)
                self.flush()
                continue
            if t in INLINE or t == "a" or t not in BLOCK and t != "img":
                if t == "a" or t in INLINE:
                    # inline containing images? pull images out as figures
                    imgs = [x for x in self.find(c, "img")]
                    if imgs and t == "a":
                        for im in imgs:
                            self.figure(im, c.attrs.get("href"))
                        continue
                    wrapper = Node("span")
                    wrapper.children = [c]
                    self.para.append(self.inline(wrapper))
                else:
                    self.walk(c)
                continue
            if t == "img":
                self.flush()
                self.figure(c)
                continue
            self.flush()
            if re.match(r"h[1-6]$", t):
                txt = self.inline(c).strip()
                if txt:
                    self.blocks.append(f"<head>{txt}</head>")
            elif t in ("ul", "ol"):
                xml = self.list_xml(c)
                if xml:
                    self.blocks.append(xml)
            elif t == "blockquote":
                sub = Converter(self.resolve_link, self.image_url)
                sub.walk(c)
                sub.flush()
                paras = [b for b in sub.blocks if b.startswith("<p>")]
                if paras:
                    self.blocks.append("<quote>" + "".join(paras) + "</quote>")
                self.blocks.extend(b for b in sub.blocks if not b.startswith("<p>"))
            elif t == "table":
                rows = []
                for tr in self.find(c, "tr"):
                    cells = [self.inline(td).strip() for td in tr.children if not isinstance(td, str) and td.tag in ("td", "th")]
                    if any(cells):
                        rows.append("<row>" + "".join(f"<cell>{x}</cell>" for x in cells) + "</row>")
                if rows:
                    self.blocks.append("<table>" + "".join(rows) + "</table>")
            elif t == "iframe":
                src = c.attrs.get("src", "")
                if src:
                    self.blocks.append(f'<p><ref target="{attr(src)}">Embedded media: {xesc(src)}</ref></p>')
            elif t == "hr":
                pass
            else:
                self.walk(c)
                self.flush()
        return self

    def list_xml(self, node):
        """<ul>/<ol> -> <list>, keeping nested lists inside their <item>."""
        items = []
        for li in node.children:
            if isinstance(li, str) or li.tag != "li":
                continue
            own = Node("li")
            own.children = [x for x in li.children if isinstance(x, str) or x.tag not in ("ul", "ol")]
            sub = "".join(self.list_xml(x) for x in li.children if not isinstance(x, str) and x.tag in ("ul", "ol"))
            text = self.inline(own).strip()
            if text or sub:
                items.append(f"<item>{text}{sub}</item>")
        if not items:
            return ""
        rend = ' rend="numbered"' if node.tag == "ol" else ""
        return f"<list{rend}>" + "".join(items) + "</list>"

    def find(self, node, tag):
        for c in node.children:
            if isinstance(c, str):
                continue
            if c.tag == tag:
                yield c
            yield from self.find(c, tag)

    def figure(self, img, href=None):
        src = img.attrs.get("src")
        if not src:
            return
        if not MIGRATE_IMAGES:
            # Images aren't migrated yet: link to the image where it is now
            alt = img.attrs.get("alt") or img.attrs.get("title") or "Image"
            self.flush()
            self.blocks.append(f'<p><ref target="{attr(self.resolve_link(href or src))}">{xesc(alt)}</ref> (image, not yet migrated)</p>')
            return
        url = self.image_url(src)
        alt = img.attrs.get("alt") or img.attrs.get("title") or ""
        head = f'<head><ref target="{attr(href)}">{xesc(alt or href)}</ref></head>' if href else (f"<head>{xesc(alt)}</head>" if alt else "")
        self.blocks.append(f'<figure><graphic url="{attr(url)}"/>{head}<figDesc>{xesc(alt)}</figDesc></figure>')

    def convert(self, fragment):
        self.walk(parse_html(fragment))
        self.flush()
        return self.blocks


URL_RE = re.compile(r"(https?://[^\s<>\"')\]]+[^\s<>\"')\].,;:!?])")


def plain_to_tei(text):
    out = []
    for para in re.split(r"\n\s*\n", text.strip()):
        para = para.strip()
        if not para:
            continue
        parts, last = [], 0
        for m in URL_RE.finditer(para):
            parts.append(xesc(para[last:m.start()]))
            parts.append(f'<ref target="{attr(m.group(1))}">{xesc(m.group(1))}</ref>')
            last = m.end()
        parts.append(xesc(para[last:]))
        out.append("<p>" + re.sub(r"\s*\n\s*", " ", "".join(parts)) + "</p>")
    return out


def inline_text(et):
    """One element text as inline TEI (for table cells)."""
    if et.get("html"):
        c = Converter()
        blocks = c.convert(et["text"])
        return " ".join(re.sub(r"^<p>|</p>$", "", b) for b in blocks if b.startswith("<p>")) or xesc(strip_tags(et["text"]))
    txt = et["text"].strip()
    m = URL_RE.fullmatch(txt)
    if m:
        return f'<ref target="{attr(txt)}">{xesc(txt)}</ref>'
    return xesc(re.sub(r"\s+", " ", txt))


def strip_tags(s):
    s = re.sub(r"</?(em|i|strong|b|u|span|a|cite|sup|sub)\b[^>]*>", "", s or "", flags=re.I)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


# ---------------------------------------------------------------- load
def load(root, name, default=None):
    p = os.path.join(root, "_omeka", name)
    if not os.path.exists(p):
        return default
    with open(p) as f:
        return json.load(f)


def texts(rec):
    """{element name: [element_text, ...]} keeping set order."""
    out = {}
    for et in rec.get("element_texts") or []:
        name = et["element"]["name"]
        out.setdefault(name, []).append(et)
    return out


def first(t, name):
    v = t.get(name)
    return v[0]["text"].strip() if v else ""


INVERSE = {
    "References": "Is Referenced By", "Is Referenced By": "References", "Is Part Of": "Has Part", "Has Part": "Is Part Of",
    "Requires": "Is Required By", "Is Required By": "Requires", "Replaces": "Is Replaced By", "Is Replaced By": "Replaces",
    "Has Version": "Is Version Of", "Is Version Of": "Has Version", "Has Format": "Is Format Of", "Is Format Of": "Has Format",
    "Related": "Related", "Relation": "Relation", "Conforms To": "Related", "Source": "Is Source Of",
}


def parse_geo_text(s):
    """The free-text "Geo Location" field: "25.577,91.888" or "25.284°N 91.721°E"."""
    if not s:
        return None
    nums = re.findall(r"-?\d+(?:\.\d+)?", s)
    if len(nums) < 2:
        return None
    lat, lng = float(nums[0]), float(nums[1])
    if re.search(r"°?\s*S\b", s):
        lat = -lat
    if not (-90 <= lat <= 90 and -180 <= lng <= 180) or (lat == 0 and lng == 0):
        return None
    return {"latitude": lat, "longitude": lng, "address": ""}


def year_of(s):
    m = re.search(r"\b(1[5-9]\d\d|20\d\d)\b", s or "")
    return m.group(1) if m else None


# ---------------------------------------------------------------- write TEI
def tei(kind, title, slug, authors=(), body=(), back=(), subject="", relations=(), created=None, omeka_url=None, community=False):
    a = "".join(f"\n        <author>{xesc(x)}</author>" for x in authors)
    comm = ('\n        <respStmt key="community">\n          <resp>Credited as</resp>\n'
            '          <name>Community Contribution</name>\n        </respStmt>') if community else ""
    bibl = "".join(f"\n          {b}" for b in back)
    rels = ""
    if relations:
        rels = "\n    <listRelation>" + "".join(
            f'\n      <relation name="{attr(n)}" active="#subject" passive="{attr(h)}"><desc>{xesc(d)}</desc></relation>'
            for n, h, d in relations) + "\n    </listRelation>"
    standoff = ""
    if subject or rels:
        standoff = f"\n  <standOff>{subject}{rels}\n  </standOff>"
    body_xml = "\n      ".join(body) if body else ""
    omeka = f'\n        <idno type="omeka">{xesc(omeka_url)}</idno>' if omeka_url else ""
    created_line = f'\n      <change when="{created}" type="created">First published on the Omeka site (sdad.omeka.net).</change>' if created else ""
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<TEI xmlns="http://www.tei-c.org/ns/1.0" type="{kind}" xml:lang="en">
  <teiHeader>
    <fileDesc>
      <titleStmt>
        <title>{xesc(title)}</title>{a}{comm}
      </titleStmt>
      <publicationStmt>
        <publisher>{SITE_NAME}</publisher>
        <idno type="entry">{slug}</idno>{omeka}
      </publicationStmt>
      <sourceDesc>
        <p>Migrated from the Omeka site sdad.omeka.net.</p>
      </sourceDesc>
    </fileDesc>
    <revisionDesc status="published">{created_line}
      <change when="{TODAY}" type="edited">Migrated from Omeka to the static site (tools/omeka_to_tei.py).</change>
    </revisionDesc>
  </teiHeader>{standoff}
  <text>
    <body>
      <div>
      {body_xml}
      </div>
    </body>{f"""
    <back>
      <div type="references">
        <listBibl>{bibl}
        </listBibl>
      </div>
    </back>""" if back else ""}
  </text>
</TEI>
'''


def subject_xml(kind, title, geo):
    el, name = {"person": ("person", "persName"), "family": ("person", "persName"), "org": ("org", "orgName"),
                "place": ("place", "placeName")}.get(kind, ("place", "placeName"))
    lst = {"person": "listPerson", "org": "listOrg", "place": "listPlace"}[el]
    place = ""
    if geo:
        label = geo.get("address") or "Location"
        place = (f'\n        <place type="location">\n          <placeName>{xesc(label)}</placeName>\n'
                 f'          <location>\n            <geo>{geo["latitude"]:.6f} {geo["longitude"]:.6f}</geo>\n'
                 f'          </location>\n        </place>')
        if el == "place":
            place = (f'\n        <location>\n          <geo>{geo["latitude"]:.6f} {geo["longitude"]:.6f}</geo>\n        </location>')
    return (f'\n    <{lst}>\n      <{el} xml:id="subject">\n        <{name} type="main">{xesc(title)}</{name}>{place}'
            f'\n      </{el}>\n    </{lst}>')


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=".")
    a = ap.parse_args()
    root = a.root

    items = load(root, "items.json", [])
    files = load(root, "files.json", [])
    collections = load(root, "collections.json", [])
    geos = load(root, "geolocations.json", []) or []
    pages = load(root, "simple_pages.json", []) or []
    downloaded = {d["id"]: d for d in (load(root, "downloaded-files.json", []) or [])}
    if not items:
        sys.exit("No _omeka/items.json: run tools/scrape_omeka.py first.")

    civic = os.path.join(root, "civic")
    os.makedirs(civic, exist_ok=True)
    for f in os.listdir(civic):
        if f.endswith(".xml"):
            os.remove(os.path.join(civic, f))

    def entry_href(slug):
        return f"civic?id={slug}"

    geo_by_item = {}
    for g in geos:
        it = (g.get("item") or {}).get("id")
        if it and g.get("latitude") is not None:
            geo_by_item[it] = {"latitude": float(g["latitude"]), "longitude": float(g["longitude"]), "address": g.get("address") or ""}

    files_by_item = {}
    for f in files:
        it = (f.get("item") or {}).get("id")
        files_by_item.setdefault(it, []).append(f)
    for v in files_by_item.values():
        v.sort(key=lambda f: (f.get("order") or 0, f["id"]))

    community_colls = {c["id"] for c in collections
                       if "community" in strip_tags(first(texts(c), "Title")).lower()}

    # Unique slugs: title, then title + Omeka id if it's taken
    reserved = {"Home", "About", "Featured-pages", "Resources", "Collections", "Entry-types"}
    slug_of, used = {}, set(reserved)
    for it in sorted(items, key=lambda i: i["id"]):
        t = texts(it)
        title = strip_tags(first(t, "Title")) or f"Untitled item {it['id']}"
        s = slugify(title) or f"item-{it['id']}"
        if s in used:
            s = f"{s}-{it['id']}"
        used.add(s)
        slug_of[it["id"]] = (s, title)

    coll_slug = {}
    for c in collections:
        t = texts(c)
        title = strip_tags(first(t, "Title")) or f"Collection {c['id']}"
        s = "Collection-" + (slugify(title) or str(c["id"]))
        if s in used:
            s = f"{s}-{c['id']}"
        used.add(s)
        coll_slug[c["id"]] = (s, title, c)

    # Item Relations plugin: subject -> object, with a Dublin Core term.
    # Shown on both entries, the object side with the inverse label.
    rels_by_item = {}
    for r in load(root, "item_relations.json", []) or []:
        sid, oid = (r.get("subject") or {}).get("id"), (r.get("object") or {}).get("id")
        label = (r.get("relation") or {}).get("label") or "Related"
        if sid in slug_of and oid in slug_of:
            rels_by_item.setdefault(sid, []).append((slugify(label).lower(), entry_href(slug_of[oid][0]), slug_of[oid][1]))
            rels_by_item.setdefault(oid, []).append((slugify(INVERSE.get(label, "Related")).lower(), entry_href(slug_of[sid][0]), slug_of[sid][1]))

    page_slug = {}
    for p in pages:
        s = p.get("slug") or ""
        if p.get("is_published", True) and (p.get("text") or "").strip():
            page_slug[s] = p

    type_slug = {t["id"]: slugify(t["name"]) for t in (load(root, "item_types.json", []) or [])}
    exhibit_slug = {e["slug"]: "Exhibit-" + slugify(e["slug"]) for e in (load(root, "exhibits.json", []) or [])}

    def resolve_link(h):
        """Point links to the old Omeka site at their new entry where we can."""
        h = html.unescape(h.strip())
        if h == "items" or re.match(r"(?:https?://sdad\.omeka\.net)?/items/?(browse/?)?$", h):
            return "aToZ"
        m = re.match(r"(?:https?://sdad\.omeka\.net)?/items/browse\?(.*)$", h)
        if m:
            from urllib.parse import parse_qs
            q = {k: v[0] for k, v in parse_qs(m.group(1)).items() if v and v[0]}
            if q.get("type", "").isdigit() and int(q["type"]) in type_slug and not (q.keys() & {"collection", "tags", "search", "range"}):
                return f"civic?id=Entry-types#{type_slug[int(q['type'])]}"
            if q.get("collection", "").isdigit() and int(q["collection"]) in coll_slug:
                return entry_href(coll_slug[int(q["collection"])][0])
            if q.get("tags"):
                return "search?q=" + q["tags"]
            if q.get("search"):
                return "search?q=" + q["search"]
        m = re.match(r"(?:https?://sdad\.omeka\.net)?/exhibits/show/([^/?#]+)", h)
        if m and m.group(1) in exhibit_slug:
            return entry_href(exhibit_slug[m.group(1)])
        m = re.match(r"(?:https?://sdad\.omeka\.net)?/items/show/(\d+)", h)
        if m and int(m.group(1)) in slug_of:
            return entry_href(slug_of[int(m.group(1))][0])
        m = re.match(r"(?:https?://sdad\.omeka\.net)?/collections/show/(\d+)", h)
        if m and int(m.group(1)) in coll_slug:
            return entry_href(coll_slug[int(m.group(1))][0])
        m = re.match(r"(?:https?://sdad\.omeka\.net)?/([A-Za-z0-9_-]+)/?$", h)
        if m and m.group(1) in PAGE_TARGETS:
            return PAGE_TARGETS[m.group(1)]
        if m and m.group(1) in page_slug:
            return entry_href(page_entry(m.group(1)))
        if h.startswith("/"):
            return OMEKA + h
        return h

    url_to_local = {}
    for f in files:
        d = downloaded.get(f["id"], {})
        saved = d.get("saved", {})
        for kind, u in (f.get("file_urls") or {}).items():
            if not u:
                continue
            local = saved.get(kind) or saved.get("fullsize") or saved.get("original")
            if local:
                url_to_local[u] = local

    def image_url(src):
        return url_to_local.get(src, src)

    index_rows, places, missing_files, type_groups, coll_items = [], [], [], {}, {}
    for it in items:
        t = texts(it)
        slug, title = slug_of[it["id"]]
        itype = (it.get("item_type") or {}).get("name") or ""
        kind = next((v for k, v in KIND_BY_TYPE if k in itype.lower()), "topic")
        geo = geo_by_item.get(it["id"]) or parse_geo_text(first(t, "Geo Location"))
        authors = [strip_tags(x["text"]) for x in t.get("Creator", []) if x["text"].strip()]
        conv = Converter(resolve_link, image_url)
        body = []
        # Main text: Dublin Core Description, then any long item-type texts
        main_fields = ["Description", "Text", "Biographical Text", "Abstract", "Transcription"]
        for fname in main_fields:
            for et in t.get(fname, []):
                if fname != "Description" and len(et["text"]) < 200:
                    continue
                if fname not in ("Description",):
                    body.append(f"<head>{xesc(fname)}</head>")
                body.extend(Converter(resolve_link, image_url).convert(et["text"]) if et.get("html") else plain_to_tei(et["text"]))
        # Files: images as figures, everything else as links
        files_out = []
        for f in files_by_item.get(it["id"], []):
            d = downloaded.get(f["id"], {})
            saved = d.get("saved", {})
            ft = texts(f)
            cap = strip_tags(first(ft, "Title") or first(ft, "Description")) or (f.get("original_filename") or "")
            urls = f.get("file_urls") or {}
            mime = f.get("mime_type") or ""
            if not MIGRATE_IMAGES:
                # The file URLs in the API are signed and expire; the file's
                # own page on Omeka doesn't
                files_out.append(f'<item><ref target="{OMEKA}/files/show/{f["id"]}">{xesc(cap or f.get("original_filename") or "File")}</ref> ({xesc(mime or "file")})</item>')
                continue
            if mime.startswith("image/") and (saved.get("fullsize") or urls.get("fullsize")):
                src = saved.get("fullsize") or urls.get("fullsize")
                if not saved.get("fullsize"):
                    missing_files.append({"file": f["id"], "item": it["id"], "why": "fullsize not downloaded; linked to Omeka"})
                big = saved.get("original") or urls.get("original") or src
                if big == urls.get("original"):
                    big_target = big
                else:
                    big_target = big
                body.append(f'<figure><graphic url="{attr(src)}"/><head><ref target="{attr(big_target)}">{xesc(cap or title)}</ref></head><figDesc>{xesc(cap or title)}</figDesc></figure>')
            else:
                target = saved.get("original") or urls.get("original") or ""
                if not saved.get("original"):
                    missing_files.append({"file": f["id"], "item": it["id"], "mime": mime, "size": f.get("size"),
                                          "why": "original not copied (too large or download failed); linked to Omeka"})
                thumb = saved.get("thumbnail")
                if thumb and mime.startswith(("video/", "application/pdf")):
                    body.append(f'<figure><graphic url="{attr(thumb)}"/><head><ref target="{attr(target)}">{xesc(cap or "Open file")} ({xesc(mime)})</ref></head><figDesc>{xesc(cap)}</figDesc></figure>')
                else:
                    body.append(f'<p><ref target="{attr(target)}">{xesc(cap or "Open file")}</ref> ({xesc(mime or "file")})</p>')
        if files_out:
            body.append(f"<head>Files ({len(files_out)}, still on the Omeka site)</head>")
            body.append("<list>" + "".join(files_out) + "</list>")
        # Every other metadata field, as a table
        skip = {"Title", "Creator"} | set(main_fields)
        rows = []
        for name, ets in t.items():
            if name in skip:
                continue
            for et in ets:
                if et["text"].strip():
                    rows.append(f"<row><cell>{xesc(name)}</cell><cell>{inline_text(et)}</cell></row>")
        for fname in main_fields[1:]:
            for et in t.get(fname, []):
                if len(et["text"]) < 200 and et["text"].strip():
                    rows.append(f"<row><cell>{xesc(fname)}</cell><cell>{inline_text(et)}</cell></row>")
        if itype:
            rows.insert(0, f"<row><cell>Entry type</cell><cell><ref target=\"civic?id=Entry-types#{attr(slugify(itype))}\">{xesc(itype)}</ref></cell></row>")
        tags = [x["name"] for x in it.get("tags") or []]
        if tags:
            rows.append("<row><cell>Tags</cell><cell>" + ", ".join(
                f'<ref target="search?q={attr(x)}">{xesc(x)}</ref>' for x in tags) + "</cell></row>")
        if rows:
            body.append("<head>Details</head>")
            body.append("<table>" + "".join(rows) + "</table>")
        if not body:
            body = ["<p>This entry has no text yet.</p>"]

        relations = []
        for rel in rels_by_item.get(it["id"], []):
            relations.append(rel)
        coll = (it.get("collection") or {}).get("id")
        if coll in coll_slug:
            cs, ct, _ = coll_slug[coll]
            relations.append(("part-of", entry_href(cs), ct))
            coll_items.setdefault(coll, []).append(it["id"])
        omeka_url = f"{OMEKA}/items/show/{it['id']}"
        back = [f'<bibl>Originally published on the Omeka site: <ref target="{omeka_url}">{omeka_url}</ref></bibl>']
        created = (it.get("added") or "")[:10] or None
        xml = tei(kind, title, slug, authors, body, back, subject_xml(kind, title, geo), relations, created, omeka_url,
                  community=("community" in itype.lower() or coll in community_colls))
        with open(os.path.join(civic, slug + ".xml"), "w") as f:
            f.write(xml)

        thumb = None
        for f in files_by_item.get(it["id"], []):
            s = downloaded.get(f["id"], {}).get("saved", {})
            if s.get("thumbnail"):
                thumb = s["thumbnail"]
                break
        plain = " ".join(strip_tags(x["text"]) for n in main_fields for x in t.get(n, []))
        index_rows.append({"slug": slug, "title": title, "kind": kind, "type": itype, "omeka": it["id"],
                           "added": created, "thumb": thumb, "tags": tags,
                           "text": re.sub(r"\s+", " ", plain)[:4000]})
        type_groups.setdefault(itype or "Other", []).append((title, slug))
        if geo:
            places.append({"slug": slug, "title": title, "kind": kind, "type": itype, "lat": geo["latitude"],
                           "lng": geo["longitude"], "address": geo["address"], "thumb": thumb})

    # Collections: one entry each
    for cid, (cs, ctitle, c) in coll_slug.items():
        t = texts(c)
        body = []
        for et in t.get("Description", []):
            body.extend(Converter(resolve_link, image_url).convert(et["text"]) if et.get("html") else plain_to_tei(et["text"]))
        members = sorted((slug_of[i][1], slug_of[i][0]) for i in coll_items.get(cid, []))
        body.append(f"<head>Entries in this collection ({len(members)})</head>")
        if members:
            body.append("<list>" + "".join(f'<item><ref target="{entry_href(s)}">{xesc(ti)}</ref></item>' for ti, s in members) + "</list>")
        url = f"{OMEKA}/collections/show/{cid}"
        back = [f'<bibl>Originally published on the Omeka site: <ref target="{url}">{url}</ref></bibl>']
        with open(os.path.join(civic, cs + ".xml"), "w") as f:
            f.write(tei("topic", ctitle, cs, [], body, back, created=(c.get("added") or "")[:10] or None, omeka_url=url))

    # Exhibits (Exhibit Builder): one entry each, its pages as sections
    exhibits = load(root, "exhibits.json", []) or []
    ex_pages = load(root, "exhibit_pages.json", []) or []
    made_exhibits = []
    for ex in exhibits:
        es = exhibit_slug[ex["slug"]]
        body = Converter(resolve_link, image_url).convert(ex.get("description") or "")
        pages_of = sorted((pg for pg in ex_pages if (pg.get("exhibit") or {}).get("id") == ex["id"]), key=lambda pg: pg.get("order") or 0)
        for pg in pages_of:
            body.append(f"<head>{xesc(pg.get('title') or '')}</head>")
            for blk in sorted(pg.get("page_blocks") or [], key=lambda b: b.get("order") or 0):
                if blk.get("text"):
                    body.extend(Converter(resolve_link, image_url).convert(blk["text"]))
                linked = []
                for att in blk.get("attachments") or []:
                    iid = (att.get("item") or {}).get("id")
                    if iid in slug_of:
                        cap = strip_tags(att.get("caption") or "")
                        linked.append(f'<item><ref target="{entry_href(slug_of[iid][0])}">{xesc(slug_of[iid][1])}</ref>{" – " + xesc(cap) if cap else ""}</item>')
                if linked:
                    title = (blk.get("options") or {}).get("carousel-title")
                    if title:
                        body.append(f"<p><hi rend=\"italic\">{xesc(title)}</hi></p>")
                    body.append("<list>" + "".join(linked) + "</list>")
        url = f"{OMEKA}/exhibits/show/{ex['slug']}"
        back = [f'<bibl>Originally published on the Omeka site: <ref target="{url}">{url}</ref></bibl>']
        authors = [ex["credits"]] if ex.get("credits") else []
        with open(os.path.join(civic, es + ".xml"), "w") as f:
            f.write(tei("topic", ex.get("title") or ex["slug"], es, authors, body, back, created=(ex.get("added") or "")[:10] or None, omeka_url=url))
        made_exhibits.append((es, ex.get("title") or ex["slug"]))
        index_rows.append({"slug": es, "title": ex.get("title") or ex["slug"], "kind": "topic", "type": "Exhibit", "omeka": None,
                           "added": (ex.get("added") or "")[:10] or None, "thumb": None, "tags": [],
                           "text": re.sub(r"\s+", " ", strip_tags(ex.get("description") or ""))[:4000]})

    for cid, (cs, ctitle, c) in coll_slug.items():
        index_rows.append({"slug": cs, "title": ctitle, "kind": "topic", "type": "Collection", "omeka": None,
                           "added": (c.get("added") or "")[:10] or None, "thumb": None, "tags": [],
                           "text": re.sub(r"\s+", " ", strip_tags(first(texts(c), "Description")))[:4000]})

    # Collections list page
    body = ["<p>The collections from the Omeka site. Each collection page lists its entries.</p>", "<list>" + "".join(
        f'<item><ref target="{entry_href(cs)}">{xesc(ct)}</ref> ({len(coll_items.get(cid, []))} entries)</item>'
        for cid, (cs, ct, _) in sorted(coll_slug.items(), key=lambda x: sort_key(x[1][1]))) + "</list>"]
    if made_exhibits:
        body.append("<head>Exhibits</head>")
        body.append("<list>" + "".join(f'<item><ref target="{entry_href(es)}">{xesc(et)}</ref></item>' for es, et in made_exhibits) + "</list>")
    write_page(civic, "Collections", "Collections and exhibits", body)

    # Entry types page
    body = ["<p>Every entry, grouped by its entry type on the Omeka site.</p>"]
    for ty in sorted(type_groups, key=str.lower):
        body.append(f'<div xml:id="{slugify(ty) or "Other"}"><head>{xesc(ty)} ({len(type_groups[ty])})</head><list>' + "".join(
            f'<item><ref target="{entry_href(s)}">{xesc(ti)}</ref></item>' for ti, s in sorted(type_groups[ty], key=lambda x: x[0].lower())) + "</list></div>")
    write_page(civic, "Entry-types", "Browse by entry type", body)

    # A-Z (the Featured pages site page)
    letters = {}
    for r in index_rows:
        k = sort_key(r["title"])
        L = k[:1].upper() if k[:1].isalpha() else "#"
        letters.setdefault(L, []).append(r)
    body = [f"<p>All {len(index_rows)} entries, A to Z. You can also <ref target=\"civic?id=Collections\">browse by collection</ref> "
            f"or <ref target=\"civic?id=Entry-types\">by entry type</ref>.</p>"]
    for L in sorted(letters, key=lambda x: (x == "#", x)):
        body.append(f"<head>{L}</head>")
        body.append("<list>" + "".join(f'<item><ref target="{entry_href(r["slug"])}">{xesc(r["title"])}</ref></item>'
                                       for r in sorted(letters[L], key=lambda r: sort_key(r["title"]))) + "</list>")
    write_page(civic, "Featured-pages", "Entries A–Z", body)

    # Simple pages -> site pages
    html_dir = os.path.join(root, "_omeka", "html")
    made_pages = []
    for s, p in page_slug.items():
        target = page_entry(s)
        title = p.get("title") or s
        text = p.get("text") or ""
        body = Converter(resolve_link, image_url).convert(text)
        if not body:
            continue
        write_page(civic, target, title, body)
        made_pages.append((s, target, title))
    if not page_slug:
        # No simple pages in the API: fall back to the saved HTML of each page
        for fn in sorted(os.listdir(html_dir)) if os.path.isdir(html_dir) else []:
            s = fn[:-5]
            if s in ("home", "collections_browse"):
                continue
            raw = open(os.path.join(html_dir, fn)).read()
            m = re.search(r'<div id="primary">(.*?)</div>\s*<!--\s*end primary', raw, re.S) or \
                re.search(r'<div id="primary"[^>]*>(.*)<footer', raw, re.S)
            tm = re.search(r"<h1>(.*?)</h1>", raw, re.S)
            if not m:
                continue
            frag = re.sub(r"<h1>.*?</h1>", "", m.group(1), count=1, flags=re.S)
            body = Converter(resolve_link, image_url).convert(frag)
            if not body:
                continue
            target = PAGE_FILES.get(s) or "Page-" + slugify(s)
            title = strip_tags(tm.group(1)) if tm else s
            write_page(civic, target, title, body)
            made_pages.append((s, target, title))
    # Home: the Omeka home page (link to Contribute, featured items, recently added)
    featured = [it for it in items if it.get("featured")]
    recent = sorted(items, key=lambda it: it.get("added") or "", reverse=True)[:10]
    li = lambda its: "<list>" + "".join(f'<item><ref target="{entry_href(slug_of[it["id"]][0])}">{xesc(slug_of[it["id"]][1])}</ref></item>' for it in its) + "</list>"
    body = ['<p><ref target="civic?id=Page-shillong">Contribute to Digital Shillong!</ref></p>']
    if featured:
        body += ["<head>Featured</head>", li(sorted(featured, key=lambda it: sort_key(slug_of[it["id"]][1])))]
    body += ["<head>Recently added</head>", li(recent), '<p><ref target="aToZ">Browse all items</ref></p>']
    write_page(civic, "Home", "Digital Shillong", body)

    # Contact: Omeka's contact form can't run on a static site
    write_page(civic, "Page-contact", "Contact Us", [
        '<p>If you would like to contribute your story, please go to <ref target="civic?id=Page-shillong">Digital Shillong</ref>.</p>',
        f'<p>To send us comments and suggestions, please use the <ref target="{OMEKA}/contact">contact form on the Omeka site</ref> for now.</p>'])
    made_pages.append(("contact", "Page-contact", "Contact Us"))

    json.dump([{"omeka": s, "entry": t, "title": ti} for s, t, ti in made_pages],
              open(os.path.join(root, "_omeka", "pages-made.json"), "w"), indent=1)

    os.makedirs(os.path.join(root, "data"), exist_ok=True)
    os.makedirs(os.path.join(root, "_data"), exist_ok=True)
    # Site pages are listed too (marked "page"), so the A-Z doesn't mark
    # them New; search leaves them out.
    write_lines(os.path.join(root, "data", "entries.json"), sorted(index_rows, key=lambda r: sort_key(r["title"])) + SITE_PAGES)
    write_lines(os.path.join(root, "data", "places.json"), places)
    json.dump({str(k): v[0] for k, v in sorted(slug_of.items())}, open(os.path.join(root, "_data", "omeka_ids.json"), "w"), indent=0)
    json.dump(missing_files, open(os.path.join(root, "_omeka", "not-migrated.json"), "w"), indent=1)
    print(f"{len(index_rows)} entries, {len(coll_slug)} collections, {len(made_pages)} pages, "
          f"{len(places)} mapped, {sum(len(v) for v in files_by_item.values())} files left on Omeka (linked)")


def sort_key(title):
    t = strip_tags(title).lstrip("'\"‘“([ ").lower()
    t = re.sub(r"^(the|a|an)\s+", "", t)
    return t


def write_lines(path, rows):
    with open(path, "w") as f:
        f.write("[\n" + ",\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n]\n")


SITE_PAGES = []


def write_page(civic, slug, title, body):
    SITE_PAGES.append({"slug": slug, "title": title, "page": True})
    with open(os.path.join(civic, slug + ".xml"), "w") as f:
        f.write(tei("topic", title, slug, [], body))


# Omeka simple-page slugs -> site page entry files (others become Page-<slug>)
PAGE_FILES = {"about": "About"}
PAGE_TARGETS = {"about": "about", "items": "aToZ", "contact": "civic?id=Page-contact",
                "browse-community-contributions": "civic?id=Collection-Digital-Shillong-Community-Contributions"}


def page_entry(s):
    return PAGE_FILES.get(s) or "Page-" + slugify(s)

if __name__ == "__main__":
    main()
