from app.core.config import settings


class BirdRecognizer:
    """Replace this provider with a real bird classifier after model access is confirmed."""

    def recognize(self, media_ids: list[str]) -> dict:
        if settings.recognizer_provider != "mock":
            raise RuntimeError(f"Recognizer provider {settings.recognizer_provider!r} is not configured")
        return {
            "species_id": "bird_001",
            "common_name": "白头鹎",
            "scientific_name": "Pycnonotus sinensis",
            "confidence": 0.92,
            "visible_evidence": ["演示候选：头部浅色区域", "演示候选：常见城市林缘鸟类"],
            "provider": "mock",
        }
