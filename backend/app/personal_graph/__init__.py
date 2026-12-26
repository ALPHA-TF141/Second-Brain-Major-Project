"""
Adaptive temporal personal knowledge graph.

    extract     text -> claims (who, relation, value, valid time, hedging...)
    consolidate claims -> facts (current / previous / conflicting / tentative...)
    query       question + facts -> evidence subgraph and an answer decision
    store       SQLite persistence, provenance, correction, deletion, retention

Only ``store`` touches the database; the rest work on plain objects, which is
what the evaluation harness uses.
"""
