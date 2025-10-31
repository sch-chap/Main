"""
Pydantic models for video batch processing service
"""
from pydantic import BaseModel, HttpUrl, Field
from typing import Optional, List
from enum import Enum
from datetime import datetime


class VideoStatus(str, Enum):
    """Status of individual video processing"""
    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"


class BatchStatus(str, Enum):
    """Status of entire batch"""
    QUEUED = "queued"
    PROCESSING = "processing"
    COMPLETED = "completed"
    PARTIALLY_FAILED = "partially_failed"
    FAILED = "failed"


class VideoInput(BaseModel):
    """Single video input"""
    url: str = Field(..., description="YouTube Shorts or TikTok video URL")
    id: str = Field(..., description="Unique identifier for tracking in n8n workflow")


class BatchSubmitRequest(BaseModel):
    """Request to submit a batch of videos for processing"""
    videos: List[VideoInput] = Field(..., min_items=1, max_items=300)
    webhook_url: Optional[HttpUrl] = Field(None, description="Optional webhook for completion notification")


class VideoMetadata(BaseModel):
    """Metadata extracted from processed video"""
    duration: float = Field(..., description="Video duration in seconds")
    resolution: str = Field(..., description="Video resolution (e.g., '1080x1920')")
    has_original_branding: bool = Field(False, description="Whether original branding detected")
    file_size: int = Field(..., description="File size in bytes")
    format: str = Field("mp4", description="Video format")


class VideoResult(BaseModel):
    """Result of processing a single video"""
    status: VideoStatus
    video_id: str
    clean_video_url: Optional[str] = Field(None, description="URL to cleaned video in temporary storage")
    metadata: Optional[VideoMetadata] = None
    error_message: Optional[str] = None
    error_code: Optional[str] = None
    processed_at: Optional[datetime] = None


class BatchSubmitResponse(BaseModel):
    """Response after submitting a batch"""
    batch_id: str = Field(..., description="Unique batch identifier")
    total_videos: int
    status: BatchStatus
    message: str = "Batch submitted successfully"


class BatchStatusResponse(BaseModel):
    """Response for batch status check"""
    batch_id: str
    status: BatchStatus
    total_videos: int
    completed: int
    failed: int
    pending: int
    progress_percentage: float
    created_at: datetime
    updated_at: datetime


class BatchResultsResponse(BaseModel):
    """Response with all processed videos"""
    batch_id: str
    status: BatchStatus
    total_videos: int
    successful: int
    failed: int
    results: List[VideoResult]


class HealthResponse(BaseModel):
    """Health check response"""
    status: str = "healthy"
    timestamp: datetime
    version: str = "1.0.0"


class MetricsResponse(BaseModel):
    """Metrics response"""
    total_batches: int
    total_videos_processed: int
    total_successful: int
    total_failed: int
    uptime_seconds: float
