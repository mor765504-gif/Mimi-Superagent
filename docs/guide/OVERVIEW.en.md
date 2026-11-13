# Mimi · Using the workspace

> Current candidate: [scoped checks and known limitations](../PUBLICATION.md#current-candidate-and-known-limitations--当前候选与已知限制). The final combined source and Mac package are not frozen or accepted. Earlier results cover only the versions and journeys actually tested.

![Mimi](../../frontend/web/assets/mimi/default.png)

[Install, configure and open Mimi](../OPERATIONS.md#macos-mimi-preparation). Mimi starts its own pinned Hermes kernel and Core and opens the same workspace in the Mac app. Configure a provider and an existing workspace during first use; the app signs in locally. A separate Hermes service is not needed.

## Work with Mimi


<img src="../../frontend/web/assets/mimi/search.png" alt="Mimi" width="100">

**Conversation and research:** Open a conversation, ask a question and request search or source reading. Inspect the returned sources and citations. Network access and a configured provider are needed for online work.

<img src="../../frontend/web/assets/mimi/lit.png" alt="Mimi" width="100">

**Materials and memory:** Add or select material in the relevant workspace, then ask about it and inspect its source or revision. Identity, permissions and current availability govern access; a saved reference is not proof that its original is still accessible.

<img src="../../frontend/web/assets/mimi/workshop.png" alt="Mimi" width="100">

**Tasks and approvals:** Describe a goal in the conversation and inspect accepted tasks, progress, requests for information or approval, and returned results. Revisit the session to read its state. Approval alone is not an external delivery receipt.

<img src="../../frontend/web/assets/mimi/finance.png" alt="Mimi" width="100">

**Finance and meetings:** In Enterprise finance, select or import materials, inspect revisions and ask questions; export is JSON. In Enterprise meetings, open a transcript, review minutes and confirm an action when available. Live incremental transcription has not been established. In the previously observed candidate the finance original viewer had a failure; later work still requires combined acceptance.

<img src="../../frontend/web/assets/mimi/report.png" alt="Mimi" width="100">

**Daily work, connections and specialist work:** Use the relevant workspace entries for briefs, research, links, calendar, connections or workshop work. Configure external services before using them, check authorization at the action and inspect receipts. Availability varies by configuration and current candidate; Google and other real external integrations are not generally accepted by the controlled connection tests.

Queued means accepted, running requires activity, and needs-you indicates missing input or approval. Check the actual result and receipt; failure, partial and unknown states remain distinct. On the previously observed workspace empty tool bubbles and narrow-screen overlap remain failures; see the linked limitations for the remaining acceptance work.

## Data and maintenance

Selected material may be sent to configured models or tools. Ordinary encryption does not establish zero-access inference. The [operations guide](../OPERATIONS.md) covers provider changes, on-demand diagnosis, updates, same-home backup and restore, and optional tools. Cross-home or cross-user restore is unsupported. The Mac preparation app is ad hoc signed and not notarized; physical final-package acceptance is pending. The private repository and its old history remain private; any public source release uses a separately reviewed, independent sanitized export.
