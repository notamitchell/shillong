# Digital Shillong (development copy)

**Dev site:** https://notamitchell.github.io/shillong/
**Planned home:** https://historicalesque.github.io/shillong/
**Migrated from:** https://sdad.omeka.net/ (Omeka Classic)

This is the Sdad / Digital Shillong site rebuilt as a static GitHub Pages site: Jekyll with the
`jekyll-theme-cayman` theme and a custom layout, entries as TEI XML files in `civic/` that the
browser renders on the fly (`_layouts/entry.html` + `scripts/tei.js`, format in
`schema/shillong.odd`), MiniSearch search (`scripts/search.js` over `data/entries.json`), an A–Z
(`aToZ.md` + `scripts/az-status.js`), and a Leaflet map (`_layouts/map.html` over
`data/places.json`).

## What was migrated

| Omeka | Here |
|---|---|
| 1,013 public items | `civic/<Title>.xml`, one TEI entry each. Dublin Core Description (and long item-type texts such as *Text*, *Biographical Text*) become the article; every other field goes in a *Details* table; tags link to a search. |
| Item types (64 in use) | `civic/Entry-types.xml` (*Browse by entry type*), and each entry's TEI `type` (person / org / place / topic, mapped in `KIND_BY_TYPE`). |
| 26 collections | `civic/Collection-*.xml`, each listing its entries; `civic/Collections.xml` lists them. |
| 2 exhibits | `civic/Exhibit-*.xml`, one section per exhibit page. |
| 10 simple pages | `shillong` → Home (`index`), `about` → About, the rest → `civic/Page-<slug>.xml`. All are `site_pages` in `_config.yml`. |
| Geolocation plugin (635) + the *Geo Location* text field | A location on the entry, and a point on the map (`data/places.json`). |
| Item Relations plugin (979) | *Related* links on both entries. |
| Links to `sdad.omeka.net/items/show/N`, collections, exhibits, pages, type/tag browse URLs | Rewritten to the new entries. |

**Not migrated yet:**

- **Images and other files** (508 files, about 3.9 GB). Entries list their files as links to the
  file's page on Omeka. A placeholder banner (`images/banner-placeholder.svg`) stands in for now.
  To migrate them later: run the *Scrape Omeka* action with *Also download images and files* ticked,
  set `MIGRATE_IMAGES = True` in `tools/omeka_to_tei.py`, and run it again. Mind GitHub's size limits:
  the scraper keeps image derivatives (fullsize, thumbnail) and originals only for non-images under 40 MB.
- Comments (5), the Contribution plugin's forms (contributions went through Qualtrics; the Home page
  still links there) and Omeka user accounts.
- The contribution form (`_layouts/form.html`) is in place but `contribution_endpoint` in
  `_config.yml` is empty, so it only previews and downloads. There is no submission backend or
  admin/review tooling yet.

## Re-running the migration

```bash
# 1. Scrape (runs on GitHub, because it needs to reach sdad.omeka.net):
#    Actions > Scrape Omeka > Run workflow. Commits _omeka/ (raw API JSON).
# 2. Convert, locally:
python3 tools/omeka_to_tei.py
# writes civic/*.xml, data/entries.json, data/places.json, _data/omeka_ids.json
```

`_omeka/` holds the raw API output (items, files, collections, element sets, tags, item types,
geolocations, item relations, simple pages, exhibits) and the HTML of the public pages, as a record of
the Omeka site. Jekyll doesn't publish it.

## Running locally

```bash
bundle install
bundle exec jekyll serve
```

## Licence

Code: MIT (see `LICENSE`). Content: as stated on each entry's
*Rights* field and by the original contributors.
