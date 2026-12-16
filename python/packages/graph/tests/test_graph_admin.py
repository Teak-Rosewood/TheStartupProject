from tsp.admin.roles import allowed
from tsp.graph.admin import GRAPH_VIEWS


def test_graph_admin_views_are_read_only_and_granted_to_support():
    ids = {v.identity for v in GRAPH_VIEWS}
    assert ids == {"graph-entity", "graph-document", "graph-claim", "graph-link", "graph-series"}
    assert all(not (v.can_create or v.can_edit or v.can_delete) for v in GRAPH_VIEWS)
    assert all(allowed("support", i, "list") and allowed("support", i, "details") for i in ids)
    assert not any(allowed("support", i, "edit") or allowed("finance", i, "list") for i in ids)
