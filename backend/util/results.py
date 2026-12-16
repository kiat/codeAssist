_NO_DEFAULT = object()


def results_score(payload, default=_NO_DEFAULT):
    """Total score from a Gradescope-format results.json payload.

    Per the Gradescope spec, a top-level "score" overrides the tests; without
    one, the total is the sum of tests[].score. Gradescope's Java sample (jh61b)
    only writes per-test scores. Raises ValueError when there is neither,
    unless a default is given.
    """
    if isinstance(payload, dict):
        if payload.get("score") is not None:
            return payload["score"]
        tests = payload.get("tests")
        if isinstance(tests, list) and tests:
            try:
                return sum(float(t.get("score") or 0) for t in tests if isinstance(t, dict))
            except (TypeError, ValueError):
                pass
    if default is not _NO_DEFAULT:
        return default
    raise ValueError("results.json has no score and no scored tests")
