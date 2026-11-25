# Booru Manager: what is left

## Needs you (blocking or unverified)
- [ ] Test on screen, then report what is off: Duplicates (Space hold-to-swap, red smaller values, Site row), Tags (sort and type dropdowns, autocomplete, push, fetch), Tagger (grid, selection, panel, AI, model choice, big viewer).
- [ ] Thumb mouse buttons: press one on the Artists page, then send `mouse_nav_debug.txt`.
- [ ] Should the Artists back button step through the inner screens (list, detail, form)? Not answered yet.
- [ ] Check the artist push on the real server (403 fix) and the new tag push (types, synonyms, implications, wiki).
- [ ] Optional: allow a read-only probe of the empty server to confirm the tag endpoints.
- [ ] Tagger: download an AI model once (Z3D about 390 MB, WD SwinV2 v3 about 467 MB; pick it in the Tag Media settings), then check suggestion quality. Preprocessing follows the model's published demo and is untested on the real model.
- [ ] `pip install -r requirements.txt` (adds numpy and onnxruntime).

## Duplicates (paused after step 4a)
- [ ] 4b: video comparison UI (time slider, both videos at the same moment, zoom and pan), video previews in the list, "Videos" scan toggle.
- [ ] 4c: opt-in "Deep scan" for trimmed or re-cut videos of different lengths.
- [ ] 4d: audio (wav/mp3): fingerprint, matching, compare view.
- [ ] Upload videos from the Uploader (later).

## Tags
- [ ] Remote delete confirmation showing the post count, and remote revert (the standard API cannot delete tags, so this needs a decision).
- [ ] Tag rename is not pushed as a rename (standard API has none).
- [ ] Artist names: decide whether lowercase/underscore normalization is sent to the remote.

## Tagger
- [ ] Remember preferences: last folder, confidence level, "known tags only".
- [ ] Optional: separate confidence for character/copyright tags; merge several models.
- [ ] Videos in the Tagger (images only for now).
- [ ] Redo (only undo exists).
- [ ] Remove the old `ui/tag_media_tab.py` once the new one is confirmed.

## Artists
- [ ] Richer list: sort and filter, A-Z jump, keyboard navigation.

## App shell
- [ ] Plug the old tabs into the new shell without scrollbars: Downloader, Uploader, Fic Tracker.
  - The Uploader's skip of flagged duplicates only works once it is plugged in.
- [ ] Pools, Sets, Posts Relationship pages (placeholders for now).

## Done recently
- Tagger: model choice in the settings (Z3D, WD v3, custom ONNX) and a big viewer (zoom, pan, step through images).
- Duplicates detail: Space (hold) swaps the two images, focus fix so shortcuts work, smaller size/resolution/aspect in red, Site row.

## Housekeeping
- [ ] Nothing from this session is committed or pushed (you asked for no git beyond pulling). Commit the delivered files yourself when ready.
