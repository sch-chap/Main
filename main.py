"""
FastAPI Video Batch Processing Service for n8n Workflow
Supports up to 300 videos from YouTube Shorts and TikTok
"""
import os
import logging
import uuid
import time
from datetime import datetime
from typing import Dict, List
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded
from celery.result import GroupResult, AsyncResult
import redis.asyncio as redis

from models import (
    BatchSubmitRequest,
    BatchSubmitResponse,
    BatchStatusResponse,
    BatchResultsResponse,
    BatchStatus,
    VideoResult,
    VideoStatus,
    HealthResponse,
    MetricsResponse,
)
from tasks import process_video, process_batch, send_webhook_notification

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)

# Global state
app_start_time = time.time()
metrics = {
    "total_batches": 0,
    "total_videos_processed": 0,
    "total_successful": 0,
    "total_failed": 0,
}

# Redis connection for state management
redis_client = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup and shutdown events"""
    # Startup
    global redis_client
    redis_url = os.getenv("REDIS_URL", "redis://localhost:6379/0")
    redis_client = await redis.from_url(redis_url, encoding="utf-8", decode_responses=True)
    logger.info("FastAPI server started successfully")
    logger.info(f"Redis connected: {redis_url}")

    yield

    # Shutdown
    await redis_client.close()
    logger.info("FastAPI server shutting down")


# Initialize FastAPI app
app = FastAPI(
    title="Video Batch Processor for n8n",
    description="Microservice for processing YouTube Shorts and TikTok videos",
    version="1.0.0",
    lifespan=lifespan,
)

# Rate limiting
limiter = Limiter(key_func=get_remote_address)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Configure for production
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# Middleware for request logging
@app.middleware("http")
async def log_requests(request: Request, call_next):
    """Log all incoming requests"""
    start_time = time.time()
    response = await call_next(request)
    process_time = time.time() - start_time
    logger.info(
        f"{request.method} {request.url.path} - {response.status_code} - {process_time:.2f}s"
    )
    return response


@app.get("/", tags=["Root"])
async def root():
    """Root endpoint"""
    return {
        "service": "Video Batch Processor",
        "version": "1.0.0",
        "docs": "/docs",
        "health": "/health",
    }


@app.get("/health", response_model=HealthResponse, tags=["Health"])
async def health_check():
    """Health check endpoint for Railway"""
    try:
        # Check Redis connection
        await redis_client.ping()

        return HealthResponse(
            status="healthy",
            timestamp=datetime.utcnow(),
            version="1.0.0",
        )
    except Exception as e:
        logger.error(f"Health check failed: {e}")
        raise HTTPException(status_code=503, detail="Service unhealthy")


@app.get("/metrics", response_model=MetricsResponse, tags=["Metrics"])
async def get_metrics():
    """Get service metrics"""
    uptime = time.time() - app_start_time

    return MetricsResponse(
        total_batches=metrics["total_batches"],
        total_videos_processed=metrics["total_videos_processed"],
        total_successful=metrics["total_successful"],
        total_failed=metrics["total_failed"],
        uptime_seconds=uptime,
    )


@app.post("/batch/submit", response_model=BatchSubmitResponse, tags=["Batch Processing"])
@limiter.limit("10/minute")
async def submit_batch(request: Request, batch_request: BatchSubmitRequest):
    """
    Submit a batch of videos for processing

    - Accepts up to 300 videos
    - Returns batch_id for tracking
    - Processes videos asynchronously
    """
    try:
        # Generate unique batch ID
        batch_id = str(uuid.uuid4())

        # Prepare videos for processing
        videos_data = [
            {"url": video.url, "id": video.id}
            for video in batch_request.videos
        ]

        # Submit batch for processing
        result = process_batch.apply_async(
            args=[batch_id, videos_data],
            task_id=batch_id,
        )

        # Store batch metadata in Redis
        batch_meta = {
            "batch_id": batch_id,
            "total_videos": len(videos_data),
            "status": BatchStatus.QUEUED.value,
            "created_at": datetime.utcnow().isoformat(),
            "webhook_url": str(batch_request.webhook_url) if batch_request.webhook_url else None,
        }

        await redis_client.hset(f"batch:{batch_id}", mapping=batch_meta)
        await redis_client.expire(f"batch:{batch_id}", 86400)  # Expire after 24h

        # Update metrics
        metrics["total_batches"] += 1

        logger.info(f"Batch {batch_id} submitted with {len(videos_data)} videos")

        return BatchSubmitResponse(
            batch_id=batch_id,
            total_videos=len(videos_data),
            status=BatchStatus.QUEUED,
            message=f"Batch submitted successfully. Use /batch/{batch_id}/status to track progress.",
        )

    except Exception as e:
        logger.error(f"Failed to submit batch: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to submit batch: {str(e)}")


@app.get("/batch/{batch_id}/status", response_model=BatchStatusResponse, tags=["Batch Processing"])
async def get_batch_status(batch_id: str):
    """
    Get status of a batch

    Returns:
    - Overall batch status
    - Progress (completed/failed/pending)
    - Timestamps
    """
    try:
        # Get batch metadata from Redis
        batch_meta = await redis_client.hgetall(f"batch:{batch_id}")

        if not batch_meta:
            raise HTTPException(status_code=404, detail=f"Batch {batch_id} not found")

        # Get Celery task result
        result = AsyncResult(batch_id)

        # Count completed/failed tasks
        completed = 0
        failed = 0
        pending = 0

        if result.ready():
            # Get group result
            group_result = result.get()
            if isinstance(group_result, dict):
                group_id = group_result.get("group_id")
                if group_id:
                    group = GroupResult.restore(group_id)
                    if group:
                        for task in group.results:
                            if task.ready():
                                task_result = task.get()
                                if isinstance(task_result, dict):
                                    status = task_result.get("status")
                                    if status == VideoStatus.COMPLETED.value:
                                        completed += 1
                                    elif status == VideoStatus.FAILED.value:
                                        failed += 1
                            else:
                                pending += 1

        total_videos = int(batch_meta.get("total_videos", 0))
        if pending == 0 and completed + failed < total_videos:
            pending = total_videos - completed - failed

        # Determine batch status
        if completed + failed == total_videos:
            if failed == 0:
                batch_status = BatchStatus.COMPLETED
            elif completed == 0:
                batch_status = BatchStatus.FAILED
            else:
                batch_status = BatchStatus.PARTIALLY_FAILED
        elif completed > 0 or failed > 0:
            batch_status = BatchStatus.PROCESSING
        else:
            batch_status = BatchStatus.QUEUED

        # Update status in Redis
        await redis_client.hset(f"batch:{batch_id}", "status", batch_status.value)
        await redis_client.hset(f"batch:{batch_id}", "updated_at", datetime.utcnow().isoformat())

        progress = ((completed + failed) / total_videos * 100) if total_videos > 0 else 0

        return BatchStatusResponse(
            batch_id=batch_id,
            status=batch_status,
            total_videos=total_videos,
            completed=completed,
            failed=failed,
            pending=pending,
            progress_percentage=round(progress, 2),
            created_at=datetime.fromisoformat(batch_meta["created_at"]),
            updated_at=datetime.utcnow(),
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get batch status: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to get batch status: {str(e)}")


@app.get("/batch/{batch_id}/results", response_model=BatchResultsResponse, tags=["Batch Processing"])
async def get_batch_results(batch_id: str):
    """
    Get all results from a completed batch

    Returns:
    - All processed videos with download URLs
    - Success/failure counts
    - Error details for failed videos
    """
    try:
        # Get batch metadata
        batch_meta = await redis_client.hgetall(f"batch:{batch_id}")

        if not batch_meta:
            raise HTTPException(status_code=404, detail=f"Batch {batch_id} not found")

        # Get Celery results
        result = AsyncResult(batch_id)

        if not result.ready():
            raise HTTPException(
                status_code=425,
                detail="Batch processing not complete. Use /batch/{batch_id}/status to check progress."
            )

        # Collect all video results
        video_results: List[VideoResult] = []
        successful = 0
        failed = 0

        group_result = result.get()
        if isinstance(group_result, dict):
            group_id = group_result.get("group_id")
            if group_id:
                group = GroupResult.restore(group_id)
                if group:
                    for task in group.results:
                        if task.ready():
                            task_result = task.get()
                            if isinstance(task_result, dict):
                                video_result = VideoResult(**task_result)
                                video_results.append(video_result)

                                if video_result.status == VideoStatus.COMPLETED:
                                    successful += 1
                                elif video_result.status == VideoStatus.FAILED:
                                    failed += 1

        # Update metrics
        metrics["total_videos_processed"] += len(video_results)
        metrics["total_successful"] += successful
        metrics["total_failed"] += failed

        # Determine final batch status
        total_videos = len(video_results)
        if failed == 0:
            batch_status = BatchStatus.COMPLETED
        elif successful == 0:
            batch_status = BatchStatus.FAILED
        else:
            batch_status = BatchStatus.PARTIALLY_FAILED

        # Update Redis
        await redis_client.hset(f"batch:{batch_id}", "status", batch_status.value)

        # Send webhook notification if configured
        webhook_url = batch_meta.get("webhook_url")
        if webhook_url:
            send_webhook_notification.delay(
                webhook_url,
                batch_id,
                {
                    "status": batch_status.value,
                    "total_videos": total_videos,
                    "successful": successful,
                    "failed": failed,
                },
            )

        logger.info(f"Batch {batch_id} results retrieved: {successful} successful, {failed} failed")

        return BatchResultsResponse(
            batch_id=batch_id,
            status=batch_status,
            total_videos=total_videos,
            successful=successful,
            failed=failed,
            results=video_results,
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get batch results: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to get batch results: {str(e)}")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=int(os.getenv("PORT", 8000)),
        reload=os.getenv("ENV", "production") == "development",
    )
