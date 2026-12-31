"""4.5.0, Lot 1: the tests of ``test_empty_validity_window_450`` and ``test_secret_guard_receipts_450`` on JSONL.

``RequestJournal`` writes a ``pending`` reservation before the action: a refusal must come before it, or the request_id
would stay uncertain. Semantic profile with the hash encoder (faiss): like ``test_secret_guard_jsonl_440``, this module
belongs to the semantic suites and to the lexical ``ignore`` lists (the lexical cells run the two SQLite modules).
"""
import pytest

from test_empty_validity_window_450 import (  # noqa: F401 - the tests, collected here with the backend below
    in_december_2026, m, test_a_blank_or_unreadable_start_is_no_start_for_the_guess,
    test_a_correction_of_the_same_date_never_creates_an_empty_window,
    test_a_request_accepted_before_the_rule_still_replays,
    test_a_store_that_already_holds_such_a_fact_opens_is_consolidated_and_is_not_rewritten,
    test_a_window_is_judged_at_one_instant_even_if_the_write_is_slow,
    test_an_empty_window_is_refused_before_any_write_and_the_request_id_stays_free,
    test_every_empty_window_of_a_batch_is_named_and_nothing_of_it_is_stored,
    test_legitimate_windows_are_stored_as_before, test_memory_migrate_v3_is_not_concerned,
    test_the_end_written_in_the_text_is_never_taken_for_the_start, test_the_event_time_of_the_chat_is_the_default_start, test_the_rule_of_the_engine_itself)
from test_secret_guard_receipts_450 import (  # noqa: F401
    engine, test_a_clean_request_of_4_4_replays_unchanged,
    test_the_declared_exception_a_request_that_v2_refuses_is_not_replayed)


@pytest.fixture
def backend():
    return "jsonl"
