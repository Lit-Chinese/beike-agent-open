from __future__ import annotations

import base64
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from pptkit.image_agent import (
    DEFAULT_MODEL,
    ImageGenerationRequest,
    ImageVersion,
    QwenImageConfig,
    build_image_prompt,
    generate_image,
    image_config_status,
    plan_image_prompt,
)
from pptkit.media_common import MediaGenerationError
from pptkit.media_common import OpenMAICConfig


PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


class FakeImageTransport:
    def __init__(self, *, fail: bool = False):
        self.fail = fail
        self.payload = None

    def post_json(self, url, *, headers, payload, timeout):
        self.payload = payload
        assert headers["Authorization"].startswith("Bearer ")
        if self.fail:
            raise MediaGenerationError("当前账户未开通这个图片模型。")
        return {
            "output": {
                "choices": [
                    {"message": {"content": [{"image": "https://example.com/result.png"}]}}
                ]
            }
        }

    def download(self, url, *, timeout, max_bytes):
        return PNG_1X1, "image/png"


class FakeOpenMAICImageTransport:
    def __init__(self):
        self.headers = None
        self.payload = None

    def post_json(self, url, *, headers, payload, timeout):
        assert url.endswith("/api/generate/image")
        self.headers = headers
        self.payload = payload
        return {
            "success": True,
            "data": {"result": {"base64": base64.b64encode(PNG_1X1).decode("ascii")}},
        }

    def download(self, url, *, timeout, max_bytes):
        assert url.endswith("/api/health")
        return b'{"success":true,"capabilities":{"imageGeneration":true,"tts":true}}', "application/json"


class DataInspectionFailureTransport(FakeImageTransport):
    def __init__(self):
        super().__init__()
        self.calls = 0
        self.prompts = []

    def post_json(self, url, *, headers, payload, timeout):
        self.calls += 1
        content = (
            ((payload.get("input") or {}).get("messages") or [{}])[0].get("content") or []
        )
        self.prompts.append(
            next((item.get("text") for item in content if isinstance(item, dict) and item.get("text")), "")
        )
        raise MediaGenerationError(
            '媒体服务拒绝了请求（400）：{"request_id":"secret",'
            '"code":"DataInspectionFailed","message":"Input data may contain inappropriate content"}'
        )


class DamagedImageTransport(FakeImageTransport):
    def download(self, url, *, timeout, max_bytes):
        # 头部看似 PNG，但没有任何可解码的像素块。
        return b"\x89PNG\r\n\x1a\n" + (b"\x00" * 32), "image/png"


class ProviderFailureTransport(FakeImageTransport):
    def __init__(self, message: str):
        super().__init__()
        self.message = message

    def post_json(self, url, *, headers, payload, timeout):
        del url, headers, payload, timeout
        raise MediaGenerationError(self.message)


class NoImageUrlTransport(FakeImageTransport):
    def post_json(self, url, *, headers, payload, timeout):
        del url, headers, payload, timeout
        return {"output": {"choices": [{"message": {"content": []}}]}}


def test_config_status_never_exposes_key(tmp_path):
    status = image_config_status(
        tmp_path / "missing.env",
        environ={"DASHSCOPE_API_KEY": "secret-value", "QWEN_IMAGE_MODEL": "qwen-image-max"},
    )
    assert status["configured"] is True
    assert status["model"] == "qwen-image-max"
    assert "secret-value" not in repr(status)
    assert "api_key" not in status


def test_default_model_uses_cost_effective_generation_and_editing_model(tmp_path):
    status = image_config_status(
        tmp_path / "missing.env",
        environ={"DASHSCOPE_API_KEY": "secret-value"},
    )
    assert DEFAULT_MODEL == "qwen-image-2.0"
    assert status["model"] == "qwen-image-2.0"


def test_prompt_carries_material_current_version_and_feedback(tmp_path):
    request = ImageGenerationRequest(
        prompt="做一张餐厅点菜情境图",
        output_dir=tmp_path,
        materials={"words": ["菜单", "服务员"]},
        current_version=ImageVersion(description="一名教师站在餐厅柜台前", version=2),
        feedback="把教师换成韩国大学生，柜台和菜单不要动",
    )
    prompt, negative = build_image_prompt(request)
    assert "菜单" in prompt
    assert "一名教师站在餐厅柜台前" in prompt
    assert "把教师换成韩国大学生" in prompt
    assert "未点名内容尽量保持" in prompt
    assert "错误汉字" in negative


def test_current_image_is_described_before_semantic_revision(tmp_path):
    current = tmp_path / "current.png"
    current.write_bytes(PNG_1X1)
    called = []

    prompt, _ = build_image_prompt(
        ImageGenerationRequest(
            prompt="调整人物",
            feedback="人物改成两名大学生",
            output_dir=tmp_path,
            current_version=ImageVersion(path=current, version=1),
        ),
        describe_image=lambda path: called.append(path) or "白底、两个人、右侧留白",
    )

    assert called == [current]
    assert "白底、两个人、右侧留白" in prompt


def test_generate_image_writes_verified_real_file(tmp_path):
    transport = FakeImageTransport()
    current = tmp_path / "current.png"
    current.write_bytes(PNG_1X1)
    result = generate_image(
        ImageGenerationRequest(
            prompt="生成一张适合初级中文课的水果摊情境图",
            feedback="不要在图片内加字",
            output_dir=tmp_path,
            current_version=ImageVersion(
                path=current,
                description="水果摊正面视角",
                version=2,
            ),
            aspect_ratio="4:3",
        ),
        config=QwenImageConfig(api_key="test-key", model="qwen-image-2.0"),
        transport=transport,
    )

    assert result.status == "ready"
    assert result.path == tmp_path / "teaching-image-v003.png"
    assert result.path.read_bytes() == PNG_1X1
    assert result.width == 1 and result.height == 1
    assert result.metadata["revision_mode"] == "image-edit"
    assert result.metadata["input_mode"] == "image-and-text"
    assert result.metadata["file_validation"]["status"] == "passed"
    assert result.metadata["semantic_review"] == "not_run_by_product_policy"
    assert transport.payload["parameters"]["size"] == "1472*1104"
    content = transport.payload["input"]["messages"][0]["content"]
    assert content[0]["image"].startswith("data:image/png;base64,")
    assert "不要在图片内加字" in content[1]["text"]


def test_ds_prompt_plan_drives_real_image_request_and_preserves_teacher_words(tmp_path):
    transport = FakeImageTransport()
    planner_calls = []

    def planner(system: str, prompt: str) -> str:
        planner_calls.append((system, prompt))
        return """{
          "operation": "generate",
          "teaching_purpose": "HSK1动作词投屏图",
          "subject": "卡通小狗",
          "action": "低头喝水",
          "scene": "明亮室内",
          "visual_style": "简洁卡通",
          "composition": "主体居中、水碗清晰",
          "aspect_ratio": "1:1",
          "required_elements": ["小狗", "水碗", "喝水动作"],
          "preserve_elements": [],
          "modify_elements": [],
          "forbidden_elements": ["水印", "图内文字"],
          "text_policy": "不加文字",
          "optimized_prompt": "一只简洁卡通小狗在明亮室内低头喝水，主体居中，水碗和动作清晰，适合HSK1投屏",
          "negative_prompt": "水印、图内文字"
        }"""

    result = generate_image(
        ImageGenerationRequest(
            prompt="生成一个卡通的 小狗喝水的",
            materials={
                "Supervisor 专业智能体工作单": {
                    "目标对象": {"operation": "generate_image"},
                    "保留项": [],
                },
                "学情": "HSK1",
            },
            output_dir=tmp_path,
            aspect_ratio="16:9",
        ),
        config=QwenImageConfig(api_key="test-key"),
        transport=transport,
        prompt_planner=planner,
    )

    assert result.status == "ready"
    assert len(planner_calls) == 1
    # 系统提示词前面不带角色前言（“图片智能体……”），这里不要求
    assert "Supervisor" in planner_calls[0][1]
    sent_text = transport.payload["input"]["messages"][0]["content"][-1]["text"]
    assert "生成一个卡通的 小狗喝水的" in sent_text
    assert "一只简洁卡通小狗在明亮室内低头喝水" in sent_text
    # 规划器想改成1:1也不能覆盖工作单的16:9。
    assert result.metadata["prompt_plan"]["aspect_ratio"] == "16:9"
    assert result.metadata["fallback_used"] is False
    assert result.metadata["teacher_prompt"] == "生成一个卡通的 小狗喝水的"
    assert result.metadata["optimized_prompt"] == result.prompt
    # 不记 role_prompt_version（角色提示词版本）


def test_broken_ds_prompt_plan_falls_back_without_blocking_image_generation(tmp_path):
    transport = FakeImageTransport()
    result = generate_image(
        ImageGenerationRequest(
            prompt="生成一只放在白色桌面上的苹果",
            output_dir=tmp_path,
        ),
        config=QwenImageConfig(api_key="test-key"),
        transport=transport,
        prompt_planner=lambda _system, _prompt: "这不是JSON",
    )

    assert result.status == "ready"
    assert result.path is not None and result.path.is_file()
    assert result.metadata["fallback_used"] is True
    assert result.metadata["prompt_plan"]["status"] == "deterministic_fallback"
    sent_text = transport.payload["input"]["messages"][0]["content"][-1]["text"]
    assert "生成一只放在白色桌面上的苹果" in sent_text


def test_edit_prompt_plan_keeps_real_source_and_modify_preserve_boundaries(tmp_path):
    current = tmp_path / "current.png"
    current.write_bytes(PNG_1X1)
    transport = FakeImageTransport()
    captured_planner_input = []

    def planner(_system: str, prompt: str) -> str:
        captured_planner_input.append(prompt)
        return """{
          "operation": "edit",
          "teaching_purpose": "课堂动作词教学",
          "subject": "小狗",
          "action": "喝水",
          "scene": "简洁背景",
          "visual_style": "保持原图",
          "composition": "保持原构图",
          "aspect_ratio": "16:9",
          "required_elements": ["小狗", "水碗"],
          "preserve_elements": ["小狗", "水碗", "动作", "构图"],
          "modify_elements": ["背景"],
          "forbidden_elements": ["改变小狗"],
          "text_policy": "不加字",
          "optimized_prompt": "仅将背景简化，小狗、水碗、喝水动作和原构图完全保持",
          "negative_prompt": "不要替换主体"
        }"""

    result = generate_image(
        ImageGenerationRequest(
            prompt="背景改简单，小狗不动",
            feedback="背景改简单，小狗不动",
            output_dir=tmp_path,
            current_version=ImageVersion(
                path=current,
                description="小狗在喝水",
                version=1,
                source={"origin": "generated", "asset_id": "image-1"},
            ),
        ),
        config=QwenImageConfig(api_key="test-key", model="qwen-image-2.0"),
        transport=transport,
        prompt_planner=planner,
    )

    assert result.status == "ready"
    planner_payload = captured_planner_input[0]
    assert '"content_hash": "sha256:' in planner_payload
    assert '"real_image_will_be_sent_to_editor": true' in planner_payload
    content = transport.payload["input"]["messages"][0]["content"]
    assert content[0]["image"].startswith("data:image/png;base64,")
    assert 'modify_elements: ["背景"]' in content[1]["text"]
    assert "小狗" in content[1]["text"] and "preserve_elements" in content[1]["text"]
    assert result.metadata["prompt_plan"]["preserve_elements"] == [
        "小狗",
        "水碗",
        "动作",
        "构图",
    ]


def test_openmaic_image_route_is_preferred_when_healthy(tmp_path):
    transport = FakeOpenMAICImageTransport()
    result = generate_image(
        ImageGenerationRequest(prompt="生成课堂插图", output_dir=tmp_path, aspect_ratio="1:1"),
        transport=transport,
        openmaic=OpenMAICConfig(base_url="https://maic.example.test"),
    )

    assert result.status == "ready"
    assert result.metadata["provider_route"] == "openmaic"
    assert result.path is not None and result.path.read_bytes() == PNG_1X1
    assert transport.headers["x-image-provider"] == "qwen-image"
    assert transport.headers["x-image-model"] == "qwen-image-2.0"
    assert transport.payload["aspectRatio"] == "1:1"


def test_text_only_model_does_not_pretend_to_edit_uploaded_image(tmp_path):
    current = tmp_path / "current.png"
    current.write_bytes(PNG_1X1)
    result = generate_image(
        ImageGenerationRequest(
            prompt="只把人物衣服改成蓝色",
            feedback="只把人物衣服改成蓝色",
            output_dir=tmp_path,
            current_version=ImageVersion(
                path=current,
                description="一名教师站在教室里",
                version=1,
            ),
        ),
        config=QwenImageConfig(api_key="test-key", model="qwen-image-max"),
        transport=FakeImageTransport(),
    )

    assert result.status == "needs_setup"
    assert result.path is None
    assert "不能直接修改上传图片" in result.message


def test_visual_review_is_not_called_or_used_as_a_delivery_gate(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "pptkit.image_agent.llm.complete_vision",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("生图后不得调用二次视觉评审")
        ),
    )
    result = generate_image(
        ImageGenerationRequest(prompt="生成带有‘欢迎’二字的课堂图片", output_dir=tmp_path),
        config=QwenImageConfig(api_key="test-key"),
        transport=FakeImageTransport(),
    )

    assert result.status == "ready"
    assert result.path is not None and result.path.is_file()
    assert result.metadata["file_validation"]["decoded"] is True
    assert "视觉复检" not in result.message


def test_image_provider_failure_does_not_create_fake_image(tmp_path):
    result = generate_image(
        ImageGenerationRequest(prompt="画一张图", output_dir=tmp_path),
        config=QwenImageConfig(api_key="test-key"),
        transport=FakeImageTransport(fail=True),
    )

    assert result.status == "needs_setup"
    assert result.path is None
    assert "鉴权或模型权限" in result.message
    assert list(tmp_path.iterdir()) == []


def test_provider_failures_are_not_all_mislabeled_as_content_rejections(tmp_path):
    cases = (
        (
            "媒体服务拒绝了请求（401）：Unauthorized",
            "鉴权或模型权限",
        ),
        ("媒体服务连续超时，请稍后重试。", "超时"),
        ("无法连接媒体服务，请稍后重试。", "暂时无法连接"),
    )
    for index, (provider_error, expected) in enumerate(cases, start=1):
        result = generate_image(
            ImageGenerationRequest(
                prompt="生成一个卡通的小狗喝水的",
                output_dir=tmp_path / str(index),
            ),
            config=QwenImageConfig(api_key="test-key"),
            transport=ProviderFailureTransport(provider_error),
        )

        assert result.status == "needs_setup"
        assert result.path is None
        assert expected in result.message
        assert "画面要求不合适" not in result.message


def test_provider_returning_no_image_url_is_reported_as_no_file(tmp_path):
    result = generate_image(
        ImageGenerationRequest(
            prompt="生成一只放在白色桌面上的苹果",
            output_dir=tmp_path,
        ),
        config=QwenImageConfig(api_key="test-key"),
        transport=NoImageUrlTransport(),
    )

    assert result.status == "needs_setup"
    assert result.path is None
    assert "没有返回可下载的图片文件" in result.message
    assert "内容安全层" not in result.message
    assert list(tmp_path.iterdir()) == []


def test_provider_content_rejection_retries_same_prompt_once_then_reports(tmp_path):
    """内容安全拒绝：同一提示词原样重试一次，仍拒则如实报告。

    供应商安全层存在偶发误杀（例：
    "喝水"被拒），一次拒绝不应立即终结本轮。允许的重试是"同一提示词原样
    重发"——依旧不改写、不偷偷换词、不生成第二候选；两次都被拒绝时向
    教师如实说明已重试。
    """

    transport = DataInspectionFailureTransport()
    result = generate_image(
        ImageGenerationRequest(
            prompt="给我生成一个中国小女孩在绿色草地跳绳的真人图片",
            output_dir=tmp_path,
        ),
        config=QwenImageConfig(api_key="test-key"),
        transport=transport,
    )

    assert result.status == "needs_setup"
    assert result.path is None
    assert transport.calls == 2, "同一提示词恰好重试一次，不能不试也不能多试"
    assert transport.prompts[0] == transport.prompts[1], "重试必须原样，不得改写"
    assert "内容安全层" in result.message
    assert "已自动重试一次" in result.message
    assert "没有返回任何图片文件" in result.message
    assert "不是系统对成图" in result.message


def test_provider_content_rejection_never_leaks_json_to_teacher(tmp_path):
    transport = DataInspectionFailureTransport()
    result = generate_image(
        ImageGenerationRequest(prompt="画一张四口之家的全家福插图", output_dir=tmp_path),
        config=QwenImageConfig(api_key="test-key"),
        transport=transport,
    )
    assert result.status == "needs_setup"
    assert "request_id" not in result.message
    assert "DataInspectionFailed" not in result.message
    assert "{" not in result.message


def test_damaged_returned_image_is_not_registered(tmp_path):
    result = generate_image(
        ImageGenerationRequest(prompt="画一张图", output_dir=tmp_path),
        config=QwenImageConfig(api_key="test-key"),
        transport=DamagedImageTransport(),
    )

    assert result.status == "needs_setup"
    assert result.path is None
    assert "无法完整解码" in result.message
    assert list(tmp_path.iterdir()) == []
