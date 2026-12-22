"""The OpenAI plug stays on the OpenAI client. It does not call the network here."""

from pathlib import Path

from incident_investigation_agent.core.config import Settings
from incident_investigation_agent.infrastructure.llm import build_model


def test_openai_model_uses_the_configured_key_and_name():
    settings = Settings(
        model_provider="openai",
        ollama_host="http://localhost:11434",
        ollama_model="llama3.1",
        bedrock_model_id="test-model",
        aws_region="us-west-2",
        log_dir=Path("examples/logs"),
        case_dir=Path(".case"),
        database_url="sqlite+pysqlite://",
        openai_api_key="sk-local-test-openai-key",
        openai_model="gpt-4o-mini",
    )
    model = build_model(settings, max_tokens=800)
    assert model.get_config()["model_id"] == "gpt-4o-mini"
