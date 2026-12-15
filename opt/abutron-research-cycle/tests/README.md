# Research-cycle tests
Run (offline, writes nothing live): cd /opt/abutron-research-cycle && /opt/abutron-rc-testenv/bin/python -m pytest -q
* pytest lives in its own venv /opt/abutron-rc-testenv (the research-os venv is untouched).
* pytest.ini limits collection to tests/ - the vendored numpy tree (vendor/, ~6800 numpy tests needing hypothesis) is NOT ours.
* conftest.py redirects ROS_LEARNER_OUT / sidecar paths to a temp dir and blocks network connects.
