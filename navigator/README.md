# Passage Navigator

A local web app for moving through the Nestle 1904 Greek New Testament by following the related-passage edges made in [`tf-idf-extention-edge-features`](https://github.com/tonyjurg/tf-idf-extention-edge-features). It displays the Greek word text, the word-aligned English `gloss` feature from CenterBLC/N1904, and a readable English translation. The public-domain Berean Standard Bible (BSB) is the default; NET Bible is optional.

## Run

```powershell
python -m pip install -r navigator/requirements.txt
python navigator/app.py
```

Open <http://127.0.0.1:8765>. The app looks for the N1904 corpus in the normal Text-Fabric cache and for the edge files in the sibling `tf-idf-extention-edge-features/notebooks/tf/1.0.0` project. Override either location if needed:

```powershell
$env:N1904_TF_DIR = 'C:\path\to\N1904\tf\1.0.0'
$env:N1904_EDGE_DIR = 'C:\path\to\edge-project\notebooks\tf\1.0.0'
python navigator/app.py --port 8765
```

The app copies only required `.tf` files into `navigator/.cache` so Text-Fabric can write its binary index there. This cache is ignored by Git. It does not modify either source dataset.

## Berean Standard Bible feature

[`navigator/tf/1.0.0/bsbtext.tf`](tf/1.0.0/bsbtext.tf) maps BSB verse text to 7,940 of the 7,944 N1904 verse nodes. The four unmatched N1904 references are `Mark 16:99`, `John 5:4`, `III_John 1:15`, and `Revelation 12:18`. The app shows a missing-text message for these rather than attaching a different verse. The feature is bundled, so BSB works offline.

To rebuild it from the [publisher's plain-text download](https://berean.bible/downloads.htm):

```powershell
python navigator/build_bsb_feature.py --refresh
```

The source file is cached in `navigator/.cache`; the generated `.tf` feature is tracked. The [Berean Bible terms](https://berean.bible/terms.htm) dedicate the text to the public domain. The publisher appreciates attribution, which the app displays.

## Optional NET Bible feature

When NET is selected, the app requests the verse's chapter from the [official NET Bible API](https://labs.bible.org/api_web_service) and caches it locally. An Internet connection is needed for chapters not already cached. To create a local `nettext` Text-Fabric node feature for all N1904 verse nodes:

```powershell
python navigator/app.py --build-net-feature
```

The generated feature is `navigator/.cache/nettext.tf`. Restart the app after building it; it then reads NET text from the feature, including when offline. References that do not align between the N1904 and NET editions are reported and omitted from the feature. Both the chapter cache and feature file are ignored by Git.

The NET Bible is copyrighted. The [current NET Bible terms](https://netbible.com/copyright/) allow quotations in noncommercial Internet apps with a NET designation, link, and copyright acknowledgment. The app supplies these. The generated full-text feature is for local study and is not distributed with this repository. For other distribution or commercial use, consult the rights holder.

## Navigation

- Pick a book, chapter, and verse or use Previous/Next.
- Select any combination of verse links: `simlex`, `rarelemma`, `sharedphrase`, `simdomain`, `simwindow`, and `bestcross`.
- If `clausepar.tf` is present, its clause links are mapped to the verses containing those clauses and appear as another selectable similarity.
- **Any** ranks the union of selected edges; **All** requires every selected edge to connect the two verses. Each feature's score is divided by its strongest link from the current verse, then combined with the chosen weights. Missing links contribute zero in **Any**. Raw feature values remain visible on each result.
- `simwindow` links point to the first verse of a five-verse window. Open one to see its five-verse passage.
- The book panel uses `simbook` and opens the first verse of another book. `bestcross` links are directed in the source data; the app follows either direction to allow exploration.
- N1904 word glosses remain beneath individual Greek words. The separate BSB or NET line is a translation.

The feature files are sparse and thresholded. A verse with no results under **All** can still have links under **Any**. The app detects unavailable edge files and leaves them out of the controls.
