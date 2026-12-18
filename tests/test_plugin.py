"""Tests du plugin : aucun appel réseau, aucune clé Mistral requise."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import batch as batch_mod  # noqa: E402
import runner  # noqa: E402
import __init__ as plugin  # noqa: E402


class TestHermesPayloads(unittest.TestCase):
    def test_delegate_unpacks_payload_and_forwards_model(self):
        with mock.patch.object(plugin, "run_vibe", return_value="ok") as run:
            result = plugin._delegate({
                "task": "hello",
                "workdir": "/repo",
                "model": "mistral-5-0-nano",
            })
        self.assertEqual(result, "ok")
        run.assert_called_once()
        self.assertEqual(run.call_args.kwargs["task"], "hello")
        self.assertEqual(run.call_args.kwargs["workdir"], "/repo")
        self.assertEqual(run.call_args.kwargs["model"], "mistral-5-0-nano")

    def test_review_unpacks_payload_and_forwards_model(self):
        completed = mock.Mock(returncode=0, stdout="diff --git a/a b/a\n", stderr="")
        with mock.patch("subprocess.run", return_value=completed), \
             mock.patch.object(plugin, "run_vibe", return_value="ok") as run:
            result = plugin._review({
                "target": "origin/main",
                "workdir": "/repo",
                "model": "mistral-5-0-flash",
            })
        self.assertEqual(result, "ok")
        self.assertEqual(run.call_args.kwargs["model"], "mistral-5-0-flash")
        self.assertIn("diff --git", run.call_args.kwargs["task"])

    def test_batch_unpacks_payload_and_forwards_model(self):
        with mock.patch.object(plugin, "create_batch", return_value={
            "id": "b1", "items": [{"task": "hello"}],
        }) as create, mock.patch.object(plugin, "run_batch", return_value="ok") as run:
            result = plugin._batch({
                "tasks": [{"task": "hello"}],
                "workdir": "/repo",
                "model": "mistral-5-0-nano",
                "run_now": True,
            })
        self.assertEqual(result, "ok")
        self.assertEqual(create.call_args.kwargs["model"], "mistral-5-0-nano")
        self.assertEqual(create.call_args.kwargs["workdir"], "/repo")
        run.assert_called_once_with("b1", max_turns=10, time_limit=300,
                                    stop_on_error=False, retry_failed=False, max_items=None)

    def test_batch_status_unpacks_optional_payload(self):
        with mock.patch.object(plugin, "list_batches", return_value="batches") as list_all:
            self.assertEqual(plugin._batch_status({}), "batches")
        list_all.assert_called_once_with()


class TestRoleModelRouting(unittest.TestCase):
    def test_default_role_models_match_plugin_defaults(self):
        self.assertEqual(plugin.DEFAULT_ROLE_MODELS, {
            "planner": "mistral-5-0-flash",
            "plan-checker": "mistral-5-0-flash",
            "executor": "mistral-5-0-nano",
            "fixer": "mistral-5-0-flash",
            "reviewer": "mistral-5-0-flash",
            "verifier": "mistral-5-0-nano",
        })

    def test_general_default_is_unchanged(self):
        self.assertEqual(plugin.DEFAULT_MODEL, "mistral-5-0-flash")
        with mock.patch.object(plugin, "ROLE_MODELS_FILE", Path("/nonexistent")), \
             mock.patch.dict("os.environ", {}, clear=True):
            self.assertEqual(plugin.resolve_model({}), "mistral-5-0-flash")

    def test_explicit_model_wins_over_role(self):
        with mock.patch.object(plugin, "run_vibe", return_value="ok") as run:
            plugin._delegate({
                "task": "hello",
                "workdir": "/repo",
                "model": "mistral-5-0-nano",
                "role": "reviewer",
            })
        self.assertEqual(run.call_args.kwargs["model"], "mistral-5-0-nano")

    def test_role_selects_configured_model(self):
        with mock.patch.object(plugin, "role_models", return_value={"reviewer": "mistral-large-4"}), \
             mock.patch.object(plugin, "run_vibe", return_value="ok") as run:
            plugin._delegate({"task": "hello", "workdir": "/repo", "role": "reviewer"})
        self.assertEqual(run.call_args.kwargs["model"], "mistral-large-4")

    def test_unknown_role_uses_default(self):
        with mock.patch.object(plugin, "role_models", return_value={}), \
             mock.patch.object(plugin, "run_vibe", return_value="ok") as run:
            plugin._delegate({"task": "hello", "workdir": "/repo", "role": "unknown"})
        self.assertEqual(run.call_args.kwargs["model"], plugin.DEFAULT_MODEL)

    def test_review_role_selects_configured_model(self):
        completed = mock.Mock(returncode=0, stdout="diff --git a/a b/a\n", stderr="")
        with mock.patch("subprocess.run", return_value=completed), \
             mock.patch.object(plugin, "role_models", return_value={"reviewer": "mistral-large-4"}), \
             mock.patch.object(plugin, "run_vibe", return_value="ok") as run:
            plugin._review({"target": "origin/main", "workdir": "/repo", "role": "reviewer"})
        self.assertEqual(run.call_args.kwargs["model"], "mistral-large-4")

    def test_batch_role_selects_configured_model_for_default(self):
        with mock.patch.object(plugin, "role_models", return_value={"executor": "mistral-5-0-nano"}), \
             mock.patch.object(plugin, "create_batch", return_value={
                 "id": "b1", "items": [{"task": "hello"}],
             }) as create, mock.patch.object(plugin, "run_batch", return_value="ok"):
            plugin._batch({"tasks": [{"task": "hello"}], "workdir": "/repo",
                           "role": "executor", "run_now": True})
        self.assertEqual(create.call_args.kwargs["model"], "mistral-5-0-nano")

    def test_batch_item_model_wins_over_batch_role(self):
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(plugin, "role_models", return_value={"executor": "mistral-5-0-nano"}), \
             mock.patch.object(batch_mod, "BATCH_DIR", Path(tmp)), \
             mock.patch.object(plugin, "run_batch", return_value="ok"):
            plugin._batch({
                "tasks": [
                    {"task": "role-default"},
                    {"task": "explicit", "model": "mistral-5-0-flash"},
                ],
                "workdir": "/repo",
                "role": "executor",
                "run_now": False,
                "batch_id": "role-models",
            })
            state = batch_mod._load("role-models")
        self.assertIsNotNone(state)
        assert state is not None
        self.assertEqual(state["items"][0]["model"], "mistral-5-0-nano")
        self.assertEqual(state["items"][1]["model"], "mistral-5-0-flash")

    def test_env_role_models_override_defaults(self):
        with mock.patch.object(plugin, "ROLE_MODELS_FILE", Path("/nonexistent")), \
             mock.patch.dict("os.environ", {
                 plugin.ROLE_MODELS_ENV: '{"executor":"mistral-5-0-flash","custom":"mistral-5-0-nano"}',
             }):
            models = plugin.role_models()
        self.assertEqual(models["executor"], "mistral-5-0-flash")
        self.assertEqual(models["custom"], "mistral-5-0-nano")
        self.assertEqual(models["reviewer"], plugin.DEFAULT_ROLE_MODELS["reviewer"])

    def test_blank_role_keys_and_values_are_ignored(self):
        with mock.patch.object(plugin, "ROLE_MODELS_FILE", Path("/nonexistent")), \
             mock.patch.dict("os.environ", {
                 plugin.ROLE_MODELS_ENV: json.dumps({
                     "   ": "mistral-5-0-nano",
                     "executor": "mistral-5-0-flash",
                     "blank": " ",
                     "wrong_type": 42,
                 }),
             }):
            models = plugin.role_models()
        self.assertNotIn("", models)
        self.assertNotIn("blank", models)
        self.assertNotIn("wrong_type", models)
        self.assertEqual(models["executor"], "mistral-5-0-flash")

    def test_invalid_env_role_models_falls_back_to_defaults(self):
        with mock.patch.object(plugin, "ROLE_MODELS_FILE", Path("/nonexistent")), \
             mock.patch.dict("os.environ", {plugin.ROLE_MODELS_ENV: "not-json"}):
            self.assertEqual(plugin.role_models(), plugin.DEFAULT_ROLE_MODELS)

    def test_profile_file_configures_roles_and_env_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "roles.json"
            config.write_text(json.dumps({"planner": "mistral-medium-latest", "executor": "bad"}))
            with mock.patch.object(plugin, "ROLE_MODELS_FILE", config), \
                 mock.patch.dict("os.environ", {
                     plugin.ROLE_MODELS_ENV: '{"executor":"mistral-5-0-flash"}',
                 }):
                models = plugin.role_models()
        self.assertEqual(models["planner"], "mistral-medium-latest")
        self.assertEqual(models["executor"], "mistral-5-0-flash")
        self.assertEqual(models["reviewer"], plugin.DEFAULT_ROLE_MODELS["reviewer"])

    def test_invalid_profile_file_entries_are_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "roles.json"
            config.write_text(json.dumps({
                "   ": "mistral-5-0-nano",
                "executor": " ",
                "reviewer": 42,
                "planner": "mistral-medium-latest",
            }))
            with mock.patch.object(plugin, "ROLE_MODELS_FILE", config), \
                 mock.patch.dict("os.environ", {}, clear=True):
                models = plugin.role_models()
        self.assertNotIn("", models)
        self.assertEqual(models["executor"], plugin.DEFAULT_ROLE_MODELS["executor"])
        self.assertEqual(models["reviewer"], plugin.DEFAULT_ROLE_MODELS["reviewer"])
        self.assertEqual(models["planner"], "mistral-medium-latest")

    def test_malformed_profile_file_falls_back_to_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "roles.json"
            config.write_text("not-json")
            with mock.patch.object(plugin, "ROLE_MODELS_FILE", config), \
                 mock.patch.dict("os.environ", {}, clear=True):
                self.assertEqual(plugin.role_models(), plugin.DEFAULT_ROLE_MODELS)


class TestUsageRouting(unittest.TestCase):
    def test_runner_default_matches_plugin_default(self):
        self.assertEqual(plugin.DEFAULT_MODEL, runner.DEFAULT_MODEL)

    def test_run_vibe_appends_native_usage_and_budget_delta(self):
        completed = mock.Mock(returncode=0, stdout="OK", stderr="")
        export = {"usage": {"input_tokens": 8, "output_tokens": 2}, "cost_usd": 0.0}
        before = {
            "vibe_budget": {"currency": "EUR", "windows": [{"used": 7.17}]},
            "api_budget": {"currency": "EUR", "windows": [{"used": 6.73}]},
        }
        after = {
            "vibe_budget": {"currency": "EUR", "windows": [{"used": 7.18}]},
            "api_budget": {"currency": "EUR", "windows": [{"used": 6.73}]},
        }
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(runner, "_resolve_vibe", return_value="/bin/vibe"), \
             mock.patch.object(runner, "_pool_api_key", return_value="secret"), \
             mock.patch.object(runner, "_prepare_home", return_value=Path(tmp)), \
             mock.patch.object(runner, "RUNS_DIR", Path(tmp) / "runs"), \
             mock.patch.object(runner.subprocess, "run", return_value=completed), \
             mock.patch.object(runner, "_read_usage", return_value=export), \
             mock.patch("usage.read_budgets", side_effect=[before, after]):
            result = runner.run_vibe(task="OK", workdir=tmp)
        self.assertIn('"cost_usd": 0.0', result)
        self.assertIn("Vibe Code: +0,01 EUR", result)
        self.assertNotIn("secret", result)


class TestKeyResolution(unittest.TestCase):
    def test_env_key_wins(self):
        with mock.patch.dict("os.environ", {"MISTRAL_API_KEY": "  env-key  "}, clear=False):
            self.assertEqual(runner._pool_api_key(), "env-key")

    def test_pool_reads_access_token(self):
        """Le pool stocke la clé dans `access_token`, pas `api_key`."""
        fake = {"credential_pool": {"mistral-vibe": [{"access_token": "pool-key", "api_key": ""}]}}
        with mock.patch.dict("os.environ", {}, clear=True), \
             mock.patch.object(runner, "PROFILE_DIR", Path("/nonexistent")), \
             mock.patch.object(Path, "is_file", return_value=True), \
             mock.patch.object(Path, "read_text", return_value=json.dumps(fake)):
            self.assertEqual(runner._pool_api_key(), "pool-key")

    def test_no_key_returns_none(self):
        with mock.patch.dict("os.environ", {}, clear=True), \
             mock.patch.object(runner, "PROFILE_DIR", Path("/nonexistent")):
            self.assertIsNone(runner._pool_api_key())


class TestChildEnv(unittest.TestCase):
    def test_strips_other_api_keys(self):
        with mock.patch.dict("os.environ", {"OPENAI_API_KEY": "x", "MISTRAL_VIBE_API_KEY": "y"}, clear=False):
            env = runner._child_env("mistral-secret")
        self.assertNotIn("OPENAI_API_KEY", env)
        self.assertNotIn("MISTRAL_VIBE_API_KEY", env)
        self.assertEqual(env["MISTRAL_API_KEY"], "mistral-secret")
        self.assertEqual(env["VIBE_HOME"], str(runner.VIBE_HOME))

    def test_local_bin_on_path_no_duplicate(self):
        env = runner._child_env("k")
        parts = env["PATH"].split(":")
        local = str(Path.home() / ".local/bin")
        self.assertIn(local, parts)
        self.assertEqual(parts.count(local), 1)


class TestUsageParsing(unittest.TestCase):
    def test_reads_export_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "export.json").write_text(json.dumps({
                "tokenUsage": {"total_tokens": 10}, "cost": 0.5, "outcome": "finished",
            }))
            usage = runner._read_usage(d)
        self.assertEqual(usage["tokens"], {"total_tokens": 10})
        self.assertEqual(usage["cost"], 0.5)
        self.assertEqual(usage["outcome"], "finished")

    def test_reads_vibe_native_cost_usd(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "export.json").write_text(json.dumps({
                "usage": {"input_tokens": 8, "output_tokens": 2},
                "cost_usd": 0.0, "outcome": "finished",
            }))
            usage = runner._read_usage(d)
        self.assertEqual(usage["cost_usd"], 0.0)
        self.assertEqual(usage["tokens"]["total_tokens"], 10)

    def test_missing_and_invalid(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            self.assertEqual(runner._read_usage(d), {})
            (d / "export.json").write_text("not json")
            self.assertEqual(runner._read_usage(d), {})


class TestBudgetDelta(unittest.TestCase):
    @staticmethod
    def _budget(vibe: float, api: float) -> dict:
        return {
            "vibe_budget": {"currency": "EUR", "windows": [{"used": vibe}]},
            "api_budget": {"currency": "EUR", "windows": [{"used": api}]},
        }

    def test_warns_when_consumption_hits_api_instead_of_vibe(self):
        import usage
        report = usage.format_delta(
            self._budget(7.2251837581, 7.7378570659),
            self._budget(7.2251837581, 7.7480570659),
        )
        self.assertIn("WARNING: Allocation API augmentée", report)
        self.assertIn("au lieu du budget Vibe Code", report)
        self.assertIn("Vérifier la connexion Vibe / la clé API", report)

    def test_small_api_delta_still_warns(self):
        import usage
        report = usage.format_delta(
            self._budget(7.2251837581, 7.7378570659),
            self._budget(7.2251837581, 7.7380570659),
        )
        self.assertIn("WARNING: Allocation API augmentée", report)

    def test_small_vibe_delta_is_not_rounded_to_zero(self):
        import usage
        before = self._budget(7.2251837581, 7.7378570659)
        after = self._budget(7.2253997006, 7.7378570659)
        report = usage.format_delta(before, after)
        self.assertIn("Vibe Code: +0,000216 EUR", report)
        self.assertIn("Allocation API: +0,00 EUR", report)
        self.assertNotIn("WARNING: Allocation API", report)

    def test_does_not_warn_when_both_counters_move(self):
        import usage
        report = usage.format_delta(
            self._budget(7.2251837581, 7.7378570659),
            self._budget(7.2263997006, 7.7480570659),
        )
        self.assertNotIn("WARNING: Allocation API", report)

    def test_no_warning_when_budgets_unavailable(self):
        import usage
        self.assertNotIn("WARNING:", usage.format_delta(None, None))

    def test_does_not_warn_when_vibe_counter_is_unavailable(self):
        import usage
        before = {"api_budget": {"currency": "EUR", "used": 7.0}}
        after = {"api_budget": {"currency": "EUR", "used": 7.01}}
        report = usage.format_delta(before, after)
        self.assertIn("Vibe Code: indisponible", report)
        self.assertNotIn("WARNING:", report)

    def test_tiny_nonzero_api_delta_is_visible_and_warns(self):
        import usage
        report = usage.format_delta(
            self._budget(7.0, 7.0),
            self._budget(7.0, 7.0000002),
        )
        self.assertIn("Allocation API: +0,0000002 EUR", report)
        self.assertIn("WARNING: Allocation API augmentée", report)

    def test_reports_observed_delta_without_inferring_bucket(self):
        import usage
        before = {
            "vibe_budget": {"used": 7.17, "initial_budget": 255, "currency": "EUR"},
            "api_budget": {"used": 6.66, "initial_budget": 25.5, "currency": "EUR"},
        }
        after = {
            "vibe_budget": {"used": 7.17, "initial_budget": 255, "currency": "EUR"},
            "api_budget": {"used": 6.73, "initial_budget": 25.5, "currency": "EUR"},
        }
        for key in ("vibe_budget", "api_budget"):
            bucket = dict(before[key])
            bucket.setdefault("windows", [{"used": bucket["used"]}])
            before[key] = bucket
            bucket = dict(after[key])
            bucket.setdefault("windows", [{"used": bucket["used"]}])
            after[key] = bucket
        report = usage.format_delta(before, after)
        self.assertIn("Vibe Code: +0,00 EUR", report)
        self.assertIn("Allocation API: +0,07 EUR", report)
        self.assertIn("WARNING: Allocation API augmentée", report)
        self.assertNotIn("les runs tapent", report)

    def test_small_delta_is_not_rounded_to_zero(self):
        import usage
        before = {
            "vibe_budget": {"currency": "EUR", "windows": [{"used": 7.2251837581}]},
            "api_budget": {"currency": "EUR", "windows": [{"used": 7.7378570659}]},
        }
        after = {
            "vibe_budget": {"currency": "EUR", "windows": [{"used": 7.2253997006}]},
            "api_budget": {"currency": "EUR", "windows": [{"used": 7.7378570659}]},
        }
        report = usage.format_delta(before, after)
        self.assertIn("Vibe Code: +0,000216 EUR", report)
        self.assertIn("Allocation API: +0,00 EUR", report)

    def test_unavailable_budget_is_explicit(self):
        import usage
        report = usage.format_delta(None, None)
        self.assertIn("indisponible", report)


class TestBatchState(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._patch = mock.patch.object(batch_mod, "BATCH_DIR", Path(self.tmp.name))
        self._patch.start()

    def tearDown(self):
        self._patch.stop()
        self.tmp.cleanup()

    def test_create_assigns_ids_and_pending(self):
        state = batch_mod.create_batch([{"task": "a"}, {"task": "b"}])
        self.assertEqual([i["id"] for i in state["items"]], ["t0", "t1"])
        self.assertTrue(all(i["status"] == "pending" for i in state["items"]))

    def test_string_items_accepted(self):
        state = batch_mod.create_batch(["a", "b"])  # type: ignore[arg-type]
        self.assertEqual(len(state["items"]), 2)

    def test_empty_task_rejected(self):
        with self.assertRaises(ValueError):
            batch_mod.create_batch([{"id": "x"}])

    def test_done_items_never_rerun(self):
        """Le cœur de la reprise : un item `done` ne doit pas rappeler run_vibe."""
        state = batch_mod.create_batch([{"task": "a"}, {"task": "b"}], batch_id="b1")
        state["items"][0]["status"] = "done"
        batch_mod._save(state)
        calls = []

        def fake_run(*args, **kw):
            calls.append(kw.get("task", args[0] if args else None))
            return "ok"

        with mock.patch.object(batch_mod, "run_vibe", fake_run):
            batch_mod.run_batch("b1")

        self.assertEqual(calls, ["b"])  # seul l'item pending a tourné

    def test_failure_isolated(self):
        batch_mod.create_batch([{"task": "bad"}, {"task": "good"}], batch_id="b2")
        results = {"bad": "ERREUR: boom", "good": "ok"}
        with mock.patch.object(batch_mod, "run_vibe", lambda **kw: results[kw["task"]]):
            batch_mod.run_batch("b2")
        state = batch_mod._load("b2") or {}
        self.assertEqual(state["items"][0]["status"], "failed")
        self.assertEqual(state["items"][1]["status"], "done")

    def test_stop_on_error_halts(self):
        batch_mod.create_batch([{"task": "bad"}, {"task": "next"}], batch_id="b3")
        calls = []

        def fake_run(*args, **kw):
            calls.append(kw.get("task", args[0] if args else None))
            return "ERREUR: boom" if kw.get("task") == "bad" else "ok"

        with mock.patch.object(batch_mod, "run_vibe", fake_run):
            batch_mod.run_batch("b3", stop_on_error=True)

        self.assertEqual(calls, ["bad"])
        self.assertEqual((batch_mod._load("b3") or {})["status"], "stopped")

    def test_max_items_pauses_then_resumes(self):
        batch_mod.create_batch([{"task": "a"}, {"task": "b"}, {"task": "c"}], batch_id="b4")
        with mock.patch.object(batch_mod, "run_vibe", lambda **kw: "ok"):
            batch_mod.run_batch("b4", max_items=1)
            state = batch_mod._load("b4") or {}
            self.assertEqual(state["status"], "paused")
            self.assertEqual(sum(1 for i in state["items"] if i["status"] == "done"), 1)

            batch_mod.run_batch("b4")  # reprise
            self.assertEqual((batch_mod._load("b4") or {})["status"], "done")

    def test_retry_failed_flag(self):
        batch_mod.create_batch([{"task": "a"}], batch_id="b5")
        calls = []

        def fake_run(*args, **kw):
            calls.append(kw.get("task", args[0] if args else None))
            return "ERREUR: boom"

        with mock.patch.object(batch_mod, "run_vibe", fake_run):
            batch_mod.run_batch("b5")
            batch_mod.run_batch("b5")  # sans retry : rien
            self.assertEqual(len(calls), 1)
            batch_mod.run_batch("b5", retry_failed=True)
            self.assertEqual(len(calls), 2)

    def test_batch_result_includes_each_task_usage(self):
        batch_mod.create_batch([{"task": "a"}], batch_id="usage-batch")
        result = "ok\n[usage] {\"cost_usd\": 0.0}\n\n[budgets]\n  Vibe Code: +0,01 EUR"
        with mock.patch.object(batch_mod, "run_vibe", return_value=result):
            report = batch_mod.run_batch("usage-batch")
        self.assertIn("[t0]", report)
        self.assertIn('"cost_usd": 0.0', report)
        self.assertIn("Vibe Code: +0,01 EUR", report)

    def test_unknown_batch(self):
        self.assertIn("ERREUR", batch_mod.run_batch("nope"))


class TestManifest(unittest.TestCase):
    def test_declares_all_registered_tools(self):
        text = (ROOT / "plugin.yaml").read_text()
        for tool in ("vibe_delegate", "vibe_review", "vibe_batch", "vibe_batch_status"):
            self.assertIn(tool, text)

    def test_entry_exists(self):
        self.assertTrue((ROOT / "__init__.py").is_file())


class TestUsage(unittest.TestCase):
    """Le relevé de facturation ne doit jamais lever, même clé absente ou API muette."""

    def test_no_key(self):
        import usage
        self.assertIn("aucune clé", usage.read_usage(None).lower())

    def test_api_unreachable_returns_message(self):
        import usage
        with mock.patch.object(usage, "_get", return_value=None):
            out = usage.read_usage("dummy")
        self.assertIn("illisibles", out.lower())

    def test_renders_both_buckets(self):
        import usage
        sub = {"plan_name": "INDIVIDUAL", "vibe_payg_enabled": False}
        bud = {
            "vibe_budget": {"usage_percentage": 2.38, "initial_budget": 255.0,
                            "currency": "EUR", "reset_at": "2027-01-01T00:00:00Z",
                            "payg_enabled": False,
                            "windows": [{"name": "month", "used": 6.07}]},
            "api_budget": {"usage_percentage": 14.03, "initial_budget": 25.5,
                           "currency": "EUR", "reset_at": "2027-01-01T00:00:00Z",
                           "payg_enabled": False,
                           "windows": [{"name": "month", "used": 3.58}]},
        }
        with mock.patch.object(usage, "_get", side_effect=lambda k, p: (
                sub if "subscription" in p else bud)):
            out = usage.read_usage("dummy")
        self.assertIn("Vibe Code", out)
        self.assertIn("2.38%", out)
        self.assertIn("Allocation API", out)
        self.assertIn("14.03%", out)
        self.assertIn("INDIVIDUAL", out)

    def test_missing_bucket_section(self):
        import usage
        bud = {"api_budget": {"usage_percentage": 5.0, "initial_budget": 10.0,
                              "currency": "EUR"}}
        with mock.patch.object(usage, "_get", side_effect=lambda k, p: (
                None if "subscription" in p else bud)):
            out = usage.read_usage("dummy")
        self.assertIn("indisponible", out)
        self.assertIn("5.00%", out)

    def test_payg_warning(self):
        import usage
        bud = {"vibe_budget": {"usage_percentage": 100.0, "initial_budget": 255.0,
                               "currency": "EUR", "payg_enabled": True}}
        with mock.patch.object(usage, "_get", side_effect=lambda k, p: (
                None if "subscription" in p else bud)):
            out = usage.read_usage("dummy")
        self.assertIn("PAYG", out)


if __name__ == "__main__":
    unittest.main()
