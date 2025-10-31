# 🎬 Video Batch Processor for n8n Workflow

Микросервис на FastAPI для автоматической обработки больших пакетов (до 300 шт.) видео из YouTube Shorts и TikTok с удалением водяных знаков.

## 🚀 Особенности

- ✅ Пакетная обработка до 300 видео одновременно
- ✅ Асинхронная архитектура с Celery + Redis
- ✅ Автоматическое удаление водяных знаков TikTok
- ✅ Загрузка во временное хранилище (Cloudinary/S3/Uploadcare)
- ✅ Rate limiting (10 запросов/минуту)
- ✅ Retry механизм (3 попытки на видео)
- ✅ Webhook уведомления для n8n
- ✅ Готов к развертыванию на Railway

## 📋 Оглавление

- [Архитектура](#архитектура)
- [Быстрый старт](#быстрый-старт)
- [API Endpoints](#api-endpoints)
- [Развертывание на Railway](#развертывание-на-railway)
- [Интеграция с n8n](#интеграция-с-n8n)
- [Конфигурация хранилищ](#конфигурация-хранилищ)

## 🏗️ Архитектура

```
┌─────────┐      ┌──────────────┐      ┌─────────┐      ┌────────────┐
│   n8n   │─────▶│  FastAPI Web │◀────▶│  Redis  │◀────▶│   Celery   │
│Workflow │      │    Server    │      │ Broker  │      │   Workers  │
└─────────┘      └──────────────┘      └─────────┘      └────────────┘
                        │                                      │
                        │                                      ▼
                        ▼                              ┌──────────────┐
                 ┌────────────┐                        │   yt-dlp +   │
                 │  Metrics   │                        │    FFmpeg    │
                 │   Health   │                        └──────────────┘
                 └────────────┘                               │
                                                              ▼
                                                    ┌──────────────────┐
                                                    │  Cloud Storage   │
                                                    │ Cloudinary/S3/UC │
                                                    └──────────────────┘
```

### Workflow обработки

1. **n8n отправляет пакет** → POST `/batch/submit` с массивом до 300 URL
2. **Сервис возвращает batch_id** → n8n сохраняет для отслеживания
3. **Celery обрабатывает видео параллельно** → скачивание, очистка, загрузка
4. **n8n периодически опрашивает** → GET `/batch/{id}/status` каждые 30 сек
5. **n8n получает результаты** → GET `/batch/{id}/results` когда `progress_percentage = 100`
6. **n8n продолжает workflow** → передает URL в Creatomate для брендинга

## ⚡ Быстрый старт

### Локальная разработка с Docker Compose

```bash
# 1. Клонировать репозиторий
git clone <your-repo>
cd video-batch-processor

# 2. Создать .env файл
cp .env.example .env

# 3. Настроить временное хранилище в .env
# Для Cloudinary:
echo "CLOUDINARY_URL=cloudinary://YOUR_API_KEY:YOUR_API_SECRET@YOUR_CLOUD_NAME" >> .env

# 4. Запустить все сервисы
docker-compose up -d

# 5. Проверить здоровье
curl http://localhost:8000/health

# 6. Открыть документацию API
open http://localhost:8000/docs

# 7. Мониторинг Celery (Flower)
open http://localhost:5555
```

### Локальная разработка без Docker

```bash
# 1. Установить зависимости
pip install -r requirements.txt

# 2. Установить Redis
# macOS: brew install redis && brew services start redis
# Linux: sudo apt install redis-server

# 3. Запустить сервисы в отдельных терминалах
# Terminal 1 - FastAPI
uvicorn main:app --reload

# Terminal 2 - Celery Worker
celery -A tasks.celery_app worker --loglevel=info

# Terminal 3 - Flower (опционально)
celery -A tasks.celery_app flower
```

## 📡 API Endpoints

### 1. Отправить пакет на обработку

```bash
POST /batch/submit
```

**Request:**
```json
{
  "videos": [
    {"url": "https://youtube.com/shorts/abc123", "id": "video_001"},
    {"url": "https://www.tiktok.com/@user/video/123", "id": "video_002"}
  ],
  "webhook_url": "https://your-n8n.com/webhook/batch-complete" // опционально
}
```

**Response:**
```json
{
  "batch_id": "550e8400-e29b-41d4-a716-446655440000",
  "total_videos": 2,
  "status": "queued",
  "message": "Batch submitted successfully. Use /batch/{batch_id}/status to track progress."
}
```

### 2. Проверить статус пакета

```bash
GET /batch/{batch_id}/status
```

**Response:**
```json
{
  "batch_id": "550e8400-e29b-41d4-a716-446655440000",
  "status": "processing",
  "total_videos": 2,
  "completed": 1,
  "failed": 0,
  "pending": 1,
  "progress_percentage": 50.0,
  "created_at": "2024-01-15T10:30:00Z",
  "updated_at": "2024-01-15T10:31:00Z"
}
```

**Возможные статусы:**
- `queued` - пакет принят, ожидает обработки
- `processing` - видео обрабатываются
- `completed` - все видео успешно обработаны
- `partially_failed` - часть видео не удалось обработать
- `failed` - все видео провалились

### 3. Получить результаты

```bash
GET /batch/{batch_id}/results
```

**Response:**
```json
{
  "batch_id": "550e8400-e29b-41d4-a716-446655440000",
  "status": "completed",
  "total_videos": 2,
  "successful": 2,
  "failed": 0,
  "results": [
    {
      "status": "completed",
      "video_id": "video_001",
      "clean_video_url": "https://res.cloudinary.com/.../video_001.mp4",
      "metadata": {
        "duration": 15.5,
        "resolution": "1080x1920",
        "has_original_branding": false,
        "file_size": 8234567,
        "format": "mp4"
      },
      "processed_at": "2024-01-15T10:31:00Z"
    }
  ]
}
```

### 4. Health Check

```bash
GET /health
```

### 5. Метрики

```bash
GET /metrics
```

## 🚂 Развертывание на Railway

### Вариант 1: Один контейнер (простой, до 50 видео)

1. **Создать новый проект в Railway**
   ```bash
   railway login
   railway init
   ```

2. **Добавить Redis**
   - Dashboard → New Service → Database → Redis
   - Railway автоматически установит `REDIS_URL`

3. **Настроить переменные окружения**
   ```
   CLOUDINARY_URL=cloudinary://...
   PORT=8000
   ```

4. **Deploy**
   ```bash
   railway up
   ```

5. **Запустить Celery worker отдельно**
   - В Railway Dashboard: New Service → Dockerfile
   - Build Command: `docker build --target celery-worker -t worker .`

### Вариант 2: Два контейнера (масштабируемый, до 300 видео)

**Service 1: Web Server**
```dockerfile
# Railway автоматически использует default CMD из Dockerfile
```

**Service 2: Celery Worker**
- Создать отдельный сервис в том же проекте
- В Settings → Deploy → Start Command:
  ```bash
  celery -A tasks.celery_app worker --loglevel=info --concurrency=4
  ```

**Service 3: Redis** (managed database)

### Railway.json (опционально)

```json
{
  "$schema": "https://railway.app/railway.schema.json",
  "build": {
    "builder": "DOCKERFILE"
  },
  "deploy": {
    "startCommand": "uvicorn main:app --host 0.0.0.0 --port $PORT",
    "healthcheckPath": "/health",
    "healthcheckTimeout": 100,
    "restartPolicyType": "ON_FAILURE",
    "restartPolicyMaxRetries": 10
  }
}
```

## 🔗 Интеграция с n8n

### Пример workflow

1. **Trigger** - Schedule/Webhook с массивом URL
2. **HTTP Request** - POST к вашему сервису
3. **Wait** - 30 секунд
4. **Loop** - Проверка статуса
5. **Condition** - `progress_percentage === 100`
6. **HTTP Request** - GET результаты
7. **Split Out** - Разделить на отдельные видео
8. **Creatomate** - Добавить брендинг WongaaFX
9. **Google Drive** - Загрузить финальные видео

### Импорт готового workflow

Файл `n8n_workflow_example.json` содержит готовую конфигурацию:

1. В n8n: Workflows → Import from File
2. Выбрать `n8n_workflow_example.json`
3. Настроить credentials (HTTP Request URL)
4. Activate workflow

### Пример кода HTTP Request Node

```json
{
  "method": "POST",
  "url": "https://your-railway-app.up.railway.app/batch/submit",
  "body": {
    "videos": "={{ $json.videos }}",
    "webhook_url": "={{ $node[\"Webhook\"].json.webhookUrl }}"
  },
  "options": {
    "timeout": 300000
  }
}
```

## 📦 Конфигурация хранилищ

### Cloudinary (рекомендуется)

```bash
# Получить URL: https://cloudinary.com/console
CLOUDINARY_URL=cloudinary://946353371624173:YOUR_API_SECRET@dqhxblahb
```

**Преимущества:**
- Бесплатный план: 25 GB
- Авто-оптимизация
- CDN включен

### AWS S3

```bash
AWS_S3_BUCKET=wongaafx-temp-videos
AWS_ACCESS_KEY_ID=AKIA...
AWS_SECRET_ACCESS_KEY=...
AWS_REGION=us-east-1
```

**Настройка lifecycle rule для авто-удаления:**

```bash
aws s3api put-bucket-lifecycle-configuration \
  --bucket wongaafx-temp-videos \
  --lifecycle-configuration '{
    "Rules": [{
      "Id": "auto-delete-temp-videos",
      "Status": "Enabled",
      "Prefix": "temp_videos/",
      "Expiration": {"Days": 1}
    }]
  }'
```

### Uploadcare

```bash
UPLOADCARE_PUBLIC_KEY=demopublickey
UPLOADCARE_SECRET_KEY=demoprivatekey
```

## 🔧 Настройка производительности

### Для малых пакетов (<50 видео)

```python
# docker-compose.yml
celery_worker:
  command: celery -A tasks.celery_app worker --concurrency=2
```

### Для больших пакетов (100-300 видео)

```python
# docker-compose.yml
celery_worker:
  command: celery -A tasks.celery_app worker --concurrency=8 --max-tasks-per-child=50
  deploy:
    resources:
      limits:
        cpus: '4'
        memory: 4G
```

## 🐛 Отладка

### Логи Celery

```bash
# Локально
docker-compose logs -f celery_worker

# Railway
railway logs
```

### Мониторинг Flower

```bash
open http://localhost:5555
```

### Проверка Redis

```bash
docker-compose exec redis redis-cli
> KEYS batch:*
> HGETALL batch:550e8400-e29b-41d4-a716-446655440000
```

## 📊 Ограничения и рекомендации

| Параметр | Рекомендация | Максимум |
|----------|-------------|----------|
| Видео в пакете | 50-100 | 300 |
| Длительность видео | 15-60 сек | 5 мин |
| Размер видео | <50 MB | 100 MB |
| Запросов/минуту | 10 | 20 |
| Время обработки | 30-60 сек/видео | 5 мин |

## 🤝 Contributing

1. Fork проект
2. Создать feature branch (`git checkout -b feature/amazing-feature`)
3. Commit изменения (`git commit -m 'Add amazing feature'`)
4. Push в branch (`git push origin feature/amazing-feature`)
5. Открыть Pull Request

## 📄 License

MIT License - см. [LICENSE](LICENSE)

## 💬 Поддержка

- Документация API: `http://localhost:8000/docs`
- Issues: [GitHub Issues](https://github.com/your-repo/issues)
- n8n Community: [n8n Forum](https://community.n8n.io/)

---

**Made with ❤️ for WongaaFX workflow automation**
