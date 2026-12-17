# Sentinel Vision application checklist

## Image upload and evidence details

- [ ] Upload one still image and preview the original.
- [ ] Show a clear error for an unsupported or unreadable file.
- [ ] Assign a unique evidence ID and record the original filename and intake time.
- [ ] Compute SHA-256 from the raw uploaded file before decoding. Preserve the original bytes and run the screening checks on a working copy.
- [ ] Read EXIF from the original file before processing and log when none is found. Display the Evidence ID, original SHA-256, and EXIF status in the review UI.
- [ ] Flag metadata issues for review, such as a missing camera model, an editing-software tag, or conflicting dates.

## Screening pipeline

- [ ] Run the three pretrained classifiers named in the proposal (dima806 ViT, Deep-Fake-Detector-v2, and AI-vs-Deepfake-vs-Real SigLIP2) on the full image, face crop, and mirrored image. Use the proposed OpenCV Haar face detector with a 45% crop margin when a face is found.
- [ ] Map the model outputs to a common set of scores and track each model’s vote. Start with the proposed model weights (0.45 / 0.35 / 0.20) and full / face / mirrored weights (0.50 / 0.30 / 0.20).
- [ ] Run ELA at JPEG quality 90, face-versus-background blur-residual analysis, and an FFT frequency-spectrum check on the working copy. Treat the proposed 92% ensemble / 8% diagnostics split as the starting configuration for evaluation.

## Analysis results

- [ ] Show the original beside the ELA and blur-residual overlays, and make the FFT visualization available.
- [ ] Display each model’s score separately and show whether the models agree.
- [ ] Display one triage outcome: **No strong signal**, **Inconclusive**, or **Flag for review**.
- [ ] Explain the outcome in plain language and identify conflicting or unavailable signals.
- [ ] Return **Inconclusive** when models disagree, a required model or signal fails, or confidence is low. Check that low-confidence recompressed images reach this outcome.
- [ ] Use evidence-based labels throughout the interface and report. Call the blur-derived view **noise residual analysis** and remove claims of verified authenticity, calibrated confidence, or specific generator attribution.

## Analyst review

- [ ] Offer the proposal’s reviewer decisions: **Refer to Lab**, **No Further Action**, and **Need More Info**.
- [ ] Provide a notes field for the analyst’s rationale and a **Save Decision** control.
- [ ] Save the decision and rationale in the report tied to the Evidence ID and original SHA-256.

## Evidence report

- [ ] Export a separate JSON report for each scan, linked to its evidence item.
- [ ] Include the evidence ID, original filename, intake time, original SHA-256 hash, available metadata and consistency flags, analysis signals, triage outcome, decision, and notes.
- [ ] Keep earlier reports available when another image is scanned.

## Local operation

- [ ] Run the demo locally with public sharing disabled and process demo evidence locally.
- [ ] Cache all three model weights and the demo samples locally before check-in. Rehearse the full demo with the network disabled.
- [ ] Use a GPU when available and fall back automatically to CPU. Measure per-image runtime on CPU and report it to the jury.

## Finale evaluation and handoff

- [ ] Target 50 labelled images, with 10 each across genuine consent-backed photos, genuine messaging-app recompressions, team-created face swaps or splices using consent-backed photos, team-generated or open-licensed synthetic images, and difficult inputs such as low light, small or absent faces, and screenshots.
- [ ] Test and tune the three-tier cutoffs and proposed fusion weights using labelled examples. Record the settings used and report measured results separately from expected benefits.
- [ ] Compare the three-model ensemble with diagnostics against the dima806 ViT baseline on identical labelled images. Record correct flags, false alarms, misses, inconclusive results, and time per image for each configuration. Time the reviewer’s end-to-end decision as well.
- [ ] Rehearse one original image from intake through a saved reviewer decision. Prepare one observed correct flag and one actual false alarm from testing, with diagnostic views and analyst notes. If testing produces no false alarm, record that result and disclose it during the demo.
- [ ] Use only synthetic or consent-backed samples. Keep real case data and personal information out of the slides, repository, and cloud. Log dataset sources, permissions, and licences for the handoff.
- [ ] Confirm organizer rules for pre-built code and pretrained weights or downloads. Credit all external models and libraries, identify the team’s integration work, and document model limitations and the evaluation status of the fusion weights.

## After the finale

- [ ] Upload a case folder or ZIP and review its images as a batch.
- [ ] Analyse video frames as evidence items and link findings to the source video and frame timestamp.
- [ ] Optional: Show a case timeline using available EXIF dates and video timestamps.

[Build plan](BUILD-PLAN.md) · [Phase 1 proposal, slides 3–7](Sentinel%20Vision%20-%20Phase%201%20Proposal.pdf) · [Theme alignment review](Sentinel%20Vision%20%20Theme%20Alignment%20Review.pdf)
