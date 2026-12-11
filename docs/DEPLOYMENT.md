# Cloud Deployment Guide (100% Free Tier)

Deploy **LedgerScale** to the cloud in ~5 minutes so technical recruiters can test the live Swagger UI (`/docs`) and `/health` endpoint with zero local setup.

## Recommended Free-Tier Stack
- **PostgreSQL 16**: [Neon](https://neon.tech) (Free tier: 0.5 GB storage, serverless Postgres 16)
- **Redis 7**: [Upstash](https://upstash.com) (Free tier: Redis with TLS `rediss://` and Streams support)
- **API Hosting**: [Render](https://render.com) (Free Web Service using the included `render.yaml` Docker blueprint)

---

## Step 1: Provision Free PostgreSQL on Neon
1. Create a free project on Neon (`ledgerscale`).
2. Copy the **Pooled** or **Direct** PostgreSQL connection string:
   ```text
   postgresql://<user>:<password>@<host>/<db>?sslmode=require
   ```

## Step 2: Provision Free Redis on Upstash
1. Create a free Redis database on Upstash.
2. Copy the `rediss://` connection URL (including password and port).

## Step 3: Deploy Web Service on Render
1. Push this repository to GitHub.
2. In Render Dashboard, select **New + -> Blueprint** and connect your GitHub repository (`render.yaml` is detected automatically).
3. Set the secret environment variables in Render:
   - `DATABASE_URL` = your Neon PostgreSQL URL
   - `REDIS_URL` = your Upstash Redis URL
4. Deploy. The container startup command automatically runs `python -m scripts.migrate` before launching Uvicorn.

## Step 4: Seed Recruiter Demo Data
Once deployed, run the lightweight demo seeder once (either via Render Shell or locally pointing `DATABASE_URL` and `REDIS_URL` to your cloud instances):

```bash
python -m scripts.demo_seed
```

This creates a ready-to-use account (`demo@ledgerscale.dev` / `DemoPass123!`) with 2 funded USD accounts and 25 sample double-entry transfers so anyone can immediately test `/api/v1/auth/login`, `/api/v1/transfers`, `/api/v1/accounts/{id}/statement`, and `/api/v1/analytics/monthly-summary` directly from `https://<your-app>.onrender.com/docs`.
