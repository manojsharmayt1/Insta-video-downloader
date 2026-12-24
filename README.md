# InstaSave Backend (Render)

1. Upload this folder's contents to a separate GitHub repository.
2. Render Dashboard → New → Blueprint, connect repository, apply `render.yaml`.
3. Copy the deployed `https://....onrender.com` URL.
4. Set `ALLOWED_ORIGIN` environment variable to the exact origin of your deployed frontend (for example `https://your-site.onrender.com`). For initial testing it defaults to `*`.
5. In frontend `app.js`, set `API_BASE` to this Render URL.

No API key or database is used. Instagram may block automated access; private/login-restricted posts are not supported. Download only content you own or have permission to save. Render free services sleep when idle and have resource limits.
