# Five-minute walkthrough

1. Start the [local Docker demo](../README.md#try-it-locally), or watch the [short recording](media/ai-code-review-demo.mp4) first.
2. Sign in to the dashboard. Select **New review → Load example → Run review**. Watch the queued run complete, then open its supporting evidence. Point out the demo label: this sample uses a deterministic rule.
3. Open the [architecture diagram](architecture.md). Trace how an accepted job reaches the worker, and how the worker validates added-line locations. Explain the opt-in posting path and what **Recheck GitHub** does when a comment might already have landed.
4. For the history of actual model use, open the [release evidence](release-status.md). The earlier live App run and the currently tested workflow have different evidence. Keep the private test repository and credentials out of a public walkthrough.
5. Show the [evaluation protocol](evaluation.md). The repository distinguishes agreement on a line location from a human judgment of whether the reviewer explained the actual defect. The six-case pilot does not measure general accuracy.
