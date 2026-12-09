"""Centralized story spoiler-event taxonomy.

All event-type and severity validation should reference this module.
"""

from __future__ import annotations

from enum import StrEnum


class StoryEventType(StrEnum):
    KILLER_REVEAL = "killer_reveal"
    CASE_TRUTH_REVEAL = "case_truth_reveal"
    IDENTITY_REVEAL = "identity_reveal"
    DEATH_STATUS_REVEAL = "death_status_reveal"
    PLOT_TWIST = "plot_twist"
    RELATIONSHIP_CHANGE = "relationship_change"
    SECRET_REVEAL = "secret_reveal"
    ENDING_REVEAL = "ending_reveal"


class StorySeverity(StrEnum):
    """Policy hint for masking priority; not a model-confidence score.

    high: core answer/identity/ending reveal that should usually be masked.
    medium: important context or candidate auto-mask for high-impact types.
    low: minor or auxiliary detail that should not auto-mask by itself.
    """

    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class EvidenceType(StrEnum):
    EXPLICIT_REVEAL = "explicit_reveal"
    HINT = "hint"
    SUSPICION = "suspicion"
    MISDIRECTION = "misdirection"
    UNKNOWN = "unknown"


# Auto-masking candidates are high-impact explicit spoilers. Other types can still
# be useful as context/risk signals but should not be auto-masked by default.
AUTO_MASK_EVENT_TYPES: frozenset[StoryEventType] = frozenset(
    {
        StoryEventType.KILLER_REVEAL,
        StoryEventType.CASE_TRUTH_REVEAL,
        StoryEventType.IDENTITY_REVEAL,
        StoryEventType.DEATH_STATUS_REVEAL,
        StoryEventType.ENDING_REVEAL,
    }
)
AUXILIARY_EVENT_TYPES: frozenset[StoryEventType] = frozenset(
    set(StoryEventType) - AUTO_MASK_EVENT_TYPES
)
AUTO_MASK_SEVERITIES: frozenset[StorySeverity] = frozenset(
    {StorySeverity.HIGH, StorySeverity.MEDIUM}
)

# Severity guidance. Consumers may override by policy, but this is the default.
DEFAULT_SEVERITY_BY_TYPE: dict[StoryEventType, StorySeverity] = {
    StoryEventType.KILLER_REVEAL: StorySeverity.HIGH,
    StoryEventType.CASE_TRUTH_REVEAL: StorySeverity.HIGH,
    StoryEventType.IDENTITY_REVEAL: StorySeverity.HIGH,
    StoryEventType.DEATH_STATUS_REVEAL: StorySeverity.HIGH,
    StoryEventType.PLOT_TWIST: StorySeverity.MEDIUM,
    StoryEventType.RELATIONSHIP_CHANGE: StorySeverity.MEDIUM,
    StoryEventType.SECRET_REVEAL: StorySeverity.MEDIUM,
    StoryEventType.ENDING_REVEAL: StorySeverity.HIGH,
}


def is_auto_mask_candidate(event_type: StoryEventType, severity: StorySeverity) -> bool:
    if event_type in AUTO_MASK_EVENT_TYPES:
        return severity in AUTO_MASK_SEVERITIES
    # Plot twists/secrets/relationship changes can be sensitive, but default to
    # assistive metadata unless a later human-reviewed policy promotes them.
    return False


def allowed_event_type_values() -> list[str]:
    return [item.value for item in StoryEventType]


def allowed_severity_values() -> list[str]:
    return [item.value for item in StorySeverity]
