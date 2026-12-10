"""Build quarterly actuals for a public company from SEC EDGAR XBRL company facts.

NEVER RUN AGAINST THE LIVE SERVICE. This adapter was written from the SEC's
public API documentation and tested only against small hand-made JSON
fixtures in the documented shape (``tests/fixtures/edgar/``). The sandbox it
was built in had no network access and no contact address to declare. Treat
its first live run as a test: check the provenance file against the filings.

* :mod:`pe_monitor.edgar.xbrl` - pure parsing of the ``companyfacts`` JSON:
  restatements, duplicates, quarter-from-year-to-date derivation, fiscal
  calendars.
* :mod:`pe_monitor.edgar.build` - picks tags per metric, forms EBITDA, keeps
  the latest run of complete quarters, writes CSVs and a provenance file.
* :mod:`pe_monitor.edgar.client` - the only code that touches the network:
  declared User-Agent from ``SEC_USER_AGENT``, a rate limit and a disk cache.
"""
