HEAD
# UnoRouter Free Model Rotator

A pure Python Streamlit web application that automatically rotates across multiple `free` models on [UnoRouter](https://api.unorouter.com/v1) so multi-step AI workflows never stall on per-model rate limits.

How it works

1. Round-robin selection: Each request picks the next model in your pool that is not currently in cooldown.
2. Header-aware 429 handling: When UnoRouter returns HTTP `429`, the rotator reads the `Retry-After` response header (`e.response.headers.get("retry-after")`, falling back to 60s if missing or unparseable), puts only that model into cooldown, and **immediately** retries with the next available model.
3. **500/503 resilience**: Transient server errors mark the affected model unavailable for 60 seconds and rotate forward.
4. **Automatic pool recovery**: If every model in the pool is simultaneously cooling down, the rotator sleeps only until the earliest cooldown expires and then resumes.

Project structure

`app.py` — Streamlit UI (`Chat`, `Batch demo`, and `Status` tabs + sidebar configuration)
 `rotator.py` — Pure-Python, thread-safe `FreeModelRotator` class (no UI imports)
`requirements.txt` — Python dependencies (`streamlit`, `openai`, `python-dotenv`)
 `.env.example` — Template for `UNOROUTER_API_KEY`

Quickstart

1. Create and activate a virtual environment (recommended)

bash
python -m venv .venv


On Windows (PowerShell):

powershell
.venv\Scripts\Activate.ps1


On macOS / Linux:

bash
source .venv/bin/activate


2. Install dependencies

bash
pip install -r requirements.txt


3. Configure your UnoRouter API key

bash
cp .env.example .env


On Windows PowerShell:

powershell
Copy-Item .env.example .env


Edit `.env` and replace `sk-...` with your real `UNOROUTER_API_KEY` (or paste it directly into the sidebar password field at runtime).

4. Run the Streamlit app

bash
streamlit run app.py


Then open the local URL printed by Streamlit (typically `http://localhost:8501`).
# unorouter-rotator
Streamlit dashboard that rotates across free UnoRouter AI models and handles rate limits for chat and batch workflows.
 bed0200df3af710f6aa213689d4430159c35d39d
