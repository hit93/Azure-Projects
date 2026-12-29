# NorthPeak Resolve — Multimodal AI Support Desk

Welcome to the interactive **Governed Multi-Agent Support Desk** (Phases 1–6: Guardrails, RAG, Deterministic Policy Engine, Vision & Content Understanding Intake, and Audit Logging).

### How to Test Different Customers, Files & Rules:
* **Attach a Photo or PDF Receipt (Phase 6):** Click the paperclip icon to upload a `.jpg`, `.png`, `.webp`, or `.pdf` alongside your message.
  * Example: switch to `/email dev@example.com`, attach a photo of gloves/label, and ask *"The gloves in O-1011 are the wrong size, I ordered M and got S."*
* **Default customer** is **`anna@example.com`** (owns orders `O-1001`, `O-1002`, `O-1010`).
* **Switch sender anytime** using **`/email <address>`**:
  * `/email dev@example.com` — Test **Photo & Label Replacement (`TK-02` / `TK-02b`)** on `O-1011` and **Damage Photo (`TK-20`)** on `O-1005`.
  * `/email ben@example.com` — Test **Ownership Gate (`GR2`)** on `O-1001`, or **90-day refund velocity (`RF4`)** on `O-1012`.
  * `/email femke@example.nl` — Test **Dutch language & Duplicate Billing (`BL1` / `TR3`)** on `O-1007`.
  * `/email carla@example.com` — Test **Fraud Flag Escalation (`RF5`)** on `O-1004`.
* **Unclear requests ask first:** Try `"Hi, the trail socks from order O-1001 don't fit anymore"` or `"is there any option to change the size"` to see `REQUEST_INFO` without triggering human review or moving money.
* Use **`/reset`** to restore the mock CSV database. Click any starter card below or type your own ticket!

