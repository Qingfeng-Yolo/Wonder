"""Local configuration for the Pineacam Wonder app.

Edit this file on the device before running the app. Keep API keys out of Git.
"""

# Wi-Fi used by the camera.
WIFI_SSID = "CHANGE_ME"
WIFI_PASSWORD = "CHANGE_ME"

# Wonder API. Use an HTTPS URL in a deployed environment.
WONDER_API_BASE = "https://your-wonder-host.example.com/api/v1"
WONDER_DEVICE_ID = "cam_demo_001"
WONDER_DEVICE_TOKEN = "CHANGE_ME"

# MAP OpenAI-compatible API. Create this key in the MAP console.
MAP_API_BASE = "https://api.modelbest.cn/v1"
MAP_API_KEY = "CHANGE_ME"
MAP_MODEL = "MiniCPM-V-4.7-1B"

# The first version captures one image on app start. The image is resized by
# the camera settings rather than by a second copy in memory.
CAMERA_WIDTH = 640
CAMERA_HEIGHT = 480
CAMERA_FPS = 30
JPEG_QUALITY = 90
