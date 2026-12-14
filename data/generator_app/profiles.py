from dataclasses import dataclass


@dataclass(frozen=True)
class Profile:
    transactions: int
    ring_count: int
    ring_members_per_ring: int
    disputes: int
    complaints: int
    device_events: int
    evidence_documents: int
    policies: int


PROFILES = {
    "small": Profile(
        transactions=1_000,
        ring_count=3,
        ring_members_per_ring=100,
        disputes=50,
        complaints=50,
        device_events=1_000,
        evidence_documents=52,
        policies=5,
    ),
    "brief": Profile(
        transactions=60_000,
        ring_count=5,
        ring_members_per_ring=100,
        disputes=3_000,
        complaints=10_000,
        device_events=20_000,
        evidence_documents=200,
        policies=20,
    ),
}
