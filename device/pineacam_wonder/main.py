"""Pineacam -> MAP -> Wonder one-shot capture app.

The app uses the MaixPy APIs documented for MaixCAM2 and the Wonder device
upload API. It captures one JPEG when started, asks MAP for a short species
name, uploads the JPEG to Wonder, and creates an observation.
"""

import base64
import json
import os
import time
import uuid

import requests
from maix import camera, err, network

import config


BUSY_FILE = "/maixapp/modelbest/run/busy"


def set_busy(enabled):
    """Tell the preinstalled OTA flow that camera/model resources are busy."""
    try:
        if enabled:
            with open(BUSY_FILE, "w") as output:
                output.write(str(os.getpid()))
        elif os.path.exists(BUSY_FILE):
            os.remove(BUSY_FILE)
    except OSError as exc:
        # A missing marker directory should not hide the actual upload error.
        print("busy marker warning:", exc)


def connect_wifi():
    wifi = network.wifi.Wifi()
    current_ip = wifi.get_ip()
    if current_ip:
        print("Wi-Fi already connected:", current_ip)
        return wifi

    print("connecting Wi-Fi:", config.WIFI_SSID)
    result = wifi.connect(
        config.WIFI_SSID,
        config.WIFI_PASSWORD,
        wait=True,
        timeout=60,
    )
    err.check_raise(result, "Wi-Fi connection failed")
    print("Wi-Fi IP:", wifi.get_ip())
    return wifi


def response_json(response, label):
    if response.status_code < 200 or response.status_code >= 300:
        raise RuntimeError(
            "%s failed with HTTP %s: %s"
            % (label, response.status_code, response.text)
        )
    try:
        return response.json()
    except Exception as exc:
        raise RuntimeError("%s returned invalid JSON" % label) from exc


def capture_jpeg():
    cam = camera.Camera(
        width=config.CAMERA_WIDTH,
        height=config.CAMERA_HEIGHT,
        fps=config.CAMERA_FPS,
    )
    try:
        # Let exposure and white balance settle before the capture.
        cam.skip_frames(30)
        frame = cam.read()
        if frame is None:
            raise RuntimeError("camera returned no frame")
        jpeg = frame.to_jpeg(config.JPEG_QUALITY).to_bytes()
        if not jpeg:
            raise RuntimeError("camera returned an empty JPEG")
        return jpeg
    finally:
        # Pineacam docs require closing the camera before model/network work.
        cam.close()


def map_content_text(body):
    choices = body.get("choices") or []
    if not choices:
        return ""
    message = choices[0].get("message") or {}
    content = message.get("content", "")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
        return "".join(parts).strip()
    return str(content).strip()


def map_recognize(jpeg):
    image_data = base64.b64encode(jpeg).decode("ascii")
    request_body = {
        "model": config.MAP_MODEL,
        "messages": [
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": (
                            "请识别图片中的主要动物或鸟类。"
                            "只返回一个中文名称，不要解释。"
                            "无法判断时只返回 null。"
                        ),
                    },
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": "data:image/jpeg;base64," + image_data
                        },
                    },
                ],
            }
        ],
        "temperature": 0.1,
    }
    response = requests.post(
        config.MAP_API_BASE.rstrip("/") + "/chat/completions",
        headers={
            "Authorization": "Bearer " + config.MAP_API_KEY,
            "Content-Type": "application/json",
        },
        data=json.dumps(request_body),
        timeout=90,
    )
    body = response_json(response, "MAP recognition")
    text = map_content_text(body).strip().strip("`")
    if not text or text.lower() in {"null", "none", "无法判断", "无法识别"}:
        return None
    # The prompt asks for one name. Trim accidental surrounding whitespace and
    # keep the value within Wonder's 120-character field limit.
    return text[:120]


def request_upload(capture_id, jpeg):
    body = {
        "device_id": config.WONDER_DEVICE_ID,
        "capture_id": capture_id,
        "media_type": "image",
        "content_type": "image/jpeg",
        "size_bytes": len(jpeg),
        "captured_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    response = requests.post(
        config.WONDER_API_BASE.rstrip("/") + "/device/uploads",
        headers={
            "Authorization": "Bearer " + config.WONDER_DEVICE_TOKEN,
            "Content-Type": "application/json",
        },
        data=json.dumps(body),
        timeout=30,
    )
    result = response_json(response, "Wonder upload request")
    return body, result["data"]


def upload_jpeg(upload_url, jpeg):
    response = requests.put(
        upload_url,
        headers={"Content-Type": "image/jpeg"},
        data=jpeg,
        timeout=60,
    )
    if response.status_code < 200 or response.status_code >= 300:
        raise RuntimeError(
            "Wonder media upload failed with HTTP %s: %s"
            % (response.status_code, response.text)
        )


def create_observation(capture_id, captured_at, media_id, recognition_result):
    body = {
        "device_id": config.WONDER_DEVICE_ID,
        "capture_id": capture_id,
        "media_ids": [media_id],
        "captured_at": captured_at,
        "recognition_result": recognition_result,
    }
    response = requests.post(
        config.WONDER_API_BASE.rstrip("/") + "/device/observations",
        headers={
            "Authorization": "Bearer " + config.WONDER_DEVICE_TOKEN,
            "Content-Type": "application/json",
        },
        data=json.dumps(body),
        timeout=30,
    )
    return response_json(response, "Wonder observation")


def main():
    set_busy(True)
    try:
        connect_wifi()
        capture_id = "cap_" + uuid.uuid4().hex
        jpeg = capture_jpeg()
        print("captured JPEG bytes:", len(jpeg))

        recognition_result = map_recognize(jpeg)
        print("MAP recognition:", recognition_result)

        metadata, upload = request_upload(capture_id, jpeg)
        upload_jpeg(upload["upload_url"], jpeg)
        observation = create_observation(
            capture_id,
            metadata["captured_at"],
            upload["media_id"],
            recognition_result,
        )
        print("Wonder observation:", observation)
    finally:
        set_busy(False)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("capture failed:", exc)
