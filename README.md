# EMBYMATTHEWS.github.io

Source for [embymatthews.com](https://embymatthews.com), served by GitHub Pages.

## Automatic song and merch updates

`.github/workflows/sync-catalog.yml` runs `scripts/sync_catalog.py` every 3 hours
(and whenever you press **Run workflow** in the Actions tab). It:

- reads Emby Matthews' releases from Apple Music and the Emby products in the
  [Big Things ITW store](https://bigthingsitw.com),
- downloads any new cover art to `RESOURCES/covers/` and merch photos to `RESOURCES/merch/`,
- rewrites the parts of `index.html` between `<!-- AUTO:... -->` markers
  (ticker, Now Playing, merch, discography, popup, share image),
- commits the result, which GitHub Pages then publishes.

Edit the rest of `index.html` by hand as usual; only the marked blocks are rewritten.

Settings live in `data/sync-config.json`:

- `hide`: Apple Music album ids to leave off the site.
- `links`: use a custom link (such as a too.fm smart link) for a release instead of its album.link page.
- `titles`: show a different title for a release.
- `discography_visible`: how many releases show before "Show older releases".
