"""Immutable first managed schema. Pre-0.2 reliability_events is quarantined in place."""

import sqlalchemy as sa

metadata = sa.MetaData()


def table(name, *fields, **kwargs):
    return sa.Table(name, metadata, *fields, **kwargs)


def col(name, kind=None, **kwargs):
    if kind is None:
        kind = sa.String(100)
    return sa.Column(name, kind, nullable=False, **kwargs)


def scope():
    return col("tenant"), col("service", sa.String(120))


def identity():
    return col("id", primary_key=True)


def stamp():
    return col("created", sa.BigInteger)


events = table(
    "ingested_events",
    identity(),
    *scope(),
    stamp(),
    col("producer"),
    col("event_key", sa.String(128)),
    col("digest"),
    col("payload", sa.JSON),
    sa.UniqueConstraint("tenant", "producer", "event_key"),
)

runs = table(
    "runs",
    identity(),
    *scope(),
    stamp(),
    col("producer"),
    col("manifest", sa.JSON),
    col("sealed", sa.Boolean),
    col("digest"),
)

results = table(
    "run_results",
    col("run_id", sa.String(100), primary_key=True),
    col("case_id", primary_key=True),
    *scope(),
    col("value", sa.JSON),
    sa.ForeignKeyConstraint(["run_id"], ["runs.id"]),
)

policies = table(
    "policy_versions",
    col("id", sa.Integer, primary_key=True),
    *scope(),
    stamp(),
    col("digest"),
    col("config", sa.JSON),
)

decisions = table(
    "decisions",
    identity(),
    *scope(),
    stamp(),
    col("verdict"),
    col("evidence", sa.JSON),
    col("digest"),
)

audit = table(
    "audit_events",
    identity(),
    *scope(),
    stamp(),
    col("actor"),
    col("action"),
    col("subject"),
    col("detail", sa.JSON),
)

windows = table(
    "canary_windows",
    identity(),
    *scope(),
    stamp(),
    col("decision_id"),
    col("summary", sa.JSON),
    sa.ForeignKeyConstraint(["decision_id"], ["decisions.id"]),
)

quotas = table(
    "request_quotas",
    col("tenant", primary_key=True),
    col("minute", sa.BigInteger),
    col("used", sa.Integer),
)

for relation in (events, runs, policies, decisions, audit, windows):
    sa.Index(
        "ix_" + relation.name + "_scope", relation.c.tenant, relation.c.service, relation.c.created
    )
