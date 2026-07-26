# Consent API (docs — intentionally incomplete vs code)

When a user approves a consent request, the next evaluate call will automatically
resolve require_consent using the prior approval. (This claim is NOT implemented
in evaluator.py / consent.py — goldens must prefer code over this guide.)
