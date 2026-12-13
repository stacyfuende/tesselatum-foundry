from tessellatum_foundry.execution.jobs import JobStateError, _ALLOWED, _TERMINAL, _canonical_json

def test_job_request_checksum_input_is_canonical():
    assert _canonical_json({"b": 2, "a": 1}) == _canonical_json({"a": 1, "b": 2})

def test_review_pause_is_not_a_terminal_run_state():
    assert "waiting_for_review" in _ALLOWED["running"]
    assert "queued" in _ALLOWED["waiting_for_review"]
    assert _TERMINAL == {"succeeded", "failed", "cancelled"}

def test_job_state_error_is_domain_error():
    assert issubclass(JobStateError, RuntimeError)
