# Sentinel Vision Phase 1 workflow

**Scenario.** A district cyber-cell analyst screens one still image locally and records whether to refer it for forensic examination.

```mermaid
flowchart TD
    Upload["Upload one original still image"] --> Valid{"Can the file be read?"}
    Valid -->|No| Retry["Show upload error"]
    Retry --> Upload
    Valid -->|Yes| Intake["Assign evidence ID, hash original bytes, and read EXIF"]
    Intake --> Screen["Screen a working copy with three models and image diagnostics"]
    Screen --> Uncertain{"Disagreement, missing signal,<br/>or score in the uncertainty range?"}
    Uncertain -->|Yes| Inconclusive["Inconclusive"]
    Uncertain -->|No| Cutoff{"At or above the review cutoff?"}
    Cutoff -->|Yes| Flag["Flag for review"]
    Cutoff -->|No| Low["No strong signal"]
    Inconclusive --> Inspect["Analyst compares the original, diagnostic views, and model scores"]
    Flag --> Inspect
    Low --> Inspect
    Inspect --> Decision["Select Refer to Lab, No Further Action, or Need More Info"]
    Decision --> Notes["Save the decision and written rationale"]
    Notes --> Report["Export a per-scan JSON report linked to the evidence ID and SHA-256"]
```

- **Intake.** Retain the original filename and bytes. Record EXIF as unavailable if it is absent.
- **Screening views.** Score the full image, mirrored image, and face crop when available. Show ELA, blur-residual, and FFT diagnostics. Final score cutoffs are a testing decision.
- **Report.** Include the original filename and hash, available metadata, model scores, screening outcome, and analyst decision with rationale.
- **Finale scope.** Run the single-image workflow offline for the demo. Batch uploads and video frames are planned after the finale.

[Phase 1 proposal, slides 3–5](Sentinel%20Vision%20-%20Phase%201%20Proposal.pdf) · [Application checklist](APPLICATION-CHECKLIST.md)
