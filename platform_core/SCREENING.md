# Portfolio candidate screening

screen_portfolio runs multiple explicit event queries within a single
transaction and shared edge, path and evidence budgets. Event order is
operator priority, not a risk ranking. Returns individual evidence-linked
reports, grouped event/holding findings and explicit unprocessed events.

An optional baseline contains exact event/holding pairs already known to
the operator. Omitted baseline differs from an explicitly empty baseline.
A path not in the supplied baseline is a candidate for investigation, not
a verified blind spot. No positions, weights, P&L, inference of missing
relationships or commercial model performance are claimed. Returned
disputes and incompleteness are retained. Caller identity mappings,
baseline completeness and truth of claims require independent validation.
Tests use synthetic source-linked graph records.
