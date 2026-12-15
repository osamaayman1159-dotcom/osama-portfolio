# Drive -> portfolio sync

Two stages, because Drive access lives in the `tools` CLI and image conversion
lives in the workspace box (Pillow).

## Stage 1: detect (tools box)

```
cd tools/drive-sync
python3 detect.py --config config.json --manifest data/drive-manifest.json
```

Walks the Drive root in `config.json`, diffs it against `data/drive-manifest.json`,
and downloads the new image files. Writes `/downloads/drive-sync/plan.json`
(`has_changes: false` when nothing moved, so a quiet check costs nothing else).

Rebuild the baseline after a publish: `python3 detect.py --baseline --out data/drive-manifest.json`.

## Stage 2: build (workspace box)

Put the current live pages next to each other (`index.html`, `en.html` from the repo), then:

```
python3 build.py --plan /downloads/drive-sync/plan.json \
    --site-dir /path/to/site-copy --out /downloads/drive-sync/out
```

Writes a handoff folder: `index.html`, `en.html`, the new `assets/` (1200px webp)
and `assets/t/` (400px webp), `data/drive-manifest.json` (the advanced baseline),
and `report.json`.

`build.py` refuses nothing silently: it prints self-checks (`p_entries == cards`,
unique gradient ids, every new asset on disk, sequential caption numbers).

## Publish

Upload `index.html`, `en.html` and the new asset files, and commit
`data/drive-manifest.json` in the same commit. The baseline must only advance when
the site does, otherwise a rejected change is lost.

## What syncs

* a new project folder inside a mapped category -> new card + new P entry
* a new image in an existing project -> appended to that project's images
* a renamed project folder -> new display name
* videos, deleted folders, changed images, unmapped categories -> reported only

## Known limits

* A new project gets a placeholder description (`الوصف لسه محتاج كتابة`). Write the
  Arabic and English blurbs before publishing.
* Drive folder names are lowercase; `display_name()` title-cases them. Check the
  spelling of new names.
* Only the first `limits.max_images_per_project` (12) images of a new folder are used.
