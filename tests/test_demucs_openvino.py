"""DSP checks for the in-process OpenVINO HTDemucs backend (no GPU needed)."""

import numpy as np

from karavoka.services.demucs_openvino import ispec, magnitude, mask_to_complex, spec


def test_spec_shape_and_roundtrip():
    x = np.random.default_rng(0).standard_normal((2, 50000)).astype(np.float32)
    z = spec(x)
    assert z.shape == (2, 2048, 49)
    m = magnitude(z)
    assert m.shape == (1, 4, 2048, 49)
    assert mask_to_complex(m[:, None]).shape == (1, 1, 2, 2048, 49)
    y = ispec(z, x.shape[-1])
    assert y.shape == x.shape
    # demucs drops the Nyquist bin and the two edge frames, so the roundtrip
    # is not sample-exact; correlation still has to be very high.
    assert np.corrcoef(x.ravel(), y.ravel())[0, 1] > 0.98
