#!/bin/bash
# Run the ACT tensor stage on voxels where the selected DWI supports a log-signal fit.
set -euo pipefail

if [[ $# != 7 ]]; then
    echo 'Usage: fit_tensor.sh dwi.mif brain_mask.mif multishell tensor_shell threads shell_bvalues bzero_prefix' >&2
    exit 2
fi

dwi=$1
brain_mask=$2
multishell=$3
requested_shell=$4
threads=$5
shell_bvalues=$6
bzero_prefix=$7
common=(-nthreads "$threads" -force -quiet)
valid_mask=tensor_fit_valid_mask.nii.gz
excluded_mask=tensor_fit_excluded_mask.nii.gz
report=tensor_fit_qc.json
work=$(mktemp -d ./tensor-fit.XXXXXXXX)
status=''
output_counts=''

write_report() {
    status=$1
    cat > "$work/report.json" <<EOF
{
  "status": "$status",
  "model": "$model",
  "shell_selection": "$shell_selection",
  "selected_volumes": $selected_volumes,
  "original_voxels": $original_voxels,
  "valid_voxels": $valid_voxels,
  "excluded_voxels": $excluded_voxels,
  "nonfinite_input_voxels": $nonfinite_input_voxels,
  "no_positive_signal_voxels": $no_positive_signal_voxels,
  "nonfinite_output_voxels": {$output_counts}
}
EOF
    mv "$work/report.json" "$report"
}

cleanup() {
    local code=$?
    if [[ $code != 0 && $status == fitting ]]; then write_report fit_error; fi
    rm -rf -- "$work"
}
trap cleanup EXIT

count_mask() {
    local count
    count=$(mrstats "$1" -mask "$1" -output count -quiet) || return 1
    if [[ $count =~ ^[[:space:]]*([0-9]+)[[:space:]]*$ ]]; then
        printf '%s\n' "${BASH_REMATCH[1]}"
    else
        echo "Unexpected MRtrix voxel count for $1: $count" >&2
        return 1
    fi
}

selected=$dwi
shell_selection=all
if [[ -n $requested_shell ]]; then
    if grep -q -- "$requested_shell" <<< "$shell_bvalues"; then
        echo "Extracting b-${requested_shell} shell for tensor fit..."
        selected="$work/selected-shell.mif"
        dwiextract "$dwi" "$selected" -bzero -shell "${bzero_prefix}${requested_shell}" "${common[@]}"
        shell_selection=requested
    else
        echo "Requested b-value $requested_shell unavailable; fitting all shells."
        requested_shell=''
    fi
fi

model=dti
fit_options=(-bvalue_scaling false)
if [[ $multishell == 1 && -z $requested_shell ]]; then
    model=dki
    fit_options=(-dkt dk.mif -bvalue_scaling true)
fi

dimensions=$(mrinfo "$selected" -size)
read -r -a input_shape <<< "$dimensions"
if [[ ${#input_shape[@]} != 4 ]]; then
    echo "Expected a 4-D tensor fit input, got $dimensions" >&2
    exit 1
fi
selected_volumes=${input_shape[3]}

# Classify each sample before reducing. An intensity reduction alone can skip NaN.
mrcalc "$selected" -finite - -datatype bit "${common[@]}" |
    mrmath - min "$work/all-finite.mif" -axis 3 "${common[@]}"
mrmath "$selected" max "$work/max.mif" -axis 3 "${common[@]}"
mrcalc "$brain_mask" "$work/all-finite.mif" -mult "$work/max.mif" 0 -gt -mult \
    "$valid_mask" -datatype uint8 "${common[@]}"
mrcalc "$brain_mask" "$valid_mask" 0 -eq -mult "$excluded_mask" -datatype uint8 "${common[@]}"
mrcalc "$brain_mask" "$work/all-finite.mif" 0 -eq -mult "$work/nonfinite.mif" -datatype bit "${common[@]}"

original_voxels=$(count_mask "$brain_mask")
valid_voxels=$(count_mask "$valid_mask")
excluded_voxels=$(count_mask "$excluded_mask")
nonfinite_input_voxels=$(count_mask "$work/nonfinite.mif")
# These reasons are disjoint. Input containing any NaN or infinity is classified above.
no_positive_signal_voxels=$((excluded_voxels - nonfinite_input_voxels))
echo "Tensor fit mask: $valid_voxels of $original_voxels usable; $nonfinite_input_voxels nonfinite, $no_positive_signal_voxels finite with no positive signal."
if ((valid_voxels == 0)); then
    write_report empty_mask
    echo 'No usable voxels in the tensor fit mask.' >&2
    exit 1
fi
write_report fitting

echo "Fitting $model with $selected_volumes selected volumes..."
dwi2tensor -mask "$valid_mask" "$selected" dt.mif "${fit_options[@]}" "${common[@]}"

check_output() {
    local name=$1 expected=$2 dimensions invalid
    local -a shape
    dimensions=$(mrinfo "$name.mif" -size)
    read -r -a shape <<< "$dimensions"
    if [[ ${shape[*]:0:3} != "${input_shape[*]:0:3}" || ${#shape[@]} -gt 4 || ${shape[3]:-1} != "$expected" ]]; then
        echo "Unexpected dimensions for tensor fit output $name: $dimensions (expected ${input_shape[*]:0:3}, $expected component(s))" >&2
        write_report invalid_output_shape
        exit 1
    fi
    if ((expected > 1)); then
        mrcalc "$name.mif" -finite - -datatype bit "${common[@]}" |
            mrmath - min "$work/finite-output.mif" -axis 3 "${common[@]}"
        mrcalc "$valid_mask" "$work/finite-output.mif" 0 -eq -mult "$work/invalid.mif" -datatype bit "${common[@]}"
    else
        mrcalc "$valid_mask" "$name.mif" -finite 0 -eq -mult "$work/invalid.mif" -datatype bit "${common[@]}"
    fi
    invalid=$(count_mask "$work/invalid.mif")
    output_counts+="${output_counts:+, }\"$name\": $invalid"
    if ((invalid > 0)); then
        echo "$name contains nonfinite values in $invalid of $valid_voxels eligible voxels." >&2
        write_report nonfinite_output
        exit 1
    fi
}

check_output dt 6
if [[ $model == dki ]]; then check_output dk 15; fi
tensor2metric -mask "$valid_mask" -adc md.mif -fa fa.mif -ad ad.mif -rd rd.mif \
    -cl cl.mif -cp cp.mif -cs cs.mif dt.mif "${common[@]}"
for scalar in md fa ad rd cl cp cs; do check_output "$scalar" 1; done
write_report ok
