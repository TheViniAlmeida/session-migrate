#!/usr/bin/env bash
# Run every credential-free exact-client gate assigned to one pinned harness.

set -euo pipefail

client="${1:?usage: run-native-test-client.sh CLIENT ENV_FILE}"
env_file="${2:?usage: run-native-test-client.sh CLIENT ENV_FILE}"
set -a
# shellcheck disable=SC1090
source "$env_file"
set +a
if [[ -n "${SESSION_MIGRATE_NATIVE_PATH:-}" ]]; then
  export PATH="$SESSION_MIGRATE_NATIVE_PATH:$PATH"
fi
isolate_network=0

case "$client" in
  antigravity)
    tests=(
      tests/test_antigravity_native.py::test_antigravity_1116_loads_adapter_database_and_continues_offline
    )
    ;;
  claude)
    tests=(
      tests/test_claude_codex_corpus_native.py::test_exact_claude_cold_reloads_sanitized_corpus_source
      'tests/test_claude_codex_corpus_native.py::test_exact_client_resumes_fresh_writer_output[claude-SESSION_MIGRATE_CLAUDE_BIN-2.1.209-b882f4b8b27772f897540df50f24000206f43a9426e8f7d19bd065959b69e9dd]'
    )
    ;;
  claude-current)
    isolate_network=1
    tests=(
      'tests/test_claude_codex_latest_native.py::test_latest_stock_capture_and_cold_resume[claude]'
      'tests/test_claude_codex_latest_native.py::test_latest_stock_cold_resumes_current_writer[historical-compacted-claude]'
      'tests/test_claude_codex_latest_native.py::test_latest_stock_cold_resumes_current_writer[historical-tool-history-claude]'
      'tests/test_claude_codex_latest_native.py::test_latest_stock_cold_resumes_current_writer[current-compacted-claude]'
      'tests/test_claude_codex_latest_native.py::test_latest_stock_cold_resumes_current_writer[current-tool-history-claude]'
      tests/test_claude_codex_latest_native.py::test_latest_claude_native_project_directory_override
    )
    ;;
  claude-nov)
    isolate_network=1
    tests=(tests/test_claude_nov_native.py)
    ;;
  claude-context)
    tests=(tests/test_claude_compaction_native.py)
    ;;
  codex)
    tests=(
      tests/test_claude_codex_corpus_native.py::test_exact_codex_cold_reloads_sanitized_corpus_source
      'tests/test_claude_codex_corpus_native.py::test_exact_client_resumes_fresh_writer_output[codex-SESSION_MIGRATE_CODEX_BIN-0.144.4-2b3edc9cdfd1717fba3dbc92817205a8a2c7511d459e456d4817eeff6f78ed7a]'
    )
    ;;
  codex-current)
    isolate_network=1
    tests=(
      'tests/test_claude_codex_latest_native.py::test_latest_stock_capture_and_cold_resume[codex]'
      'tests/test_claude_codex_latest_native.py::test_latest_stock_cold_resumes_current_writer[historical-compacted-codex]'
      'tests/test_claude_codex_latest_native.py::test_latest_stock_cold_resumes_current_writer[historical-tool-history-codex]'
      'tests/test_claude_codex_latest_native.py::test_latest_stock_cold_resumes_current_writer[current-compacted-codex]'
      'tests/test_claude_codex_latest_native.py::test_latest_stock_cold_resumes_current_writer[current-tool-history-codex]'
      tests/test_claude_codex_latest_native.py::test_latest_codex_app_server_reads_writer_history
    )
    ;;
  codex-nov)
    isolate_network=1
    tests=(tests/test_codex_nov_native.py tests/test_codex_storage_native.py)
    ;;
  copilot)
    tests=(tests/test_copilot_source_native.py)
    ;;
  cursor)
    tests=(
      tests/test_cursor_native.py::test_pinned_cursor_loads_renders_and_serves_imported_history
    )
    ;;
  devin)
    tests=(
      tests/test_devin_native.py
      tests/test_devin_corpus_native.py::test_exact_devin_cold_reloads_sanitized_corpus_source
    )
    ;;
  grok)
    tests=(
      tests/test_grok_kilo_openhands_native.py::test_grok_105_creates_native_multimodal_tool_source_from_empty_state
      tests/test_grok_kilo_openhands_native.py::test_grok_105_loads_prefix_and_appends_through_loopback
      tests/test_grok_kilo_openhands_native.py::test_grok_105_cold_reloads_sanitized_native_corpus_source
    )
    ;;
  hermes)
    tests=(
      tests/test_hermes_native.py
      tests/test_hermes_corpus_source.py::test_hermes_fixture_cold_reloads_and_continues_in_exact_client
    )
    ;;
  kilo)
    tests=(
      tests/test_grok_kilo_openhands_native.py::test_kilo_750_official_import_replay_and_export
      'tests/test_opencode_kilo_corpus_native.py::test_exact_client_captures_from_empty_through_public_surfaces[kilo]'
      'tests/test_opencode_kilo_corpus_native.py::test_exact_client_cold_import_export_and_continuation_preserve_prefix[kilo]'
    )
    ;;
  kimi)
    tests=(
      tests/test_muse_qwen_kimi_native.py::test_kimi_0380_offline_resume_replays_imported_history
      tests/test_qwen_kimi_corpus_native.py::test_exact_kimi_cold_reloads_sanitized_corpus_source
    )
    ;;
  mastracode)
    tests=(
      tests/test_mastracode_native.py
      tests/test_mastracode_corpus_source.py::test_mastracode_fixture_cold_reloads_and_continues_in_exact_client
    )
    ;;
  muse)
    tests=(
      tests/test_muse_qwen_kimi_native.py::test_muse_021_offline_resume_replays_imported_history
      tests/test_muse_corpus_source.py::test_exact_muse_cold_reloads_and_continues_sanitized_fixture
    )
    ;;
  omp)
    tests=(
      tests/test_omp_native.py
      'tests/test_pi_omp_corpus_native.py::test_exact_pi_omp_native_from_empty_media_tools_and_cold_reload[omp]'
      'tests/test_pi_omp_corpus_native.py::test_exact_pi_omp_public_fixture_cold_reload[omp-fixture1]'
    )
    ;;
  opencode)
    tests=(
      tests/test_additional_formats_native.py::test_opencode_11720_official_import_and_loopback_resume
      tests/test_additional_formats_native.py::test_opencode_cli_import_uses_official_importer_and_rejects_native_collision
      tests/test_additional_formats_native.py::test_opencode_native_replay_preserves_source_order_with_decreasing_timestamps
      'tests/test_opencode_kilo_corpus_native.py::test_exact_client_captures_from_empty_through_public_surfaces[opencode]'
      'tests/test_opencode_kilo_corpus_native.py::test_exact_client_cold_import_export_and_continuation_preserve_prefix[opencode]'
    )
    ;;
  opencode-v2|opencode-v21|opencode-v22|opencode-v25)
    tests=(
      tests/test_opencode_v2.py::test_native_v2_isolated_import_export_dry_run_and_collision
      tests/test_opencode_v2_native.py
      tests/test_title_native.py
      tests/test_projections_native.py
      tests/test_opencode_v2_review.py::test_stock_v2_accepts_and_cold_exports_review_sources_and_fixed_targets
      tests/test_profiles.py::test_profile_stock_opencode_two_stores_exact_native_id
    )
    if [[ "$client" == opencode-v21 ]]; then
      tests+=(tests/test_opencode_v21_native.py)
    elif [[ "$client" == opencode-v22 ]]; then
      tests+=(
        tests/test_opencode_v22_native.py
        tests/test_tree_operations.py::test_stock_225_three_levels_cold_export_and_child_collision
        tests/test_tree_publication_mode.py::test_stock_225_default_independent_publishes_three_visible_roots
      )
    elif [[ "$client" == opencode-v25 ]]; then
      tests+=(tests/test_opencode_v25_native.py)
    fi
    ;;
  openhands)
    tests=(
      tests/test_grok_kilo_openhands_native.py::test_openhands_1160_creates_native_tool_source_from_empty_state
      tests/test_grok_kilo_openhands_native.py::test_openhands_1160_reloads_sanitized_native_source
      'tests/test_grok_kilo_openhands_native.py::test_openhands_1160_rejects_binary_media_on_its_text_file_surface[corpus-card.png]'
      'tests/test_grok_kilo_openhands_native.py::test_openhands_1160_rejects_binary_media_on_its_text_file_surface[corpus-document.pdf]'
      'tests/test_grok_kilo_openhands_native.py::test_openhands_1160_rejects_binary_media_on_its_text_file_surface[corpus-tone.wav]'
      'tests/test_grok_kilo_openhands_native.py::test_openhands_1160_rejects_binary_media_on_its_text_file_surface[corpus-transition.mp4]'
      tests/test_grok_kilo_openhands_native.py::test_openhands_1160_loads_prefix_and_appends_through_loopback
    )
    ;;
  pi)
    tests=(
      tests/test_additional_formats_native.py::test_pi_0806_loads_compaction_images_and_tools_via_offline_rpc
      'tests/test_pi_omp_corpus_native.py::test_exact_pi_omp_native_from_empty_media_tools_and_cold_reload[pi]'
      'tests/test_pi_omp_corpus_native.py::test_exact_pi_omp_public_fixture_cold_reload[pi-fixture0]'
    )
    ;;
  qwen)
    tests=(
      tests/test_muse_qwen_kimi_native.py::test_qwen_0221_offline_resume_replays_imported_history
      tests/test_qwen_kimi_corpus_native.py::test_exact_qwen_cold_reloads_sanitized_corpus_source
    )
    ;;
  vibe)
    tests=(tests/test_vibe_native.py)
    ;;
  *)
    printf 'Unknown native client: %s\n' "$client" >&2
    exit 2
    ;;
esac

report_file="$(mktemp "${TMPDIR:-/tmp}/session-migrate-native-junit.XXXXXX.xml")"
trap 'rm -f -- "$report_file"' EXIT
if [[ "$isolate_network" == 1 ]]; then
  # Enter only a network namespace as root, then drop privileges before pytest.
  # An outer bubblewrap user namespace can prevent the clients' inner sandbox.
  # Dependencies and stock packages have already been installed.
  uv_binary="$(command -v uv)"
  runner_uid="$(id -u)"
  runner_gid="$(id -g)"
  if [[ "$runner_uid" == 0 ]]; then
    printf 'Current native tests require a non-root invoking user.\n' >&2
    exit 2
  fi
  native_environment=("HOME=$HOME" "PATH=$PATH")
  for variable in \
    SESSION_MIGRATE_LATEST_CLAUDE_BIN SESSION_MIGRATE_LATEST_CLAUDE_SHA256 \
    SESSION_MIGRATE_LATEST_CODEX_BIN SESSION_MIGRATE_LATEST_CODEX_SHA256 \
    SESSION_MIGRATE_NOV_CLAUDE_BIN SESSION_MIGRATE_NOV_CLAUDE_SHA256 \
    SESSION_MIGRATE_NOV_CODEX_BIN SESSION_MIGRATE_NOV_CODEX_SHA256 \
    UV_CACHE_DIR UV_PYTHON UV_PYTHON_INSTALL_DIR UV_PROJECT_ENVIRONMENT VIRTUAL_ENV TMPDIR; do
    if [[ -v "$variable" ]]; then
      native_environment+=("$variable=${!variable}")
    fi
  done
  sudo unshare --net -- /bin/sh -ec '
    ip link set lo up
    task_uid="$1"
    task_gid="$2"
    shift 2
    exec setpriv --reuid "$task_uid" --regid "$task_gid" --clear-groups -- "$@"
  ' sh "$runner_uid" "$runner_gid" \
    /usr/bin/env -i "${native_environment[@]}" \
    "$uv_binary" run --offline --locked pytest -q \
    --junitxml="$report_file" "${tests[@]}"
  uv run --offline --locked python scripts/assert_junit_no_skips.py "$report_file"
else
  uv run pytest -q --junitxml="$report_file" "${tests[@]}"
  uv run python scripts/assert_junit_no_skips.py "$report_file"
fi
