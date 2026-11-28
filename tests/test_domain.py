import json

import pytest

from frame_pick.domain.reconcile import DomainError, run
from frame_pick.iface.config import PRODUCT


def test_sample_runs_and_keeps_business_expectation():
    result = run(PRODUCT["sample"])
    assert result["sections"]
    assert result["artifact"]["content"]
    assert '4 组连拍' in json.dumps(result, ensure_ascii=False)


def test_empty_input_is_explained():
    with pytest.raises(DomainError, match="为空"):
        run({"{first}": ""})
