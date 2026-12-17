# Sentinel Vision build plan

**Surakshit Bharat Innovation Challenge · 22–23 December 2026**

**Goal.** Help an investigator decide whether a submitted image warrants closer review. The demo starts with one original image and ends with a saved, traceable reviewer decision.

**Demo workflow.** Upload one image → assign an evidence ID and hash the original bytes → show the original beside the diagnostic views → display **No strong signal**, **Inconclusive**, or **Flag for review** → record whether the analyst accepts, dismisses, or defers the finding, with notes → export a JSON report for that evidence item.

| Workstream | Deliverable | Owner |
|---|---|---|
| Evidence intake and export | Preserve the original bytes, read available metadata before processing, and export a separate report with the evidence ID, filename, SHA-256 hash, signals, and reviewer decision. | Assign at kickoff |
| Scoring and uncertainty | Show available model and diagnostic signals. Return **Inconclusive** if models disagree or required signals are unavailable. | Assign at kickoff |
| Analyst review | Show the original beside the diagnostics and save the analyst’s decision and notes with the evidence ID. | Assign at kickoff |
| Testing and demo | Log sample sources and permissions, expected results, and observed outcomes. Prepare local run steps, model and library credits, and a backup demo. | Assign at kickoff |

**Build order.** Connect intake, review, and export for one sample first. Then add uncertainty handling and run labelled tests. Rehearse the local demo after the workflow passes the checks below. Defer batch uploads and video handling until the single-image workflow is ready.

**Definition of done**

- The exported SHA-256 matches an independent hash of the original file. Scanning a second image leaves the first report available.
- The report ties the signals, outcome, reviewer decision, and notes to the same evidence ID. Model disagreement or failure produces **Inconclusive**.
- A labelled synthetic or permissioned test set includes clean and manipulated images and a noisy input or simulated model failure. The log records correct flags, false alarms, misses, and inconclusive outcomes.
- A teammate can run the demo locally and walk the jury from upload to saved review. The pitch shows a correct flag and a false alarm from testing if observed, and explains the prototype’s limits.

**At kickoff.** Assign the owners and check the shortlist instructions for what existing code the team can use and what files the organizers require.

[Team briefing](Sentinel%20Vision%20-%20Team%20Briefing.pdf) · [Student participant guidelines](../hackathon-reference/Student%20Participant%20Guidelines.pdf)
