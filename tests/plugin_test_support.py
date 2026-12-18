"""Minimal AstrBot API test doubles for importing the actual plugin entrypoint."""

from __future__ import annotations

import importlib
import importlib.util
import sys
import types
from pathlib import Path
from unittest.mock import patch


PLUGIN_ROOT = Path(__file__).resolve().parents[1]


class _Filter:
    EventMessageType = types.SimpleNamespace(ALL=0)

    def __init__(self) -> None:
        self.commands: list[tuple[str, str, dict]] = []
        self.regexes: list[tuple[str, str, dict]] = []

    def command(self, *args, **kwargs):
        def decorate(fn):
            command = str(args[0]) if args else ""
            self.commands.append((command, fn.__name__, dict(kwargs)))
            return fn
        return decorate

    def regex(self, *args, **kwargs):
        def decorate(fn):
            pattern = str(args[0]) if args else ""
            self.regexes.append((pattern, fn.__name__, dict(kwargs)))
            return fn
        return decorate

    @staticmethod
    def _decorator(*_args, **_kwargs):
        return lambda fn: fn

    button_action = event_message_type = _decorator


class _Button:
    class Style:
        DEFAULT = 0
        SUCCESS = 1

    class CallbackAction:
        def __init__(self, data=None):
            self.data = data

    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)


class _ActionRow:
    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)


class _Plain:
    def __init__(self, text):
        self.text = text


def load_plugin_entrypoint(package_name: str = "ci_plugin_entrypoint"):
    """Import `main.py` and capture plugin metadata plus declared commands.

    The API-shaped doubles let decorators execute at class definition time. This
    catches import-time globals and declaration failures, but does not replace a
    smoke test against a real AstrBot installation.
    """
    for name in list(sys.modules):
        if name == package_name or name.startswith(package_name + "."):
            sys.modules.pop(name, None)

    package = types.ModuleType(package_name)
    package.__path__ = [str(PLUGIN_ROOT)]
    package.__package__ = package_name
    sys.modules[package_name] = package

    filter_api = _Filter()
    metadata: list[tuple] = []
    astrbot = types.ModuleType("astrbot")
    astrbot.__path__ = []
    api = types.ModuleType("astrbot.api")
    api.__path__ = []
    api.AstrBotConfig = dict
    api.logger = types.SimpleNamespace(
        debug=lambda *_: None, info=lambda *_: None,
        warning=lambda *_: None, error=lambda *_: None,
    )
    event = types.ModuleType("astrbot.api.event")
    event.AstrMessageEvent = object
    event.filter = filter_api
    star = types.ModuleType("astrbot.api.star")
    star.Context = object
    star.Star = type("Star", (), {})
    star.StarTools = types.SimpleNamespace()

    def register(*args, **kwargs):
        metadata.append(args)
        return lambda cls: cls

    star.register = register
    components = types.ModuleType("astrbot.api.message_components")
    components.ActionRow = _ActionRow
    components.Button = _Button
    components.Plain = _Plain
    api.event = event
    api.star = star
    api.message_components = components
    astrbot.api = api
    modules = {
        "astrbot": astrbot,
        "astrbot.api": api,
        "astrbot.api.event": event,
        "astrbot.api.star": star,
        "astrbot.api.message_components": components,
    }

    with patch.dict(sys.modules, modules):
        importlib.import_module(package_name + ".core")
        module_name = package_name + ".main"
        spec = importlib.util.spec_from_file_location(
            module_name, PLUGIN_ROOT / "main.py"
        )
        if spec is None or spec.loader is None:
            raise RuntimeError("could not create the plugin entrypoint import spec")
        module = importlib.util.module_from_spec(spec)
        module.__package__ = package_name
        sys.modules[module_name] = module
        spec.loader.exec_module(module)

    return module, metadata, filter_api
