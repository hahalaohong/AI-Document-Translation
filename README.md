# AI Document Translation

AI-powered multi-format document translation system with a web-based interface. Supports DOCX, PPTX, XLSX, and PDF files with layout preservation. Built with React, Flask, Celery, and Docker.

## Features

- **Multi-Format Support** -- Translate DOCX, PPTX, XLSX, and PDF documents while preserving original formatting and layout
- **LLM-Powered Translation** -- Uses large language models (e.g., Qwen, DeepSeek) via configurable API providers such as SiliconFlow
- **Batch Processing** -- Concurrent batch translation with configurable parallelism for high throughput
- **User Management** -- Role-based access control (admin/user) with account expiration and enable/disable
- **API Key Management** -- Issue API keys for third-party integrations with rate limiting and origin restrictions
- **Admin Panel** -- Web UI for managing users, API keys, and LLM configuration (model, API endpoint, API key)
- **Async Task Queue** -- Celery + Redis for background translation with real-time progress tracking
- **Internationalization** -- UI supports Chinese (Simplified/Traditional) and Japanese

## Architecture

```
                    +-------------------+
                    |   Browser (React) |
                    +--------+----------+
                             |
                    +--------v----------+
                    |  Nginx (Frontend) |
                    |    Port 3005      |
                    +--------+----------+
                             |
                    +--------v----------+
                    | Flask + Gunicorn  |
                    |  (8 workers)      |
                    +---+----------+----+
                        |          |
              +---------v--+  +----v---------+
              |   Redis    |  | Celery Workers|
              | (Queue +   |  | (2 workers,   |
              |  Progress) |  |  10 threads)  |
              +------------+  +-------+-------+
                                      |
                              +-------v-------+
                              |   LLM API     |
                              | (SiliconFlow) |
                              +---------------+
```

## Supported Formats

| Format | Engine | Features |
|--------|--------|----------|
| DOCX   | Built-in XML parser | Text, tables, headers/footers |
| PPTX   | Built-in XML parser | Slides, notes, shapes |
| XLSX   | Built-in XML parser | Cells, shared strings, drawings |
| PDF    | BabelDOC | Full layout preservation |

## Quick Start

### Prerequisites

- Docker & Docker Compose
- An LLM API key (e.g., [SiliconFlow](https://siliconflow.cn))

### Setup

1. **Clone the repository**

   ```bash
   git clone https://github.com/<your-username>/AI-Document-Translation.git
   cd AI-Document-Translation
   ```

2. **Configure API key**

   ```bash
   cp .env.example .env
   ```

   Edit `.env` and fill in your API key:
   ```
   SILICONFLOW_API_KEY=your_api_key_here
   ```

3. **Start the services**

   ```bash
   chmod +x start.sh
   ./start.sh
   ```

4. **Access the application**

   Open http://localhost:3005 in your browser.

### Default Credentials

| Username | Password | Role |
|----------|----------|------|
| `admin` | `admin123` | Admin |

> **Important**: Change the default password after your first login.

## Configuration

### Environment Variables (`.env`)

| Variable | Description | Required |
|----------|-------------|----------|
| `SILICONFLOW_API_KEY` | LLM provider API key | Yes |
| `SILICONFLOW_BASE_URL` | API endpoint (default: `https://api.siliconflow.cn/v1`) | No |
| `SILICONFLOW_MODEL` | Model name (default: `Qwen/Qwen2.5-72B-Instruct`) | No |

### LLM Configuration

The LLM provider, model, and API key can be changed at runtime through the Admin Panel without restarting services. Navigate to **Admin Panel > LLM Settings** to update.

## Tech Stack

| Component | Technology |
|-----------|-----------|
| Frontend | React 18, Axios |
| Backend API | Flask, Gunicorn |
| Task Queue | Celery (thread pool) |
| Message Broker | Redis 7 |
| PDF Engine | BabelDOC |
| Auth | Werkzeug password hashing |
| Deployment | Docker, Docker Compose, Nginx |

## Project Structure

```
.
├── backend/
│   ├── app.py                  # Flask API application
│   ├── document_translator.py  # Core translation engine
│   ├── user_manager.py         # User authentication & management
│   ├── api_key_manager.py      # API key management
│   ├── llm_config_manager.py   # Dynamic LLM configuration
│   ├── tasks.py                # Celery task definitions
│   ├── celery_app.py           # Celery application setup
│   ├── gunicorn_config.py      # Gunicorn configuration
│   ├── requirements.txt        # Python dependencies
│   ├── Dockerfile              # Backend container
│   └── BabelDOC-main/          # PDF translation engine
├── frontend/
│   ├── src/
│   │   ├── App.js              # Main application component
│   │   ├── Translator.js       # Translation interface
│   │   ├── AdminPanel.js       # Admin management panel
│   │   ├── LLMSettings.js      # LLM configuration UI
│   │   ├── ApiKeyManager.js    # API key management UI
│   │   ├── Login.js            # Login page
│   │   └── i18n.js             # Internationalization
│   ├── nginx.conf              # Nginx configuration
│   ├── Dockerfile              # Frontend container
│   └── package.json            # Node.js dependencies
├── docker-compose.yml          # Service orchestration
├── .env.example                # Environment template
├── start.sh                    # Start script
└── stop.sh                     # Stop script
```

## Stopping the Services

```bash
./stop.sh
```

Or manually:

```bash
docker-compose down
```

## License

MIT
