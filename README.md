# 🎬 Video Processing Service

Облачный сервис для автоматической обработки видео из YouTube и TikTok с возможностью брендирования и загрузки в облачные хранилища.

## 📋 Возможности

- ✅ Скачивание видео из YouTube Shorts и TikTok
- ✅ Автоматическое удаление водяных знаков (для TikTok)
- ✅ Наложение логотипа на видео
- ✅ Загрузка в Google Drive или Dropbox
- ✅ REST API для интеграции с n8n и другими сервисами
- ✅ Автоматическая очистка временных файлов

## 🚀 Быстрый старт

### Развертывание на Railway

1. **Создай новый проект на Railway:**
   - Перейди на [railway.app](https://railway.app)
   - Нажми "New Project" → "Deploy from GitHub repo"
   - Выбери этот репозиторий

2. **Настрой переменные среды:**
   - В панели Railway перейди в раздел "Variables"
   - Добавь следующие переменные (см. `.env.example` для подробностей):
     - `GOOGLE_CREDENTIALS_JSON` - для Google Drive
     - `DROPBOX_ACCESS_TOKEN` - для Dropbox
     - `GOOGLE_DRIVE_FOLDER_ID` - (опционально) ID папки в Google Drive

3. **Railway автоматически:**
   - Обнаружит Dockerfile
   - Соберёт образ
   - Развернёт приложение
   - Предоставит публичный URL

## 📡 API Endpoints

### `GET /`
Проверка работоспособности API.

**Ответ:**
```json
{
  "message": "Video Processing Service API",
  "status": "running",
  "version": "1.0.0"
}
```

### `GET /health`
Health check для мониторинга.

**Ответ:**
```json
{
  "status": "healthy"
}
```

### `POST /process-video`
Обработка видео.

**Request Body:**
```json
{
  "video_url": "https://www.tiktok.com/@user/video/123456789",
  "logo_url": "https://example.com/logo.png",
  "output_filename": "my_video.mp4",
  "upload_destination": "dropbox"
}
```

**Параметры:**
- `video_url` (обязательно): URL видео с YouTube или TikTok
- `logo_url` (опционально): URL PNG-логотипа для наложения
- `output_filename` (опционально): Имя итогового файла
- `upload_destination` (обязательно): `"gdrive"` или `"dropbox"`

**Успешный ответ:**
```json
{
  "status": "success",
  "uploaded_url": "https://www.dropbox.com/s/xxxxx/my_video.mp4"
}
```

**Ответ при ошибке:**
```json
{
  "status": "error",
  "message": "Описание ошибки"
}
```

## 🔧 Локальная разработка

### Требования
- Python 3.11+
- FFmpeg

### Установка

1. Клонируй репозиторий:
```bash
git clone <repo-url>
cd <repo-name>
```

2. Установи зависимости:
```bash
pip install -r requirements.txt
```

3. Установи FFmpeg:
```bash
# Ubuntu/Debian
sudo apt-get install ffmpeg

# macOS
brew install ffmpeg

# Windows
# Скачай с https://ffmpeg.org/download.html
```

4. Создай `.env` файл на основе `.env.example`:
```bash
cp .env.example .env
```

5. Заполни переменные среды в `.env`

6. Запусти приложение:
```bash
python main.py
```

Или через uvicorn:
```bash
uvicorn main:app --reload --port 8000
```

Приложение будет доступно по адресу: `http://localhost:8000`

## 🔑 Настройка API ключей

### Google Drive

1. Перейди в [Google Cloud Console](https://console.cloud.google.com/)
2. Создай новый проект
3. Включи Google Drive API
4. Создай Service Account и скачай JSON ключ
5. Скопируй содержимое JSON в переменную `GOOGLE_CREDENTIALS_JSON`
6. (Опционально) Создай папку в Google Drive и поделись ей с email из Service Account

### Dropbox

1. Перейди в [Dropbox App Console](https://www.dropbox.com/developers/apps)
2. Создай новое приложение
3. Выбери "Scoped access"
4. Настрой разрешения: `files.content.write`, `files.content.read`, `sharing.write`
5. Сгенерируй Access Token
6. Скопируй токен в переменную `DROPBOX_ACCESS_TOKEN`

## 🔗 Интеграция с n8n

### Пример HTTP Request ноды:

1. **Method:** POST
2. **URL:** `https://your-railway-app.railway.app/process-video`
3. **Body Content Type:** JSON
4. **Body:**
```json
{
  "video_url": "{{ $json.video_url }}",
  "logo_url": "{{ $json.logo_url }}",
  "output_filename": "{{ $json.filename }}",
  "upload_destination": "dropbox"
}
```

### Workflow пример:

```
Webhook → HTTP Request (Video Processing) → Success/Error handling
```

## 📝 Примеры использования

### С логотипом:
```bash
curl -X POST "https://your-app.railway.app/process-video" \
  -H "Content-Type: application/json" \
  -d '{
    "video_url": "https://www.tiktok.com/@user/video/123",
    "logo_url": "https://example.com/logo.png",
    "output_filename": "branded_video.mp4",
    "upload_destination": "gdrive"
  }'
```

### Без логотипа:
```bash
curl -X POST "https://your-app.railway.app/process-video" \
  -H "Content-Type: application/json" \
  -d '{
    "video_url": "https://youtube.com/shorts/xxxxx",
    "upload_destination": "dropbox"
  }'
```

## 🎨 Настройка логотипа

По умолчанию логотип накладывается с такими параметрами:
- **Позиция:** правый нижний угол
- **Размер:** 15% от ширины видео
- **Отступы:** 10% от краёв видео

Для изменения этих параметров, отредактируй функцию `add_logo_to_video()` в `main.py`.

## 🐛 Отладка

Логи можно просматривать в панели Railway или локально при запуске.

Уровень логирования: `INFO`

Для более подробных логов измени в `main.py`:
```python
logging.basicConfig(level=logging.DEBUG)
```

## 📦 Структура проекта

```
.
├── main.py              # Основной код приложения
├── requirements.txt     # Python зависимости
├── Dockerfile          # Конфигурация Docker для Railway
├── .env.example        # Пример переменных среды
└── README.md           # Документация
```

## 🤝 Поддержка

При возникновении проблем:
1. Проверь логи в Railway
2. Убедись, что все переменные среды настроены корректно
3. Проверь, что API ключи имеют необходимые разрешения

## 📄 Лицензия

MIT