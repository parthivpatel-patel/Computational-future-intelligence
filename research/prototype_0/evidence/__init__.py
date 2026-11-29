"""Evidence extraction from original filings and notices.

The package turns locally stored source bytes into candidate claims with exact
character offsets. Extraction never verifies that a source's statement is true;
every record remains a candidate for human review.
"""

PARSER_VERSION = "evidence-parser-0.1"
RULES_VERSION = "rules-v1"
