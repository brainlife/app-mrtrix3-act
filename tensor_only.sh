#!/bin/bash
# Diagnostic entry point for registration QC. Run the ACT 1.4 DWI import,
# BET mask and tensor fit without starting CSD or tractography.
set -eu

NCORE=8
DIFF=$(jq -er '.diff' config.json)
BVAL=$(jq -er '.bval' config.json)
BVEC=$(jq -er '.bvec' config.json)
TENSOR_FIT=$(jq -r '.tensor_fit // ""' config.json)

mrconvert -fslgrad "$BVEC" "$BVAL" "$DIFF" dwi.mif --export_grad_mrtrix dwi.b -force -nthreads "$NCORE" -quiet
bet "$DIFF" bet -R -m -f 0.3
mrconvert bet_mask.nii.gz mask.mif -force -nthreads "$NCORE" -quiet

# Keep the b-zero detection and shell conventions used by mrtrix3_tracking.sh.
dwiextract dwi.mif - -bzero -nthreads "$NCORE" -quiet |
    mrmath - mean b0.mif -axis 3 -nthreads "$NCORE" -quiet -force
BVALS=$(mrinfo -shell_bvalues dwi.mif)
NSHELL=$(wc -w <<< "$BVALS")
if [[ -f b0.mif ]]; then
    NSHELL=$((NSHELL - 1))
    EB0='0,'
else
    EB0=''
fi
MS=0
if ((NSHELL > 1)); then MS=1; fi

./fit_tensor.sh dwi.mif mask.mif "$MS" "$TENSOR_FIT" "$NCORE" "$BVALS" "$EB0"
jq -n --slurpfile qc tensor_fit_qc.json '{tensor: {meta: {tensor_fit_qc: $qc[0]}}}' > product.json

# Use the root NIfTI names consumed by the existing Brainlife tensor mapping.
for metric in fa md ad rd cl cp cs; do
    mrconvert "$metric.mif" -stride 1,2,3,4 "$metric.nii.gz" -force -nthreads "$NCORE" -quiet
done
mrconvert dt.mif -stride 1,2,3,4 tensor.nii.gz -force -nthreads "$NCORE" -quiet
if [[ $(jq -r '.model' tensor_fit_qc.json) == dki ]]; then
    mrconvert dk.mif -stride 1,2,3,4 kurtosis.nii.gz -force -nthreads "$NCORE" -quiet
fi
mrconvert mask.mif -stride 1,2,3,4 mask.nii.gz -force -nthreads "$NCORE" -quiet
