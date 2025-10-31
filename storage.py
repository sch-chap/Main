"""
Storage module for uploading processed videos to temporary cloud storage
Supports: Cloudinary, AWS S3, Uploadcare
"""
import os
import logging
from typing import Optional
from pathlib import Path
from abc import ABC, abstractmethod

logger = logging.getLogger(__name__)


class StorageProvider(ABC):
    """Abstract base class for storage providers"""

    @abstractmethod
    async def upload_file(self, file_path: str, video_id: str) -> str:
        """Upload file and return public URL"""
        pass


class CloudinaryStorage(StorageProvider):
    """Cloudinary storage provider"""

    def __init__(self):
        try:
            import cloudinary
            import cloudinary.uploader

            cloudinary_url = os.getenv("CLOUDINARY_URL")
            if not cloudinary_url:
                raise ValueError("CLOUDINARY_URL environment variable not set")

            cloudinary.config(cloudinary_url=cloudinary_url)
            self.uploader = cloudinary.uploader
            logger.info("Cloudinary storage initialized")
        except ImportError:
            raise ImportError("cloudinary package not installed. Run: pip install cloudinary")

    async def upload_file(self, file_path: str, video_id: str) -> str:
        """Upload video to Cloudinary"""
        try:
            result = self.uploader.upload(
                file_path,
                resource_type="video",
                public_id=f"wongaafx/{video_id}",
                folder="temp_videos",
                # Auto-delete after 24 hours
                tags=["temporary", "wongaafx"],
            )
            url = result.get("secure_url")
            logger.info(f"Uploaded {video_id} to Cloudinary: {url}")
            return url
        except Exception as e:
            logger.error(f"Cloudinary upload failed for {video_id}: {e}")
            raise


class S3Storage(StorageProvider):
    """AWS S3 storage provider"""

    def __init__(self):
        try:
            import boto3

            self.bucket_name = os.getenv("AWS_S3_BUCKET")
            if not self.bucket_name:
                raise ValueError("AWS_S3_BUCKET environment variable not set")

            self.s3_client = boto3.client(
                's3',
                aws_access_key_id=os.getenv("AWS_ACCESS_KEY_ID"),
                aws_secret_access_key=os.getenv("AWS_SECRET_ACCESS_KEY"),
                region_name=os.getenv("AWS_REGION", "us-east-1")
            )
            logger.info("S3 storage initialized")
        except ImportError:
            raise ImportError("boto3 package not installed. Run: pip install boto3")

    async def upload_file(self, file_path: str, video_id: str) -> str:
        """Upload video to S3"""
        try:
            key = f"temp_videos/{video_id}.mp4"

            self.s3_client.upload_file(
                file_path,
                self.bucket_name,
                key,
                ExtraArgs={
                    'ContentType': 'video/mp4',
                    # Make publicly accessible
                    'ACL': 'public-read',
                    # Auto-delete after 24 hours using lifecycle rule
                    'Metadata': {'auto-delete': 'true'}
                }
            )

            region = os.getenv("AWS_REGION", "us-east-1")
            url = f"https://{self.bucket_name}.s3.{region}.amazonaws.com/{key}"
            logger.info(f"Uploaded {video_id} to S3: {url}")
            return url
        except Exception as e:
            logger.error(f"S3 upload failed for {video_id}: {e}")
            raise


class UploadcareStorage(StorageProvider):
    """Uploadcare storage provider"""

    def __init__(self):
        try:
            from pyuploadcare import Uploadcare

            public_key = os.getenv("UPLOADCARE_PUBLIC_KEY")
            secret_key = os.getenv("UPLOADCARE_SECRET_KEY")

            if not public_key or not secret_key:
                raise ValueError("UPLOADCARE_PUBLIC_KEY and UPLOADCARE_SECRET_KEY required")

            self.uploadcare = Uploadcare(public_key=public_key, secret_key=secret_key)
            logger.info("Uploadcare storage initialized")
        except ImportError:
            raise ImportError("pyuploadcare package not installed. Run: pip install pyuploadcare")

    async def upload_file(self, file_path: str, video_id: str) -> str:
        """Upload video to Uploadcare"""
        try:
            with open(file_path, 'rb') as file_obj:
                ucare_file = self.uploadcare.upload(file_obj)

            url = ucare_file.cdn_url
            logger.info(f"Uploaded {video_id} to Uploadcare: {url}")
            return url
        except Exception as e:
            logger.error(f"Uploadcare upload failed for {video_id}: {e}")
            raise


class LocalStorage(StorageProvider):
    """Local storage for development/testing"""

    def __init__(self):
        self.base_url = os.getenv("LOCAL_STORAGE_URL", "http://localhost:8000/files")
        self.storage_dir = Path("/tmp/video_storage")
        self.storage_dir.mkdir(exist_ok=True)
        logger.info("Local storage initialized")

    async def upload_file(self, file_path: str, video_id: str) -> str:
        """Copy file to local storage"""
        try:
            import shutil

            dest_path = self.storage_dir / f"{video_id}.mp4"
            shutil.copy2(file_path, dest_path)

            url = f"{self.base_url}/{video_id}.mp4"
            logger.info(f"Copied {video_id} to local storage: {url}")
            return url
        except Exception as e:
            logger.error(f"Local storage failed for {video_id}: {e}")
            raise


def get_storage_provider() -> StorageProvider:
    """Factory function to get configured storage provider"""

    # Priority order: Cloudinary > S3 > Uploadcare > Local
    if os.getenv("CLOUDINARY_URL"):
        return CloudinaryStorage()
    elif os.getenv("AWS_S3_BUCKET"):
        return S3Storage()
    elif os.getenv("UPLOADCARE_PUBLIC_KEY"):
        return UploadcareStorage()
    else:
        logger.warning("No cloud storage configured, using local storage")
        return LocalStorage()
