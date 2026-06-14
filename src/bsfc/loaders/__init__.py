"""BSFC Loaders package."""
from bsfc.loaders.base_loader import BaseLoader
from bsfc.loaders.image_loader import ImageLoader
from bsfc.loaders.audio_loader import AudioLoader
from bsfc.loaders.video_loader import VideoLoader
from bsfc.loaders.document_loader import DocumentLoader

__all__ = ["BaseLoader", "ImageLoader", "AudioLoader", "VideoLoader", "DocumentLoader"]
