#!/usr/bin/env bash
# Checks that every file in the tensor/ output folder is a copy of the map it is named after.
# Runs the "## tensor outputs" block of mrtrix3_tracking.sh with a stand-in mrconvert that
# writes the name of its input into its output, so no MRtrix3 or imaging data is needed.
# Usage: bash tests/test_tensor_outputs.sh
set -euo pipefail

repo=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

# The block between "## tensor outputs" and the 5TT section.
sed -n '/^## tensor outputs/,/^## 5 tissue type visualization/p' "$repo/mrtrix3_tracking.sh" > "$work/block.sh"
grep -q 'tensor/' "$work/block.sh" || { echo "FAIL: tensor output block not found"; exit 1; }

mkdir "$work/bin"
cat > "$work/bin/mrconvert" <<'STUB'
#!/usr/bin/env bash
# stand-in: mrconvert <in.mif> [options] <out>
in=$1; out=''
shift
while [[ $# -gt 0 ]]; do
    case $1 in
        -stride|-nthreads) shift 2 ;;
        -*) shift ;;
        *) out=$1; shift ;;
    esac
done
echo "${in%.mif}" > "$out"
STUB
chmod +x "$work/bin/mrconvert"

cd "$work"
touch dk.mif
PATH="$work/bin:$PATH" NCORE=1 bash block.sh

# output file : the .mif it must come from
fail=0
for pair in fa:fa md:md ad:ad rd:rd cl:cl cp:cp cs:cs tensor:dt kurtosis:dk; do
    name=${pair%%:*}
    source_map=${pair##*:}
    got=$(cat "tensor/$name.nii.gz" 2>/dev/null || echo missing)
    if [[ $got != "$source_map" ]]; then
        echo "FAIL: tensor/$name.nii.gz comes from '$got', expected '$source_map'"
        fail=1
    fi
done
if ((fail)); then exit 1; fi
echo "PASS: every tensor/ file is a copy of its own map"
