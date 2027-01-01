"""ask_ai() on Gemini, with a fake Google client: checks what we send
and how we read the answer. Nothing here talks to Google."""
import pytest
from google.genai import errors, types

from app.services import ai

SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}},
          "required": ["ok"], "additionalProperties": False}


class FakeModels:
    def __init__(self, answer=None, error=None):
        self.sent, self.answer, self.error = {}, answer, error

    def generate_content(self, **kwargs):
        self.sent.update(kwargs)
        if self.error:
            raise self.error
        return self.answer


def answer(text='{"ok": true}', finish=types.FinishReason.STOP):
    return types.GenerateContentResponse(candidates=[types.Candidate(
        finish_reason=finish,
        content=types.Content(role="model", parts=[types.Part(text=text)]))])


@pytest.fixture
def gemini(app, monkeypatch):
    app.config["AI_PROVIDER"] = "gemini"
    models = FakeModels(answer())
    monkeypatch.setattr(ai, "_gemini_client", lambda: type("C", (), {"models": models})())
    with app.test_request_context():
        yield models


def test_sends_image_bytes_and_schema(gemini, app):
    assert ai.ask_ai("hi", SCHEMA, image_bytes=b"abc") == {"ok": True}
    assert gemini.sent["model"] == "gemini-3.5-flash-lite"
    config = gemini.sent["config"]
    assert config.response_mime_type == "application/json"
    assert config.response_json_schema == SCHEMA
    image, text = gemini.sent["contents"][0].parts
    assert image.inline_data.data == b"abc" and image.inline_data.mime_type == "image/jpeg"
    assert text.text == "hi"


def test_sends_picture_by_url(gemini):
    ai.ask_ai("hi", SCHEMA, image_url="https://i.pinimg.com/736x/x.png?v=1")
    image = gemini.sent["contents"][0].parts[0]
    assert image.file_data.file_uri == "https://i.pinimg.com/736x/x.png?v=1"
    assert image.file_data.mime_type == "image/png"


def test_cut_off_answer_is_an_error(gemini):
    gemini.answer = answer('{"ok": tr', types.FinishReason.MAX_TOKENS)
    with pytest.raises(ai.AiError):
        ai.ask_ai("hi", SCHEMA)


def test_blocked_question_is_an_error(gemini):
    gemini.answer = types.GenerateContentResponse(candidates=[])
    with pytest.raises(ai.AiError):
        ai.ask_ai("hi", SCHEMA)


def test_too_many_requests_says_busy(gemini):
    gemini.error = errors.ClientError(429, {"error": {"message": "quota", "status": "RESOURCE_EXHAUSTED"}})
    with pytest.raises(ai.AiError, match="busy"):
        ai.ask_ai("hi", SCHEMA)


def test_no_internet_says_couldnt_reach(gemini):
    gemini.error = TimeoutError()
    with pytest.raises(ai.AiError, match="Couldn't reach"):
        ai.ask_ai("hi", SCHEMA)


def test_the_key_of_the_chosen_ai_switches_it_on(app):
    with app.test_request_context():
        app.config.update(AI_PROVIDER="gemini", GEMINI_API_KEY="", ANTHROPIC_API_KEY="x")
        assert not ai.is_enabled()
        app.config["GEMINI_API_KEY"] = "y"
        assert ai.is_enabled()
        app.config["AI_PROVIDER"] = "claude"
        app.config["ANTHROPIC_API_KEY"] = ""
        assert not ai.is_enabled()


def test_real_client_builds_without_sending_anything(app):
    with app.test_request_context():
        assert ai._gemini_client().models is not None
