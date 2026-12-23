"""Makes `outfit_refs.npz` — what Identify Outfits (outfits.py) compares pictures with — from the reference photos.

    python3 mac/make_outfit_refs.py <photos folder> [--text <CLIP text_model.onnx> <tokenizer.json>]

`<photos folder>` holds the photos of `outfit_refs_sources.json` as "<flickr id>.jpg" (≈1024 px; each entry's
`page` is where it is, credited there) or under an entry's own `file` name (the owner's examples); the photos
themselves aren't in the repository. An entry's `variant` ("blue and gold", "scalloped blue"…) is kept as a note,
so a finding can say which version of the outfit it is most like.
Each is read exactly as the app reads a photo (`outfits.features_of`: the whole picture and the bodies in it) and
kept as numbers with its hand-given label: an outfit's key, or "other" (the tour's other outfits, dancers, crowds).

`--text` embeds `outfits.PROMPTS` with CLIP's text half (the `tokenizers` package is needed for it — only here,
never on the Mac); without it the words already in the file are kept. Run it again after changing the prompts or
the sources, and measure again (docs/feature-notes.md §6cg) before shipping the file.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import outfits  # noqa: E402


def text_rows(model: str, tokenizer: str) -> tuple[np.ndarray, list[str]]:
    import onnxruntime as ort
    from tokenizers import Tokenizer
    tok = Tokenizer.from_file(tokenizer)
    s = ort.InferenceSession(model, providers=["CPUExecutionProvider"])
    rows, keys = [], []
    for key, prompts in outfits.PROMPTS.items():
        for p in prompts:
            ids = tok.encode(p).ids[:77]
            ids = ids + [0] * (77 - len(ids))
            e = s.run(None, {s.get_inputs()[0].name: np.array([ids], np.int64)})[0][0]
            rows.append(e / np.linalg.norm(e))
            keys.append(key)
    return np.array(rows, np.float32), keys


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    photos = Path(argv[0])
    sources = json.loads((HERE / "outfit_refs_sources.json").read_text(encoding="utf-8"))
    vectors, labels, whole, notes, src_ids, missing = [], [], [], [], [], 0
    for i, s in enumerate(sources["photos"]):
        path = photos / (s.get("file") or f"{s['id']}.jpg")
        if not path.is_file():
            missing += 1
            continue
        f = outfits.features_of(outfits.open_upright(str(path)))
        vectors.append(f.whole)
        labels.append(s["label"])
        whole.append(True)
        notes.append(s.get("variant") or "")
        src_ids.append(str(s["id"]))
        for c in f.crops:
            vectors.append(c)
            labels.append(s["label"])
            whole.append(False)
            notes.append(s.get("variant") or "")
            src_ids.append(str(s["id"]))
        if i % 50 == 0:
            print(f"{i} of {len(sources['photos'])}…", flush=True)
    out = outfits.refs_path()
    if "--text" in argv:
        j = argv.index("--text")
        text, keys = text_rows(argv[j + 1], argv[j + 2])
    else:
        old = np.load(str(out), allow_pickle=False)
        text, keys = old["text"], [str(k) for k in old["text_keys"]]
    np.savez_compressed(str(out), vectors=np.array(vectors, np.float16), labels=np.array(labels), whole=np.array(whole),
                        notes=np.array(notes), sources=np.array(src_ids),
                        text=np.array(text, np.float16), text_keys=np.array(keys), version=np.array(outfits.VERSION))
    counts = {k: sum(1 for lab, w in zip(labels, whole) if lab == k and w) for k in sorted(set(labels))}
    print(f"{out.name}: {len(labels)} rows from {sum(whole)} photos {counts}; {missing} photos missing; "
          f"{os.path.getsize(out) / 1e6:.1f} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
