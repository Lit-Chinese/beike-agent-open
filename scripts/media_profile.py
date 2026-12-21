"""配图、朗读用哪个模型、多大的图、要不要改写——一处写定，大家共用：
课件工具（ppt_tools.py，经 chain_mcp.py）、简单任务的小工具（simple_tools.py）、网页上“补上缺的图和朗读”按钮。
启动环境里设了同名变量就以环境为准。
"""
import os

# 课件工具和网页按钮各读各的设置的话，按钮会悄悄用回慢的默认设置，所以只写这一处。
MEDIA_PROFILE = {
    "QWEN_IMAGE_MODEL": "qwen-image-2.0",          # 选最快的：一张约 1.5 秒（Pro 要 60—75 秒）
    "QWEN_IMAGE_MAX_SIDE": "1024",                 # 出 1024 宽的图，课件图框够用，快一倍
    "QWEN_IMAGE_PROMPT_EXTEND": "false",           # 关掉百炼自带的改写（快约 2 秒）
    "PPT_IMAGE_PLANNER": "off",                    # 生图前不再用 DeepSeek 整理提示词（快 2—3 秒）
    "TEXT_MODEL": "deepseek-v4-flash",             # 真要打开上面那一项时用的模型
    # 配音：带课堂朗读指令的 qwen3-tts-instruct-flash 百炼已下线（404 Model not exist），
    # 百炼上只剩 qwen3-tts-flash（不认朗读指令）
    "QWEN_TTS_MODEL": "qwen3-tts-flash",
    # 看图找位置（VR 场景课件放热点）：pptkit 里默认的 qwen3-vl-flash 百炼上已经没有了（404），用 qwen3-vl-plus
    "QWEN_VISION_MODEL": "qwen3-vl-plus",
    # VR 场景图补成一整圈：只重画接缝那一竖条要“局部重绘”（白色涂抹区），qwen-image 改图会把整张重画
    "VR_MEND_MODEL": "wanx2.1-imageedit",
    # VR 场景图：要较便宜、最快、不太糊的。wan2.7-image 画真正的 360° 全景（左右接得上），2880×1440 约 29 秒、约 0.2 元
    "VR_SCENE_MODEL": "wan2.7-image",
    # VR 场景的深度图（纵深效果）：wan2.7-image 改图画得出、边对得上，8 秒；qwen-image 画不出
    "VR_DEPTH_MODEL": "wan2.7-image",
    "WIKIMEDIA_ENABLED": "false",                  # 维基共享资源在国内很慢，不查
    "ARASAAC_RESOLUTION": "500",                   # ARASAAC 用小图
}


def apply_media_profile() -> None:
    for name, value in MEDIA_PROFILE.items():
        os.environ.setdefault(name, value)
