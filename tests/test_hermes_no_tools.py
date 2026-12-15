"""Offline contract tests at the adapter's installed-Hermes boundary."""

import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

from scripts import hermes_no_tools as adapter


class HermesAdapterTests(unittest.TestCase):
    def setUp(self):
        resources = contextlib.ExitStack()
        self.addCleanup(resources.close)
        work = resources.enter_context(tempfile.TemporaryDirectory())
        self.home = Path(work) / "hermes"
        self.home.mkdir()
        self.bundled = Path(work) / "bundled"
        self.bundled.mkdir()
        (self.bundled / "openai-codex").mkdir()
        self.prompt = Path(work) / "prompt.txt"
        self.prompt.write_text("Exact benchmark input\n", encoding="utf-8")
        self.usage = Path(work) / "usage.json"
        self.requests = []
        self.dispatches = []
        self.loaded = []
        self.config = {}
        self.profiles = {}
        self.failure = None
        self.native_admission = None

        modules = {}

        def module(name, **attributes):
            result = ModuleType(name)
            vars(result).update(attributes)
            modules[name] = result
            if "." in name:
                parent, leaf = name.rsplit(".", 1)
                setattr(modules[parent], leaf, result)
            return result

        def forbidden(*_args, **_kwargs):
            self.fail("benchmark called a discovery, recovery, or agent-state path")

        def bind_config(config):
            self.config = config

        def import_provider(path, source, **_kwargs):
            self.loaded.append((path.name, source))
            self.profiles[path.name] = SimpleNamespace(name=path.name, env_vars=("EXAMPLE_API_KEY",))

        def get_profile(name):
            if not providers._discovered:
                providers._discovered = True
                providers._run_discovery_steps()
            providers._refresh_home_layer(None, self.home, "test")
            return self.profiles.get(name)

        module("agent")
        module("agent.safe_worker_policy", _bind_worker_config=bind_config)
        module("agent.runtime_scope", bind_state=lambda *_args, **_kwargs: contextlib.nullcontext(),
               scope_for_profile=lambda home: home)
        module("agent.auxiliary_client", _prepare_aux_request=self.prepare, call_llm=forbidden)
        module("hermes_cli")
        module("hermes_cli.oneshot")  # the removed CLI hooks deliberately don't exist
        module("hermes_cli.mcp_startup", ensure_mcp_discovery_before_agent_build=forbidden)
        module("hermes_cli.config")
        module("hermes_cli.plugins_discovery", suppress_plugin_discovery=contextlib.nullcontext)
        module("hermes_constants", hermes_home_key=str)
        module("dotenv", dotenv_values=lambda path, *, interpolate: dict(
            line.split("=", 1) for line in path.read_text().splitlines()) if not interpolate else forbidden())
        module("run_agent", AIAgent=type("AIAgent", (), {"__init__": forbidden}))
        providers = module(
            "providers", _discovered=False, _run_discovery_steps=forbidden,
            _refresh_home_layer=forbidden, _BUNDLED_PLUGINS_DIR=self.bundled,
            _import_plugin_dir=import_provider, _manifest_field=self.manifest_field,
            get_provider_profile=get_profile, list_providers=lambda: list(self.profiles.values()),
        )
        resources.enter_context(patch.dict(sys.modules, modules))
        resources.enter_context(patch.dict(os.environ, {
            "HERMES_CONFIG_BACKEND": "unsafe", "HERMES_KANBAN_TASK": "not-a-benchmark-task",
        }))

    def manifest_field(self, path, key):
        return json.loads((path / "plugin.yaml").read_text(encoding="utf-8"))[key]

    def add_plugin(self, name, kind="model-provider"):
        directory = self.home / "plugins" / name
        directory.mkdir(parents=True)
        (directory / "__init__.py").touch()
        (directory / "plugin.yaml").write_text(json.dumps({
            "name": name, "version": "2.3.4", "kind": kind,
        }), encoding="utf-8")
        return directory

    def prepare(self, task, **request):
        self.requests.append((task, request))
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=self.dispatch)))
        kwargs = {"model": request["model"], "messages": request["messages"]}
        return SimpleNamespace(client=client, kwargs=kwargs, final_model=request["model"],
                               request_provider=request["provider"], resolved_provider=request["provider"])

    def dispatch(self, **kwargs):
        self.dispatches.append(kwargs)
        if self.failure:
            raise self.failure
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="ok", tool_calls=None),
                                                        finish_reason="stop")],
                               usage=SimpleNamespace(prompt_tokens=7, completion_tokens=1, total_tokens=8,
                                                     native_admission=self.native_admission))

    def run_adapter(self, provider="openai-codex", reasoning="high", *, extra_args=()):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            status = adapter.main([
                "--hermes-home", str(self.home), "--provider", provider, "--model", "example-model",
                "--reasoning", reasoning, "--query-file", str(self.prompt), "--usage-file", str(self.usage),
                *extra_args,
            ])
        return status, stdout.getvalue(), stderr.getvalue()

    def test_current_stateless_request_has_only_exact_input_and_no_state(self):
        self.add_plugin("openai-codex")  # can't shadow the shipped provider
        self.add_plugin("unrelated")
        canaries = ("config.yaml", "AGENTS.md", "SOUL.md", "memories/MEMORY.md", "memories/USER.md",
                    "skills/example/SKILL.md", "CLAUDE.md")
        for name in canaries:
            path = self.home / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_text("not benchmark context\n", encoding="utf-8")
        before = {p.relative_to(self.home): p.read_bytes() for p in self.home.rglob("*") if p.is_file()}

        status, text, error = self.run_adapter()

        self.assertEqual(status, 0, error)
        self.assertEqual(text, "ok\n")
        self.assertEqual(len(self.requests), 1)
        _, request = self.requests[0]
        self.assertEqual(request["messages"], [{"role": "user", "content": "Exact benchmark input\n"}])
        self.assertFalse(request["tools"])
        self.assertEqual(request["reasoning_config"], {"enabled": True, "effort": "high"})
        self.assertNotIn("tools", self.dispatches[0])
        self.assertEqual(self.loaded, [("openai-codex", "bundled")])
        self.assertEqual(self.config["model"], {"default": "example-model", "provider": "openai-codex"})
        self.assertFalse(self.config["fallback_providers"])
        self.assertFalse(self.config["sessions"]["write_json_snapshots"])
        self.assertNotIn("HERMES_CONFIG_BACKEND", os.environ)
        self.assertNotIn("HERMES_KANBAN_TASK", os.environ)
        self.assertEqual(before, {p.relative_to(self.home): p.read_bytes()
                                  for p in self.home.rglob("*") if p.is_file()})
        usage = json.loads(self.usage.read_text(encoding="utf-8"))
        self.assertEqual((usage["provider"], usage["model"], usage["reasoning_effort"], usage["provider_plugin"]),
                         ("openai-codex", "example-model", "high", "none"))
        self.assertEqual((usage["input_tokens"], usage["output_tokens"], usage["total_tokens"]), (7, 1, 8))

    def test_exact_plugin_only_with_version(self):
        self.add_plugin("selected")
        self.add_plugin("unrelated")
        status, _, error = self.run_adapter("selected", "medium")
        self.assertEqual(status, 0, error)
        self.assertEqual(self.loaded, [("selected", "user")])
        self.assertEqual(self.requests[0][1]["reasoning_config"], {"enabled": True, "effort": "medium"})
        usage = json.loads(self.usage.read_text(encoding="utf-8"))
        self.assertEqual(usage["provider_plugin"], {"name": "selected", "version": "2.3.4"})

    def test_explicit_home_passes_only_the_selected_providers_credential_variables(self):
        (self.home / ".env").write_text(
            "EXAMPLE_API_KEY=fictional-example\nHERMES_CONFIG_BACKEND=must-not-leak\n", encoding="utf-8")
        status, _, error = self.run_adapter()
        self.assertEqual(status, 0, error)
        self.assertEqual(os.environ.get("EXAMPLE_API_KEY"), "fictional-example")
        self.assertNotIn("HERMES_CONFIG_BACKEND", os.environ)

    def test_claude_usage_child_receives_only_the_selected_homes_oauth_token(self):
        provider = "claude-subscription-directsdk-experimental"
        token_key = "CLAUDE_CODE_OAUTH_TOKEN"
        self.add_plugin(provider)
        (self.home / ".env").write_text(
            f"{token_key}=fictional-login\nEXAMPLE_API_KEY=not-for-claude\n"
            "ANTHROPIC_CUSTOM_HEADERS=not-for-the-benchmark\n", encoding="utf-8")
        os.environ.pop(token_key, None)
        os.environ.pop("EXAMPLE_API_KEY", None)
        os.environ.pop("ANTHROPIC_CUSTOM_HEADERS", None)
        scope = None
        child_envs = []

        @contextlib.contextmanager
        def bind_state(home, *, secrets, terminal):
            nonlocal scope
            self.assertEqual(home, self.home.resolve())
            self.assertFalse(terminal)
            scope = dict(secrets)
            try:
                yield
            finally:
                scope = None

        def dispatch(**kwargs):
            # Native usage probing scrubs inherited credentials before adding
            # the profile login back from Hermes's scoped secret reader.
            child_envs.append({**(scope or {}), **{
                key: os.environ[key] for key in ("EXAMPLE_API_KEY", "ANTHROPIC_CUSTOM_HEADERS") if key in os.environ
            }})
            return original_dispatch(**kwargs)

        runtime_scope = ModuleType("agent.runtime_scope")
        vars(runtime_scope).update(bind_state=bind_state, scope_for_profile=lambda home: home)
        original_dispatch = self.dispatch
        with patch.dict(sys.modules, {runtime_scope.__name__: runtime_scope}), patch.object(self, "dispatch", dispatch):
            status, _, error = self.run_adapter(provider)

        self.assertEqual(status, 0, error)
        self.assertEqual(child_envs, [{token_key: "fictional-login"}])
        self.assertNotIn(token_key, os.environ)
        self.assertIsNone(scope)
        self.assertEqual(self.config["plugins"]["entries"][provider]["settings"]["extra_usage"], "stop")
        self.assertEqual(json.loads(self.usage.read_text())["claude_extra_usage"], "stop")

    def test_claude_notify_reaches_frozen_settings_and_usage(self):
        provider = "claude-subscription-directsdk-experimental"
        self.add_plugin(provider)
        status, _, error = self.run_adapter(provider, extra_args=("--claude-extra-usage", "notify"))
        self.assertEqual(status, 0, error)
        self.assertEqual(self.config["plugins"]["entries"][provider]["settings"], {"extra_usage": "notify"})
        self.assertEqual(json.loads(self.usage.read_text())["claude_extra_usage"], "notify")

    def test_claude_extra_usage_rejects_unapproved_values_before_dispatch(self):
        for mode in ("allow", "ask", "NOTIFY", ""):
            with self.subTest(mode=mode):
                with self.assertRaises(SystemExit) as rejected:
                    self.run_adapter(extra_args=("--claude-extra-usage", mode))
                self.assertEqual(rejected.exception.code, 2)
                self.assertEqual(self.dispatches, [])
                self.assertFalse(self.usage.exists())

    def test_non_claude_adapter_ignores_notify(self):
        self.native_admission = SimpleNamespace(rate_limit=SimpleNamespace(window="seven_day"))
        status, _, error = self.run_adapter(extra_args=("--claude-extra-usage", "notify"))
        self.assertEqual(status, 0, error)
        self.assertNotIn("plugins", self.config)
        self.assertNotIn("claude_extra_usage", json.loads(self.usage.read_text()))
        self.assertNotIn("claude_rate_limit", json.loads(self.usage.read_text()))

    def test_claude_records_only_allowed_fields_of_final_native_rate_limit_summary(self):
        provider = "claude-subscription-directsdk-experimental"
        self.add_plugin(provider)
        self.native_admission = SimpleNamespace(request_id="omit-admission-id", rate_limit=SimpleNamespace(
            window="seven_day", utilization=0.375, overage_status="allowed", using_overage=False,
            overage_resets_at=123, account_id="omit-account", headers={"x-example": "omit-header"},
        ))
        status, _, error = self.run_adapter(provider)
        self.assertEqual(status, 0, error)
        usage = json.loads(self.usage.read_text())
        self.assertEqual(usage["claude_rate_limit"], {
            "window": "seven_day", "utilization": 0.375, "overage_status": "allowed", "using_overage": False,
        })
        self.assertNotIn("native_admission", usage)

    def test_non_provider_plugin_is_never_executed(self):
        self.add_plugin("selected", "memory")
        status, _, error = self.run_adapter("selected")
        self.assertEqual(status, 2)
        self.assertIn("model-provider", error)
        self.assertEqual(self.loaded, [])
        self.assertEqual(self.dispatches, [])

    def test_failed_dispatch_does_not_retry_or_fall_back(self):
        self.failure = RuntimeError("transport failure")
        status, text, _ = self.run_adapter()
        self.assertEqual(status, 2)
        self.assertEqual(text, "")
        self.assertEqual(len(self.dispatches), 1)
        self.assertFalse(json.loads(self.usage.read_text(encoding="utf-8"))["completed"])
