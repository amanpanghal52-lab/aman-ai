# AMAN AI — Ranking & YouTube Video Studio

This is a deployable web app package for the free Hugging Face Static frontend plus a separate FastAPI/FFmpeg backend. It includes:

- Ranking editor with 10–100 entry layouts, animated canvas preview, countdown and browser recording.
- Live web research through Tavily or Brave Search.
- AI source-based draft ranking generation through Gemini, with evidence notes, confidence labels and a downloadable source report.
- AI narration/script generation through Gemini; device speech preview and uploaded voice-over audio.
- AI image generation through Hugging Face Inference Providers.
- FFmpeg MP4 encoding (1080p landscape or portrait) of the recorded animation.
- Optional YouTube OAuth and upload, with Private as the default visibility.

## Important truth about the features

- **Rankings are research-assisted drafts, not guaranteed verified global rankings.** Search snippets and AI can be incomplete or wrong. Check primary sources, metric, geography, year and methodology before publishing. The system deliberately returns fewer than the requested number when evidence is insufficient.
- **This is not prompt-to-realistic-video generation.** It animates the ranking cards on a canvas, records that animation in the browser and encodes the recording to MP4 with FFmpeg. Realistic AI footage/text-to-video needs a separate paid or quota-limited video-generation provider and API integration; it is not included in this package.
- **AI features need API credentials.** Free hosting does not mean unlimited free AI or search usage. Provider quotas, billing and access rules apply. A public Space can be used by anyone; do not connect paid API keys to an unrestricted public frontend without adding authentication and usage limits.
- Render Free services sleep after inactivity and use ephemeral storage. The YouTube OAuth token may be lost after restart/redeploy. Long 1080p renders may be slow or exceed free compute limits. The backend caps uploaded render source files at 250 MB for free-hosting safety.
- YouTube publishing requires the owner to authorize the Google account. Review title, description and privacy before upload.

## Deploy backend (Render)

1. Create a GitHub repository and upload the **contents** of this folder to its root. Keep `Dockerfile`, `render.yaml`, `app.py`, `index.html` and `requirements.txt` at repository root.
2. In Render, choose **New → Blueprint**, connect the repository, and deploy `render.yaml`. Choose the Free plan if it is offered for the service.
3. Open the deployed service URL and confirm `/api/health` reports `status: ok`.
4. The app UI is served from the same Render URL. You can use that URL directly. If you want to keep the Hugging Face Static Space as the public frontend, upload `index.html` there, set `CORS_ORIGINS` in Render to the exact Space origin (for example `https://YOUR-SPACE.static.hf.space`), then open the HF page and enter the Render service URL in the Backend URL field. Static Spaces do not execute Python/FFmpeg themselves.

## API keys / environment variables

Add these in Render → your service → Environment. Never paste keys into HTML or commit them to GitHub.

- `CORS_ORIGINS`: optional comma-separated list of exact website origins allowed to call the backend. Set your Hugging Face Space origin if using it as the frontend.
- `TAVILY_API_KEY` **or** `BRAVE_SEARCH_API_KEY`: live web search. Create an account with the provider and copy its API key.
- `GEMINI_API_KEY`: automatic source-based ranking and AI narration. Create a key in Google AI Studio. `GEMINI_MODEL` defaults to `gemini-2.5-flash` and can be changed if that model is unavailable to your account.
- `HF_TOKEN`: image generation through Hugging Face Inference Providers. Use a token with the required inference permissions and check model/provider availability.
- `YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET`, `YOUTUBE_REDIRECT_URI`: optional YouTube upload. Create a Google OAuth 2.0 Web application client. After deploy, set redirect URI to exactly `https://YOUR-RENDER-SERVICE.onrender.com/api/youtube/callback` both in Render and Google Cloud Console.

`render.yaml` declares the variables as unsynced secrets; fill only the keys for features you intend to use. Restart/redeploy after changing variables.

## Local run

Requires Python 3.11+ and FFmpeg.

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env  # Windows: copy .env.example .env
uvicorn app:app --host 0.0.0.0 --port 7860
```

Open http://localhost:7860.

## Endpoints

- `GET /api/health`
- `GET /api/config-status`
- `POST /api/research`
- `POST /api/ranking`
- `POST /api/script`
- `POST /api/image`
- `POST /api/render`
- `GET /api/youtube/status`
- `GET /api/youtube/auth-url`
- `POST /api/youtube/upload`
