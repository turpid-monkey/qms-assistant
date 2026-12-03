# qms-assistant

Local AI assistant for a Swiss pharmacy. This repository contains the **QMS agent prototype** (milestone M1 precursor): a self-contained Python application that lets the pharmacy team work conversationally with the quality management (QMS) documents stored as Markdown files in a GitHub repository.

## How it works

```
Browser chat UI  <->  FastAPI (main.py)  <->  Ollama (local LLM)
                                  |
                                  +--> GitHub QMS repo (Markdown, PR-based changes)
```

- The LLM runs **locally via Ollama** (e.g. `mistral-small3.2`). No data leaves the local network.
- The agent offers the LLM four tools: `list_documents`, `read_document`, `propose_edit`, `diff_document`.
- Every content change is committed to an `ai/…` branch and opened as a **pull request**. The agent never pushes to `main`; merging is done by a human in the GitHub web UI.
- The agent never inserts person names into documents; roles are used instead.

## Files

| File | Purpose |
|---|---|
| `main.py` | The complete prototype: FastAPI server, GitHub tools, agent loop, embedded chat UI |

## Setup

1. Install [Ollama](https://ollama.com) and pull a tool-capable model:

   ```bash
   ollama pull mistral-small3.2
   ```

2. Install Python dependencies:

   ```bash
   pip install fastapi uvicorn requests pygithub python-dotenv
   ```

3. Create a fine-grained GitHub personal access token (scopes: only the QMS docs repository; permissions: Contents read/write, Pull requests read/write).

4. Create a `.env` file next to `main.py` (never commit it):

   ```
   GITHUB_TOKEN=github_pat_xxx...
   QMS_REPO=your-username/qms-docs-test
   OLLAMA_HOST=http://localhost:11434
   MODEL=mistral-small3.2
   ```

5. Run:

   ```bash
   uvicorn main:app --host 0.0.0.0 --port 8000
   ```

6. Open <http://localhost:8000> in a browser.

## Example prompts

- "Welche Dokumente sind fällig für ein Review?"
- "Entwirf eine Revision von SOP-003, die die neuen Rückraum-Prozesse berücksichtigt."
- "Zeig mir den Diff des offenen AI-Vorschlags."

## Safety rules (enforced by system prompt and repo design)

1. No direct pushes to `main` (additionally protect `main` in the repo settings).
2. No person names in documents; roles instead.
3. Every AI-proposed change is a pull request requiring human review and merge.
4. On revisions, the agent bumps `version` and sets a new `review_date` in the front matter.

## Roadmap

This prototype is the precursor of milestone M1 of the local pharmacy AI assistant. Later milestones: M2 inventory integration (generic nightly CSV import into PostgreSQL), M3 task management, M4 prescription validation assistance.

## License

Private project of the pharmacy; not for distribution.
