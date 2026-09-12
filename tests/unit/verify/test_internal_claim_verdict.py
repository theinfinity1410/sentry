"""Pin the renamed public surface of the internal verify layer.

After the schema-unification commit, the verify package exports
``InternalClaimVerdict`` (the dataclass) instead of ``ClaimVerdict``
(which collides with the pydantic event-shape class in
``sentry.core.events``). This test guards the rename.
"""

from __future__ import annotations


def test_internal_claim_verdict_importable_from_verify_package() -> None:
    from sentry.verify import InternalClaimVerdict

    assert InternalClaimVerdict.__module__ == "sentry.verify.base"


def test_internal_claim_verdict_importable_from_verify_base() -> None:
    from sentry.verify.base import InternalClaimVerdict

    assert InternalClaimVerdict.__dataclass_fields__["claim"].name == "claim"
    assert InternalClaimVerdict.__dataclass_fields__["status"].name == "status"
    assert InternalClaimVerdict.__dataclass_fields__["observed"].name == "observed"
    assert InternalClaimVerdict.__dataclass_fields__["expected"].name == "expected"
    assert InternalClaimVerdict.__dataclass_fields__["confidence"].name == "confidence"


def test_old_name_claim_verdict_removed_from_verify_base() -> None:
    """The old dataclass name must not exist on sentry.verify.base."""
    import sentry.verify.base as base_mod

    assert not hasattr(base_mod, "ClaimVerdict"), (
        "sentry.verify.base.ClaimVerdict was renamed to InternalClaimVerdict; the old name collides with sentry.core.events.ClaimVerdict."
    )
#
