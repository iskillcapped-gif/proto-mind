#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
PROJECT_DIR="$(pwd)"
source "${PROJECT_DIR}/scripts/python_common.sh"

PYTHON_BIN="$(select_proto_mind_python "${PROJECT_DIR}")" || {
  echo "Could not find Python 3.11+ for Proto-Mind tests." >&2
  echo "Recommended: /opt/homebrew/opt/python@3.11/bin/python3.11 -m unittest proto_mind.tests.test_flow" >&2
  exit 1
}

echo "Using Python: ${PYTHON_BIN}"
"${PYTHON_BIN}" -m unittest proto_mind.tests.test_flow proto_mind.tests.test_native proto_mind.tests.test_native_github proto_mind.tests.test_native_workspace proto_mind.tests.test_native_library proto_mind.tests.test_native_agent proto_mind.tests.test_native_file_changes proto_mind.tests.test_native_agent_contract proto_mind.tests.test_native_progress proto_mind.tests.test_native_work_sessions proto_mind.tests.test_work_session_history proto_mind.tests.test_native_turn_lineage proto_mind.tests.test_native_desk proto_mind.tests.test_native_instructions proto_mind.tests.test_native_review proto_mind.tests.test_native_images proto_mind.tests.test_native_pdf proto_mind.tests.test_native_codex_threads proto_mind.tests.test_persona_engine proto_mind.tests.test_native_persona proto_mind.tests.test_persona_activation_readiness proto_mind.tests.test_persona_activation proto_mind.tests.test_backup_coverage \
    proto_mind.tests.test_native_private_backup proto_mind.tests.test_codex_controls proto_mind.tests.test_codex_loopback proto_mind.tests.test_native_codex_usage proto_mind.tests.test_native_codex_accounts proto_mind.tests.test_native_steering proto_mind.tests.test_native_codex_reset proto_mind.tests.test_native_learning_review proto_mind.tests.test_learning_apply_integrity proto_mind.tests.test_memory_concurrency proto_mind.tests.test_ukrainian_memory proto_mind.tests.test_memory_intent proto_mind.tests.test_native_skill_authoring proto_mind.tests.test_native_skill_inspection proto_mind.tests.test_native_skill_outcome proto_mind.tests.test_native_skill_decision proto_mind.tests.test_native_skill_lifecycle proto_mind.tests.test_native_skill_restore proto_mind.tests.test_native_learning_history proto_mind.tests.test_native_project_memory proto_mind.tests.test_native_project_recall proto_mind.tests.test_project_learning proto_mind.tests.test_project_reasoning proto_mind.tests.test_project_recall_search proto_mind.tests.test_native_memory_suggestions proto_mind.tests.test_session_spine proto_mind.tests.test_native_session_spine proto_mind.tests.test_native_session_spine_live proto_mind.tests.test_native_session_spine_writer proto_mind.tests.test_native_chat_history proto_mind.tests.test_session_spine_store proto_mind.tests.test_session_spine_transfer proto_mind.tests.test_session_spine_composition proto_mind.tests.test_session_spine_composition_transfer proto_mind.tests.test_session_spine_archive_copy proto_mind.tests.test_session_spine_private_backup proto_mind.tests.test_session_spine_forward proto_mind.tests.test_session_spine_handshake proto_mind.tests.test_session_spine_intent proto_mind.tests.test_native_skill_tasks proto_mind.tests.test_native_auto_skills proto_mind.tests.test_native_starter_skills
"${PYTHON_BIN}" -m unittest proto_mind.tests.test_native_portable proto_mind.tests.test_native_claude proto_mind.tests.test_native_claude_sessions proto_mind.tests.test_native_claude_transcripts proto_mind.tests.test_native_claude_metadata proto_mind.tests.test_native_api proto_mind.tests.test_personal_archive proto_mind.tests.test_shared_persona proto_mind.tests.test_native_api_tools proto_mind.tests.test_api_media_web proto_mind.tests.test_native_studio proto_mind.tests.test_native_workspace_tools proto_mind.tests.test_native_mcp proto_mind.tests.test_native_documents proto_mind.tests.test_native_worktrees proto_mind.tests.test_native_show_me proto_mind.tests.test_chat_videos proto_mind.tests.test_native_workspace_key
"${PYTHON_BIN}" -m unittest windows.tests.test_automation_core windows.tests.test_acp proto_mind.tests.test_home_tools
"${PYTHON_BIN}" -m compileall proto_mind

if "${PYTHON_BIN}" -c "import pytest" >/dev/null 2>&1; then
  "${PYTHON_BIN}" -m pytest
else
  echo "pytest not installed; skipping optional pytest run."
fi
