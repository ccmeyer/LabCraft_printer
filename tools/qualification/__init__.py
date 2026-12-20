"""Python qualification helpers for LabCraft self-test runs."""

from .manifest import ManifestError, QualificationManifest, load_manifest

__all__ = [
    "CampaignError",
    "CampaignRunResult",
    "ManifestError",
    "QualificationCampaign",
    "QualificationManifest",
    "QualificationRunResult",
    "load_campaign",
    "load_manifest",
    "run_campaign",
    "run_qualification",
]


def __getattr__(name):
    # Keep the public API while allowing offline evidence readers to run
    # without loading the self-test launcher and its serial dependencies.
    if name in ("QualificationRunResult", "run_qualification"):
        from . import runner
        return getattr(runner, name)
    if name in ("CampaignError", "CampaignRunResult", "QualificationCampaign", "load_campaign", "run_campaign"):
        from . import campaign
        return getattr(campaign, name)
    raise AttributeError(name)
