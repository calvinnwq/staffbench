"""Send one stateless, tool-free benchmark request through installed Hermes."""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import os
import re
import sys
from pathlib import Path


VALID_REASONING_EFFORTS = {"minimal", "low", "medium", "high", "xhigh", "max", "ultra"}
CLAUDE_DIRECTSDK = "claude-subscription-directsdk-experimental"
CLAUDE_EXTRA_USAGE_FLAG = "--claude-extra-usage"
CLAUDE_EXTRA_USAGE_MODES = ("stop", "notify")
DEFAULT_CLAUDE_EXTRA_USAGE = "stop"


class AdapterError(RuntimeError):
    """A failure with a message safe to print."""


def add_claude_extra_usage_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(CLAUDE_EXTRA_USAGE_FLAG, choices=CLAUDE_EXTRA_USAGE_MODES,
                        default=DEFAULT_CLAUDE_EXTRA_USAGE,
                        help="Claude DirectSDK only: stop on unknown or paid usage (default), or notify")


def _parse_reasoning_config(effort: str) -> dict[str, object]:
    normalized = effort.strip().lower()
    if normalized in {"none", "false", "disabled"}:
        return {"enabled": False}
    if normalized in VALID_REASONING_EFFORTS:
        return {"enabled": True, "effort": normalized}
    raise AdapterError("unsupported reasoning effort")


def _configure_isolation(home: Path, model: str, provider: str, claude_extra_usage: str) -> None:
    if not home.is_dir():
        raise AdapterError("Hermes home does not exist or is not a directory")
    for variable in tuple(os.environ):
        if variable.startswith(("HERMES_KANBAN_", "HERMES_SESSION_", "HERMES_GATEWAY_", "HERMES_DELEGATED_")) or variable in {
            "HERMES_CONFIG_BACKEND", "HERMES_CONFIG_PATH", "HERMES_ENV_PATH", "HERMES_PROFILE",
        }:
            os.environ.pop(variable)
    os.environ.update(HERMES_HOME=str(home), HERMES_SAFE_MODE="1",
                      HERMES_IGNORE_USER_CONFIG="1", HERMES_IGNORE_RULES="1")
    # Bind before importing the runtime. All implicit config readers (including
    # the provider plugin) see this snapshot, not the active profile's settings.
    from agent.safe_worker_policy import _bind_worker_config

    config: dict[str, object] = {
        "model": {"default": model, "provider": provider},
        "providers": {}, "fallback_providers": [], "toolsets": [], "memory": {},
        "sessions": {"write_json_snapshots": False},
    }
    if provider == CLAUDE_DIRECTSDK:
        config["plugins"] = {"entries": {provider: {"settings": {"extra_usage": claude_extra_usage}}}}
        # Never let the plugin resend a rejected gzip request.
        os.environ["CLAUDE_CODE_GZIP_REQUEST_BODIES"] = "0"
    _bind_worker_config(config)


def _load_provider(home: Path, provider: str) -> str | dict[str, str]:
    import providers
    from hermes_constants import hermes_home_key

    if providers._discovered:
        raise AdapterError("Hermes provider discovery already ran before benchmark isolation")
    builtin = providers._BUNDLED_PLUGINS_DIR / provider
    if builtin.is_dir():
        directory, source, metadata = builtin, "bundled", "none"
    else:
        options = (home / "plugins" / provider, home / "plugins" / "model-providers" / provider)
        installed = [path for path in options if path.is_dir()]
        if len(installed) != 1:
            raise AdapterError("expected one installed model-provider directory for the requested provider")
        directory, source = installed[0], "user"
        kind = providers._manifest_field(directory, "kind")
        name = providers._manifest_field(directory, "name")
        version = providers._manifest_field(directory, "version")
        if kind != "model-provider" or not name or not version:
            raise AdapterError("the selected plugin needs a model-provider manifest with name and version")
        metadata = {"name": name, "version": version}

    # General plugin discovery is suppressed separately. Hermes also has a
    # provider-specific scanner (including pip entry points and home refresh).
    # Replace its sweep in this dedicated process with one exact directory.
    def load_selected():
        providers._import_plugin_dir(directory, source, home_key=hermes_home_key(home))

    setattr(providers, "_run_discovery_steps", load_selected)
    setattr(providers, "_refresh_home_layer", lambda *_args, **_kwargs: False)
    profile = providers.get_provider_profile(provider)
    if profile is None or [p.name for p in providers.list_providers()] != [provider]:
        raise AdapterError("the selected directory did not register exactly the requested provider")
    # The Claude plugin adds the login to its children from a bound scope.
    # Other routes still resolve their declared dotenv credentials as env vars.
    if provider != CLAUDE_DIRECTSDK:
        os.environ.update(_dotenv_credentials(home, profile.env_vars))
    return metadata


def _dotenv_credentials(home: Path, keys: tuple[str, ...]) -> dict[str, str]:
    # Frozen worker config bypasses normal dotenv hydration. Do not import
    # runtime knobs, interpolate ambient values, or hydrate secret sources.
    dotenv = home / ".env"
    if not keys or not dotenv.is_file():
        return {}
    from dotenv import dotenv_values

    values = dotenv_values(dotenv, interpolate=False)
    return {key: value for key in keys if (value := values.get(key))}


def _provider_secret_scope(home: Path, provider: str):
    if provider != CLAUDE_DIRECTSDK:
        return contextlib.nullcontext()
    from agent.runtime_scope import bind_state, scope_for_profile

    return bind_state(scope_for_profile(home), terminal=False,
                      secrets=_dotenv_credentials(home, ("CLAUDE_CODE_OAUTH_TOKEN",)))


def _claude_rate_limit(metering: object) -> dict[str, str | int | float | bool]:
    # DirectSDK returns its last native rate-limit summary on the completion.
    # Do not persist the containing admission object (which includes request IDs).
    admission = getattr(metering, "native_admission", None)
    summary = getattr(admission, "rate_limit", None)
    fields = {
        "window": (str,), "utilization": (int, float), "resets_at": (int, float),
        "overage_status": (str,), "using_overage": (bool,),
    }
    return {name: value for name, types in fields.items()
            if (value := getattr(summary, name, None)) is not None and type(value) in types
            and (type(value) is not float or math.isfinite(value))}


def _run_request(prompt: str, model: str, provider: str, reasoning: dict, usage: dict) -> str:
    from agent.auxiliary_client import _prepare_aux_request

    # The stateless `agent.oneshot` helper uses this same request preparation
    # path via call_llm, but returns text only and can retry/fall back. Dispatch
    # its prepared request once, without a conversation, tools or recovery.
    request = _prepare_aux_request(
        None, provider=provider, model=model, base_url=None, api_key=None, main_runtime={},
        messages=[{"role": "user", "content": prompt}], temperature=None, max_tokens=None,
        tools=[], timeout=600.0, extra_body=None, reasoning_config=reasoning,
        extra_headers=None, api_mode=None, route_info=None, async_mode=False,
    )
    try:
        if request.resolved_provider != provider or request.request_provider != provider or not request.final_model:
            raise AdapterError("Hermes did not resolve the explicit benchmark route")
        if request.kwargs.get("tools"):
            raise AdapterError("Hermes prepared a request with tools")
        usage.update(model=request.final_model, provider=request.request_provider)
        response = request.client.chat.completions.create(**request.kwargs)
        metering = getattr(response, "usage", None)
        for field, attribute in (("input_tokens", "prompt_tokens"), ("output_tokens", "completion_tokens"),
                                 ("total_tokens", "total_tokens")):
            value = getattr(metering, attribute, None)
            if type(value) is int and value >= 0:
                usage[field] = value
        if provider == CLAUDE_DIRECTSDK and (rate_limit := _claude_rate_limit(metering)):
            usage["claude_rate_limit"] = rate_limit
        choice = response.choices[0]
        finish = choice.finish_reason
        if finish != "stop" or getattr(choice.message, "tool_calls", None):
            usage["partial"] = finish == "length"
            raise AdapterError("provider did not complete a tool-free turn")
        text = choice.message.content
        if not isinstance(text, str) or not text.strip():
            raise AdapterError("provider did not return a text answer")
        return text
    finally:
        close = getattr(request.client, "close", None)
        if callable(close):
            close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hermes-home", type=Path, required=True, help="Hermes home that holds provider credentials")
    parser.add_argument("--model", required=True)
    parser.add_argument("--provider", required=True)
    parser.add_argument("--reasoning", default="medium")
    add_claude_extra_usage_argument(parser)
    parser.add_argument("--query-file", type=Path, required=True)
    parser.add_argument("--usage-file", type=Path, required=True)
    # Kept for existing callers. These isolation guarantees are unconditional.
    parser.add_argument("--ignore-rules", action="store_true")
    parser.add_argument("--ignore-user-config", action="store_true")
    args = parser.parse_args(argv)
    usage = {"completed": False, "failed": True, "partial": False}
    if args.provider == CLAUDE_DIRECTSDK:
        usage["claude_extra_usage"] = args.claude_extra_usage
    text = None
    try:
        # Hermes/plugin diagnostics must not contaminate the benchmark answer.
        with contextlib.redirect_stdout(sys.stderr):
            if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", args.provider) or args.provider in {"auto", "custom", "moa"}:
                raise AdapterError("an explicit provider ID is required")
            if not args.model.strip() or args.model.lower() == "auto":
                raise AdapterError("an explicit model ID is required")
            home = args.hermes_home.expanduser().resolve()
            prompt = args.query_file.read_text(encoding="utf-8")
            reasoning = _parse_reasoning_config(args.reasoning)
            _configure_isolation(home, args.model, args.provider, args.claude_extra_usage)
            from hermes_cli.plugins_discovery import suppress_plugin_discovery

            with suppress_plugin_discovery():
                usage["provider_plugin"] = _load_provider(home, args.provider)
                usage["reasoning_effort"] = reasoning.get("effort", "none")
                with _provider_secret_scope(home, args.provider):
                    text = _run_request(prompt, args.model, args.provider, reasoning, usage)
            usage.update(completed=True, failed=False)
    except Exception as exc:
        # SDK errors may contain credentials, paths, or request payloads.
        detail = str(exc) if isinstance(exc, AdapterError) else type(exc).__name__
        print(f"benchmark Hermes adapter failed: {detail}", file=sys.stderr)
    try:
        args.usage_file.write_text(json.dumps(usage, sort_keys=True) + "\n", encoding="utf-8")
    except OSError:
        print("benchmark Hermes adapter failed: unable to write usage", file=sys.stderr)
        return 2
    if text is None or not usage["completed"]:
        return 2
    print(text)
    return 0


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    raise SystemExit(main())
