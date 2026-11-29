# Putting the app online (free)

The app is one Docker container (`Dockerfile`), so any host that runs Docker works.
You need: a GitHub account and a free Render account. **You** create these accounts.

## Option A: Render (recommended, free)
1. Put this `iip_project` folder in a GitHub repository. `waqi_token.txt` and `aviationstack_key.txt` are in `.gitignore`, so your keys aren't uploaded.
2. On https://render.com, choose **New → Blueprint** and pick the repository. Render reads `render.yaml`.
3. Optional: in the service's **Environment** tab, set `IIP_WAQI_TOKEN` (aqicn.org token) and `IIP_AVIATIONSTACK_KEY` (flights).
4. Wait for the build (about 3–5 min). You get a link like `https://invisible-impact-predictor.onrender.com`.
   HTTPS means **phone GPS works** on the online version. Profile → "Open on your phone" shows a QR code for this public link.

Free-plan limits: the app sleeps after 15 minutes without visitors, and the first visit then takes about a minute.
The disk is temporary: profiles, reports, trips and accuracy samples reset when it restarts.
Open the link a few minutes before your review to wake it up.

## Option B: Railway
New Project → Deploy from GitHub → pick the repository. Railway detects the `Dockerfile`.
Add `IIP_WAQI_TOKEN` under Variables (optional), then **Settings → Generate Domain**.

## Run the container locally (optional, needs Docker Desktop)
```
docker build -t iip .
docker run -p 8000:8000 -e IIP_WAQI_TOKEN=your_token iip
```
