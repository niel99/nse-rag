from app.core.config import Settings


def test_claude_key_is_read_from_env_file_and_not_printed(tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    env = tmp_path / ".env"
    env.write_text("ANTHROPIC_API_KEY=example-key\n")
    settings = Settings(_env_file=env)
    assert settings.anthropic_api_key == "example-key"
    assert "example-key" not in repr(settings)
