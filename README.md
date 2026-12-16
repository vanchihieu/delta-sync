# Knowledge Base Delta-Sync & RAG Uploader

Automated daily ingestion pipeline that pulls Help Center articles via the Zendesk API, normalizes HTML into clean Markdown (`<slug>.md`), and synchronizes **only new or modified deltas** into a persistent **Google Gemini File Search Vector Store** via Python SDK.

---

## 1. Setup & Assistant Configuration

1. **Clone & configure environment:**
   ```bash
   cp .env.sample .env
   # Set GEMINI_API_KEY (or API_KEY) from https://aistudio.google.com/apikey
   ```
2. **Configure Assistant in Google AI Studio:**
   - Open [Google AI Studio](https://aistudio.google.com/), enable the **File Search** tool attached to store `optibot-support-kb`, and paste the verbatim **System Instructions**:
     ```text
     You are OptiBot, the customer-support bot for OptiSigns.com.
     • Tone: helpful, factual, concise.
     • Only answer using the uploaded docs.
     • Max 5 bullet points; else link to the doc.
     • Cite up to 3 "Article URL:" lines per reply.
     ```

---

## 2. Chunking & Stateless Delta Strategy

- **Chunking Strategy (`500` max tokens / `80` overlap tokens):** Configured programmatically via `ChunkingConfig(white_space_config=WhiteSpaceConfig(max_tokens_per_chunk=500, max_overlap_tokens=80))`. A 500-token window captures complete procedural steps and fenced GraphQL/JSON code blocks without diluting retrieval precision, while the 80-token (~16%) sliding overlap prevents splitting multi-step instructions across chunk boundaries. Each normalized `.md` file prepends `# <Title>` and `Article URL: <url>` so top chunks retain direct citation provenance.
- **Stateless Delta Detection:** Every indexed document stores `article_id`, `content_hash` (SHA-256 of normalized Markdown), `updated_at`, and `chunk_count` inside remote Vector Store `custom_metadata`. Ephemeral daily containers inspect remote metadata directly—uploading **added** articles, replacing **updated** articles (`force=True` delete + re-index), and **skipping** unchanged articles with zero local state files required.

---

## 3. How to Run Locally & via Docker

**Local Python:**
```bash
python -m venv .venv
# Windows: .venv\Scripts\activate | macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt

# Run scraper + delta vector-store sync (exits 0)
python main.py

# Optional: run grounded sanity-check query or unit tests
python main.py --ask "How do I add a YouTube video?"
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
- **Live Job Logs & Last Run Artefact:** [View Daily Sync Workflow Runs & Artefacts](https://github.com/vanchihieu/delta-sync/actions/workflows/daily-sync.yml)

---

## 5. Sanity Check Screenshot (`"How do I add a YouTube video?"`)

![Assistant Sanity Check Screenshot](docs/optibot-sanity-check.png)
