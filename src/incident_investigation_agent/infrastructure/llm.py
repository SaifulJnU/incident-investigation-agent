"""Select Amazon Bedrock, Ollama, OpenRouter, or OpenAI. The agent code stays the same."""

from __future__ import annotations

from incident_investigation_agent.core.config import Settings


def build_model(settings: Settings, max_tokens: int | None = None):
    if settings.model_provider == "ollama":
        from strands.models.ollama import OllamaModel

        config = {
            "host": settings.ollama_host,
            "model_id": settings.ollama_model,
            "temperature": 0,
        }
        if max_tokens is not None:
            config["max_tokens"] = max_tokens
        return OllamaModel(**config)

    if settings.model_provider == "openrouter":
        from strands.models.openai import OpenAIModel

        params: dict = {
            "temperature": 0,
            # Free models spend the token budget on hidden reasoning and then stop
            # before the note. Ask OpenRouter for the answer only.
            "extra_body": {"reasoning": {"enabled": False}},
        }
        if max_tokens is not None:
            params["max_tokens"] = max_tokens
        return OpenAIModel(
            client_args={
                "api_key": settings.openrouter_api_key,
                "base_url": settings.openrouter_base_url,
            },
            model_id=settings.openrouter_model,
            params=params,
        )

    if settings.model_provider == "openai":
        from strands.models.openai import OpenAIModel

        params: dict = {"temperature": 0}
        if max_tokens is not None:
            params["max_tokens"] = max_tokens
        client_args: dict = {"api_key": settings.openai_api_key}
        if settings.openai_base_url:
            client_args["base_url"] = settings.openai_base_url
        return OpenAIModel(
            client_args=client_args,
            model_id=settings.openai_model,
            params=params,
        )

    from strands.models.bedrock import BedrockModel

    config = {
        "model_id": settings.bedrock_model_id,
        "region_name": settings.aws_region,
    }
    if max_tokens is not None:
        config["max_tokens"] = max_tokens
    return BedrockModel(**config)
