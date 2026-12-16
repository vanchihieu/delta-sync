# Knowledge Base Delta-Sync & OptiBot Mini-Clone

[![Daily Knowledge Base Delta Sync](https://github.com/vanchihieu/delta-sync/actions/workflows/daily-sync.yml/badge.svg)](https://github.com/vanchihieu/delta-sync/actions/workflows/daily-sync.yml)
[![Live Demo — OptiBot Mini-Clone](https://img.shields.io/badge/Live_Demo-OptiBot_Mini--Clone-00c2a8?style=flat&logo=vercel)](https://delta-sync.vercel.app/)

> **Live Web Chat Widget Demo (Extra Credit):** [https://delta-sync.vercel.app/](https://delta-sync.vercel.app/) — Grounded directly on the live Gemini File Search Vector Store (`optibot-support-kb`) kept fresh by the daily Docker sync job.

Automated daily ingestion pipeline that pulls Help Center articles via the Zendesk API, normalizes HTML into clean Markdown (`<slug>.md`), synchronizes **only new or modified deltas** into a persistent **Google Gemini File Search Vector Store** via Python SDK, and serves an interactive **OptiBot Mini-Clone Web Chat Widget** *(Extra Credit)*.

---

## 1. Setup & Assistant Configuration

1. **Configure environment:** Copy `.env.sample` to `.env` and set `GEMINI_API_KEY` (from [Google AI Studio](https://aistudio.google.com/apikey)).
2. **Verbatim System Prompt** (used in Google AI Studio & `src/vector_store.py`):
   ```text
   You are OptiBot, the customer-support bot for OptiSigns.com.
   • Tone: helpful, factual, concise.
   • Only answer using the uploaded docs.
   • Max 5 bullet points; else link to the doc.
   • Cite up to 3 "Article URL:" lines per reply.
   ```

---

## 2. Chunking & Stateless Delta Strategy

- **Chunking (`500` max tokens / `80` overlap tokens):** Configured via `ChunkingConfig(white_space_config=WhiteSpaceConfig(max_tokens_per_chunk=500, max_overlap_tokens=80))`. A 500-token window captures complete procedural steps and fenced GraphQL/JSON code blocks without diluting retrieval precision, while the 80-token (~16%) overlap preserves multi-step continuity. Every `.md` file prepends `# <Title>` and `Article URL: <url>` for deterministic citation grounding.
- **Stateless Delta Sync:** Each indexed document stores `article_id`, `content_hash` (SHA-256), `updated_at`, and `chunk_count` inside remote Vector Store `custom_metadata`. Ephemeral daily containers inspect remote metadata directly—uploading **added** articles, replacing **updated** ones (`force=True` delete + re-index), and **skipping** unchanged ones with zero local state files.

---

## 3. How to Run Locally & via Docker

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate | macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt

# 1. Run scraper + delta vector-store sync (exits 0)
python main.py

# 2. Launch Extra-Credit OptiBot Mini-Clone Web Chat UI (http://127.0.0.1:8000)
python web_app.py

# 3. Run unit tests (9 tests: Markdown cleaner, stateless delta sync, chat API)
pytest -v
```

**Docker (runs once and exits `0`):**
```bash
docker build -t delta-sync .
docker run --rm -e API_KEY="your_gemini_api_key" delta-sync main.py
```

---

## 4. Daily Scheduled Job Logs & Run Artefact

- **Schedule:** Runs daily at `02:00 UTC` via containerized GitHub Actions Cron (`docker build` + `docker run`) and publishes `daily-sync.log` + `last-run-summary.json` (`added`, `updated`, `skipped`, embedded files & chunks).
- **Live Job Logs & Last Run Artefact:** [Daily Knowledge Base Delta Sync — Runs & Artefacts](https://github.com/vanchihieu/delta-sync/actions/workflows/daily-sync.yml)

---

## 5. Sanity Check Screenshots (`"How do I add a YouTube video?"`)

### Google AI Studio Playground
![Google AI Studio Sanity Check](docs/aistudio-sanity-check.jpg)

### Extra Credit — Fullstack OptiBot Mini-Clone Web Widget (Grounded on Live Gemini Vector Store)
![OptiBot Mini-Clone Web Chat Widget](docs/optibot-web-widget.png)
