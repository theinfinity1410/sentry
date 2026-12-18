# Sentry landing page

A build-free, responsive landing page for the [Sentry Python runtime](https://github.com/theinfinity1410/sentry). The trace inspector uses illustrative local data, not a live agent. The vector mark also serves as the favicon.

Preview from the repository root with

```sh
python -m http.server 3000 --directory website
```

Open http://localhost:3000. The page needs no build step or API keys.

## Deployment

Use the existing Vercel project for [the landing page](https://sentry-landing-kappa.vercel.app/). Connect `theinfinity1410/sentry`, select `main` for production, and set Root Directory to `website`. Use the Other framework preset with no install or build command and serve the directory directly. Verify the deployment commit and test all three trace buttons on the production URL.
