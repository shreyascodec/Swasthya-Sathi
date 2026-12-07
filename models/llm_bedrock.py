"""Claude on Amazon Bedrock — LLM adapter for the GPU-free web demo (cloud_api).

Replaces the local Ollama/Transformers LLM with Claude Sonnet served by Bedrock,
so the summary + translation stages need no GPU. Same contract as every LLM
adapter (generate(system, user) -> str); the stage's faithfulness gate is
unchanged, so a hosted model still cannot add a value OCR did not read.

Auth: a Bedrock API key (bearer token) via ``AWS_BEARER_TOKEN_BEDROCK``, plus
``AWS_REGION``. The model id comes from the spec or ``SS_BEDROCK_MODEL``.

    llm.primary:
      impl: bedrock_llm
      model: anthropic.claude-sonnet-5-5
      region: us-east-1
      effort: low          # summary extraction is not a hard-reasoning task
"""

from __future__ import annotations

import logging
import os
import re

from core.model_manager import register_adapter
from models.llm_base import LLMAdapterBase, LLMUnavailable

log = logging.getLogger("swasthya.llm.bedrock")

_FENCE = re.compile(r"^\s*```[a-zA-Z]*\s*\n(.*?)\n\s*```\s*$", re.DOTALL)


class BedrockClaudeAdapter(LLMAdapterBase):
    default_vram_mb = 0  # hosted — no local GPU footprint

    def vram_mb(self) -> int:
        return 0

    def _build(self):
        try:
            from anthropic import AnthropicBedrockMantle
        except ImportError as exc:  # pragma: no cover - env dependent
            raise LLMUnavailable("`pip install \"anthropic[bedrock]\"` for bedrock_llm") from exc
        if not (os.environ.get("AWS_BEARER_TOKEN_BEDROCK") or os.environ.get("ANTHROPIC_AWS_API_KEY")):
            raise LLMUnavailable("AWS_BEARER_TOKEN_BEDROCK not set — Bedrock LLM unavailable")
        region = (os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION")
                  or self.spec.get("region", "us-east-1"))
        self.model_id = os.environ.get("SS_BEDROCK_MODEL") or self.model_id or "anthropic.claude-sonnet-5-5"
        return AnthropicBedrockMantle(aws_region=region, timeout=120.0, max_retries=2)

    def _generate(self, system: str, user: str, max_tokens: int, temperature: float) -> str:
        import anthropic

        client = self._handle
        kwargs = {}
        effort = self.spec.get("effort")
        if effort:
            kwargs["output_config"] = {"effort": effort}
        try:
            resp = client.messages.create(
                model=self.model_id,
                max_tokens=max(int(max_tokens), 1024),
                system=system,
                messages=[{"role": "user", "content": user}],
                **kwargs,
            )
        except anthropic.APIConnectionError as exc:
            raise LLMUnavailable(f"Bedrock unreachable: {exc}") from exc
        except anthropic.APIStatusError as exc:
            raise LLMUnavailable(f"Bedrock error {exc.status_code}: {exc.message}") from exc

        if resp.stop_reason == "refusal":
            log.warning("Bedrock refusal: %s", getattr(resp, "stop_details", None))
            raise LLMUnavailable("Claude declined this request")
        text = "".join(b.text for b in resp.content if b.type == "text").strip()
        # Stages parse bare JSON; strip a ```json fence if the model added one.
        m = _FENCE.match(text)
        return m.group(1).strip() if m else text


register_adapter("bedrock_llm", lambda logical_name, spec, env: BedrockClaudeAdapter(logical_name, spec, env))
