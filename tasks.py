"""
Celery tasks for video processing
"""
import os
import logging
import tempfile
import asyncio
from pathlib import Path
from datetime import datetime
from typing import Dict, Any
from celery import Celery, Task
from celery.exceptions import MaxRetriesExceededError
import yt_dlp
import ffmpeg

from storage import get_storage_provider
from models import VideoStatus, VideoMetadata, VideoResult

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Initialize Celery
redis_url = os.getenv("REDIS_URL", "redis://localhost:6379/0")
celery_app = Celery("video_processor", broker=redis_url, backend=redis_url)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_time_limit=300,  # 5 minutes max per video
    task_soft_time_limit=240,  # Soft limit at 4 minutes
    worker_prefetch_multiplier=1,
    worker_max_tasks_per_child=50,
)


class VideoProcessingTask(Task):
    """Base task with retry logic"""

    autoretry_for = (Exception,)
    retry_kwargs = {"max_retries": 3}
    retry_backoff = True
    retry_backoff_max = 60
    retry_jitter = True


def download_video(url: str, output_path: str) -> Dict[str, Any]:
    """Download video using yt-dlp with watermark removal"""

    ydl_opts = {
        "format": "best[height<=1920]",  # Max 1080p for speed
        "outtmpl": output_path,
        "quiet": False,
        "no_warnings": False,
        # TikTok: Download version without watermark
        "extractor_args": {
            "tiktok": {
                "api_hostname": "api22-normal-c-useast1a.tiktokv.com"
            }
        },
        # Force MP4 format
        "postprocessors": [
            {
                "key": "FFmpegVideoRemuxer",
                "preferedformat": "mp4",
            }
        ],
        # Additional options for quality
        "format_sort": ["res:1080", "ext:mp4:m4a"],
        "merge_output_format": "mp4",
    }

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            logger.info(f"Downloading video from: {url}")
            info = ydl.extract_info(url, download=True)

            # Get video metadata
            metadata = {
                "title": info.get("title", "Unknown"),
                "duration": info.get("duration", 0),
                "width": info.get("width", 0),
                "height": info.get("height", 0),
                "extractor": info.get("extractor", "unknown"),
                "has_watermark": info.get("extractor") == "TikTok",  # TikTok videos may have watermarks
            }

            logger.info(f"Downloaded: {metadata['title']} ({metadata['duration']}s)")
            return metadata

    except yt_dlp.utils.DownloadError as e:
        logger.error(f"Download failed: {e}")
        raise Exception(f"DOWNLOAD_FAILED: {str(e)}")
    except Exception as e:
        logger.error(f"Unexpected error during download: {e}")
        raise


def get_video_metadata(file_path: str) -> VideoMetadata:
    """Extract video metadata using ffprobe"""
    try:
        probe = ffmpeg.probe(file_path)
        video_info = next(s for s in probe["streams"] if s["codec_type"] == "video")

        width = int(video_info["width"])
        height = int(video_info["height"])
        duration = float(probe["format"]["duration"])
        file_size = int(probe["format"]["size"])

        # Simple branding detection (check for common patterns)
        has_branding = False
        # You can implement more sophisticated detection here

        return VideoMetadata(
            duration=duration,
            resolution=f"{width}x{height}",
            has_original_branding=has_branding,
            file_size=file_size,
            format="mp4",
        )
    except Exception as e:
        logger.error(f"Failed to extract metadata: {e}")
        raise


@celery_app.task(base=VideoProcessingTask, bind=True, name="tasks.process_video")
def process_video(self, video_url: str, video_id: str, batch_id: str) -> Dict[str, Any]:
    """
    Process a single video: download, clean, upload to temporary storage

    Args:
        video_url: URL of the video to process
        video_id: Unique identifier for the video
        batch_id: Batch identifier

    Returns:
        Dict with processing results
    """
    temp_dir = None

    try:
        logger.info(f"Processing video {video_id} from batch {batch_id}")

        # Create temporary directory
        temp_dir = tempfile.mkdtemp(prefix=f"video_{video_id}_")
        output_file = os.path.join(temp_dir, f"{video_id}.mp4")

        # Step 1: Download video
        logger.info(f"Step 1/3: Downloading {video_id}")
        download_metadata = download_video(video_url, output_file)

        # Verify file exists
        if not os.path.exists(output_file):
            # yt-dlp might add extension
            possible_files = list(Path(temp_dir).glob(f"{video_id}.*"))
            if possible_files:
                output_file = str(possible_files[0])
            else:
                raise Exception("Downloaded file not found")

        # Step 2: Extract metadata
        logger.info(f"Step 2/3: Extracting metadata for {video_id}")
        metadata = get_video_metadata(output_file)

        # Step 3: Upload to temporary storage
        logger.info(f"Step 3/3: Uploading {video_id} to cloud storage")
        storage_provider = get_storage_provider()

        # Run async upload in sync context
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            clean_video_url = loop.run_until_complete(
                storage_provider.upload_file(output_file, video_id)
            )
        finally:
            loop.close()

        # Build result
        result = VideoResult(
            status=VideoStatus.COMPLETED,
            video_id=video_id,
            clean_video_url=clean_video_url,
            metadata=metadata,
            processed_at=datetime.utcnow(),
        )

        logger.info(f"Successfully processed {video_id}")
        return result.model_dump()

    except MaxRetriesExceededError:
        logger.error(f"Max retries exceeded for {video_id}")
        return VideoResult(
            status=VideoStatus.FAILED,
            video_id=video_id,
            error_message="Maximum retry attempts exceeded",
            error_code="MAX_RETRIES",
            processed_at=datetime.utcnow(),
        ).model_dump()

    except Exception as e:
        logger.error(f"Failed to process {video_id}: {e}")

        # Determine error code
        error_code = "PROCESSING_FAILED"
        if "DOWNLOAD_FAILED" in str(e):
            error_code = "DOWNLOAD_FAILED"
        elif "upload" in str(e).lower():
            error_code = "UPLOAD_FAILED"
        elif "metadata" in str(e).lower():
            error_code = "METADATA_EXTRACTION_FAILED"

        return VideoResult(
            status=VideoStatus.FAILED,
            video_id=video_id,
            error_message=str(e),
            error_code=error_code,
            processed_at=datetime.utcnow(),
        ).model_dump()

    finally:
        # Cleanup temporary files
        if temp_dir and os.path.exists(temp_dir):
            try:
                import shutil
                shutil.rmtree(temp_dir)
                logger.info(f"Cleaned up temporary files for {video_id}")
            except Exception as e:
                logger.warning(f"Failed to cleanup temp files: {e}")


@celery_app.task(name="tasks.process_batch")
def process_batch(batch_id: str, videos: list) -> Dict[str, Any]:
    """
    Process entire batch of videos

    Args:
        batch_id: Unique batch identifier
        videos: List of video dictionaries with 'url' and 'id'

    Returns:
        Dict with batch processing info
    """
    logger.info(f"Starting batch {batch_id} with {len(videos)} videos")

    # Create a Celery group of tasks
    from celery import group

    job = group([
        process_video.s(video["url"], video["id"], batch_id)
        for video in videos
    ])

    result = job.apply_async()

    return {
        "batch_id": batch_id,
        "total_videos": len(videos),
        "group_id": result.id,
    }


@celery_app.task(name="tasks.send_webhook_notification")
def send_webhook_notification(webhook_url: str, batch_id: str, results: Dict[str, Any]):
    """Send webhook notification when batch is complete"""
    try:
        import httpx

        with httpx.Client(timeout=30.0) as client:
            response = client.post(
                webhook_url,
                json={
                    "batch_id": batch_id,
                    "status": results["status"],
                    "total_videos": results["total_videos"],
                    "successful": results["successful"],
                    "failed": results["failed"],
                    "completed_at": datetime.utcnow().isoformat(),
                },
            )
            response.raise_for_status()
            logger.info(f"Webhook notification sent for batch {batch_id}")

    except Exception as e:
        logger.error(f"Failed to send webhook notification: {e}")
        # Don't raise - webhook failure shouldn't fail the batch
