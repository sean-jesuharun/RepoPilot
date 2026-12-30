"""Built-in ablation profiles (Config A/B/C from the specification).

These mirror ``configs/legacy/ablation-profiles.yaml`` so the CLI works without the repo's
``configs/`` folder; a test keeps the two identical.
"""

from __future__ import annotations

from pathlib import Path

from repopilot.models import AblationProfile, load_ablation_profiles

_ALL_OFF = {
    "enable_repo_map": False,
    "enable_reproduction_gate": False,
    "enable_post_edit_hooks": False,
    "enable_governance_locks": False,
    "enable_stagnation_detector": False,
    "enable_observation_masking": False,
    "enable_retry_loop": False,
}

BUILTIN_PROFILES: dict[str, AblationProfile] = {
    "baseline": AblationProfile(
        description="Raw model + basic tools. No repo map, no reproduction gate, no hooks.",
        **_ALL_OFF,
    ),
    "governance": AblationProfile(
        description="Adds AST repo map, observation masking, and test file locks.",
        **{
            **_ALL_OFF,
            "enable_repo_map": True,
            "enable_governance_locks": True,
            "enable_observation_masking": True,
        },
    ),
    "context_only": AblationProfile(
        description="AST repo map and observation masking without OS or router locks.",
        **{
            **_ALL_OFF,
            "enable_repo_map": True,
            "enable_observation_masking": True,
        },
    ),
    "full": AblationProfile(description="Full RepoPilot harness with all features enabled."),
}
PROFILE_NAMES = tuple(BUILTIN_PROFILES)


def get_profile(name: str, profiles_file: Path | None = None) -> AblationProfile:
    """Return a profile by name, from ``profiles_file`` if given, else the built-ins.

    Raises:
        KeyError: Unknown profile name (the message lists the known ones).
    """
    profiles = load_ablation_profiles(profiles_file) if profiles_file else BUILTIN_PROFILES
    if name not in profiles:
        raise KeyError(f"Unknown profile '{name}'. Known profiles: {', '.join(profiles)}")
    return profiles[name]
