"""Chooses the AI from the keys that exist, and switches to the next one when it is down."""

import logging
import time
from collections.abc import AsyncIterator

from app.agent.claude import ClaudeModel
from app.agent.gemini import GeminiModel
from app.agent.model import Model, Reply
from app.config import Settings

log = logging.getLogger("twiggy.genie")
REST_SECONDS = 60


def choose_model(settings: Settings) -> Model | None:
    models: dict[str, Model] = {}
    if settings.anthropic_api_key:
        key = settings.anthropic_api_key.get_secret_value()
        models["anthropic"] = ClaudeModel(key, settings.anthropic_model, settings.genie_effort)
    if settings.gemini_api_key:
        key = settings.gemini_api_key.get_secret_value()
        models["gemini"] = GeminiModel(key, settings.gemini_model, settings.genie_effort)
    names = sorted(models, key=lambda name: name != settings.genie_first_provider)
    ordered = [models[name] for name in names]
    if settings.gemini_api_key and settings.gemini_backup_model:
        # One of Google's models can be overloaded while another still answers.
        ordered.append(GeminiModel(key, settings.gemini_backup_model, settings.genie_effort))
    if len(ordered) < 2:
        return ordered[0] if ordered else None
    return WithBackup(ordered)


class WithBackup:
    """Tries the first model. If it fails before saying anything, the next one takes over.

    A refusal is an answer, not a failure: we do not go looking for a model that says yes.
    """

    def __init__(self, models: list[Model]):
        self.name = " / ".join(model.name for model in models)
        self._models = models
        self._resting_until: dict[str, float] = {}

    async def reply(
        self, system: str, tools: list[dict], messages: list[dict], may_use_tools: bool
    ) -> AsyncIterator[str | Reply]:
        now = time.monotonic()
        # One that just failed goes last for a minute, so not every user has to wait for it.
        order = sorted(self._models, key=lambda m: self._resting_until.get(m.name, 0) > now)
        for model in order:
            started = False
            try:
                async for piece in model.reply(system, tools, messages, may_use_tools):
                    started = True
                    yield piece
                return
            except Exception as error:
                self._resting_until[model.name] = time.monotonic() + REST_SECONDS
                # Words already on the user's screen cannot be taken back.
                if started or model is order[-1]:
                    raise
                cause = error.__cause__ or error
                log.warning("%s failed (%s), switching", model.name, type(cause).__name__)
