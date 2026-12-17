# Deployment Guide

## Prerequisites
- Docker and Docker Compose installed
- Python 3.11 or higher
- PostgreSQL 16+ (included in docker-compose)
- Redis 7+ (included in docker-compose)

## Local Development Setup

### Step 1: Clone and Configure
```bash
git clone https://github.com/your-org/dexora.git
cd dexora
cp .env.example .env
# Edit .env with your configuration
```

### Step 2: Start Services
```bash
docker-compose up -d
```
This starts PostgreSQL, Redis, and the Dexora API server.

### Step 3: Run Migrations
```bash
python -m dexora.server.migrate
```

### Step 4: Create API Key
```bash
python -m dexora.server.create_key --scope admin --name "dev-key"
```

### Step 5: Verify
```bash
curl -H "X-API-Key: YOUR_KEY" http://localhost:8000/api/v1/health
```

## Production Deployment

### Resource Requirements
- API Server: 256MB RAM, 0.5 vCPU minimum
- PostgreSQL: 512MB RAM, 1 vCPU minimum
- Redis: 128MB RAM, 0.25 vCPU minimum

### Environment Variables
| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| DATABASE_URL | Yes | - | PostgreSQL connection string |
| REDIS_URL | Yes | - | Redis connection string |
| AUTH_ENABLED | No | true | Enable API key authentication |
| XAI_LLM_API_KEY | No | - | Groq API key for XAI computation |
| LOG_LEVEL | No | info | Logging level |

### Scaling
The API server is stateless and can be horizontally scaled. Use a load balancer with health check endpoint at `/api/v1/health`. PostgreSQL handles connection pooling via asyncpg (5-20 connections default). Redis is used for caching and pub/sub only.

### Monitoring
- Health: `GET /api/v1/health` returns database and Redis status
- Metrics: `GET /api/v1/metrics` returns p50/p99 latency per endpoint
- WebSocket: `ws://host/api/v1/ws/traces` for real-time trace streaming
