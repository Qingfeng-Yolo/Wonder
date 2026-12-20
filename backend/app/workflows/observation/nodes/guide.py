from app.workflows.observation.state import ObservationState


def guide_node(state: ObservationState) -> dict:
    candidate = state["candidate"]
    knowledge = state.get("knowledge", {})
    if state.get("provider") == "hardware":
        status = state.get("recognition_status")
        name = candidate.get("common_name")
        messages = {
            "no_result": "设备没有返回识别名称，已保留这次照片。",
            "unmatched": "没有找到与设备名称准确匹配的鸟种，已保留这次观察。",
            "ambiguous": "设备名称对应多个候选，请对照照片核对后再试。",
            "unavailable": "暂时无法获取可靠的物种匹配结果，已保留这次观察。",
        }
        summary = f"设备名称匹配到{name}的资料，请对照原图确认。" if name else messages[status]
        return {
            "summary": summary,
            "prompt": {
                "text": f"你确认照片里是{name}，想把它带回花园吗？" if name else summary,
                "choices": ["add_to_garden", "later", "ignore"] if name else ["later", "ignore"],
            },
            "steps": state.get("steps", []) + [{"step": "guidance_ready", "status": "completed"}],
        }

    if state.get("provider") == "mock":
        summary = "这是演示识别候选，不代表真实照片识别结果。" + knowledge.get("child_friendly_fact", "我们还在整理它的资料。")
    else:
        summary = knowledge.get("child_friendly_fact", "我们还没有找到足够可靠的资料。")
    return {
        "summary": summary,
        "prompt": {
            "text": f"这次发现可能是{candidate['common_name']}。你想把它带回花园吗？",
            "choices": ["add_to_garden", "later", "ignore"],
        },
        "steps": state.get("steps", []) + [{"step": "guidance_ready", "status": "completed"}],
    }
