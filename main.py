import os
import logging
import tempfile
import uuid
from pathlib import Path
from typing import Optional
import json

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
import yt_dlp
import ffmpeg
from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
import dropbox
from dropbox.files import WriteMode
from dropbox.exceptions import ApiError

# Настройка логирования
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(
    title="Video Processing Service",
    description="API для обработки видео из YouTube и TikTok",
    version="1.0.0"
)


# Модели данных
class VideoProcessRequest(BaseModel):
    video_url: str = Field(..., description="Ссылка на видео (YouTube Short или TikTok)")
    logo_url: Optional[str] = Field(None, description="Ссылка на PNG файл логотипа")
    output_filename: Optional[str] = Field(None, description="Желаемое имя для финального видеофайла")
    upload_destination: str = Field(..., description="Куда загрузить видео: 'dropbox' или 'gdrive'")


class VideoProcessResponse(BaseModel):
    status: str
    uploaded_url: Optional[str] = None
    message: Optional[str] = None


# Вспомогательные функции

def download_video(url: str, output_dir: str) -> str:
    """
    Скачивает видео используя yt-dlp.
    Пытается скачать версию без водяных знаков для TikTok.

    Args:
        url: URL видео
        output_dir: Директория для сохранения

    Returns:
        Путь к скачанному файлу
    """
    try:
        output_template = os.path.join(output_dir, f'video_{uuid.uuid4().hex}.%(ext)s')

        ydl_opts = {
            'format': 'best',
            'outtmpl': output_template,
            'quiet': False,
            'no_warnings': False,
            # Для TikTok: пытаться скачать версию без водяных знаков
            'extractor_args': {
                'tiktok': {
                    'api_hostname': 'api16-normal-c-useast1a.tiktokv.com'
                }
            },
            # Дополнительные настройки для лучшего качества
            'postprocessors': [{
                'key': 'FFmpegVideoConvertor',
                'preferedformat': 'mp4',
            }],
        }

        logger.info(f"Начинаю скачивание видео: {url}")

        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            filename = ydl.prepare_filename(info)

        logger.info(f"Видео успешно скачано: {filename}")
        return filename

    except Exception as e:
        logger.error(f"Ошибка при скачивании видео: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Не удалось скачать видео: {str(e)}")


def download_logo(logo_url: str, output_dir: str) -> str:
    """
    Скачивает логотип по URL.

    Args:
        logo_url: URL логотипа
        output_dir: Директория для сохранения

    Returns:
        Путь к скачанному логотипу
    """
    try:
        import requests

        logo_path = os.path.join(output_dir, f'logo_{uuid.uuid4().hex}.png')

        logger.info(f"Скачиваю логотип: {logo_url}")
        response = requests.get(logo_url, timeout=30)
        response.raise_for_status()

        with open(logo_path, 'wb') as f:
            f.write(response.content)

        logger.info(f"Логотип успешно скачан: {logo_path}")
        return logo_path

    except Exception as e:
        logger.error(f"Ошибка при скачивании логотипа: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Не удалось скачать логотип: {str(e)}")


def add_logo_to_video(video_path: str, logo_path: str, output_path: str) -> str:
    """
    Накладывает логотип на видео в правом нижнем углу.

    Args:
        video_path: Путь к исходному видео
        logo_path: Путь к логотипу
        output_path: Путь для сохранения результата

    Returns:
        Путь к обработанному видео
    """
    try:
        logger.info(f"Начинаю наложение логотипа на видео")

        # Получаем информацию о видео
        probe = ffmpeg.probe(video_path)
        video_info = next(s for s in probe['streams'] if s['codec_type'] == 'video')
        width = int(video_info['width'])
        height = int(video_info['height'])

        # Вычисляем размеры и позицию логотипа
        # Логотип будет 15% от ширины видео
        logo_width = int(width * 0.15)
        # Отступы 10% от краёв
        x_offset = int(width * 0.10)
        y_offset = int(height * 0.10)

        # Позиция: правый нижний угол
        x_position = f'W-w-{x_offset}'
        y_position = f'H-h-{y_offset}'

        # Создаём фильтр для наложения логотипа
        input_video = ffmpeg.input(video_path)
        input_logo = ffmpeg.input(logo_path)

        # Масштабируем логотип и накладываем
        (
            ffmpeg
            .filter([input_video, input_logo.filter('scale', logo_width, -1)],
                   'overlay', x=x_position, y=y_position)
            .output(output_path, vcodec='libx264', acodec='aac', strict='experimental')
            .overwrite_output()
            .run(capture_stdout=True, capture_stderr=True)
        )

        logger.info(f"Логотип успешно наложен: {output_path}")
        return output_path

    except ffmpeg.Error as e:
        logger.error(f"Ошибка FFmpeg: {e.stderr.decode()}")
        raise HTTPException(status_code=500, detail=f"Ошибка при обработке видео: {e.stderr.decode()}")
    except Exception as e:
        logger.error(f"Ошибка при наложении логотипа: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Не удалось наложить логотип: {str(e)}")


def upload_to_google_drive(file_path: str, filename: str) -> str:
    """
    Загружает файл в Google Drive.

    Args:
        file_path: Путь к файлу для загрузки
        filename: Имя файла в Google Drive

    Returns:
        Ссылка на загруженный файл
    """
    try:
        logger.info(f"Начинаю загрузку в Google Drive: {filename}")

        # Получаем credentials из переменной среды
        credentials_json = os.getenv('GOOGLE_CREDENTIALS_JSON')
        if not credentials_json:
            raise HTTPException(
                status_code=500,
                detail="GOOGLE_CREDENTIALS_JSON не настроен в переменных среды"
            )

        # Парсим JSON с credentials
        credentials_info = json.loads(credentials_json)
        credentials = service_account.Credentials.from_service_account_info(
            credentials_info,
            scopes=['https://www.googleapis.com/auth/drive.file']
        )

        # Создаём сервис Google Drive
        service = build('drive', 'v3', credentials=credentials)

        # Метаданные файла
        file_metadata = {
            'name': filename,
        }

        # Можно также указать папку, если нужно
        folder_id = os.getenv('GOOGLE_DRIVE_FOLDER_ID')
        if folder_id:
            file_metadata['parents'] = [folder_id]

        # Загружаем файл
        media = MediaFileUpload(file_path, resumable=True)
        file = service.files().create(
            body=file_metadata,
            media_body=media,
            fields='id, webViewLink'
        ).execute()

        file_id = file.get('id')

        # Делаем файл доступным по ссылке (опционально)
        try:
            service.permissions().create(
                fileId=file_id,
                body={'type': 'anyone', 'role': 'reader'}
            ).execute()
        except Exception as perm_error:
            logger.warning(f"Не удалось сделать файл публичным: {perm_error}")

        file_url = file.get('webViewLink', f'https://drive.google.com/file/d/{file_id}/view')
        logger.info(f"Файл успешно загружен в Google Drive: {file_url}")

        return file_url

    except Exception as e:
        logger.error(f"Ошибка при загрузке в Google Drive: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Не удалось загрузить в Google Drive: {str(e)}")


def upload_to_dropbox(file_path: str, filename: str) -> str:
    """
    Загружает файл в Dropbox.

    Args:
        file_path: Путь к файлу для загрузки
        filename: Имя файла в Dropbox

    Returns:
        Ссылка на загруженный файл
    """
    try:
        logger.info(f"Начинаю загрузку в Dropbox: {filename}")

        # Получаем токен из переменной среды
        access_token = os.getenv('DROPBOX_ACCESS_TOKEN')
        if not access_token:
            raise HTTPException(
                status_code=500,
                detail="DROPBOX_ACCESS_TOKEN не настроен в переменных среды"
            )

        # Создаём клиент Dropbox
        dbx = dropbox.Dropbox(access_token)

        # Путь к файлу в Dropbox
        dropbox_path = f'/{filename}'

        # Загружаем файл
        with open(file_path, 'rb') as f:
            file_size = os.path.getsize(file_path)

            # Для больших файлов используем upload_session
            CHUNK_SIZE = 4 * 1024 * 1024  # 4MB

            if file_size <= CHUNK_SIZE:
                dbx.files_upload(f.read(), dropbox_path, mode=WriteMode('overwrite'))
            else:
                # Загружаем большой файл по частям
                upload_session_start_result = dbx.files_upload_session_start(f.read(CHUNK_SIZE))
                cursor = dropbox.files.UploadSessionCursor(
                    session_id=upload_session_start_result.session_id,
                    offset=f.tell()
                )
                commit = dropbox.files.CommitInfo(path=dropbox_path, mode=WriteMode('overwrite'))

                while f.tell() < file_size:
                    if (file_size - f.tell()) <= CHUNK_SIZE:
                        dbx.files_upload_session_finish(f.read(CHUNK_SIZE), cursor, commit)
                    else:
                        dbx.files_upload_session_append_v2(f.read(CHUNK_SIZE), cursor)
                        cursor.offset = f.tell()

        # Создаём общую ссылку
        try:
            shared_link = dbx.sharing_create_shared_link_with_settings(dropbox_path)
            file_url = shared_link.url
        except ApiError as e:
            if e.error.is_shared_link_already_exists():
                links = dbx.sharing_list_shared_links(path=dropbox_path)
                file_url = links.links[0].url
            else:
                raise

        # Преобразуем ссылку для прямого просмотра (заменяем dl=0 на dl=1)
        file_url = file_url.replace('dl=0', 'dl=1')

        logger.info(f"Файл успешно загружен в Dropbox: {file_url}")
        return file_url

    except Exception as e:
        logger.error(f"Ошибка при загрузке в Dropbox: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Не удалось загрузить в Dropbox: {str(e)}")


def cleanup_files(*file_paths):
    """Удаляет временные файлы."""
    for file_path in file_paths:
        try:
            if file_path and os.path.exists(file_path):
                os.remove(file_path)
                logger.info(f"Удалён временный файл: {file_path}")
        except Exception as e:
            logger.warning(f"Не удалось удалить файл {file_path}: {str(e)}")


# API Endpoints

@app.get("/")
async def root():
    """Корневой endpoint для проверки работоспособности API."""
    return {
        "message": "Video Processing Service API",
        "status": "running",
        "version": "1.0.0"
    }


@app.get("/health")
async def health_check():
    """Health check endpoint для Railway."""
    return {"status": "healthy"}


@app.post("/process-video", response_model=VideoProcessResponse)
async def process_video(request: VideoProcessRequest):
    """
    Обрабатывает видео: скачивает, добавляет логотип и загружает в облако.

    Args:
        request: Данные запроса с параметрами обработки

    Returns:
        Результат обработки с ссылкой на загруженный файл
    """
    temp_dir = None
    video_file = None
    logo_file = None
    output_file = None

    try:
        # Создаём временную директорию
        temp_dir = tempfile.mkdtemp()
        logger.info(f"Создана временная директория: {temp_dir}")

        # Валидация upload_destination
        if request.upload_destination not in ['gdrive', 'dropbox']:
            raise HTTPException(
                status_code=400,
                detail="upload_destination должен быть 'gdrive' или 'dropbox'"
            )

        # Шаг 1: Скачиваем видео
        video_file = download_video(request.video_url, temp_dir)

        # Определяем имя выходного файла
        if request.output_filename:
            output_filename = request.output_filename
            if not output_filename.endswith('.mp4'):
                output_filename += '.mp4'
        else:
            output_filename = f'processed_video_{uuid.uuid4().hex}.mp4'

        # Шаг 2: Накладываем логотип (если указан)
        if request.logo_url:
            logo_file = download_logo(request.logo_url, temp_dir)
            output_file = os.path.join(temp_dir, f'branded_{uuid.uuid4().hex}.mp4')
            add_logo_to_video(video_file, logo_file, output_file)
        else:
            # Если логотип не нужен, используем скачанное видео
            output_file = video_file

        # Шаг 3: Загружаем в облако
        if request.upload_destination == 'gdrive':
            uploaded_url = upload_to_google_drive(output_file, output_filename)
        else:  # dropbox
            uploaded_url = upload_to_dropbox(output_file, output_filename)

        # Шаг 4: Очистка временных файлов
        cleanup_files(video_file, logo_file, output_file)
        if temp_dir and os.path.exists(temp_dir):
            os.rmdir(temp_dir)
            logger.info(f"Удалена временная директория: {temp_dir}")

        # Шаг 5: Возвращаем успешный результат
        return VideoProcessResponse(
            status="success",
            uploaded_url=uploaded_url
        )

    except HTTPException:
        # Перебрасываем HTTP исключения как есть
        cleanup_files(video_file, logo_file, output_file)
        if temp_dir and os.path.exists(temp_dir):
            try:
                os.rmdir(temp_dir)
            except:
                pass
        raise

    except Exception as e:
        # Обрабатываем неожиданные ошибки
        logger.error(f"Неожиданная ошибка: {str(e)}", exc_info=True)
        cleanup_files(video_file, logo_file, output_file)
        if temp_dir and os.path.exists(temp_dir):
            try:
                os.rmdir(temp_dir)
            except:
                pass

        return VideoProcessResponse(
            status="error",
            message=f"Произошла ошибка при обработке видео: {str(e)}"
        )


if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("PORT", 8000))
    uvicorn.run(app, host="0.0.0.0", port=port)
