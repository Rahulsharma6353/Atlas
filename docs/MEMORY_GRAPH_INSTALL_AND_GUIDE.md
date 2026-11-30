# Supermemory Graph Map — Installation & Complete Guide

Atlas includes a built-in **Supermemory Living Knowledge Graph** (`atlas-core/supermemory_engine.py` + `atlas-dashboard/memory-vault.mjs`) paired with a portable, plain-Markdown **Obsidian-compatible Vault** (`memory-vault/`).

---

## 1. How to Install the Graph Map

### Option A: Automatic One-Step Setup (Recommended)
Running `Setup-Atlas.bat` from the repository root automatically installs and initializes the entire Graph Map stack:

```powershell
.\Setup-Atlas.bat
```

Behind the scenes, `scripts/install_atlas.ps1` performs three Graph Map setup tasks:
1. Creates the portable Markdown vault folders (`memory-vault/Core Notes`, `memory-vault/Saved Memory`, `memory-vault/Profile`).
2. Seeds `Welcome to Atlas Vault.md` so the graph renders immediately on first launch.
3. Initializes `atlas-core/data/supermemory.sqlite3` (WAL mode, indexed tables for documents, atomic facts, semantic relations, and user profile buckets).

### Option B: Manual CLI Initialization (Existing Python Setup)
If you want to initialize or rebuild the Graph Map database manually without re-running the full installer:

```powershell
# 1. Ensure runtime dependencies are installed
python -m pip install numpy requests

# 2. Initialize the SQLite Knowledge Graph and sync existing Markdown notes
python -c "import sys, pathlib; sys.path.insert(0, 'atlas-core'); import supermemory_engine; sm = supermemory_engine.engine(pathlib.Path('atlas-core/data'), pathlib.Path('memory-vault')); print(sm.sync_from_vault()); print(sm.stats())"
```

### Option C: Syncing an Existing Obsidian Vault
1. Place any `.md` notes or folders inside `memory-vault/` (or `Obsidian/Vault/Atlas` if configured).
2. Open **Atlas Dashboard → Settings (gear icon) → Memories**.
3. Click **Sync Vault** to index every Markdown note, `#tag`, and `[[WikiLink]]` into the Supermemory Graph Map, then click **✦ Dream Graph** to extract atomic facts and cross-note insights.

---

## 2. How the Graph Map Works Internally

```mermaid
flowchart LR
    INPUT["Sources\n• Chat Conversations\n• + Add Memory (Text / URL)\n• Markdown Notes (memory-vault/)"] --> DOC["Document Nodes\n(Rounded Rectangles\nGrouped by Space/Category)"]
    DOC -->|Fact Extraction| FACT["Atomic Memory Facts\n(Hexagon Nodes\nStatic vs Dynamic + Bucket)"]
    FACT -->|Contradiction / Newer Info| UPD["updates Edge\n(Marks older fact is_latest=0)"]
    FACT -->|Adds Detail| EXT["extends Edge\n(Contextual enrichment)"]
    FACT -->|Dream Graph Synthesis| DER["derives Edge\n(Cross-note insight & WikiLinks)"]
    FACT --> PROF["Auto-Maintained User Profile\n(About · Preferences · Stack · Focus)"]
```

### Core Data Model (`atlas-core/supermemory_engine.py`)
1. **Documents vs. Atomic Facts:**
   - Raw notes, transcripts, and saved web pages are stored as **Documents** (`type: "document"`).
   - `SupermemoryEngine` extracts concise, self-contained **Atomic Facts** (`type: "memory"`) tagged with:
     - `is_static`: `1` for durable personal/project truths, `0` for temporary/recent context.
     - `bucket`: `identity`, `work`, `preferences`, `skills`, `goals`, or `context`.
     - `is_latest`: `1` when active, `0` when superseded by a newer `updates` edge.
2. **Typed Semantic Edges (`memory_relations`):**
   - **`document`:** Connects each extracted atomic fact back to its source document.
   - **`updates`:** Tracks state evolution (e.g., when a preference or tool changes), preserving version history while keeping active retrieval crisp.
   - **`extends`:** Connects facts that enrich or elaborate on the same entity/topic.
   - **`derives`:** Created during **✦ Dream Graph** runs and `[[WikiLink]]` resolution to capture higher-order connections across separate notes.
3. **Zero-Overlap Sector Physics (`atlas-dashboard/memory-vault.mjs`):**
   - Categories ("Spaces") are arranged around radial sector anchors.
   - Force-directed repulsion + spring attraction + collision padding keep clusters separated.
   - Screen-space bounding-box collision checks (`occupiedBoxes`) guarantee **0% overlapping text labels** at every zoom level.

---

## 3. Navigating the 4 Memory Views

Open **Settings → Memories** to access three top-level tabs and two Graph modes:

| View | Purpose | Key Controls |
| :--- | :--- | :--- |
| **Memory Graph → Graph Map** | Visual interactive map of all Spaces, Documents, Atomic Facts, and semantic links (`updates`, `extends`, `derives`). | Space dropdown, live search highlighter, pan/zoom, Fit (`⊡`), Re-layout (`↻`), right-hand Node Inspector. |
| **Memory Graph → Structured View** | Clean, human-friendly card layout for reading key facts without visual clutter. | Category filter pills (`All`, `Personal Profile`, `Skills`, `Learned Knowledge`), sort (`Most Key Facts` / `A → Z`), hides empty unindexed notes by default. |
| **User Profile** | Automatically curated personal summary used by Atlas to personalize replies. | 4 clean cards (*About You & Work*, *Preferences & Style*, *Projects, Tools & Stack*, *Current Focus*), `×` to forget any item, collapsed *History* & *Removed Items*. |
| **Vault Explorer** | Clean Markdown reader & editor over your portable `.md` files. | Logical folder tree, `#tag` filter chips, clean human note titles, live Markdown preview/edit, and a collapsible *Connected Notes & Links* footer. |

---

## 4. Memory REST API Reference (`Port 9120`)

| Endpoint | Method | Description |
| :--- | :--- | :--- |
| `/api/memory/supergraph?space=all&q=` | `GET` | Returns nodes, semantic edges, spaces, and graph statistics for the Graph Map & Structured View. |
| `/api/memory/profile` | `GET` | Returns deduplicated Static/Dynamic profile buckets, version history, and soft-forgotten items. |
| `/api/memory/add` | `POST` | Ingests raw text or an `https://` URL (`{ content, title, category }`), extracts facts, and links the graph. |
| `/api/memory/dream` | `POST` | Runs background graph consolidation (`{ max_docs, use_llm }`) to extract missing facts and `derives` edges. |
| `/api/memory/forget` | `POST` | Soft-forgets (`{ id }`) or restores (`{ id, restore: true }`) an atomic memory fact. |
| `/api/memory/sync` | `POST` | Synchronizes all `.md` files in `memory-vault/` with the SQLite Supermemory graph. |
| `/api/memory/tree` / `/api/memory/note` | `GET` | Lists folders/notes and reads individual Markdown notes with backlinks and outgoing `[[WikiLinks]]`. |
