# The screening checks

What each check does, where its cutoffs come from, how it did on practice photos, and the licences of the models.
Engine version 0.2.0, frozen on 23 Dec 2026.

## The checks

| Check | Question | Models | Low below | Signal from |
|---|---|---|---|---|
| AI-made photo | Was the whole photo made by AI? | Smaug AI image detector and Community Forensics; the higher value counts | 0.50 | 0.90 |
| Face swap | Was a face swapped or altered? | GenD, on each face of at least 96 px, up to 5; the highest value counts | 0.65 | 0.80 |
| Edited area | Was an area added, removed or repainted? | TruFor, which also draws a map of possible edited areas | 0.70 | 0.90 |

A value between the two cutoffs is Uncertain. Values run from 0 to 1 on each model's own scale. They are not
probabilities and cannot be compared between checks.

## The outcome, in this order

1. A needed model fails: the photo is **Failed**, with no outcome. TruFor is optional, so without it the edit check only
   reads "Not checked".
2. The photo is heavily compressed, or very blurred, dark or flat: **Inconclusive**. The reason names a check that still
   gave a signal.
3. Any check gives a signal: **Flag for Review**.
4. Any check is Uncertain: **Inconclusive**.
5. Otherwise: **No Strong Signal**. The reason lists what was not checked, including faces that were too small.

Checks are never averaged, because a face-swap signal should not be cancelled by a model that looks for AI-made scenes.
A photo with no face can still be flagged or get No Strong Signal; only the face check is skipped.

## How the cutoffs were chosen

Public photos were split into a development half and a held-back half. Cutoffs were chosen on the development half only.
Test photos supplied for the project were not used.

| Source | Used for |
|---|---|
| NTIRE 2026 robust AI-image detection, training part | AI-made and real photos from the open web |
| OpenFake, Reddit and core parts | AI-made and real photos |
| DeepFakeFace | Real faces, swapped faces and AI-repainted faces |
| Celeb-DF frames | Swapped faces from videos, and real frames |
| WIDER FACE and FFHQ | Real photos of crowds, events and portraits, for false alarms |
| Edits made for this test | Pasted, copied and removed areas in real photos |

Choices made on the development half:

- **Either AI-photo model is enough.** This flagged 43 of 45 AI-made photos and 3 of 64 real ones. Averaging the two, with
  a cutoff of 0.65, flagged 41 and 2, and found fewer AI-repainted faces (9 of 20 instead of 13).
- **Faces under 96 px are not checked.** Small real faces caused most of the face check's false alarms.
- **Heavy compression means JPEG tables with a mean of 45 or more**, about quality 60 and lower. Bits per pixel used to
  count too, but it also made 37 ordinary practice photos Inconclusive, 17 of them AI-made Reddit photos. It is now only a note.
  A PNG or WebP made from a heavily compressed photo cannot be recognised this way.

## Results on the held-back half

The complete engine, on 234 photos:

| Photos | Flag for Review | Inconclusive | No Strong Signal |
|---|---|---|---|
| 36 fully AI-made | 33 | 1 | 2 |
| 24 with a swapped face | 14 | 3 | 7 |
| 12 with an AI-repainted face | 8 | 1 | 3 |
| 18 with a pasted, copied or removed area | 8 | 5 | 5 |
| **90 fakes in total** | **63** | **10** | **17** |
| **86 real photos** | **5** | **9** | **72** |
| 31 fakes, forwarded-style copy | 20 | 7 | 4 |
| 27 real photos, forwarded-style copy | 0 | 4 | 23 |

A forwarded-style copy is resized to 1600 px and saved again at JPEG quality 75. Heavier copies (1280 px, quality 60)
always come out Inconclusive.

**These counts are not an accuracy claim:**

- The groups are small, and real casework will look different.
- The held-back half was run a second time after two changes. The first run, with a more compressed copy of GenD,
  flagged 64 fakes and 8 real photos. GenD was then replaced with a more exact copy, which had been compared on
  development faces, and photos above 24 megapixels were accepted. No cutoff was changed.
- The practice edits are simple. Careful edits are harder to find.
- Many missed face swaps had a face under 96 px.

On a laptop with an Intel i5-10210U and 8 GB of memory, a photo took about 18 seconds (33 at most). The models used about
2 GB of memory.

## Not covered

Staged scenes, false captions, hidden AI watermarks such as SynthID, small or careful edits, and new AI tools. No check can
show that a photo is real. ELA, noise and frequency views are for looking only.

## Models and licences

| Model | Licence | In this repo |
|---|---|---|
| [Smaug AI image detector](https://huggingface.co/abacusai/Smaug-AI-Image-Detector), Abacus.AI, based on Google's EmbeddingGemma 2 | Apache 2.0 for both | No. Made with `tools/convert_models.py`, 302 MB |
| [Community Forensics, frontier version](https://huggingface.co/Thermostatic/community-forensics-frontier-detector-2026-08), based on OwensLab's model | MIT | No. Downloaded by `prepare_models.py`, 42 MB |
| [GenD, CLIP ViT-L/14](https://huggingface.co/yermandy/GenD_CLIP_L_14) | MIT | No. Made with `tools/convert_models.py`, 345 MB |
| [TruFor](https://github.com/grip-unina/TruFor) | **Non-profit use only** | No. Made with `tools/convert_trufor.py`, 276 MB |
| [YuNet face detector](https://huggingface.co/opencv/face_detection_yunet), OpenCV | See its page | No. Downloaded by `prepare_models.py` |

**TruFor** is copyright (c) 2023 Image Processing Research Group of University Federico II of Naples (GRIP-UNINA). Its
[licence](https://www.grip.unina.it/download/LICENSE_OPEN.txt) allows only informational and non-profit use, and asks that
its notices are kept and the authors are named when results are published: F. Guillaro, D. Cozzolino, A. Sud, N. Dufour
and L. Verdoliva, "TruFor: Leveraging all-round clues for trustworthy image forgery detection and localization", CVPR 2023.
For any other use, set `SENTINEL_TRUFOR=0`; results then say that edits were not checked.

SwinV2 and SigLIP2, used by engine 0.1.0, no longer vote. In a partial practice run SigLIP2 called almost every full photo
fake. Results saved by 0.1.0 still open as they were.
