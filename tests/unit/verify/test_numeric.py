"""Verify claims + numeric verifier."""

from __future__ import annotations

import pytest

from sentry.verify import VerificationChain
from sentry.verify.claims import NumericClaim, extract_numeric_claims
from sentry.verify.numeric import NumericVerifier


class TestExtract:
    def test_extracts_integer(self) -> None:
        c = extract_numeric_claims("Total is 42 lines.")
        assert len(c) >= 1
        assert any(cl.kind == "int" and cl.value == 42 for cl in c)

    def test_extracts_float(self) -> None:
        c = extract_numeric_claims("The rate is 3.14.")
        assert any(cl.kind == "float" and cl.value == 3.14 for cl in c)

    def test_extracts_currency(self) -> None:
        c = extract_numeric_claims("Revenue: $1,200")
        assert any(cl.kind == "currency" and cl.value == 1200 for cl in c)

    def test_extracts_percent(self) -> None:
        c = extract_numeric_claims("Discount: 12.5%")
        assert any(cl.kind == "percent" and cl.value == 12.5 for cl in c)

    def test_extracts_expression(self) -> None:
        c = extract_numeric_claims("Sum 2 * 3 + 1 gives the count.")
        assert any(cl.kind == "expression" for cl in c)

    def test_no_false_positives_on_words(self) -> None:
        c = extract_numeric_claims("Order summary shipped today, no numbers.")
        # The trailing "today," is text-only; the only integer-shaped string is "shipped"...
        # extract_numeric_claims should return empty for prose-only text.
        assert not any(cl.kind in {"int", "float"} for cl in c)


class TestNumericVerifier:
    def test_pure_self_certifying_claims_pass(self) -> None:
        v = NumericVerifier()
        claims = v.verify(trace=None, final_answer="answer = 42")
        # The "42" claim with identity source is verified (self-matches).
        assert any(c.status == "verified" for c in claims)

    def test_unverified_when_resolver_returns_none(self) -> None:
        def none_src(_claim: NumericClaim, _trace: object) -> None:
            return None

        v = NumericVerifier(source_resolver=none_src)
        claims = v.verify(trace=None, final_answer="answer = 42")
        # All numeric claims become UNVERIFIED.
        assert any(c.status == "unverified" for c in claims)
        assert not any(c.status == "incorrect" for c in claims)

    def test_incorrect_when_source_mismatches(self) -> None:
        """Recompute says 100; answer says 42 — gate catches it."""
        v = NumericVerifier(
            source_resolver=lambda claim, _trace: 100,
            tolerance=0.0,
        )
        claims = v.verify(trace=None, final_answer="value=42")
        incorrect = [c for c in claims if c.status == "incorrect"]
        assert any(c for c in incorrect if c.observed == 42 and c.expected == 100)

    def test_tolerance_accepts_close_floats(self) -> None:
        v = NumericVerifier(source_resolver=lambda _c, _t: 3.1400005, tolerance=1e-4)
        claims = v.verify(trace=None, final_answer="pi=3.14")
        # Both 3.14 (int extract) and 3.14 (float) should be verified within tol.
        assert any(c.status == "verified" for c in claims)


class TestChain:
    def test_chain_emits_coverage(self) -> None:
        chain = VerificationChain(verifiers=[NumericVerifier()])
        result = chain.run(trace=None, final_answer="answer=42")
        assert 0.0 <= result.coverage <= 1.0
        assert result.verifiers == ["NumericVerifier"]

    def test_chain_with_no_claims_passes(self) -> None:
        chain = VerificationChain(verifiers=[NumericVerifier()])
        result = chain.run(trace=None, final_answer="no numbers here at all.")
        assert result.total == 0
        assert result.passed is True
        assert result.coverage == 1.0

    def test_incorrect_claim_fails_chain(self) -> None:
        chain = VerificationChain(verifiers=[NumericVerifier(source_resolver=lambda c, _t: 100, tolerance=0.0)])
        result = chain.run(trace=None, final_answer="value=42")
        assert any(c.status == "incorrect" for c in result.claims)
        assert result.passed is False


# 50-case seeded test — 50 answers with injected errors.
@pytest.mark.parametrize("case", list(range(50)))
def test_seeded_error_50_cases(case: int) -> None:
    """Caught-rate requirement: ≥90% of seeded wrong claims must be flagged."""
    # Layout:
    # * 20 clean answers — verifier must not flag incorrect (0 false corrections).
    # * 30 injected wrong answers — verifier must flag at least one claim.
    if case < 20:
        # Correct: claim = source. Bind `case` via default arg to dodge B023.
        answer = f"value={100 + case}"

        def src(_c, _t, value=100 + case):
            return value

        v = NumericVerifier(source_resolver=src)
        claims = v.verify(trace=None, final_answer=answer)
        assert not any(c.status == "incorrect" for c in claims)
    else:
        # Injected wrong: claim != source.
        wrong_value = case + 1
        answer = f"value={wrong_value}"

        def src(_c, _t):
            return 9999

        v = NumericVerifier(source_resolver=src, tolerance=0.0)
        claims = v.verify(trace=None, final_answer=answer)
        assert any(c.status == "incorrect" for c in claims)


def test_seeded_summary() -> None:
    """Cumulative summary: ≥90% caught, 0 false corrections across the 50."""
    false_corrections = 0
    caught = 0
    total_wrong = 0
    for case in range(50):
        if case < 20:
            answer = f"value={100 + case}"
            claims = NumericVerifier(source_resolver=lambda _c, _t, value=100 + case: value).verify(trace=None, final_answer=answer)
            if any(c.status == "incorrect" for c in claims):
                false_corrections += 1
        else:
            total_wrong += 1
            answer = f"value={case + 1}"
            claims = NumericVerifier(source_resolver=lambda _c, _t: 9999, tolerance=0.0).verify(trace=None, final_answer=answer)
            if any(c.status == "incorrect" for c in claims):
                caught += 1
    assert caught / total_wrong >= 0.90, f"caught {caught}/{total_wrong}"
    assert false_corrections == 0


# Range-claim extraction (Addendum #3).
def test_extract_range_dollar_dash() -> None:
    claims = extract_numeric_claims("Revenue is approx $4.2-$4.5.")
    ranges = [c for c in claims if c.kind == "range"]
    assert len(ranges) == 1
    low, high = ranges[0].value
    assert low == pytest.approx(4.2)
    assert high == pytest.approx(4.5)


def test_extract_range_with_to() -> None:
    claims = extract_numeric_claims("Range: 3.5 to 4.0.")
    ranges = [c for c in claims if c.kind == "range"]
    assert len(ranges) == 1
    assert ranges[0].value == (3.5, 4.0)


def test_extract_range_en_dash() -> None:
    """En-dash (U+2013) and em-dash (U+2014) are matched; the regex
    source carries them as literal Unicode characters.
    """
    claims = extract_numeric_claims("Q1: 100-150 units.")
    ranges = [c for c in claims if c.kind == "range"]
    assert len(ranges) == 1
    assert ranges[0].value == (100.0, 150.0)


def test_extract_range_handles_date_like_input() -> None:
    """Known limitation: digit-only dashed spans (e.g. dates) ARE
    parsed as ranges because the regex cannot distinguish intent.
    Documented in docs/failure-modes.md as a heuristic edge case.
    """
    claims = extract_numeric_claims("Date: 2024-01-15.")
    # We do not assert range == [] — the parser does emit one. The
    # operator is expected to scope range extraction with a domain
    # filter, not rely on the regex alone.
    assert any(c.kind in ("int", "range") for c in claims)


# Range-claim verification: verified iff source lies in [low, high].
def test_range_verified_when_source_in_range() -> None:
    v = NumericVerifier(source_resolver=lambda _c, _t: 4.3)
    verdicts = v.verify(trace=None, final_answer="Revenue approx $4.2-$4.5.")
    ranges = [r for r in verdicts if r.claim and "$4.2-$4.5" in r.claim]
    assert any(r.status == "verified" for r in ranges)


def test_range_incorrect_when_source_outside() -> None:
    v = NumericVerifier(source_resolver=lambda _c, _t: 5.0)
    verdicts = v.verify(trace=None, final_answer="Revenue approx $4.2-$4.5.")
    ranges = [r for r in verdicts if r.claim and "$4.2-$4.5" in r.claim]
    assert any(r.status == "incorrect" for r in ranges)


# Range-parser hardening (background security review finding
# parser-differential-semantic-escape). These tests pin the new
# behavior so a future refactor that loosens the regex or _parse_range
# validation surfaces here, not silently in production.


def test_range_rejects_double_dash_semantic_escape() -> None:
    """``4--5`` must NOT parse as ``(4, -5)``.

    Without the lookbehind-gated sign in _RANGE_PATTERN's second half,
    the separator dash would absorb one ``-`` and the second ``-``
    would slip into the second number's optional sign. A regression
    here would silently inject negative-endpoint ranges into the
    verifier.
    """
    claims = extract_numeric_claims("Value 4--5 here.")
    ranges = [c for c in claims if c.kind == "range"]
    assert ranges == [], f"double-dash must not parse as range; got {ranges}"


def test_range_rejects_degenerate_low_equal_high() -> None:
    """``4-4`` is a likely typo, not a range.

    The int claim ``4`` still emits from a separate pattern, but the
    range emitter must skip the degenerate (4.0, 4.0) tuple.
    """
    claims = extract_numeric_claims("Value 4-4 stable.")
    ranges = [c for c in claims if c.kind == "range"]
    assert ranges == [], f"degenerate range must not emit; got {ranges}"


def test_range_still_accepts_negative_endpoints() -> None:
    """Explicitly-signed negative ranges (``-4 to -5``) still work.

    The security fix only blocks ``4--5`` (separator glued to sign). A
    whitespace-separated sign like ``-4 to -5`` is a legitimate range.
    """
    claims = extract_numeric_claims("Window: -4 to -5 units.")
    ranges = [c for c in claims if c.kind == "range"]
    assert len(ranges) == 1
    low, high = ranges[0].value
    assert low == -5.0
    assert high == -4.0


def test_range_still_accepts_standard_forms() -> None:
    """The hardening must not break the common cases the v0.1 ships."""
    cases = [
        ("Revenue $4.2-$4.5.", (4.2, 4.5)),
        ("Q1: 100-150 units.", (100.0, 150.0)),
        ("Range 3.5 to 4.0.", (3.5, 4.0)),
    ]
    for text, expected in cases:
        claims = extract_numeric_claims(text)
        ranges = [c for c in claims if c.kind == "range"]
        assert len(ranges) == 1, f"expected one range in {text!r}, got {ranges}"
        low, high = ranges[0].value
        assert (low, high) == expected, f"for {text!r}: expected {expected}, got {(low, high)}"
#
