#!/usr/bin/env python3
"""Scrape the Omeka Classic site at sdad.omeka.net into the repository.

Writes raw API JSON to _omeka/ (not published by Jekyll) and downloads files
into files/ (only with --with-files). Safe to run again: downloads that already exist are skipped.

Usage: python tools/scrape_omeka.py [--base https://sdad.omeka.net] [--max-original-mb 40]
"""
import argparse, json, os, re, sys, time, urllib.request, urllib.error

UA = "Mozilla/5.0 (compatible; omeka-migration-script)"

def get(url, binary=False, tries=4):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=120) as r:
                data = r.read()
                return data if binary else data.decode("utf-8")
        except urllib.error.HTTPError as e:
            if e.code in (404, 403, 400, 501):
                print(f"  {e.code} {url}", flush=True)
                return None
            print(f"  retry {i+1} ({e.code}) {url}", flush=True)
        except Exception as e:
            print(f"  retry {i+1} ({e}) {url}", flush=True)
        time.sleep(2 * (i + 1))
    print(f"  FAILED {url}", flush=True)
    return None

def get_json(url):
    t = get(url)
    if t is None:
        return None
    try:
        return json.loads(t)
    except Exception:
        print(f"  not JSON: {url}", flush=True)
        return None

def paged(base, resource, out):
    allrows, page = [], 1
    while True:
        rows = get_json(f"{base}/api/{resource}?page={page}&per_page=50")
        if not rows:
            break
        allrows.extend(rows)
        print(f"{resource}: page {page}, {len(allrows)} so far", flush=True)
        if len(rows) < 50:
            break
        page += 1
        time.sleep(0.3)
    if allrows or resource in ("items", "files", "collections"):
        json.dump(allrows, open(os.path.join(out, f"{resource}.json"), "w"), ensure_ascii=False, indent=1)
    return allrows

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="https://sdad.omeka.net")
    ap.add_argument("--out", default="_omeka")
    ap.add_argument("--files", default="files")
    ap.add_argument("--max-original-mb", type=float, default=40)
    ap.add_argument("--with-files", action="store_true",
                    help="also download image derivatives and small originals (off: metadata only)")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)

    for single in ("site", "resources"):
        j = get_json(f"{a.base}/api/{single}")
        if j is not None:
            json.dump(j, open(os.path.join(a.out, f"{single}.json"), "w"), ensure_ascii=False, indent=1)
    resources = {}
    try:
        resources = json.load(open(os.path.join(a.out, "resources.json")))
    except Exception:
        pass
    print("API resources:", ", ".join(resources), flush=True)

    names = ["items", "files", "collections", "item_types", "elements", "element_sets", "tags",
             "simple_pages", "exhibits", "exhibit_pages", "geolocations", "users"]
    names += [r for r in resources if r not in names and r not in ("site", "resources")]
    for r in names:
        paged(a.base, r, a.out)

    # HTML of the public pages, as a fallback for anything the API leaves out
    html_dir = os.path.join(a.out, "html")
    os.makedirs(html_dir, exist_ok=True)
    seen, queue = set(), ["/", "/shillong", "/shillong_khasi", "/about", "/contact", "/bleap1238",
                          "/editorial-policy", "/bleap", "/category", "/collections/browse"]
    while queue:
        p = queue.pop(0)
        if p in seen:
            continue
        seen.add(p)
        t = get(a.base + p)
        if t is None:
            continue
        fn = re.sub(r"[^A-Za-z0-9_-]+", "_", p.strip("/")) or "home"
        open(os.path.join(html_dir, fn + ".html"), "w").write(t)
        # follow nav links that look like simple pages (one path segment)
        for m in re.findall(r'href="(?:https?://sdad\.omeka\.net)?(/[A-Za-z0-9_-]+)"', t):
            if m not in seen and m not in ("/items", "/admin", "/users", "/search") and len(seen) < 80:
                queue.append(m)
        time.sleep(0.3)

    if not a.with_files:
        print("Metadata only: file downloads skipped (use --with-files).", flush=True)
        return

    # Files
    files = json.load(open(os.path.join(a.out, "files.json")))
    log = []
    for i, f in enumerate(files):
        fid = f["id"]
        urls = f.get("file_urls") or {}
        name = f.get("filename") or f"{fid}"
        base_noext = os.path.splitext(name)[0]
        entry = {"id": fid, "item": (f.get("item") or {}).get("id"), "mime": f.get("mime_type"),
                 "size": f.get("size"), "original_filename": f.get("original_filename"), "saved": {}}
        for kind in ("fullsize", "thumbnail"):
            u = urls.get(kind)
            if not u:
                continue
            ext = os.path.splitext(u.split("?")[0])[1] or ".jpg"
            dest = os.path.join(a.files, kind, f"{fid}{ext}")
            if not os.path.exists(dest):
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                d = get(u, binary=True)
                if d:
                    open(dest, "wb").write(d)
            if os.path.exists(dest):
                entry["saved"][kind] = dest
        mime = f.get("mime_type") or ""
        size = f.get("size") or 0
        # Keep originals of things that have no image derivative (PDFs, audio, documents)
        if urls.get("original") and not mime.startswith("image/") and size <= a.max_original_mb * 1e6:
            ext = os.path.splitext(name)[1]
            dest = os.path.join(a.files, "original", f"{fid}{ext}")
            if not os.path.exists(dest):
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                d = get(urls["original"], binary=True)
                if d:
                    open(dest, "wb").write(d)
            if os.path.exists(dest):
                entry["saved"]["original"] = dest
        elif urls.get("original"):
            entry["original_url"] = urls["original"]
        log.append(entry)
        if i % 50 == 0:
            print(f"files: {i}/{len(files)}", flush=True)
        time.sleep(0.15)
    json.dump(log, open(os.path.join(a.out, "downloaded-files.json"), "w"), ensure_ascii=False, indent=1)
    total = sum(e.get("size") or 0 for e in files)
    print(f"Done. {len(files)} files listed, originals total {total/1e6:.0f} MB on Omeka.", flush=True)

if __name__ == "__main__":
    main()
