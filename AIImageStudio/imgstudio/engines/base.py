"""Interface every image engine implements, so the panel never depends on a specific engine."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Capabilities:
    name: str
    aspect_ratios: tuple
    max_reference_images: int
    qualities: tuple


@dataclass
class GenerateRequest:
    image_prompt: str
    aspect_ratio: str
    reference_paths: list
    image_name: str
    output_dir: str
    model: str = ""  # empty: the engine's own default
    timeout_s: float = 180.0
    archive: bool = True


@dataclass
class GenerateResult:
    ok: bool
    image_path: str = ""
    error: str = ""
    elapsed_s: float = 0.0
    conversation_id: str = ""
    model: str = ""  # the model that actually ran, when the engine can tell
    stopped: bool = False  # the user stopped it


@dataclass
class EngineStatus:
    ok: bool
    message: str


class Engine:
    def capabilities(self):
        raise NotImplementedError

    def check(self):
        raise NotImplementedError

    def generate(self, request, log, cancel):
        """Blocking; runs on a worker thread. `log` takes one line of text, `cancel` is a threading.Event."""
        raise NotImplementedError
