"""Run the required browser tests from bridge/ and verify their JUnit evidence."""

from collections import Counter
from pathlib import Path
import subprocess
import sys
from xml.etree import ElementTree


TEST_IDS = (
    "tests/test_spawn_model_first.py::test_browser_icon_selects_modes_without_adding_a_layout_control[chrome]",
    "tests/test_spawn_model_first.py::test_browser_icon_selects_modes_without_adding_a_layout_control[brave]",
    "tests/test_spawn_model_first.py::test_browser_icon_selects_modes_without_adding_a_layout_control[edge]",
    "tests/test_spawn_model_first.py::test_browser_icon_selects_modes_without_adding_a_layout_control[empty]",
    "tests/test_reader_restore_bottom.py::test_bottom_wins_over_a_restore_scheduled_just_before_it",
    "tests/test_reader_restore_bottom.py::test_partial_move_during_the_same_window_is_reported",
    "tests/test_reader_restore_bottom.py::test_partial_move_after_old_wheel_survives_rescheduled_restore",
    "tests/test_reader_restore_bottom.py::test_old_wheel_does_not_suppress_a_later_reading_restore",
    "tests/test_reader_terminal_fit.py::test_close_full_reader_preserves_terminal_scroll_after_live_output[follow-new-outer-scroll-after-close]",
    "tests/test_reader_terminal_fit.py::test_close_full_reader_preserves_terminal_scroll_after_live_output[follow-new-snapshot-after-close]",
    "tests/test_reader_terminal_fit.py::test_close_full_reader_preserves_terminal_scroll_after_live_output[follow-snapshot-pending-at-close]",
    "tests/test_prompt_composer.py::test_an_unconfirmed_send_is_marked_and_cannot_go_out_twice",
    "tests/test_prompt_composer.py::test_a_refused_send_keeps_the_plain_draft_without_a_mark",
    "tests/test_prompt_composer.py::test_a_recipient_pin_survives_the_draft_and_refuses_a_reused_name",
    "tests/test_prompt_composer.py::test_session_and_account_commands_require_confirmation",
    "tests/test_reader_approval_browser.py::test_numbered_choice_dialog_opens_with_buttons_and_answers",
    "tests/test_reader_approval_browser.py::test_stale_reader_command_cannot_confirm_the_replacement[codex]",
    "tests/test_reader_approval_focus.py::test_a_redraw_keeps_the_picked_choice[after-click-without-focus]",
    "tests/test_roster_bulk_reboot.py::test_cancel_and_disabled_permissions_send_no_actions",
    "tests/test_roster_bulk_reboot.py::test_permission_restart_checks_current_conversation_before_exit",
    "tests/test_roster_bulk_reboot.py::test_permission_restarts_only_after_the_same_conversation_is_stopped",
    "tests/test_reader_pane_ownership.py::test_reader_does_not_fallback_to_another_agent[terminal-less]",
    "tests/test_reader_pane_ownership.py::test_reader_does_not_fallback_to_another_agent[pending-stage]",
    "tests/test_conversation_load_earlier_batch.py::test_a_conversation_switched_mid_click_reads_no_further_and_shows_nothing_old",
    "tests/test_reader_mail_card.py::test_preview_with_message_id_fetches_the_full_body_once",
    "tests/test_reader_mail_card.py::test_mismatched_mail_body_stays_a_preview",
    "tests/test_peer_mail_view.py::test_browser_real_local_mail_isolation_and_cross_tab_filter_menu_cleanup",
    "tests/test_conversation_reply_motion.py::test_older_pages_reconnect_and_reader_visibility_do_not_replay_replies",
    "tests/test_planetarium_network.py::test_an_unanswered_dashboard_says_so_and_the_next_open_retries",
    "tests/test_planetarium_network.py::test_focus_and_planetarium_expand_the_same_graph[telemetry-Planetarium-window.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape'}))]",
    "tests/test_planetarium_network.py::test_closing_pauses_and_reopening_resumes_the_same_document[dashboard_page]",
    "tests/test_mail_feed_avatar.py::test_old_mail_preferences_migrate_once_across_reloads",
    "tests/test_settings_rail.py::test_alt_arrow_reorders_saves_focuses_and_survives_a_reload",
    "tests/test_spawn_machine.py::test_machine_choice_uses_the_remote_catalog_and_opens_the_agent",
    "tests/test_spawn_draft.py::test_two_launches_can_be_pending_and_recover_their_own_drafts",
    "tests/test_split_reattach.py::test_old_output_new_reset_then_closed_cannot_remove_a_different_incarnation[old-True]",
    "tests/test_conversation_held_poll_hidden.py::test_becoming_hidden_ends_a_held_poll",
    "tests/test_conversation_reference_receipt.py::test_quoted_send_matches_a_record_whose_reference_carries_the_turn_time[antigravity-cursor]",
    "tests/test_conversation_reference_receipt.py::test_a_truncated_quote_reply_cannot_choose_between_two_pending_sends",
    "tests/test_conversation_reference_receipt.py::test_long_quote_cannot_supply_the_truncated_reply_length_floor[]",
    "tests/test_conversation_reference_receipt.py::test_long_quote_cannot_supply_the_truncated_reply_length_floor[A]",
    "tests/test_mail_delivery_path_browser.py::test_direct_mail_uses_the_drawn_path_instead_of_the_parent_links",
    "tests/test_mail_delivery_path_browser.py::test_mail_follows_the_same_lineage_curve_in_both_surfaces[False]",
    "tests/test_mail_delivery_path_browser.py::test_mail_follows_the_same_lineage_curve_in_both_surfaces[True]",
    "tests/test_mail_delivery_path_browser.py::test_mail_without_a_drawn_path_still_shows_the_arrival[False]",
    "tests/test_mail_delivery_path_browser.py::test_mail_without_a_drawn_path_still_shows_the_arrival[True]",
    "tests/test_mail_delivery_path_browser.py::test_network_comet_tracks_a_clipped_and_offset_path_after_zoom",
    "tests/test_roster_bulk_reboot.py::test_confirmed_bulk_exit_marks_each_agent_until_disappearance_or_failure",
    "tests/test_reader_text_size.py::test_narrow_viewport_reduces_the_whole_reader_scale",
    "tests/test_cockpit_idle_dom.py::test_reenabling_peer_preview_restores_unchanged_machines",
    "tests/test_cockpit_idle_dom.py::test_search_poll_keeps_past_in_place_and_resume_focused",
    "tests/test_conversation_reply.py::test_multiple_document_notes_send_one_guarded_reply[disabled]",
    "tests/test_prompt_composer.py::test_document_notes_use_only_explicit_local_send_and_keep_the_draft_until_late_ack",
    "tests/test_conversation_pdf_layout.py::test_pdf_and_conversation_stay_side_by_side_after_send",
    "tests/test_conversation_pdf_edit.py::test_a_note_is_not_sent_once_its_pdf_was_replaced[open-pdf]",
    "tests/test_reader_approval_browser.py::test_claude_once_is_four_and_stale_click_sends_nothing",
    "tests/test_reader_approval_browser.py::test_quoted_example_does_not_offer_or_send_approval",
    "tests/test_roster_bulk_reboot.py::test_failed_permission_exit_never_resumes",
    "tests/test_roster_bulk_reboot.py::test_bulk_exit_results_do_not_confirm_timeout_or_same_name_replacement[replacement]",
    "tests/test_roster_bulk_reboot.py::test_bulk_exit_results_do_not_confirm_timeout_or_same_name_replacement[timeout]",
    "tests/test_conversation_reply.py::test_binding_change_before_dispatch_cancels_submission",
    "tests/test_conversation_reply.py::test_reference_does_not_hide_destructive_command_guard_or_clear_draft",
    "tests/test_conversation_submissions.py::test_failed_or_guarded_send_never_claims_sent[disconnected]",
    "tests/test_conversation_submissions.py::test_failed_or_guarded_send_never_claims_sent[guard]",
    "tests/test_conversation_submissions.py::test_failed_or_guarded_send_never_claims_sent[refused]",
    "tests/test_conversation_submissions.py::test_failed_or_guarded_send_never_claims_sent[removed]",
    "tests/test_instant_prompt.py::test_refusal_after_changing_panes_keeps_each_draft_separate[False]",
    "tests/test_instant_prompt.py::test_refusal_after_changing_panes_keeps_each_draft_separate[reply-demo]",
    "tests/test_peer_recipients.py::test_single_remote_send_checks_address_and_confirmation",
    "tests/test_markdown_local_images.py::test_inline_image_uses_validated_png_and_opens_the_existing_preview",
    "tests/test_markdown_local_images.py::test_local_images_in_markdown_file_preview_share_the_same_action",
    "tests/test_markdown_local_images.py::test_closing_reader_aborts_a_pending_markdown_image",
    "tests/test_markdown_local_images.py::test_extensionless_http_image_loads_in_the_open_markdown_document",
    "tests/test_markdown_local_images.py::test_only_a_file_preview_requests_remote_images",
    "tests/test_markdown_wikilinks.py::test_reader_follows_a_heading_and_returns_to_the_same_scroll_position[[[child#Destination|Jump to section]]-True]",
    "tests/test_markdown_wikilinks.py::test_reader_follows_a_heading_and_returns_to_the_same_scroll_position[[**Jump to section**](../docs/child.md#section-destination)-False]",
    "tests/test_mail_markdown.py::test_mail_body_renders_safe_markdown_and_scrolls_wide_tables[False-reader]",
    "tests/test_reader_header_notices.py::test_provider_notices_live_only_in_the_owning_header[dsh-desktop-dark]",
    "tests/test_reader_header_notices.py::test_provider_notices_live_only_in_the_owning_header[dsh-desktop-light]",
    "tests/test_reader_header_notices.py::test_provider_notices_live_only_in_the_owning_header[dsh-phone-dark]",
    "tests/test_reader_header_notices.py::test_provider_notices_live_only_in_the_owning_header[dsh-phone-light]",
    "tests/test_reader_header_notices.py::test_provider_notices_live_only_in_the_owning_header[dsh-split-dark]",
    "tests/test_reader_header_notices.py::test_provider_notices_live_only_in_the_owning_header[dsh-split-light]",
    "tests/test_reader_header_notices.py::test_provider_notices_live_only_in_the_owning_header[dsh-split-phone-dark]",
    "tests/test_reader_header_notices.py::test_provider_notices_live_only_in_the_owning_header[dsh-split-phone-light]",
    "tests/test_reader_notices.py::test_sparse_reader_keeps_mode_notice_and_first_rows_separate[dsh-1600-dark]",
    "tests/test_reader_notices.py::test_sparse_reader_keeps_mode_notice_and_first_rows_separate[dsh-1600-light]",
    "tests/test_reader_notices.py::test_sparse_reader_keeps_mode_notice_and_first_rows_separate[dsh-390-dark]",
    "tests/test_reader_notices.py::test_sparse_reader_keeps_mode_notice_and_first_rows_separate[dsh-390-light]",
    "tests/test_conversation_lightbox.py::test_full_screen_button_opens_a_modal_layer_fitted_to_the_window",
    "tests/test_conversation_lightbox.py::test_bar_buttons_are_icons_only_with_names_in_aria_label_and_title",
    "tests/test_conversation_lightbox.py::test_wheel_zooms_around_the_cursor_and_is_bounded",
    "tests/test_conversation_lightbox.py::test_drag_pans_and_a_still_click_toggles_actual_size",
    "tests/test_conversation_lightbox.py::test_arrow_keys_walk_the_conversation_images_and_keys_stay_in_the_layer",
    "tests/test_conversation_lightbox.py::test_plus_minus_zero_one_and_escape_restore_focus_to_the_button",
    "tests/test_conversation_lightbox.py::test_clicking_the_preview_image_opens_it_and_escape_returns_to_the_image",
    "tests/test_conversation_lightbox.py::test_text_preview_has_no_full_screen_door",
    "tests/test_conversation_lightbox.py::test_closing_the_preview_while_the_layer_is_open_removes_the_layer",
    "tests/test_pin_card.py::test_fix_1_return_after_unknown",
    "tests/test_pin_card.py::test_pending_pin_allows_draft_edit_without_resending[False]",
    "tests/test_pin_card.py::test_pending_pin_allows_draft_edit_without_resending[True]",
    "tests/test_pin_card.py::test_restoring_pins_blocks_normal_send_until_known[pending]",
    "tests/test_pin_card.py::test_restoring_pins_blocks_normal_send_until_known[empty]",
    "tests/test_pin_card.py::test_restoring_pins_blocks_normal_send_until_known[failed]",
    "tests/test_pin_card.py::test_pending_pin_recovery_does_not_discard_without_confirmation[False]",
    "tests/test_pin_card.py::test_pending_pin_recovery_does_not_discard_without_confirmation[True]",
    "tests/test_roster_edit.py::test_live_annotation_save_reaches_the_other_cockpit_tab",
)


SHARD_COUNT = 2
# Shard 1 runs these files and shard 0 every other one. Balanced by the times of
# CI run 51229558613, about 160 seconds each.
SHARD_ONE_FILES = (
    "tests/test_reader_restore_bottom.py",
    "tests/test_markdown_local_images.py",
    "tests/test_conversation_reference_receipt.py",
    "tests/test_roster_bulk_reboot.py",
    "tests/test_conversation_lightbox.py",
)


def shard_ids(shard: int) -> tuple[str, ...]:
    if shard not in range(SHARD_COUNT):
        raise ValueError(f"no such shard: {shard}")
    return tuple(
        node_id for node_id in TEST_IDS
        if (node_id.split("::", 1)[0] in SHARD_ONE_FILES) == (shard == 1)
    )


def verify_report(path: Path, test_ids: tuple[str, ...] = TEST_IDS) -> None:
    expected = Counter(
        (filename.removesuffix(".py").replace("/", "."), name)
        for filename, name in (node_id.split("::", 1) for node_id in test_ids)
    )
    cases = list(ElementTree.parse(path).iter("testcase"))
    recorded = Counter((case.get("classname", ""), case.get("name", "")) for case in cases)
    if recorded != expected:
        raise ValueError(
            f"Required browser test IDs differ: missing {list((expected - recorded).elements())!r}, "
            f"unexpected {list((recorded - expected).elements())!r}"
        )
    for case in cases:
        for outcome in ("skipped", "failure", "error"):
            if case.find(outcome) is not None:
                raise ValueError(f"{case.attrib['classname']}::{case.attrib['name']} reported {outcome}")


def merge_reports(directory: Path, output: Path) -> None:
    """Join the shard reports and apply the same checks to the whole set."""
    reports = sorted(directory.rglob("reader-browser-*.xml"))
    names = [report.name for report in reports]
    if names != [f"reader-browser-{shard}.xml" for shard in range(SHARD_COUNT)]:
        raise ValueError(f"expected one report from each of {SHARD_COUNT} shards, found {names!r}")
    merged = ElementTree.Element("testsuites")
    for report in reports:
        merged.extend(ElementTree.parse(report).getroot().iter("testsuite"))
    output.parent.mkdir(parents=True, exist_ok=True)
    ElementTree.ElementTree(merged).write(output, encoding="utf-8", xml_declaration=True)
    verify_report(output)


def run_shard(shard: int, report: Path) -> None:
    test_ids = shard_ids(shard)
    result = subprocess.run([
        sys.executable, "-m", "pytest", "-q", "-rs", f"--junitxml={report}",
        *test_ids,
    ], check=False)
    if result.returncode:
        raise SystemExit(result.returncode)
    verify_report(report, test_ids)


if __name__ == "__main__":
    try:
        match sys.argv[1:]:
            case ["--shard", shard, report]:
                run_shard(int(shard), Path(report))
            case ["--merge", directory, output]:
                merge_reports(Path(directory), Path(output))
            case _:
                raise SystemExit("usage: ci_reader_browser.py --shard N REPORT | --merge DIRECTORY OUTPUT")
    except (OSError, ValueError, ElementTree.ParseError) as error:
        raise SystemExit(f"Required browser report rejected: {error}") from error
