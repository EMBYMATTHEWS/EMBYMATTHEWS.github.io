#!/usr/bin/env python3
"""Keep embymatthews.com in sync with Emby Matthews' newest releases and merch.

Sources
  * Releases: the public iTunes lookup API for the Apple Music artist id.
  * Merch:    the Shopify store's public /products.json, filtered to Emby products.

What it does
  * Downloads cover art and merch photos into RESOURCES/covers and RESOURCES/merch
    (only files it doesn't have yet).
  * Rewrites the blocks of index.html that sit between
    <!-- AUTO:name START --> and <!-- AUTO:name END --> markers: the ticker,
    the "Now Playing" feature, the merch window, the discography and the popup.
  * Writes data/catalog.json with everything it found.

If a source can't be reached or returns nothing, the script stops without
touching the site, so an outage never blanks a section.

Usage: python3 scripts/sync_catalog.py [--offline releases.json products.json]
"""

import html
import json
import os
import re
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = json.loads((ROOT / "data" / "sync-config.json").read_text())
INDEX = ROOT / "index.html"
COVERS = ROOT / "RESOURCES" / "covers"
MERCH = ROOT / "RESOURCES" / "merch"
UA = "Mozilla/5.0 (compatible; embymatthews-site-sync/1.0)"


# ---------------------------------------------------------------- fetching

def fetch(url, binary=False, tries=3):
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=30) as r:
                data = r.read()
            return data if binary else data.decode("utf-8")
        except Exception as e:  # noqa: BLE001
            if attempt == tries - 1:
                raise RuntimeError(f"could not fetch {url}: {e}") from e
            time.sleep(2 * (attempt + 1))


def fetch_releases():
    url = (f"https://itunes.apple.com/lookup?id={CONFIG['apple_artist_id']}"
           f"&entity=album&limit=200&country=us")
    return json.loads(fetch(url))["results"]


def fetch_products():
    products, page = [], 1
    while page <= 20:
        data = json.loads(fetch(f"{CONFIG['store_url']}/products.json?limit=250&page={page}"))
        batch = data.get("products", [])
        products += batch
        if len(batch) < 250:
            break
        page += 1
    return products


# ---------------------------------------------------------------- releases

SUFFIX = re.compile(r"\s+-\s+(Single|EP)$", re.I)


def norm(title):
    return re.sub(r"[^a-z0-9]+", "", SUFFIX.sub("", title).lower())


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60] or "item"


def build_releases(raw):
    hidden = {str(h) for h in CONFIG.get("hide", [])}
    me = CONFIG.get("artist_name", "emby matthews").lower()
    best = {}
    for r in raw:
        if r.get("wrapperType") != "collection" or not r.get("collectionName"):
            continue
        cid = str(r["collectionId"])
        if cid in hidden or me not in r.get("artistName", "").lower():
            continue
        name = r["collectionName"]
        m = SUFFIX.search(name)
        n = r.get("trackCount", 1)
        kind = m.group(1).upper() if m else ("ALBUM" if n >= 7 else "EP" if n > 1 else "SINGLE")
        item = {
            "id": cid,
            "title": CONFIG.get("titles", {}).get(cid, SUFFIX.sub("", name)),
            "kind": kind,
            "date": r.get("releaseDate", "")[:10],
            "tracks": r.get("trackCount", 1),
            "apple_url": r.get("collectionViewUrl", "").split("?")[0],
            "art_src": re.sub(r"/\d+x\d+bb\.(jpg|png)$", r"/1000x1000bb.jpg", r.get("artworkUrl100", "")),
        }
        item["link"] = CONFIG.get("links", {}).get(cid, f"https://album.link/i/{cid}")
        key = norm(name)
        # Apple lists some songs more than once (re-uploads, deluxe copies): keep the newest
        if key not in best or (item["date"], item["tracks"]) > (best[key]["date"], best[key]["tracks"]):
            best[key] = item
    return sorted(best.values(), key=lambda x: (x["date"], x["id"]), reverse=True)


# ---------------------------------------------------------------- merch

def build_merch(raw):
    match = CONFIG.get("merch_match", "emby matthews").lower()
    items = []
    for p in raw:
        hay = " ".join([p.get("title", ""), p.get("vendor", ""), " ".join(p.get("tags", []) or [])]).lower()
        if match not in hay:
            continue
        variants = p.get("variants", [])
        avail = [v for v in variants if v.get("available")]
        if not avail or not p.get("images"):
            continue
        title = re.sub(r"^\s*emby\s+matthews\s*[-:|]\s*", "", p["title"], flags=re.I).strip()
        price = min(float(v["price"]) for v in avail)
        kind_m = re.search(r"\(([^)]+)\)\s*$", title)
        items.append({
            "id": str(p["id"]),
            "handle": p["handle"],
            "title": re.sub(r"\s*\([^)]+\)\s*$", "", title) if kind_m else title,
            "kind": kind_m.group(1) if kind_m else (p.get("product_type") or "Merch").split(",")[0].strip().title(),
            "price": price,
            "price_label": f"${price:,.0f}" if price == int(price) else f"${price:,.2f}",
            "url": f"{CONFIG['store_url']}/products/{p['handle']}?variant={avail[0]['id']}",
            "date": (p.get("published_at") or p.get("created_at") or "")[:10],
            "art_src": p["images"][0]["src"],
        })
    return sorted(items, key=lambda x: x["date"], reverse=True)


# ---------------------------------------------------------------- images

def download(url, dest):
    if dest.exists() and dest.stat().st_size > 0:
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    data = fetch(url, binary=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    tmp.write_bytes(data)
    os.replace(tmp, dest)
    print(f"  downloaded {dest.relative_to(ROOT)}")


def attach_art(releases, merch, offline):
    for r in releases:
        path = COVERS / f"{slug(r['title'])}-{r['id']}.jpg"
        r["art"] = path.relative_to(ROOT).as_posix()
        if not offline:
            download(r["art_src"], path)
    for m in merch:
        ext = os.path.splitext(m["art_src"].split("?")[0])[1].lower() or ".jpg"
        path = MERCH / f"{m['handle']}{ext}"
        m["art"] = path.relative_to(ROOT).as_posix()
        if not offline:
            sep = "&" if "?" in m["art_src"] else "?"
            download(f"{m['art_src']}{sep}width=900", path)


# ---------------------------------------------------------------- html

e = lambda s: html.escape(str(s), quote=True)  # noqa: E731


def filename(r):
    base = re.sub(r"[^a-z0-9]+", "_", r["title"].lower()).strip("_")
    return f"{base}.mp3" if r["kind"] == "SINGLE" else base


def track(name, cat):
    return f"track('ViewContent', {{content_name: '{e(name)}', content_category: '{cat}'}})"


def render_ticker(rel, merch):
    parts = [f"NEW {rel[0]['kind']} &ldquo;{e(rel[0]['title'].upper())}&rdquo; OUT NOW"]
    if merch:
        parts.append(f"{e(merch[0]['title'].upper())} {e(merch[0]['kind'].upper())} IN THE STORE")
    text = "&#9733; " + " &#9733; ".join(parts) + " &#9733;"
    return f'<p class="ticker"><span>{text}</span><span aria-hidden="true">{text}</span></p>'


def render_feature(rel):
    r = rel[0]
    ev = track(f"New_{slug(r['title'])}", "Music")
    return f'''<section class="win win-feature" id="listen" aria-labelledby="np-title">
            <div class="title-bar">
                <span class="title-text" id="np-title"><img src="{e(r['art'])}" alt="" class="tb-icon">Now Playing - {e(filename(r))}</span>
                <span class="title-buttons" aria-hidden="true"><i>_</i><i>&#9633;</i><i>&times;</i></span>
            </div>
            <div class="win-body feature">
                <a class="cover" href="{e(r['link'])}" target="_blank" rel="noopener"
                   onclick="{ev}">
                    <img src="{e(r['art'])}" alt="{e(r['title'])} cover art" width="1000" height="1000">
                </a>
                <div class="feature-info">
                    <p class="label">NEW {e(r['kind'])}</p>
                    <h2 class="display">{e(r['title'])}</h2>
                    <p class="artist">Emby Matthews</p>

                    <div class="player" aria-hidden="true">
                        <div class="eq"><i></i><i></i><i></i><i></i><i></i><i></i><i></i><i></i><i></i><i></i><i></i><i></i></div>
                        <div class="progress"><span></span></div>
                    </div>

                    <a class="btn btn-primary" href="{e(r['link'])}" target="_blank" rel="noopener"
                       onclick="{ev}">&#9654;&nbsp; Listen now</a>

                    <div class="stream-row">
                        <a class="btn" href="https://open.spotify.com/artist/7B1iWa7NEPeD7YlaxpJRNC" target="_blank" rel="noopener"
                           onclick="track('ViewContent', {{content_name: 'Spotify_Profile', content_category: 'Social'}})">
                            <img src="RESOURCES/spotify_logo.png" alt="">Spotify</a>
                        <a class="btn" href="{e(r['apple_url'] or 'https://music.apple.com/us/artist/emby-matthews/1546039557')}" target="_blank" rel="noopener"
                           onclick="track('ViewContent', {{content_name: 'AppleMusic_Profile', content_category: 'Social'}})">
                            <img src="RESOURCES/apple_music_logo.png" alt="">Apple Music</a>
                        <a class="btn" href="https://emby.bandcamp.com/music" target="_blank" rel="noopener"
                           onclick="track('ViewContent', {{content_name: 'Bandcamp_Profile', content_category: 'Social'}})">
                            <img src="RESOURCES/bandcamp_logo.png" alt="">Bandcamp</a>
                    </div>
                </div>
            </div>
        </section>'''


def merch_click(m):
    return f"track('InitiateCheckout', {{content_name: 'Merch_{slug(m['title'])}', content_category: 'Merch'}})"


def render_merch(merch):
    if not merch:
        body = f'''<div class="win-body merch-body">
                    <div class="merch-info">
                        <h2 class="display small">New merch soon</h2>
                        <a class="btn btn-primary" href="{e(CONFIG['store_url'])}" target="_blank" rel="noopener">Visit the store</a>
                    </div>
                </div>'''
        count = "0 item(s)"
    else:
        m = merch[0]
        more = ""
        if len(merch) > 1:
            thumbs = "\n".join(
                f'''                        <a href="{e(x['url'])}" target="_blank" rel="noopener" onclick="{merch_click(x)}" title="{e(x['title'])} &middot; {e(x['price_label'])}">
                            <img src="{e(x['art'])}" alt="{e(x['title'])} {e(x['kind'])}" loading="lazy" width="900" height="900"><span>{e(x['price_label'])}</span></a>'''
                for x in merch[1:7])
            more = f'''
                <div class="merch-more">
{thumbs}
                </div>'''
        body = f'''<div class="win-body merch-body">
                    <a class="merch-img" href="{e(m['url'])}" target="_blank" rel="noopener"
                       onclick="{merch_click(m)}">
                        <img src="{e(m['art'])}" alt="{e(m['title'])} {e(m['kind'])}" loading="lazy" width="900" height="900">
                        <span class="sticker">ONLY<br>{e(m['price_label'])}</span>
                    </a>
                    <div class="merch-info">
                        <h2 class="display small">{e(m['title'])}</h2>
                        <p class="muted">{e(m['kind'])}</p>
                        <a class="btn btn-primary" href="{e(m['url'])}" target="_blank" rel="noopener"
                           onclick="{merch_click(m)}">Buy now &middot; {e(m['price_label'])}</a>
                    </div>
                </div>{more}'''
        count = f"{len(merch)} item(s)"
    return f'''<section class="win" id="merch" aria-labelledby="merch-title">
                <div class="title-bar">
                    <span class="title-text" id="merch-title"><img src="RESOURCES/ITEMFORSALE.png" alt="" class="tb-icon">Merch.exe - Official Store</span>
                    <span class="title-buttons" aria-hidden="true"><i>_</i><i>&#9633;</i><i>&times;</i></span>
                </div>
                {body}
                <div class="status-bar"><span>{count}</span><a href="{e(CONFIG['store_url'])}" target="_blank" rel="noopener">Open store &rarr;</a></div>
            </section>'''


def disc_tile(r, lazy=True):
    return f'''<a class="disc" href="{e(r['link'])}" target="_blank" rel="noopener"
                   onclick="{track('Disc_' + slug(r['title']), 'Music')}">
                    <img src="{e(r['art'])}" alt="{e(r['title'])}" loading="lazy" width="1000" height="1000">
                    <span>{e(filename(r))}</span>
                </a>'''


def render_disc(rel):
    n = int(CONFIG.get("discography_visible", 12))
    shown = "\n                ".join(disc_tile(r) for r in rel[:n])
    rest = ""
    if len(rel) > n:
        older = "\n                    ".join(disc_tile(r) for r in rel[n:])
        rest = f'''
            <details class="disc-more">
                <summary>Show {len(rel) - n} older release(s)</summary>
                <div class="win-body disc-grid">
                    {older}
                </div>
            </details>'''
    return f'''<section class="win" id="music" aria-labelledby="disc-title">
            <div class="title-bar">
                <span class="title-text" id="disc-title"><span class="folder" aria-hidden="true"></span>C:\\EMBY\\MUSIC</span>
                <span class="title-buttons" aria-hidden="true"><i>_</i><i>&#9633;</i><i>&times;</i></span>
            </div>
            <div class="menu-bar" aria-hidden="true"><span><u>F</u>ile</span><span><u>E</u>dit</span><span><u>V</u>iew</span><span><u>H</u>elp</span></div>
            <div class="win-body disc-grid">
                {shown}
            </div>{rest}
            <div class="status-bar"><span>{len(rel)} object(s)</span><span>Stream everywhere</span></div>
        </section>'''


def render_popup(rel, merch):
    if merch:
        m = merch[0]
        href, img, text, cta, click = m["url"], m["art"], f"{m['title']} {m['kind']}", f"BUY {m['price_label']}", merch_click(m)
        label = f"Buy {m['title']}"
    else:
        r = rel[0]
        href, img, text, cta = r["link"], r["art"], f"{r['title']} out now", "LISTEN"
        click, label = track(f"Popup_{slug(r['title'])}", "Music"), f"Listen to {r['title']}"
    return f'''<aside id="mini-popup" class="win popup" aria-label="{e(label)}" hidden>
    <div class="title-bar">
        <span class="title-text">buy_it.exe</span>
        <span class="title-buttons"><button type="button" class="close-btn" aria-label="Close" id="popup-close">&times;</button></span>
    </div>
    <div class="win-body popup-body">
        <a href="{e(href)}" target="_blank" rel="noopener"
           onclick="{click}">
            <img src="{e(img)}" alt="{e(text)}" width="900" height="900">
            <span class="popup-text">{e(text)}</span>
            <span class="btn btn-primary">{e(cta)}</span>
        </a>
    </div>
</aside>'''


def render_meta(rel):
    r = rel[0]
    return (f'<meta property="og:image" content="https://embymatthews.com/{e(r["art"])}">\n'
            f'    <link rel="icon" href="{e(r["art"])}">')


def replace_block(doc, name, content):
    pat = re.compile(rf"(<!-- AUTO:{name} START -->)(.*?)(\s*<!-- AUTO:{name} END -->)", re.S)
    if not pat.search(doc):
        raise RuntimeError(f"index.html is missing the AUTO:{name} markers")
    indent = re.search(rf"\n([ \t]*)<!-- AUTO:{name} START -->", doc)
    pad = indent.group(1) if indent else ""
    return pat.sub(lambda m: f"{m.group(1)}\n{pad}{content}{m.group(3)}", doc, count=1)


# ---------------------------------------------------------------- main

def main():
    offline = "--offline" in sys.argv
    if offline:
        i = sys.argv.index("--offline")
        raw_rel = json.loads(Path(sys.argv[i + 1]).read_text())["results"]
        raw_prod = json.loads(Path(sys.argv[i + 2]).read_text())["products"]
    else:
        raw_rel, raw_prod = fetch_releases(), fetch_products()

    releases = build_releases(raw_rel)
    if not releases:
        sys.exit("No releases came back from Apple Music; leaving the site as it is.")
    if not raw_prod:
        sys.exit("The store returned no products; leaving the site as it is.")
    merch = build_merch(raw_prod)

    attach_art(releases, merch, offline)

    doc = INDEX.read_text()
    doc = replace_block(doc, "meta", render_meta(releases))
    doc = replace_block(doc, "ticker", render_ticker(releases, merch))
    doc = replace_block(doc, "feature", render_feature(releases))
    doc = replace_block(doc, "merch", render_merch(merch))
    doc = replace_block(doc, "discography", render_disc(releases))
    doc = replace_block(doc, "popup", render_popup(releases, merch))
    INDEX.write_text(doc)

    catalog = {"releases": releases, "merch": merch}
    (ROOT / "data" / "catalog.json").write_text(json.dumps(catalog, indent=2, ensure_ascii=False) + "\n")
    print(f"Synced {len(releases)} releases (newest: {releases[0]['title']}, {releases[0]['date']}) "
          f"and {len(merch)} merch item(s).")


if __name__ == "__main__":
    main()
