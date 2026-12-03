"""Generate one real image through Antigravity without Cinema 4D, to check the engine end to end.

Usage (from the repository root):  python AIImageStudio\\tools\\try_engine.py [reference.png] [output folder]
Uses one image generation from the Antigravity quota.
"""
import os
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from imgstudio import prompts, settings, store  # noqa: E402
from imgstudio.engines.antigravity import AntigravityEngine  # noqa: E402
from imgstudio.engines.base import GenerateRequest  # noqa: E402

DEFAULT_REF = os.path.join(HERE, "sample_reference.png")


def main():
    reference = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_REF
    output = sys.argv[2] if len(sys.argv) > 2 else tempfile.mkdtemp(prefix="aistudio_try_")
    engine = AntigravityEngine()
    status = engine.check()
    print("check:", status.message)
    if not status.ok:
        return 1
    width, height = store.image_size(reference) or (1280, 720)
    image_prompt = prompts.build_image_prompt(
        "把灰模球体渲染成抛光镀铬金属，立方体渲染成胡桃木，地面为哑光混凝土，柔和摄影棚布光",
        template_text=prompts.DEFAULT_TEMPLATES[1][1], ref_count=1, lock=True)
    request = GenerateRequest(image_prompt=image_prompt, aspect_ratio=prompts.closest_ratio(width, height),
                              reference_paths=[reference], image_name=prompts.new_image_name(), output_dir=output,
                              model=settings.DEFAULTS["model"])
    started = time.monotonic()

    def log(line):
        print("[%5.1fs] %s" % (time.monotonic() - started, line))

    result = engine.generate(request, log, threading.Event())
    print("ok:", result.ok)
    print("elapsed: %.1fs" % result.elapsed_s)
    print("conversation:", result.conversation_id)
    print("model: requested %s, ran on %s" % (request.model, result.model or "unknown"))
    if result.ok:
        print("image:", result.image_path, store.image_size(result.image_path))
    else:
        print("error:", result.error)
    return 0 if result.ok else 2


if __name__ == "__main__":
    sys.exit(main())
