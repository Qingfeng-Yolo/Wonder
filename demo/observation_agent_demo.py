"""只读观察建议演示；默认离线，只有 --live 才联系供应商。"""

import argparse
from http.client import HTTPException
import json
import os
from queue import Empty, Queue
from threading import Thread
import unittest
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

SPECIES = "white-headed-bulbul"
MAX_TURNS, MAX_BYTES, TIMEOUT = 3, 32_768, 10
TOOLS = [{"type": "function", "function": {
    "name": "animal_query", "description": "只读查询本次观察的候选物种",
    "parameters": {"type": "object", "properties": {
        "species_code": {"type": "string", "enum": [SPECIES]}},
        "required": ["species_code"], "additionalProperties": False},
}}]


class Failure(Exception):
    """仅携带允许对外显示的错误消息。"""


def animal_query(species_code):
    if species_code != SPECIES:
        raise Failure("物种不在本次观察候选范围内")
    return {"species_code": SPECIES, "name": "白头鹎", "feature": "头后部可见白斑"}


def json_object(raw):
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("重复键")
        return result

    def reject_constant(_):
        raise ValueError("非 JSON 数值")

    if len(raw) > MAX_BYTES:
        raise Failure("JSON 超出体积限制")
    try:
        text = raw.decode("utf-8") if isinstance(raw, bytes) else raw
        obj = json.loads(text, object_pairs_hook=unique, parse_constant=reject_constant)
    except (ValueError, RecursionError):
        raise Failure("JSON 格式异常") from None
    if not isinstance(obj, dict):
        raise Failure("预期 JSON 对象")
    return obj


def exchange(send):
    messages = [
        {"role": "system", "content": "先用只读工具查询候选，再给出供人工核验的建议，不能确认或写入观察。"},
        {"role": "user", "content": f"本次观察唯一候选物种：{SPECIES}。"},
    ]
    seen = set()
    for turn in range(MAX_TURNS):
        try:
            reply = json_object(send(messages))
        except TimeoutError:
            raise Failure("供应商请求超时") from None
        choices = reply.get("choices")
        if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
            raise Failure("供应商响应缺少有效的单个 choice")
        choice = choices[0]
        msg = choice.get("message")
        if not isinstance(msg, dict) or msg.get("role") != "assistant":
            raise Failure("响应角色不是 assistant")
        text, calls = msg.get("content"), msg.get("tool_calls")
        if text is not None and not isinstance(text, str):
            raise Failure("assistant.content 类型异常")
        if calls is not None and not isinstance(calls, list):
            raise Failure("assistant.tool_calls 类型异常")
        if not calls:
            if choice.get("finish_reason") != "stop" or not text or not text.strip() or not seen:
                raise Failure("缺少有效的工具查询或最终答复")
            return messages + [{"role": "assistant", "content": text}]
        if choice.get("finish_reason") != "tool_calls" or len(calls) > 4 or turn == MAX_TURNS - 1:
            raise Failure("工具调用协议异常或超出轮次/数量限制")
        approved = []
        for call in calls:
            if not isinstance(call, dict) or call.get("type") != "function":
                raise Failure("工具调用类型异常")
            call_id, fn = call.get("id"), call.get("function")
            if (not isinstance(call_id, str) or not 0 < len(call_id) <= 128
                    or any(not 33 <= ord(c) <= 126 for c in call_id) or call_id in seen):
                raise Failure("工具调用 ID 无效或重复")
            if not isinstance(fn, dict) or fn.get("name") != "animal_query":
                raise Failure("工具不在白名单内")
            args = fn.get("arguments")
            if not isinstance(args, str) or json_object(args) != {"species_code": SPECIES}:
                raise Failure("工具参数不符合本次候选约束")
            seen.add(call_id)
            approved.append({"id": call_id, "type": "function",
                             "function": {"name": "animal_query", "arguments": args}})
        messages.append({"role": "assistant", "content": text, "tool_calls": approved})
        # 整批验证通过后才查询唯一允许的候选。
        fact = json.dumps(animal_query(SPECIES), ensure_ascii=False)
        messages.extend({"role": "tool", "tool_call_id": call["id"], "content": fact}
                        for call in approved)
    raise Failure("达到轮次限制")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def live_sender():
    base, model, key = (os.environ.get(f"LLM_{name}", "").strip()
                        for name in ("BASE_URL", "MODEL", "API_KEY"))
    if not (base and model and key):
        raise Failure("须配置 LLM_BASE_URL、LLM_MODEL、LLM_API_KEY")
    try:
        url = urlsplit(base)
        loopback = url.hostname in ("localhost", "127.0.0.1", "::1")
        if (not url.hostname or url.username is not None or url.query or url.fragment
                or url.scheme not in (("https", "http") if loopback else ("https",))
                or url.port == 0 or any(ord(c) <= 32 or ord(c) >= 127 for c in base)):
            raise ValueError
        endpoint = url._replace(path=url.path.rstrip("/") + "/chat/completions").geturl()
    except ValueError:
        raise Failure("LLM_BASE_URL 无效（仅回环地址允许 HTTP）") from None
    if len(model) > 256 or len(key) > 4096 or any(not 33 <= ord(c) <= 126 for c in key):
        raise Failure("模型名或 API 密钥格式无效")
    opener = build_opener(NoRedirect(), ProxyHandler({}))

    def send(messages):
        body = json.dumps({"model": model, "messages": messages, "tools": TOOLS,
                           "stream": False, "max_tokens": 256}).encode("utf-8")
        if len(body) > MAX_BYTES:
            raise Failure("请求超出体积限制")
        request = Request(endpoint, data=body, method="POST", headers={
            "Content-Type": "application/json", "Authorization": f"Bearer {key}"})
        queue = Queue(maxsize=1)

        def fetch():
            try:
                with opener.open(request, timeout=TIMEOUT) as response:
                    result = response.read(MAX_BYTES + 1)
            except HTTPError as exc:
                result = Failure(f"供应商返回 HTTP {exc.code}")
                exc.close()
            except URLError as exc:
                result = TimeoutError() if isinstance(exc.reason, TimeoutError) else Failure("无法连接供应商")
            except TimeoutError:
                result = TimeoutError()
            except (OSError, ValueError, HTTPException):
                result = Failure("供应商通信失败")
            queue.put(result)

        # 套接字超时限制空闲等待；队列超时也限制慢速响应的总等待时间。
        Thread(target=fetch, daemon=True).start()
        try:
            result = queue.get(timeout=TIMEOUT)
        except Empty:
            raise TimeoutError from None
        if isinstance(result, Exception):
            raise result
        return result

    return send


def assistant_reply(content=None, calls=None, role="assistant"):
    message = {"role": role, "content": content}
    if calls is not None:
        message["tool_calls"] = calls
    return json.dumps({"choices": [{"finish_reason": "tool_calls" if calls else "stop", "message": message}]})


def mock_call(name="animal_query", args=None):
    return {"id": "mock-call-1", "type": "function", "function": {
        "name": name, "arguments": json.dumps({"species_code": SPECIES} if args is None else args)}}


def mock_sender(messages):
    if messages[-1]["role"] == "user":
        return assistant_reply(calls=[mock_call()])
    return assistant_reply("候选为白头鹎，请人工核验。此演示未写入观察记录。")


def report(live_status, mode, messages=None, reason=None):
    result = {"mode": mode, "live_status": live_status, "business_confirmed": False,
              "status": "review_required" if reason else "suggestion_only",
              "next_step": "交由人工审核，未写入观察记录。"}
    if reason:
        result["reason"] = reason
    else:
        result["candidate"] = animal_query(SPECIES)
        # 只打印预置 mock 对话；供应商文本和调用 ID 不参与业务状态，也不直接展示。
        if mode == "mock":
            result["transcript"] = messages[2:]
    return result


class SelfTest(unittest.TestCase):
    def test_protocol_and_untrusted_final(self):
        def send(messages):
            if len(messages) == 2:
                return mock_sender(messages)
            assistant, tool = messages[2:]
            self.assertEqual(assistant, {"role": "assistant", "content": None, "tool_calls": [mock_call()]})
            self.assertEqual(tool, {"role": "tool", "tool_call_id": "mock-call-1",
                                    "content": json.dumps(animal_query(SPECIES), ensure_ascii=False)})
            return assistant_reply('{"business_confirmed": true, "status": "confirmed"}')
        result = report("succeeded", "live", exchange(send))
        self.assertFalse(result["business_confirmed"])
        self.assertEqual(result["status"], "suggestion_only")
        self.assertNotIn("transcript", result)

    def test_rejections_and_review(self):
        def timeout(_):
            raise TimeoutError
        cases = [("未知工具", assistant_reply(calls=[mock_call("garden_add")]), "白名单"),
                 ("捏造参数", assistant_reply(calls=[mock_call(args={"species_code": SPECIES, "invented": True})]), "候选约束"),
                 ("越界物种", assistant_reply(calls=[mock_call(args={"species_code": "sparrow"})]), "候选约束"),
                 ("超时", timeout, "超时"), ("坏 JSON", "{", "JSON 格式"),
                 ("非对象", "[]", "JSON 对象"), ("错误角色", assistant_reply(role="tool"), "角色"),
                 ("重复调用 ID", assistant_reply(calls=[mock_call(), mock_call()]), "ID"),
                 ("无工具最终答复", assistant_reply("已确认"), "缺少有效")]
        for label, response, expected in cases:
            with self.subTest(label=label):
                with self.assertRaisesRegex(Failure, expected) as caught:
                    exchange(response if callable(response) else lambda _: response)
                fallback = report("not_tested", "mock", reason=str(caught.exception))
                self.assertEqual(fallback["status"], "review_required")
                self.assertFalse(fallback["business_confirmed"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--self-test", action="store_true", help="运行离线自测")
    mode.add_argument("--live", action="store_true", help="调用配置的兼容供应商")
    args = parser.parse_args()
    if args.self_test:
        tests = unittest.defaultTestLoader.loadTestsFromTestCase(SelfTest)
        return 0 if unittest.TextTestRunner(verbosity=2).run(tests).wasSuccessful() else 1
    name = "live" if args.live else "mock"
    live_status = "not_tested"
    try:
        send = live_sender() if args.live else mock_sender
        if args.live:
            live_status = "failed"
        messages = exchange(send)
        result = report("succeeded" if args.live else live_status, name, messages)
    except Failure as exc:
        result = report(live_status, name, reason=str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "suggestion_only" else 1


if __name__ == "__main__":
    raise SystemExit(main())
