import pytest

from ablmod.analyzer import Severity, analyze, render_report
from ablmod.lexer import LexError, TokenKind, tokenize


class TestNestedComments:
    def test_block_comments_nest(self):
        """In C, `/* a /* b */` ends at the first `*/`. In ABL it does not.

        Developers use this to comment out a block that already contains
        comments, so it is common in exactly the old code a modernization
        project has to read. Treating `*/` as an unconditional terminator makes
        the lexer parse commented-out code as live code.
        """
        tokens = tokenize("/* outer /* inner */ still comment */ DEFINE")
        assert [t.text for t in tokens] == ["DEFINE"]

    def test_single_level_comment(self):
        assert tokenize("/* gone */ x") == tokenize("x")

    def test_unterminated_comment_is_an_error(self):
        with pytest.raises(LexError, match="unterminated block comment"):
            tokenize("/* never closed")

    def test_line_numbers_survive_a_multiline_comment(self):
        tokens = tokenize("/* one\ntwo\nthree */\nDEFINE")
        assert tokens[0].line == 4


class TestLexer:
    def test_keywords_are_case_insensitive(self):
        # Real ABL files mix all three within one module.
        for text in ("FOR EACH", "for each", "For Each"):
            kinds = [t.kind for t in tokenize(text)]
            assert kinds == [TokenKind.KEYWORD, TokenKind.KEYWORD]

    def test_identifiers_keep_hyphens(self):
        tokens = tokenize("cust-num")
        assert len(tokens) == 1 and tokens[0].text == "cust-num"

    def test_qualified_reference_is_one_token(self):
        """The period is both a statement terminator and a field separator.

        Splitting here made the analyzer think a statement ended mid-clause,
        which silently hid the NO-LOCK that followed and produced a lock warning
        on correct code.
        """
        tokens = tokenize("order-line.order-num")
        assert len(tokens) == 1
        assert tokens[0].text == "order-line.order-num"

    def test_statement_terminating_period_is_still_a_period(self):
        tokens = tokenize("ASSIGN x = 5.")
        assert tokens[-1].kind is TokenKind.PERIOD

    def test_decimal_numbers_are_not_split(self):
        tokens = tokenize("0.95")
        assert tokens[0].kind is TokenKind.NUMBER and tokens[0].text == "0.95"

    def test_doubled_quote_escapes_inside_a_string(self):
        tokens = tokenize("""'it''s fine'""")
        assert tokens[0].text == "it's fine"

    def test_unterminated_string_is_an_error(self):
        with pytest.raises(LexError, match="unterminated string"):
            tokenize('"never closed')

    def test_rejects_an_unexpected_character(self):
        with pytest.raises(LexError, match="unexpected character"):
            tokenize("x @ y")


SAMPLE = """
DEFINE VARIABLE iOrderNum AS INTEGER NO-UNDO.
DEFINE VARIABLE dTotal AS DECIMAL NO-UNDO.

PROCEDURE calculate-total:
  FOR EACH order-line WHERE order-line.order-num = iOrderNum NO-LOCK:
    ASSIGN dTotal = dTotal + order-line.price.
  END.
  IF dTotal > 5000 THEN ASSIGN dTotal = dTotal * 0.95.
END PROCEDURE.

PROCEDURE scan-everything:
  FOR EACH item:
    DISPLAY item.item-num.
  END.
END PROCEDURE.
"""


class TestStructure:
    def test_counts_procedures_not_their_ends(self):
        # `END PROCEDURE.` is not a new procedure.
        assert len(analyze(SAMPLE).procedures) == 2

    def test_names_procedures(self):
        names = [p.name for p in analyze(SAMPLE).procedures]
        assert names == ["calculate-total", "scan-everything"]

    def test_extracts_variables_with_types(self):
        variables = analyze(SAMPLE).variables
        assert variables["iOrderNum"] == "integer"
        assert variables["dTotal"] == "decimal"

    def test_inventories_tables(self):
        assert analyze(SAMPLE).tables == ["item", "order-line"]

    def test_does_not_mistake_a_qualified_field_for_a_table(self):
        assert "order-line.order-num" not in analyze(SAMPLE).tables


class TestLockFindings:
    def test_no_lock_read_is_not_flagged(self):
        # The regression from the qualified-reference bug.
        findings = [f for f in analyze(SAMPLE).findings if f.rule == "implicit-share-lock"]
        assert all("order-line" not in f.detail for f in findings)

    def test_missing_lock_is_a_blocker(self):
        findings = analyze(SAMPLE).by_severity(Severity.BLOCKER)
        assert any("item" in f.detail for f in findings)

    def test_the_finding_explains_why_it_matters(self):
        # A rule with no rationale gets waved through in review.
        finding = analyze(SAMPLE).by_severity(Severity.BLOCKER)[0]
        assert "SHARE-LOCK" in finding.why_it_matters
        assert "web request" in finding.why_it_matters

    def test_explicit_exclusive_lock_is_accepted(self):
        source = "FIND FIRST customer WHERE customer.id = 1 EXCLUSIVE-LOCK."
        assert not [f for f in analyze(source).findings if f.rule == "implicit-share-lock"]


class TestScanFindings:
    def test_unfiltered_read_is_a_warning(self):
        findings = [f for f in analyze(SAMPLE).findings if f.rule == "unfiltered-scan"]
        assert len(findings) == 1 and "item" in findings[0].detail

    def test_a_filtered_read_is_not_flagged(self):
        source = "FOR EACH item WHERE item.active = TRUE NO-LOCK:\nEND."
        assert not [f for f in analyze(source).findings if f.rule == "unfiltered-scan"]


class TestBusinessRules:
    def test_extracts_conditions(self):
        rules = analyze(SAMPLE).business_rules
        assert any("dTotal > 5000" in rule for rule in rules)

    def test_deduplicates(self):
        source = "IF x > 10 THEN ASSIGN y = 1.\nIF x > 10 THEN ASSIGN z = 2."
        assert len(analyze(source).business_rules) == 1

    def test_flags_a_hardcoded_threshold(self):
        findings = [f for f in analyze(SAMPLE).findings if f.rule == "hardcoded-threshold"]
        assert any("5000" in f.detail for f in findings)

    def test_ignores_zero_and_one(self):
        # Structural rather than policy; flagging them buries the real findings.
        source = "IF count > 0 THEN ASSIGN x = 1."
        assert not [f for f in analyze(source).findings if f.rule == "hardcoded-threshold"]

    def test_ignores_values_inside_comments(self):
        source = "/* threshold was > 9999 before */\nIF x > 0 THEN ASSIGN y = 1."
        assert not [f for f in analyze(source).findings if f.rule == "hardcoded-threshold"]


class TestReport:
    def test_renders_a_summary(self):
        text = render_report(analyze(SAMPLE))
        assert "procedures      2" in text
        assert "BLOCKER" in text

    def test_empty_source_produces_an_empty_report(self):
        report = analyze("")
        assert report.procedures == [] and report.findings == []

    def test_comment_only_file_is_handled(self):
        assert analyze("/* nothing here */").tables == []
