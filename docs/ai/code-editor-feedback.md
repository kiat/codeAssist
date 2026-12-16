# Code Editor + Student-Facing AI Feedback

> Moved from `docs/code_editor.md` into the AI docs folder, since this is the student-facing side of the AI feature: where AI feedback and the controlled AI prompt panel surface for a student, alongside the file-upload path. General editor mechanics (autosave, version history) are included since they share the same page and backend routes.

## Overview

The Code Editor feature lets students write, run, and submit code directly in the browser, as an alternative to uploading files. It is a VS Code-style multi-file workspace (Monaco, the VS Code editor) with a file explorer and tabs, the controlled AI prompt panel, version history with auto-save, and a Run button for output/test results.

Students get AI feedback on their work through **two different surfaces**, both backed by the same `ai_feedback/integration.py` pipeline described in `architecture.md`:

- **Submission feedback** — after `/submit_code` (code editor) or `/upload_submission` (file upload) finishes autograding, `async_get_ai_feedback` runs in the background and writes structured JSON feedback (`insights` + line `annotations`) onto the submission, shown on the results page.
- **Controlled AI prompt panel** — only available in the code editor (there's no AI panel UI for uploaded files). Students select instructor-enabled prompts or trigger fixed feedback actions; there is no free-text student chat box in the current React panel. The backend route is still `/ai_chat` and keeps memory of the last 20 messages (see `architecture.md`).

## Architecture

```
┌──────────────────────────────────────────────────────────┐
│                    Frontend (React)                       │
│                                                          │
│  ┌─────────────────────┐  ┌────────────────────────────┐ │
│  │   Workspace (left)   │  │   AIChatPanel (right)      │ │
│  │   - Monaco, files    │  │   - Prompt panel, memory   │ │
│  │   - Auto-save (30s)  │  │   - Code review & hints    │ │
│  │   - Run / Submit     │  │                            │ │
│  └──────────┬──────────┘  └────────────┬───────────────┘ │
│             │                           │                 │
│  ┌──────────▼───────────────────────────▼───────────────┐ │
│  │              VersionHistoryModal                      │ │
│  │              (manual saves + latest auto-save)        │ │
│  └──────────────────────────────────────────────────────┘ │
└──────────────────────────┬───────────────────────────────┘
                           │ HTTP API
┌──────────────────────────▼───────────────────────────────┐
│                    Backend (Flask)                        │
│                                                          │
│  /save_code_draft    — Save a draft (auto or manual)     │
│  /get_code_drafts    — List drafts (condensed option)    │
│  /get_latest_draft   — Fetch most recent draft           │
│  /run_code           — Execute code, return output       │
│  /submit_code        — Submit for grading + AI feedback  │
│  /ai_chat            — Chat with AI about current code   │
└──────────────────────────────────────────────────────────┘
```

## Key Components

| Component | Role |
|---|---|
| `frontend/src/pages/codeEditor/index.js` | Page at `/codeEditor/:assignmentId`; left panel editor, right panel controlled AI prompt panel; auto-saves every 30s |
| `frontend/src/components/workspace/Workspace.js` | Toolbar (Save/Submit/Run/Feedback/History), save status, file explorer, tabs and the editor |
| `frontend/src/components/workspace/FileExplorer.js`, `EditorTabs.js`, `MonacoPane.js` | New/rename/delete files (required files are pinned), open-file tabs with unsaved markers, one Monaco model per file |
| `frontend/src/components/workspace/monacoSetup.js` | Bundles Monaco locally (no CDN). The editor page is lazy-loaded in `App.js`, so Monaco only downloads when a student opens the editor |
| `frontend/src/components/workspace/workspaceUtils.js` | Path rules (same as the backend's), starter/required file handling, old-draft conversion |
| `frontend/src/components/AIChatPanel.js` | Preset-prompt UI; the page sends the selected prompt plus every workspace file to `/ai_chat`; system prompt pushes hints over full solutions |
| `frontend/src/components/VersionHistoryModal.js` | Save history browsing/restore |
| `backend/routes/code_editor.py` | All routes below, Docker-sandboxed execution |
| `backend/util/workspace.py` | Validates `files`, packs several files into `submission.zip`, builds the grading tar |

## The Workspace Payload

Every editor endpoint takes the whole workspace as `files: [{ path, content }]`:

- Paths are relative and may contain folders (`src/Main.java`). Each part uses only letters, digits, `_`, `.` and `-`, and may not start with `.` or `-`. So no `..`, no absolute paths, no hidden files. `__init__.py` is fine.
- The limits match AI source extraction: 200 KB per file, 1 MB in total, 100 files.
- The older single-file payload `{ content, file_name }` still works and means a one-file workspace.

How a workspace is stored and graded (the same rules as file upload):

- One file at the top level is stored and graded under its own name, as before.
- Several files (or one inside a folder) are stored as `submission.zip`.
- Grading a `.zip` copies the zip **and** its extracted files into `/autograder/submission/`, like Gradescope. So an autograder that does `cp /autograder/submission/calculator.py ...` works whether the student sent one file, several, or a zip.
- **Submit** fails with a 400 that names any missing required file. Required files must be at the top level: `src/calculator.py` does not count for `calculator.py`, since the autograder looks in `/autograder/submission/` itself, and the error says where the file was found.

## How the Run Button Works

1. Student clicks **Run** → frontend sends `{ student_id, assignment_id, files, entry_point }` to `POST /run_code`. `entry_point` is the open tab. It defaults to the first required file.
2. Backend validates the assignment exists, is published, and checks due dates.
3. **With autograder configured:** copies every file into `/tmp/run/` in the autograder image and runs the open file from there, as uid 65534 with no network (`util/sandbox.py`). Then it also runs `run_autograder` on the workspace for test results. Returns `{ output, stdout, stderr, passed, score, tests[] }`.
   - **Python** (`.py`): `python <entry_point>`, so imports between files work.
   - **Java** (`.java`): compiles every `.java` file in the workspace into `/tmp/out`, then runs the open file's class, package included. That needs a `main` method. A class without one, or any other file type, shows only the test results. `util/languages.py` has the rules.
4. **Without autograder:** runs in a default image, `python:3.11-slim` or `eclipse-temurin:17-jdk` by the open file's language. Output is stdout/stderr only, `passed` is based on the exit code, `score: 0`, `tests: []`.
5. Java runs get the Java memory limit and 5 extra seconds for JVM startup.
6. Run does **not** create a submission or trigger AI feedback — only `/submit_code` and `/upload_submission` do that.

## Where File Names Come From

- **Required File Name(s)** (`Assignment.submission_files`) are pinned in the explorer: students cannot rename or delete them. If a workspace is missing one, an empty file is added.
- **Starter Files** (`Assignment.starter_files`, `[{path, content}]`) are what a first visit opens with. Without them, the editor opens the required names, empty. Without those, it opens one file named after the assignment (lowercased, spaces to `_`, plus `.py`).
- A draft saved before multi-file support (only `content`/`file_name`) opens as one file. If the assignment requires exactly one name, the file opens under that name.
- On the server, a one-file workspace takes the required name when exactly one is required (`util/submission_files.py::resolve_submission_name` for the old payload).

## How Auto-Save Works

- `setInterval`, 30s, only fires if any file changed since the last save. The explorer and tabs mark unsaved files with a dot.
- Save status: `idle` → `saving` → `saved` → `idle` (after 3s).
- Ctrl+S / Cmd+S triggers an immediate manual save.

## How Submit Works (triggers AI feedback)

1. Student clicks **Submit** → confirmation dialog → `POST /submit_code` with `{ student_id, assignment_id, files }`.
2. Backend checks due dates/extensions.
3. If autograder exists: runs in Docker, saves submission with results, **then launches `async_get_ai_feedback` in a background thread**.
4. If no autograder: saves the submission directly (AI feedback is still attempted if `ai_feedback_enabled`).
5. A final (non-auto-saved) draft snapshot is recorded for version history.
6. Student is redirected to the results page, where feedback appears once the background job finishes (may not be instant).

## Assignment Configuration (Instructor)

In `CreateAssignment.js`:

| Setting | Description |
|---|---|
| **Enable Code Editor** | Allows students to write code in-browser (`allow_file_upload` and `enable_code_editor` — at least one must stay on) |
| **Required File Name(s)** | The exact name(s) the autograder copies from `/autograder/submission/` (`submission_files`). Pinned in the editor, renames single-file uploads, and must all be present when several files are submitted |
| **Starter Files** | Files a student's editor starts with (`starter_files`), e.g. templates with function stubs. Uploaded as text in the settings form |
| **Language** | `python` or `java` (`Assignment.language`). Sets the default file (a Java assignment with no starter or required files opens `Main.java`), the container memory limit (`SANDBOX_JAVA_MEM_LIMIT` for Java), and the "Programming language" line in AI prompts |
| **Configure Autograder** | Enables Docker-based execution for Run and Submit |
| **Enable AI Feedback** | Enables both submission feedback generation and the controlled AI prompt panel |

An assignment can have the code editor enabled with no autograder — students can write/save/run code (against a default Python image, no test results) but won't get scored test results until an autograder is configured.

## Data Model — CodeDraft

| Column | Type | Description |
|---|---|---|
| `id` | UUID | Primary key |
| `student_id` | UUID (FK → users) | Owner |
| `assignment_id` | UUID (FK → assignments) | Assignment |
| `files` | JSON | The workspace, `[{path, content}]`, when it has more than one file or a file in a folder. Null for a single top-level file (and for drafts saved before multi-file support) |
| `content` | TEXT | The file's content when `files` is null, else empty, so each file is stored once. The API always returns `files` |
| `file_name` | VARCHAR | The main file's path, e.g. `solution.py` |
| `version_number` | INT | Incrementing per student/assignment |
| `saved_at` | TIMESTAMP | |
| `auto_saved` | BOOLEAN | True if auto-save, False if manual/submit snapshot |

Only the newest 10 auto-saves per student and assignment are kept (`KEEP_AUTO_SAVES` in `routes/code_editor.py`). Version history shows manual saves and the newest auto-save, and manual saves and submit snapshots are never deleted.

## Manual QA Checklist

**Prerequisites:** Docker running; a course with an assignment that has `enable_code_editor: true`; an autograder image configured if testing scored Run results.

- **Page load** — editor loads with default comment, latest draft restored, controlled AI prompt panel visible.
- **Auto-save** — type code, wait 30s, see Saving→Saved, refresh, confirm code persists.
- **Manual save (Ctrl+S)** — Saving→Saved indicator, new entry in version history.
- **Run, no autograder** — `print("Hello, world!")` → output panel shows it, green pass indicator.
- **Run, with autograder** — output panel shows stdout/stderr + a test results table.
- **Run, error case** — `def foo(` → error shown, red fail indicator.
- **Submit** — confirmation dialog → redirect to results page with submission ID in URL.
- **Controlled AI prompt panel** — click an enabled instructor prompt, confirm the AI responds with hint-style feedback and **not** the complete solution.
- **Prompt-panel memory** — click another enabled prompt or trigger the toolbar feedback action, confirm the AI's reply has context from the previous turn (tests this in code: `get_chat_history(limit=20)`).
- **Version history** — make several manual saves with different code, open History, restore an older version, confirm every file matches.
- **Multi-file** — add `helpers.py`, import it from the main file, Run, confirm the import works; Submit and confirm the result page lists each file.
- **Required files** — with two required names, confirm both are pinned (no rename/delete), and that removing one's content still submits while a missing name is reported.
- **File-upload parity check**
  - Upload a `.py` file and confirm AI feedback appears.
  - Select several files at once and confirm they are graded together (stored as `submission.zip`).
  - Upload `A5/stats.ipynb` to an assignment using `A5.zip`, and confirm a 20/20 score, the notebook shown as cells on the result page, and AI feedback that mentions the code cells.
  - Upload a ZIP file containing source files and confirm AI feedback is generated.
  - Upload an invalid ZIP and confirm a clear extraction error is shown.
