from __future__ import annotations

import base64

from pptkit.media_common import sanitize_media_payload


PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def test_sanitizer_preserves_valid_inline_image_for_multimodal_provider():
    data_uri = f"data:image/png;base64,{base64.b64encode(PNG_1X1).decode('ascii')}"
    payload = {
        "input": {
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"image": data_uri},
                        {"text": "只修改教师点名的部分。"},
                    ],
                }
            ]
        }
    }

    sanitized = sanitize_media_payload(payload)

    assert sanitized["input"]["messages"][0]["content"][0]["image"] == data_uri


def test_sanitizer_does_not_preserve_invalid_inline_image():
    invalid = "data:text/plain;base64," + ("c2VjcmV0" * 2_000)
    payload = {"content": [{"image": invalid}]}

    sanitized = sanitize_media_payload(payload)

    assert sanitized["content"][0]["image"] != invalid
    assert len(sanitized["content"][0]["image"]) <= 12_001
