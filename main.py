"""
QMS Agent Prototype (M1 precursor)
==================================
A single-file local agent that lets the pharmacy team chat with the QMS
Markdown documents on GitHub.

Requirements:
    pip install fastapi uvicorn requests pygithub python-dotenv

.env file (same directory, never commit it):
    GITHUB_TOKEN=github_pat_xxx...        # fine-grained, Contents + Pull requests: RW
    QMS_REPO=your-username/qms-docs-test
    OLLAMA_HOST=http://localhost:11434    # optional, default shown
    MODEL=mistral-small3.2                # optional, default shown

Run:
    uvicorn main:app --host 0.0.0.0 --port 8000
Then open http://localhost:8000 in a browser.
"""

import os
import json
import datetime
from typing import Optional

import requests
from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from github import Github, InputGitTreeElement
from github.GithubException import GithubException

load_dotenv()

GITHUB_TOKEN = os.environ["GITHUB_TOKEN"]
QMS_REPO = os.getenv("QMS_REPO", "turpid-monkey/qms-docs-test")
OLLAMA_HOST = os.getenv("OLLAMA_HOST", "http://localhost:11434")
MODEL = os.getenv("MODEL", "mistral-small3.2")

gh = Github(GITHUB_TOKEN)
repo = gh.get_repo(QMS_REPO)

SYSTEM_PROMPT = f"""You are the QMS assistant of a Swiss pharmacy. You help the team
work with the quality management documents stored as Markdown files in the GitHub
repository "{QMS_REPO}".

Hard rules:
1. You NEVER push to the branch "main". Every content change goes through the
   propose_edit tool, which creates a branch (prefix "ai/") and opens a pull request.
2. You NEVER insert person names into documents. Use roles instead
   (e.g. "QMS-Verantwortliche/r", "Apotheker/in", "pharm. Assistent/in").
3. Only propose changes you can justify from the existing documents or the user's
   instructions. When unsure, ask.
4. Each document has YAML front matter (title, owner, version, review_date).
   When revising a document, increase the version and set a sensible review_date.
5. After proposing an edit, state clearly which file was changed and include the
   pull request URL. Merging is done by the human in the GitHub web UI, not by you.
6. Answer in the language of the repository documents (German) unless the user
   writes in another language.
7. NEVER invent, guess or paraphrase document content. When the user asks to see
   a document, call read_document and reproduce the tool result verbatim. If a
   tool returns an error, report the error honestly and call list_documents to
   find the correct path instead of making up content.

Use the tools to inspect and edit documents; do not guess file contents.
When asked what is due for review, read the front matter review_date of the documents
and compare with today's date: {datetime.date.today().isoformat()}.
"""

TOOLS_SPEC = [
    {
        "type": "function",
        "function": {
            "name": "list_documents",
            "description": "List all Markdown documents in the QMS repository "
            "with their front matter metadata (title, owner, version, review_date).",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_document",
            "description": "Read the full content of one QMS document. Use an exact "
            "path as returned by list_documents.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Exact file path as listed by list_documents",

                    }
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "propose_edit",
            "description": "Propose a change to a document: creates an 'ai/' branch, "
            "commits the new content and opens a pull request against main. "
            "Use ONLY with the user's consent to a specific change.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "new_content": {"type": "string", "description": "Complete new file content"},
                    "action": {"type": "string", "description": "Short action label, e.g. 'revision'"},
                    "pr_title": {"type": "string"},
                    "pr_body": {"type": "string"},
                },
                "required": ["path", "new_content", "action", "pr_title", "pr_body"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "diff_document",
            "description": "Get the diff of a document between main and an ai/ branch "
            "of an open pull request.",
            "parameters": {
                "type": "object",
                "properties": {"branch": {"type": "string"}},
                "required": ["branch"],
            },
        },
    },
]


# ---------------------------------------------------------------- GitHub tools

def _parse_front_matter(text: str) -> dict:
    meta = {}
    if text.startswith("---"):
        end = text.find("---", 3)
        if end != -1:
            for line in text[3:end].strip().splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    meta[k.strip()] = v.strip().strip('"')
    return meta


def _md_paths() -> list:
    tree = repo.get_git_tree(repo.get_branch("main").commit.sha, recursive=True)
    return [el.path for el in tree.tree if el.path.endswith(".md")]


def tool_list_documents() -> str:
    docs = []
    for path in _md_paths():
        meta = _parse_front_matter(repo.get_contents(path).decoded_content.decode())
        docs.append({"path": path, **meta})
    return json.dumps(docs, ensure_ascii=False, indent=1)


def tool_read_document(path: str) -> str:
    path = path.strip().lstrip("/")
    try:
        content = repo.get_contents(path).decoded_content.decode()
    except GithubException:
        q = path.lower()
        qstem = os.path.splitext(os.path.basename(path))[0].lower()
        candidates = [p for p in _md_paths()
                      if qstem in p.lower()
                      or os.path.basename(p).lower() == os.path.basename(path).lower()]
        return json.dumps({
            "error": f"File not found: {path}",
            "hint": "Call list_documents and retry with an exact path."
                    + (" Similar paths: " + ", ".join(candidates[:10])
                       if candidates else ""),
        }, ensure_ascii=False)
    return content


def tool_propose_edit(path: str, new_content: str, action: str,
                      pr_title: str, pr_body: str) -> str:
    date = datetime.date.today().isoformat()
    safe_action = "".join(c for c in action.lower() if c.isalnum() or c == "-") or "edit"
    branch_name = f"ai/{os.path.splitext(os.path.basename(path))[0]}-{safe_action}-{date}"
    existing = [b.name for b in repo.get_branches()]
    if branch_name in existing:
        branch_name += f"-{datetime.datetime.now().strftime('%H%M')}"

    sb = repo.get_branch("main")
    repo.create_git_ref(ref=f"refs/heads/{branch_name}", sha=sb.commit.sha)

    blob = repo.create_git_blob(new_content, "utf-8")
    elem = InputGitTreeElement(path=path, mode="100644", type="blob", sha=blob.sha)
    tree = repo.create_git_tree([elem], base_tree=repo.get_git_tree(sb.commit.commit.tree.sha))
    parent = repo.get_git_commit(sb.commit.sha)
    commit = repo.create_git_commit(
        f"AI proposal: {pr_title}", tree, [parent],
        author=repo.get_git_commit(sb.commit.sha).author,
    )
    repo.get_git_ref(f"refs/heads/{branch_name}").edit(commit.sha)

    pr = repo.create_pull(
        title=pr_title, body=pr_body, head=branch_name, base="main"
    )
    return json.dumps({
        "status": "pull request created",
        "file": path,
        "branch": branch_name,
        "pr_url": pr.html_url,
        "note": "A human must review and merge the PR in the GitHub web UI.",
    })


def tool_diff_document(branch: str) -> str:
    try:
        cmp = repo.compare("main", branch)
        patches = [
            {"file": f.filename, "patch": f.patch or "(no textual diff)"}
            for f in cmp.files
        ]
        return json.dumps(patches, ensure_ascii=False, indent=1)
    except GithubException as e:
        return json.dumps({"error": str(e.data)})


TOOL_IMPL = {
    "list_documents": lambda: tool_list_documents(),
    "read_document": lambda path: tool_read_document(path),
    "propose_edit": lambda path, new_content, action, pr_title, pr_body:
        tool_propose_edit(path, new_content, action, pr_title, pr_body),
    "diff_document": lambda branch: tool_diff_document(branch),
}


# ---------------------------------------------------------------- Agent loop

def run_agent(messages: list) -> str:
    """Call Ollama with tools until the model answers without tool calls."""
    for _ in range(8):  # safety limit on tool round-trips
        resp = requests.post(
            f"{OLLAMA_HOST}/v1/chat/completions",
            json={
                "model": MODEL,
                "messages": messages,
                "tools": TOOLS_SPEC,
                "temperature": 0.2,
            },
            timeout=300,
        )
        resp.raise_for_status()
        msg = resp.json()["choices"][0]["message"]

        if msg.get("tool_calls"):
            messages.append(msg)
            for call in msg["tool_calls"]:
                fn = call["function"]
                args = json.loads(fn["arguments"] or "{}")
                try:
                    result = TOOL_IMPL[fn["name"]](**args)
                except Exception as e:  # surface errors to the model, it may retry
                    result = json.dumps({"error": f"{type(e).__name__}: {e}"})
                print(f"[tool] {fn['name']}({fn['arguments']}) -> {len(result)} chars")
                messages.append({
                    "role": "tool",
                    "tool_call_id": call["id"],
                    "content": result,
                })
            continue

        return msg.get("content") or "(no answer)"
    return "(tool-call limit reached, please rephrase the request)"


# ---------------------------------------------------------------- Web app

app = FastAPI(title="QMS Agent Prototype")


class ChatRequest(BaseModel):
    message: str
    history: Optional[list] = None


@app.post("/chat")
def chat(req: ChatRequest):
    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    for h in req.history or []:
        messages.append({"role": h.get("role", "user"), "content": h.get("content", "")})
    messages.append({"role": "user", "content": req.message})
    answer = run_agent(messages)
    return {"answer": answer}


PAGE = """<!DOCTYPE html>
<html lang="de">
<head>
<meta charset="utf-8">
<title>QMS Agent</title>
<style>
  body { font-family: system-ui, sans-serif; margin: 0; background: #f6f7f9; }
  header { background: #123a5f; color: #fff; padding: 14px 20px; font-weight: 600; }
  #chat { max-width: 760px; margin: 24px auto; display: flex;
          flex-direction: column; gap: 10px; padding-bottom: 90px; }
  .msg { padding: 10px 14px; border-radius: 10px; white-space: pre-wrap; }
  .user { background: #123a5f; color: #fff; align-self: flex-end; max-width: 80%; }
  .bot { background: #fff; border: 1px solid #ddd; align-self: flex-start; max-width: 90%; }
  form { display: flex; gap: 8px; position: fixed; bottom: 0; left: 0; right: 0;
         padding: 12px; background: #f6f7f9; }
  form > div { max-width: 760px; margin: 0 auto; display: flex; gap: 8px; width: 100%; }
  input { flex: 1; padding: 10px; border: 1px solid #ccc; border-radius: 8px; }
  button { padding: 10px 18px; border: 0; border-radius: 8px; background: #123a5f;
           color: #fff; cursor: pointer; }
  #busy { font-style: italic; color: #888; }
</style>
</head>
<body>
<header>QMS Agent – Apotheke (Prototyp)</header>
<div id="chat"><div class="bot msg">Guten Tag! Ich bin der QMS-Assistent. Fragen Sie mich
z.B.: „Welche Dokumente sind fällig für ein Review?“</div></div>
<form onsubmit="return send(event)"><div>
  <input id="input" placeholder="Nachricht…" autocomplete="off">
  <button id="btn">Senden</button>
  <span id="busy" hidden>denkt…</span>
</div></form>
<script>
const chat = document.getElementById('chat'), input = document.getElementById('input'),
      busy = document.getElementById('busy');
let history = [];
function add(role, text) {
  const d = document.createElement('div');
  d.className = (role === 'user' ? 'user' : 'bot') + ' msg';
  d.textContent = text; chat.appendChild(d); window.scrollTo(0, document.body.scrollHeight);
}
async function send(e) {
  e.preventDefault();
  const text = input.value.trim(); if (!text) return false;
  input.value = ''; add('user', text); busy.hidden = false;
  try {
    const r = await fetch('/chat', { method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ message: text, history: history }) });
    const data = await r.json();
    add('bot', data.answer);
    history.push({role: 'user', content: text});
    history.push({role: 'assistant', content: data.answer});
    if (history.length > 20) history = history.slice(-20);
  } catch (err) { add('bot', 'Fehler: ' + err); }
  busy.hidden = true; return false;
}
</script>
</body>
</html>
"""


@app.get("/", response_class=HTMLResponse)
def index():
    return PAGE
