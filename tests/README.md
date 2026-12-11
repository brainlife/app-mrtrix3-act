# Tensor-fit regression tests

The suite executes the production `fit_tensor.sh` with real MRtrix 3.0_RC3 commands.
It generates tiny synthetic NIfTI images and gradients with Python's standard
library. It needs Python 3.5 or later, Bash, and the RC3 commands on `PATH`.
No participant data or additional Python packages are required.

```sh
bash tests/run_tensor_guard.sh
```

With a locally cached container containing RC3 and Python 3, run from the repository
root. This tested image uses `/mrtrix3/bin` for MRtrix commands:

```sh
docker run --rm --pull never --platform linux/amd64 --network none --read-only \
  --mount "type=bind,source=$PWD,target=/app,readonly" \
  --tmpfs /tmp:exec \
  --env PATH=/mrtrix3/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
  --env PYTHONDONTWRITEBYTECODE=1 \
  --entrypoint /bin/bash brainlife/vncserver-mrview:4.2 \
  /app/tests/run_tensor_guard.sh
```

Temporary storage must allow execution because failure tests place a wrapper
around the real fitter or metric command to inject one nonfinite output. The
underlying fits run normally; the wrapper tests the final validation gate.

Checks cover all-shell DKI, selected-shell and single-shell DTI, absent-shell
fallback, negative/zero/nonfinite inputs, original-mask exclusion, an empty valid
mask, and nonfinite scalar/tensor/kurtosis output rejection. Valid outputs must
remain bit-for-bit identical to the original fitting commands, and excluded
voxels must be zero outside the saved validity mask.
