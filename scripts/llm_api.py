"""Provider routing for the project's chat-completion requests."""

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from scripts.shared import PROJECT_ROOT


@dataclass(frozen=True)
class LLMEndpoint:
    provider: str
    model: str
    url: str
    api_key: str = field(repr=False)
    key_name: str

    def request_args(self, payload):
        body = {**payload, "model": self.model}
        if self.provider == "gemini":
            thinking = body.pop("thinking", None)
            if thinking:
                body["reasoning_effort"] = "low" if thinking["type"] == "disabled" else "medium"
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        return self.url, headers, body


def resolve_endpoint(deepseek_model, root=None, *, task=None):
    path = Path(root or PROJECT_ROOT) / "llm.local.toml"
    try:
        with path.open("rb") as config_file:
            config = tomllib.load(config_file)
    except FileNotFoundError:
        config = {}
    provider = config.get("provider", "deepseek")
    if provider == "deepseek":
        key = "DEEPSEEK_API_KEY"
        base = os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
        model = deepseek_model
        api_key = os.environ.get(key, "").strip()
    elif provider == "gemini":
        key = "GEMINI_API_KEY"
        base = "https://generativelanguage.googleapis.com/v1beta/openai"
        model = "gemini-4-hydrogen"
        api_key = os.environ.get(key, "").strip() or os.environ.get("GOOGLE_API_KEY", "").strip()
        key_file = config.get("gemini_key_file")
        if not api_key and key_file:
            try:
                api_key = Path(key_file).expanduser().read_text(encoding="utf-8").strip()
            except OSError as exc:
                raise ValueError("Unable to read gemini_key_file from llm.local.toml") from exc
    else:
        raise ValueError("llm.local.toml provider must be deepseek or gemini")
    model = config.get("model", model)
    if task:
        model = config.get(task, {}).get("model", model)
    if not isinstance(model, str) or not model.strip():
        raise ValueError("llm.local.toml model must be a non-empty string")
    return LLMEndpoint(provider, model.strip(), f"{base.rstrip('/')}/chat/completions", api_key, key)
