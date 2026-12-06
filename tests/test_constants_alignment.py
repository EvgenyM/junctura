"""
The comment in constants.py says STAGE_* must match JobStage values
in web/core/models.py. Workers don't import Django, so the alignment
is hand-maintained — this test is the safety net.
"""
import constants
from core.models import JobStage


def test_stage_constants_match_jobstage_values():
    assert constants.STAGE_EXTRACT == JobStage.EXTRACT.value
    assert constants.STAGE_TRANSCRIBE == JobStage.TRANSCRIBE.value
    assert constants.STAGE_SUMMARIZE == JobStage.SUMMARIZE.value
