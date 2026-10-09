from os import environ

from . import ChatModel, DemoModel


def configured(*, demo=False):
    if demo:
        return DemoModel()
    name, base = environ.get("LOOPKITE_MODEL"), environ.get("LOOPKITE_BASE_URL")
    if not (name and base):
        raise ValueError(
            "set LOOPKITE_MODEL and LOOPKITE_BASE_URL, or pass --demo for offline replay"
        )
    return ChatModel(name, base, environ.get("LOOPKITE_API_KEY", ""))
