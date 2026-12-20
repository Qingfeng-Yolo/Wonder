# Pineacam Wonder Capture

这是一个按松果 CAM 板端文档编写的 MaixPy 应用示例。它会在启动时完成一次完整链路：

```text
CAM 拍照 → MAP 视觉识别 → Wonder 申请上传地址 → 上传 JPEG → 创建观察任务
```

## 1. 修改配置

编辑 `config.py`，填写 Wi‑Fi、Wonder 设备令牌和 MAP API Key。API Key 只放在 CAM 本地，不要提交到 Git。

`WONDER_API_BASE` 要填到 `/api/v1`，例如：

```python
WONDER_API_BASE = "https://example.com/api/v1"
```

开发阶段如果电脑和 CAM 在同一个局域网，可以填电脑的局域网地址，例如：

```python
WONDER_API_BASE = "http://192.168.1.20:8000/api/v1"
```

电脑上的后端需要监听局域网地址，防火墙也要允许端口访问。

## 2. 先运行验证

把 `main.py`、`config.py` 和 `app.yaml` 放到 MaixVision 项目中运行。启动后应用会自动拍一张照片，退出摄像头，再调用 MAP 和 Wonder。

## 3. 安装到 CAM

官方支持使用 `maixtool deploy`。在本目录执行：

```bash
maixtool deploy
```

保持电脑和 CAM 在同一个 Wi‑Fi，在 CAM 的应用商店中扫描命令输出的二维码。

也可以通过 SSH 直接复制文件。假设 CAM 地址是 `192.168.1.50`：

```bash
ssh root@192.168.1.50 "mkdir -p /maixapp/apps/wonder_capture"
scp app.yaml main.py config.py root@192.168.1.50:/maixapp/apps/wonder_capture/
ssh root@192.168.1.50 "python3 /maixapp/apps/gen_app_info.py"
```

刷新 CAM 首页后，打开“Wonder 观察上传”。

## 4. 当前示例的范围

- 应用启动后自动拍摄一张图片，便于先验证链路。
- MAP 结果要求只返回一个中文名称，失败时会提交 `null`。
- 应用没有包含触摸按钮和连续拍摄循环，确认链路跑通后再加交互。
- 使用的是 Wonder 当前演示设备接口，设备 ID 和令牌需要与后端配置一致。
