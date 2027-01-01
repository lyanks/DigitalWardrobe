"""Talking to an AI (Gemini or Claude) from the server. No routes here.

One function, ask_ai(), sends a question (and maybe a picture) and gets
back JSON in the exact shape we asked for. Anything AI in the app goes
through it, so the key, the model, the time limit and the daily limit
live in one place. The rest of the app never knows which AI answered.

Which AI: AI_PROVIDER in .env.
    AI_PROVIDER=gemini   Google Gemini, key in GEMINI_API_KEY (the default)
    AI_PROVIDER=claude   Anthropic Claude, key in ANTHROPIC_API_KEY
Without a key for the chosen AI, is_enabled() is False and the AI
buttons are hidden.

Why the answer is reliable JSON: we pass a "JSON schema" (a description
of the shape: these keys, this one is a list of these words...). Both
APIs then make the reply match it, so the code never has to guess what
the model meant.
"""
import base64
import json
import mimetypes
from datetime import date

from flask import current_app
from flask_babel import gettext as _

from app.extensions import db


class AiError(Exception):
    """Something went wrong; the message is safe to show to the user."""


def provider():
    """ "gemini" or "claude", from AI_PROVIDER in .env."""
    return current_app.config["AI_PROVIDER"]


def is_enabled():
    key = "GEMINI_API_KEY" if provider() == "gemini" else "ANTHROPIC_API_KEY"
    return bool(current_app.config.get(key))

def daily_limit():
    from app.guests import is_guest
    config = current_app.config
    return config["AI_GUEST_DAILY_LIMIT"] if is_guest() else config["AI_DAILY_LIMIT"]


def use_quota(user_id):
    """Count one AI request for today, or raise AiError over the limit.

    Each request costs real money (a tenth of a cent), so a bug or a
    curious friend pressing the button 1,000 times can't run up a bill.
    """
    from app.models import AiUsage
    today = date.today()
    row = db.session.get(AiUsage, (user_id, today))  # primary key: (user, day)
    if row is None:
        row = AiUsage(user_id=user_id, day=today, count=0)
        db.session.add(row)
    if row.count >= daily_limit():
        raise AiError(_("That's all the AI help for today. It's back tomorrow."))
    row.count += 1
    db.session.commit()


def ask_ai(prompt, schema, image_bytes=None, media_type="image/jpeg", max_tokens=2048,
           image_url=None):
    """Ask the AI and return its answer as a dict shaped like `schema`.

    image_bytes: an optional picture (JPEG/PNG bytes) to look at.
    image_url: or a picture on the web. Google (or Anthropic) downloads
    it, not our server, so it works even for sites PythonAnywhere
    doesn't allow.
    Raises AiError with a friendly message if anything fails.
    """
    if not is_enabled():
        raise AiError(_("AI suggestions are switched off on this server."))
    ask = _ask_gemini if provider() == "gemini" else _ask_claude
    return ask(prompt, schema, image_bytes, media_type, max_tokens, image_url)


def _parse(text):
    try:
        return json.loads(text)
    except (TypeError, json.JSONDecodeError) as error:
        raise AiError(_("The AI couldn't answer. Try again later.")) from error


# ---------- Gemini (Google) ----------

def _gemini_client():
    # Imported here, like anthropic below: the app runs without the package.
    from google import genai
    from google.genai import types
    return genai.Client(
        api_key=current_app.config["GEMINI_API_KEY"],
        # timeout is in milliseconds here; attempts=2: try once more by
        # itself after a network error or an overloaded server.
        http_options=types.HttpOptions(timeout=30_000,
                                       retry_options=types.HttpRetryOptions(attempts=2)),
    )


def _ask_gemini(prompt, schema, image_bytes, media_type, max_tokens, image_url):
    from google.genai import errors, types

    parts = []
    if image_bytes:
        # The SDK turns the bytes into base64 for us.
        parts.append(types.Part.from_bytes(data=image_bytes, mime_type=media_type))
    elif image_url:
        # Google fetches the picture itself. It wants to know the type;
        # guess it from the ending (.jpg, .png, .webp), JPEG if unsure.
        url_type = mimetypes.guess_type(image_url.split("?")[0])[0] or "image/jpeg"
        parts.append(types.Part.from_uri(file_uri=image_url, mime_type=url_type))
    parts.append(types.Part.from_text(text=prompt))

    try:
        response = _gemini_client().models.generate_content(
            model=current_app.config["GEMINI_MODEL"],
            contents=[types.Content(role="user", parts=parts)],
            config=types.GenerateContentConfig(
                max_output_tokens=max_tokens,
                response_mime_type="application/json",
                response_json_schema=schema,
            ),
        )
    except errors.APIError as error:  # Google answered with an error code
        current_app.logger.warning("Gemini API error %s: %s", error.code, error.message)
        if error.code == 429:  # too many requests (the free tier has a per-minute limit)
            raise AiError(_("The AI is busy right now. Try again in a minute.")) from error
        raise AiError(_("The AI couldn't answer. Try again later.")) from error
    except Exception as error:  # no answer at all: timeout, no internet...
        current_app.logger.warning("Gemini request failed: %r", error)
        raise AiError(_("Couldn't reach the AI. Try again.")) from error

    # No candidates = Google blocked the question; MAX_TOKENS = cut off
    # half-way, so the JSON is broken; SAFETY and friends = it refused.
    candidate = (response.candidates or [None])[0]
    finish = getattr(getattr(candidate, "finish_reason", None), "name", "STOP")
    if candidate is None or finish not in ("STOP", "FINISH_REASON_UNSPECIFIED"):
        current_app.logger.warning("Gemini stopped: %s", finish if candidate else "blocked")
        raise AiError(_("The AI couldn't answer. Try again later."))
    return _parse(response.text)


# ---------- Claude (Anthropic) ----------

def _client():
    # Imported here, so the rest of the app (and the tests) run even
    # where the anthropic package isn't installed yet.
    import anthropic
    # timeout in seconds; max_retries: the SDK tries once more by itself
    # after a network error or an overloaded server.
    return anthropic.Anthropic(api_key=current_app.config["ANTHROPIC_API_KEY"],
                               timeout=30.0, max_retries=1)


def _ask_claude(prompt, schema, image_bytes, media_type, max_tokens, image_url):
    import anthropic

    content = []
    if image_bytes:
        content.append({
            "type": "image",
            # The picture goes inside the request as base64: bytes written
            # as plain letters, because JSON can only carry text.
            "source": {"type": "base64", "media_type": media_type,
                       "data": base64.standard_b64encode(image_bytes).decode("ascii")},
        })
    elif image_url:
        content.append({"type": "image", "source": {"type": "url", "url": image_url}})
    content.append({"type": "text", "text": prompt})

    try:
        response = _client().messages.create(
            model=current_app.config["AI_MODEL"],
            max_tokens=max_tokens,
            # effort "low": a quick look is enough for tagging, and cheaper.
            output_config={"effort": "low",
                           "format": {"type": "json_schema", "schema": schema}},
            messages=[{"role": "user", "content": content}],
        )
    except anthropic.RateLimitError as error:
        raise AiError(_("The AI is busy right now. Try again in a minute.")) from error
    except anthropic.APIConnectionError as error:  # includes timeouts
        raise AiError(_("Couldn't reach the AI. Try again.")) from error
    except anthropic.APIStatusError as error:  # any other answer with an error code
        current_app.logger.warning("Claude API error %s: %s", error.status_code, error.message)
        raise AiError(_("The AI couldn't answer. Try again later.")) from error

    if response.stop_reason in ("refusal", "max_tokens"):
        raise AiError(_("The AI couldn't answer. Try again later."))
    text = next((block.text for block in response.content if block.type == "text"), "")
    return _parse(text)
