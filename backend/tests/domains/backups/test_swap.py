"""What is left of putting a restored volume in place, from every state a cut can leave
(ADR 0020, "As built: step 3"). N is the derived name, I the incoming one, K the kept one."""

import itertools

import pytest

from domains.backups import swap
from domains.backups.swap import (
    CREATE,
    CURRENT,
    INCOMING,
    KEEP,
    KEPT,
    MARK_KEPT,
    MARK_PLACED,
    OTHER,
    PLACE,
    REPLACE,
)

STACK, R = "11111111-1111-4111-8111-111111111111", "aaaaaaaa-0000-4000-8000-000000000001"

ROWS = {
    (REPLACE, CURRENT, INCOMING, None): [KEEP, PLACE, MARK_KEPT, MARK_PLACED],
    (REPLACE, None, INCOMING, CURRENT): [PLACE, MARK_KEPT, MARK_PLACED],
    (REPLACE, INCOMING, None, CURRENT): [MARK_KEPT, MARK_PLACED],
    (REPLACE, INCOMING, None, KEPT): [MARK_PLACED],
    (REPLACE, CURRENT, None, KEPT): [],
    (CREATE, None, INCOMING, None): [PLACE, MARK_PLACED],
    (CREATE, INCOMING, None, None): [MARK_PLACED],
    (CREATE, CURRENT, None, None): [],
}


@pytest.mark.parametrize("state, moves", ROWS.items())
def test_each_state_a_cut_leaves_has_its_moves(state, moves):
    assert swap.left(*state) == moves


def test_the_moves_of_each_row_lead_to_the_next_one():
    """Doing the first move of a row gives the row below it, down to nothing left."""
    after = {KEEP: lambda n, i, k: (None, i, n), PLACE: lambda n, i, k: (i, None, k),
             MARK_KEPT: lambda n, i, k: (n, i, KEPT), MARK_PLACED: lambda n, i, k: (CURRENT, i, k)}
    for mode, start in ((REPLACE, (CURRENT, INCOMING, None)), (CREATE, (None, INCOMING, None))):
        state = start
        while moves := swap.left(mode, *state):
            state = after[moves[0]](*state)
            assert swap.left(mode, *state) == moves[1:]
        assert state[0] == CURRENT and state[1] is None


@pytest.mark.parametrize("mode, n, i, k", [
    state for state in itertools.product((REPLACE, CREATE), (None, CURRENT, INCOMING, KEPT, OTHER),
                                         (None, CURRENT, INCOMING, KEPT, OTHER),
                                         (None, CURRENT, INCOMING, KEPT, OTHER))
    if state not in ROWS])
def test_any_other_state_is_refused(mode, n, i, k):
    with pytest.raises(swap.Incoherent, match="no step of this restore"):
        swap.left(mode, n, i, k)


def test_nothing_is_moved_aside_unless_its_replacement_is_there():
    with pytest.raises(swap.Incoherent):
        swap.left(REPLACE, CURRENT, None, None)


def test_nothing_is_put_in_place_unless_what_it_replaces_was_kept():
    with pytest.raises(swap.Incoherent):
        swap.left(REPLACE, None, INCOMING, None)
    with pytest.raises(swap.Incoherent):
        swap.left(REPLACE, None, INCOMING, OTHER)


@pytest.mark.parametrize("config, part", [
    (None, None),
    (swap.current(STACK, 3, "data").keys(), CURRENT),
    (swap.incoming(STACK, 3, R, "data").keys(), INCOMING),
    (swap.kept(STACK, 5, R, "data").keys(), KEPT),              # whatever its revision
    (swap.current(STACK, 3, "logs").keys(), OTHER),
    (swap.incoming(STACK, 3, "another", "data").keys(), OTHER),
    (swap.kept(STACK, 3, "another", "data").keys(), OTHER),
    ({**swap.current(STACK, 3, "data").keys(), "user.corral.restore": R}, OTHER),
    ({**swap.current(STACK, 3, "data").keys(), "user.corral.backup": "b"}, OTHER),
    (swap.current("22222222-2222-4222-8222-222222222222", 3, "data").keys(), OTHER),
    ({}, OTHER),
])
def test_a_volume_is_told_by_its_keys(config, part):
    assert swap.part(config, STACK, R, "data") == part


def test_names_come_from_the_restore_and_the_volumes_place_in_it():
    assert swap.incoming_name(R, 0) == "corral-restore-aaaaaaaa-0"
    assert swap.kept_name(R, 2) == "corral-replaced-aaaaaaaa-2"
