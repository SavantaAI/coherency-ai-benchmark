"""F6 (2) of the second reviewer's second pass: a name or link target in the
workspace that matches an instruction file's name is masked to a neutral form
by the bundle maker, never a reason to fail the export."""

from cohbench.trajectory import bundle
from cohbench.trajectory.changelog import DEFAULT_INSTRUCTION_FILES, ChangeLog


def records():
    base = {"type": "change", "batch": 1, "t": 10, "from": None, "sha256": None, "content": "none", "file_type": "symlink",
            "mode": "0777", "content_unknown": False}
    return [{**base, "seq": 1, "kind": "created", "path": "note_link", "target": "CLAUDE.md"},
            {**base, "seq": 2, "kind": "created", "path": "docs/AGENTS.md", "target": None, "file_type": "file"},
            {**base, "seq": 3, "kind": "moved", "path": "kept.md", "from": "old/CLAUDE.md", "target": None, "file_type": "file"}]


def test_an_agent_made_link_to_an_instruction_file_fails_the_gate_unmasked():
    raw = ChangeLog({"type": "header"}, records())
    assert bundle._gate_changes(raw, DEFAULT_INSTRUCTION_FILES, ()) != []


def test_the_bundle_maker_masks_a_link_target_and_the_gate_passes():
    rec = records()[:1]
    masked = bundle.mask_instruction_names(ChangeLog({"type": "header"}, rec), DEFAULT_INSTRUCTION_FILES)
    assert bundle._gate_changes(masked, DEFAULT_INSTRUCTION_FILES, ()) == []
    assert masked.records[0]["target"] == bundle.INSTRUCTION_MASK and masked.records[0]["path"] == "note_link"


def test_a_path_named_like_an_instruction_file_still_fails_the_gate():
    # The watcher leaves such paths out (D-026); one in the log is the watcher's fault, not the agent's.
    masked = bundle.mask_instruction_names(ChangeLog({"type": "header"}, records()[1:]), DEFAULT_INSTRUCTION_FILES)
    assert bundle._gate_changes(masked, DEFAULT_INSTRUCTION_FILES, ()) != []
